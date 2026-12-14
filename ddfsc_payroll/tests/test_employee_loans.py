"""Acceptance scenarios EL-01 .. EL-18 for employee loans and purchase advances."""
import base64
from datetime import date, timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import TransactionCase, tagged

Y = 2027  # payroll periods in the future, so nothing turns overdue by today's date


@tagged("post_install", "-at_install")
class TestEmployeeLoans(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        group_user = cls.env.ref("base.group_user")
        cls.employee_user = cls._user("loan.employee", [group_user])
        cls.other_user = cls._user("loan.other", [group_user])
        finance_groups = [group_user, cls.env.ref("hr.group_hr_user"), cls.env.ref("payroll.group_payroll_manager")]
        cls.finance_1 = cls._user("loan.finance1", finance_groups)
        cls.finance_2 = cls._user("loan.finance2", finance_groups)

        cls.employee = cls.env["hr.employee"].create({"name": "Loan Test Employee", "user_id": cls.employee_user.id})
        cls.other_employee = cls.env["hr.employee"].create({"name": "Other Employee", "user_id": cls.other_user.id})
        cls.structure = cls.env["hr.payroll.structure"].create({
            "name": "Loan Test Structure", "code": "LOAN_TEST",
            "rule_ids": [(4, cls.env.ref("ddfsc_payroll.rule_loan_repayment").id),
                         (4, cls.env.ref("ddfsc_payroll.rule_advance_recovery").id)],
        })
        for employee in (cls.employee, cls.other_employee):
            employee.version_id.write({"contract_date_start": date(2026, 1, 1), "wage": 6000.0,
                                       "struct_id": cls.structure.id, "name": "Loan Test Contract"})
        cls.contract = cls.employee.version_id
        cls.loan_type = cls.env["ddfsc.loan.type"].create({
            "name": "Test Loan", "code": "TEST_LOAN", "transaction_type": "employee_loan",
            "maximum_months_basic": 3, "maximum_term_months": 12, "maximum_net_deduction_percent": 30,
        })
        cls.advance_type = cls.env["ddfsc.loan.type"].create({
            "name": "Test Advance", "code": "TEST_ADV", "transaction_type": "purchase_advance",
            "approval_route": "hr_finance", "maximum_months_basic": 0, "settlement_days": 7,
            "maximum_net_deduction_percent": 30,
        })

    @classmethod
    def _user(cls, login, groups):
        return cls.env["res.users"].create({
            "name": login, "login": login, "email": "%s@example.com" % login,
            "group_ids": [(6, 0, [group.id for group in groups])],
        })

    # ------------------------------------------------------------------ helpers
    def _loan(self, amount=3000.0, months=3, **values):
        vals = {"employee_id": self.employee.id, "transaction_type": "employee_loan",
                "loan_type_id": self.loan_type.id, "amount": amount, "term_months": months,
                "purpose": "Test loan", "requested_date": date(Y, 1, 1)}
        vals.update(values)
        return self.env["ddfsc.employee.loan"].create(vals)

    def _approve(self, loan):
        loan.action_submit()
        if loan.state == "submitted":
            loan.action_manager_approve()
        if loan.state == "manager":
            loan.action_hr_approve()
        loan.action_finance_approve()
        return loan

    def _disburse(self, loan, when=date(Y, 1, 5)):
        loan.write({"disbursement_date": when, "disbursement_reference": "DISB-%s" % loan.id})
        loan.action_disburse()
        return loan

    def _active_loan(self, **values):
        return self._disburse(self._approve(self._loan(**values)))

    def _advance(self, amount=2000.0, when=date(Y, 1, 5)):
        advance = self.env["ddfsc.employee.loan"].create({
            "employee_id": self.employee.id, "transaction_type": "purchase_advance",
            "loan_type_id": self.advance_type.id, "amount": amount, "purpose": "Buy spare parts",
            "requested_date": when,
        })
        return self._disburse(self._approve(advance), when)

    def _payslip(self, month, employee=None):
        employee = employee or self.employee
        slip = self.env["hr.payslip"].create({
            "name": "Loan payslip", "employee_id": employee.id, "contract_id": employee.version_id.id,
            "struct_id": self.structure.id, "date_from": date(Y, month, 1), "date_to": date(Y, month, 28),
        })
        inputs = slip.get_inputs(employee.version_id, slip.date_from, slip.date_to)
        slip.write({"input_line_ids": [(0, 0, line) for line in inputs if line.get("code") in ("LOAN_DED", "ADV_REC")]})
        return slip

    def _confirm(self, slip):
        slip.with_context(without_compute_sheet=True).action_payslip_done()
        return slip

    def _input(self, slip, code="LOAN_DED"):
        return slip.input_line_ids.filtered(lambda line: line.code == code)

    def _attachment(self, user=None):
        Attachment = self.env["ir.attachment"].with_user(user) if user else self.env["ir.attachment"]
        return Attachment.create({"name": "evidence.txt", "datas": base64.b64encode(b"evidence")})

    # ------------------------------------------------------------------ EL-01 request and approval
    def test_el01_request_follows_approval_route_and_is_interest_free(self):
        loan = self._loan()
        self.assertEqual(loan.state, "draft")
        self.assertTrue(loan.name.startswith("LOAN/"))
        loan.action_submit()
        self.assertEqual(loan.state, "submitted")
        loan.action_manager_approve(); loan.action_hr_approve()
        self.assertEqual(loan.state, "hr")
        loan.action_finance_approve()
        self.assertEqual(loan.state, "approved")
        self.assertEqual(loan.approved_amount, 3000)
        with self.assertRaises(ValidationError):
            self.loan_type.interest_rate = 5
        advance = self.env["ddfsc.employee.loan"].create({
            "employee_id": self.employee.id, "transaction_type": "purchase_advance",
            "loan_type_id": self.advance_type.id, "amount": 500, "purpose": "Stationery"})
        self.assertTrue(advance.name.startswith("ADV/"))
        advance.action_submit()
        self.assertEqual(advance.state, "manager", "HR → Finance route skips the manager step")

    def test_el01b_finance_approval_needs_payroll_manager(self):
        loan = self._loan()
        loan.action_submit(); loan.action_manager_approve(); loan.action_hr_approve()
        with self.assertRaises(AccessError):
            loan.with_user(self.employee_user).action_finance_approve()

    # ------------------------------------------------------------------ EL-02 custom schedule
    def test_el02_custom_installments_must_equal_principal(self):
        loan = self._loan(amount=3000, months=0)
        loan.write({"repayment_ids": [(0, 0, {"sequence": 1, "due_date": date(Y, 2, 1), "total_due": 500}),
                                      (0, 0, {"sequence": 2, "due_date": date(Y, 3, 1), "total_due": 1500})]})
        loan.action_submit(); loan.action_manager_approve(); loan.action_hr_approve()
        with self.assertRaises(ValidationError):
            loan.action_finance_approve()
        loan.write({"repayment_ids": [(0, 0, {"sequence": 3, "due_date": date(Y, 4, 1), "total_due": 1000})]})
        loan.action_finance_approve()
        self.assertEqual(loan.repayment_ids.mapped("total_due"), [500, 1500, 1000])
        with self.assertRaises(UserError):
            loan.repayment_ids[0].total_due = 600  # approved schedule: only through an authorized change

    # ------------------------------------------------------------------ EL-03 disbursement and ledger
    def test_el03_disbursement_posts_transaction_and_balance(self):
        loan = self._active_loan()
        self.assertEqual(loan.state, "disbursed")
        self.assertEqual(loan.transaction_ids.ledger_type, "disbursement")
        self.assertEqual(loan.outstanding_balance, 3000)
        self.assertTrue(all(line.state == "scheduled" for line in loan.repayment_ids))
        with self.assertRaises(UserError):
            loan.transaction_ids.amount = 1
        with self.assertRaises(UserError):
            loan.transaction_ids.unlink()

    # ------------------------------------------------------------------ EL-04 payroll deduction
    def test_el04_payroll_deducts_scheduled_installment(self):
        loan = self._active_loan()
        slip = self._payslip(2)
        self.assertEqual(self._input(slip).amount, 1000)
        self._confirm(slip)
        first = loan.repayment_ids[0]
        self.assertEqual(first.state, "paid")
        self.assertEqual(first.paid_payslip_id, slip)
        self.assertEqual(loan.outstanding_balance, 2000)
        for month in (3, 4):
            self._confirm(self._payslip(month))
        self.assertEqual(loan.outstanding_balance, 0)
        self.assertEqual(loan.state, "closed")

    # ------------------------------------------------------------------ EL-05 limit and carry-forward
    def test_el05_deduction_limit_carries_shortfall_forward(self):
        self.loan_type.maximum_net_deduction_percent = 10  # 600 of a 6000 wage
        loan = self._active_loan()
        slip = self._confirm(self._payslip(2))
        self.assertEqual(self._input(slip).amount, 600)
        first, second = loan.repayment_ids.sorted("sequence")[:2]
        self.assertEqual((first.total_due, first.original_amount, first.state), (600, 1000, "paid"))
        self.assertEqual(second.total_due, 1400)
        self.assertEqual(loan.outstanding_balance, 2400)

    def test_el05b_new_installment_policy(self):
        self.loan_type.write({"maximum_net_deduction_percent": 10, "shortfall_policy": "new_installment"})
        loan = self._active_loan()
        self._confirm(self._payslip(2))
        self.assertEqual(len(loan.repayment_ids), 4)
        self.assertEqual(loan.repayment_ids.sorted("sequence")[-1].total_due, 400)
        self.assertEqual(sum(loan.repayment_ids.mapped("total_due")), 3000)

    # ------------------------------------------------------------------ EL-06 no double deduction
    def test_el06_no_double_deduction(self):
        loan = self._active_loan()
        slip = self._confirm(self._payslip(2))
        self._confirm(slip)  # confirming again posts nothing new
        self.assertEqual(len(loan.transaction_ids.filtered(lambda tx: tx.payslip_id)), 1)
        with self.assertRaises(ValidationError):
            self._payslip(2)  # a second payslip for the same month is refused outright
        draft = self.env["hr.payslip"].new({
            "employee_id": self.employee.id, "contract_id": self.contract.id, "struct_id": self.structure.id,
            "date_from": date(Y, 2, 1), "date_to": date(Y, 2, 28)})
        inputs = draft.get_inputs(self.contract, date(Y, 2, 1), date(Y, 2, 28))
        self.assertFalse(sum(line.get("amount", 0) for line in inputs if line.get("code") == "LOAN_DED"),
                         "an installment already deducted is not offered again")
        stale = self.env["hr.payslip"].create({  # a later payslip carrying the already-deducted installment
            "name": "Stale", "employee_id": self.employee.id, "contract_id": self.contract.id,
            "struct_id": self.structure.id, "date_from": date(Y, 3, 1), "date_to": date(Y, 3, 28),
            "input_line_ids": [(0, 0, {"name": "Loan", "code": "LOAN_DED", "amount": 1000,
                                       "contract_id": self.contract.id,
                                       "loan_installment_ids": [(6, 0, loan.repayment_ids[0].ids)]})],
        })
        with self.assertRaises(UserError):
            self._confirm(stale)

    # ------------------------------------------------------------------ EL-07 reversal
    def test_el07_payslip_refund_reverses_deduction(self):
        loan = self._active_loan()
        slip = self._confirm(self._payslip(2))
        self.assertEqual(loan.outstanding_balance, 2000)
        slip.refund_sheet()
        self.assertEqual(loan.outstanding_balance, 3000)
        original = loan.transaction_ids.filtered(lambda tx: tx.payslip_id == slip and not tx.reversal_of_id)
        self.assertTrue(original.reversed)
        self.assertTrue(loan.transaction_ids.filtered("reversal_of_id"))
        self.assertNotEqual(loan.repayment_ids[0].state, "paid")
        again = self._payslip(3)
        self.assertEqual(self._input(again).amount, 1800, "the reversed installment is due again (within the 30% limit)")

    # ------------------------------------------------------------------ EL-08 schedule change
    def test_el08_schedule_change_needs_authorization_and_keeps_history(self):
        loan = self._active_loan()
        self._confirm(self._payslip(2))
        revision = self.env["ddfsc.loan.schedule.revision"].create({"loan_id": loan.id, "reason": "Hardship"})
        self.assertEqual(revision.amount_to_schedule, 2000)
        revision.line_ids.unlink()
        revision.write({"line_ids": [(0, 0, {"due_date": date(Y, 3, 1), "amount": 500}),
                                     (0, 0, {"due_date": date(Y, 4, 1), "amount": 500}),
                                     (0, 0, {"due_date": date(Y, 5, 1), "amount": 500})]})
        with self.assertRaises(ValidationError):
            revision.action_approve()  # totals 1500, 2000 is due
        revision.write({"line_ids": [(0, 0, {"due_date": date(Y, 6, 1), "amount": 500})]})
        with self.assertRaises(AccessError):
            revision.with_user(self.employee_user).action_approve()
        revision.with_user(self.finance_1).action_approve()
        self.assertEqual(revision.state, "approved")
        self.assertIn('"state": "scheduled"', revision.previous_schedule)
        live = loan.repayment_ids.filtered(lambda line: line.state not in ("cancelled",))
        self.assertEqual(sum(live.mapped("total_due")), 3000)
        self.assertEqual(loan.repayment_ids.sorted("sequence")[0].state, "paid", "paid installment untouched")

    # ------------------------------------------------------------------ EL-09/10 advance receipts and return
    def test_el09_multiple_receipts_reviewed_independently(self):
        advance = self._advance(2000)
        self.assertEqual(advance.settlement_deadline, date(Y, 1, 12))
        Expense = self.env["ddfsc.advance.expense"]
        receipts = Expense.create([
            {"advance_id": advance.id, "description": "Bearings", "amount": 800, "attachment_ids": [(6, 0, self._attachment().ids)]},
            {"advance_id": advance.id, "description": "Belts", "amount": 500, "attachment_ids": [(6, 0, self._attachment().ids)]},
        ])
        receipts.action_submit()
        receipts[0].action_approve()
        receipts[1].rejection_reason = "Receipt unreadable"
        receipts[1].action_reject()
        self.assertEqual(advance.outstanding_balance, 1200)
        self.assertEqual(advance.state, "partially_settled")
        self.assertEqual(receipts.mapped("state"), ["approved", "rejected"])

    def test_el10_receipts_and_returned_funds_settle_the_advance(self):
        advance = self._advance(2000)
        receipt = self.env["ddfsc.advance.expense"].create({
            "advance_id": advance.id, "description": "Parts", "amount": 1500,
            "attachment_ids": [(6, 0, self._attachment().ids)]})
        receipt.action_submit(); receipt.action_approve()
        self.assertNotEqual(advance.state, "settled", "not settled while a balance remains")
        settlement = self.env["ddfsc.loan.settlement"].create({
            "loan_id": advance.id, "settlement_type": "cash_return", "amount": 500, "reference": "CASH-1"})
        settlement.action_submit(); settlement.action_approve()
        self.assertEqual(advance.outstanding_balance, 0)
        self.assertEqual(advance.state, "settled")

    # ------------------------------------------------------------------ EL-11 over-settlement
    def test_el11_over_settlement_is_prevented(self):
        advance = self._advance(1000)
        receipt = self.env["ddfsc.advance.expense"].create({
            "advance_id": advance.id, "description": "Too much", "amount": 1200,
            "attachment_ids": [(6, 0, self._attachment().ids)]})
        with self.assertRaises(ValidationError):
            receipt.action_submit()
        settlement = self.env["ddfsc.loan.settlement"].create({
            "loan_id": advance.id, "settlement_type": "cash_return", "amount": 1500, "reference": "X"})
        with self.assertRaises(ValidationError):
            settlement.action_submit()
        no_evidence = self.env["ddfsc.advance.expense"].create({
            "advance_id": advance.id, "description": "No receipt", "amount": 100})
        with self.assertRaises(ValidationError):
            no_evidence.action_submit()

    # ------------------------------------------------------------------ EL-12 payroll recovery of an advance
    def test_el12_finance_authorized_payroll_recovery(self):
        advance = self._advance(1000)
        settlement = self.env["ddfsc.loan.settlement"].create({
            "loan_id": advance.id, "settlement_type": "payroll_recovery", "amount": 1000,
            "recovery_start_date": date(Y, 2, 1), "recovery_months": 2})
        settlement.action_submit()
        with self.assertRaises(AccessError):
            settlement.with_user(self.employee_user).action_approve()
        settlement.action_approve()
        self.assertEqual(settlement.installment_ids.mapped("total_due"), [500, 500])
        slip = self._confirm(self._payslip(2))
        self.assertEqual(self._input(slip, "ADV_REC").amount, 500)
        self.assertEqual(advance.payroll_recovery_amount, 500)
        self._confirm(self._payslip(3))
        self.assertEqual(advance.state, "settled")

    # ------------------------------------------------------------------ EL-13 write-off
    def test_el13_writeoff_needs_reason_evidence_and_second_approver(self):
        advance = self._advance(1000)
        Settlement = self.env["ddfsc.loan.settlement"].with_user(self.finance_1)
        writeoff = Settlement.create({"loan_id": advance.id, "settlement_type": "writeoff", "amount": 1000})
        with self.assertRaises(ValidationError):
            writeoff.action_submit()
        writeoff.write({"reason": "Employee deceased", "attachment_ids": [(6, 0, self._attachment(self.finance_1).ids)]})
        writeoff.action_submit()
        with self.assertRaises(AccessError):
            writeoff.action_approve()  # same user who requested it
        writeoff.with_user(self.finance_2).action_approve()
        self.assertEqual(advance.state, "written_off")
        self.assertEqual(advance.writeoff_amount, 1000)

    def test_el13b_writeoff_posts_accounting_entry_when_configured(self):
        journal = self.env["account.journal"].search([("type", "=", "cash"), ("company_id", "=", self.company.id)], limit=1)
        if not journal:
            self.skipTest("No cash journal (chart of accounts not installed).")
        Account = self.env["account.account"]
        receivable = Account.create({"name": "Employee advances", "code": "141999", "account_type": "asset_current"})
        writeoff_account = Account.create({"name": "Advance write-offs", "code": "689999", "account_type": "expense"})
        self.advance_type.write({"journal_id": journal.id, "receivable_account_id": receivable.id,
                                 "writeoff_account_id": writeoff_account.id, "expense_account_id": writeoff_account.id})
        advance = self._advance(1000)
        self.assertTrue(advance.transaction_ids.account_move_id, "disbursement entry posted")
        writeoff = self.env["ddfsc.loan.settlement"].create({
            "loan_id": advance.id, "settlement_type": "writeoff", "amount": 1000, "reason": "Uncollectable",
            "attachment_ids": [(6, 0, self._attachment().ids)]})
        writeoff.action_submit(); writeoff.action_approve()
        move = writeoff.transaction_ids.account_move_id
        self.assertEqual(move.state, "posted")
        self.assertEqual(move.line_ids.filtered(lambda line: line.debit).account_id, writeoff_account)

    # ------------------------------------------------------------------ EL-14 deadlines and overdue
    def test_el14_deadline_policy_reminders_and_overdue(self):
        today = fields.Date.context_today(self.env.user)
        advance = self._advance(1000, when=today - timedelta(days=10))
        self.assertEqual(advance.settlement_deadline, today - timedelta(days=3))
        self.advance_type.settlement_days = 60  # a policy change does not move existing deadlines
        self.assertEqual(advance.settlement_deadline, today - timedelta(days=3))
        self.env["ddfsc.employee.loan"]._cron_overdue_and_reminders()
        self.assertEqual(advance.state, "overdue")
        self.assertTrue(advance.activity_ids or advance.message_ids)
        self.advance_type.settlement_days = 7
        upcoming = self._advance(500, when=today - timedelta(days=6))  # due tomorrow: reminder window
        self.env["ddfsc.employee.loan"]._cron_overdue_and_reminders()
        self.assertEqual(upcoming.last_reminder_date, today)
        self.advance_type.overdue_policy = "block"
        blocked = self.env["ddfsc.employee.loan"].create({
            "employee_id": self.employee.id, "transaction_type": "purchase_advance",
            "loan_type_id": self.advance_type.id, "amount": 100, "purpose": "Another"})
        with self.assertRaises(UserError):
            blocked.action_submit()

    def test_el14b_return_date_basis(self):
        self.advance_type.deadline_basis = "return"
        advance = self.env["ddfsc.employee.loan"].create({
            "employee_id": self.employee.id, "transaction_type": "purchase_advance", "loan_type_id": self.advance_type.id,
            "amount": 300, "purpose": "Field trip", "return_date": date(Y, 3, 1)})
        self._disburse(self._approve(advance))
        self.assertEqual(advance.settlement_deadline, date(Y, 3, 8))

    # ------------------------------------------------------------------ EL-15 extension
    def test_el15_deadline_extension_with_reason_and_audit(self):
        today = fields.Date.context_today(self.env.user)
        advance = self._advance(1000, when=today - timedelta(days=10))
        self.env["ddfsc.employee.loan"]._cron_overdue_and_reminders()
        self.assertEqual(advance.state, "overdue")
        extension = self.env["ddfsc.loan.deadline.extension"].create({
            "loan_id": advance.id, "new_deadline": today + timedelta(days=10), "reason": "Supplier delayed"})
        with self.assertRaises(AccessError):
            extension.with_user(self.employee_user).action_approve()
        extension.action_approve()
        self.assertEqual(advance.settlement_deadline, today + timedelta(days=10))
        self.assertEqual(extension.old_deadline, today - timedelta(days=3))
        self.assertTrue(extension.approved_by)
        self.assertEqual(advance.state, "disbursed")

    # ------------------------------------------------------------------ EL-16/17 exit
    def test_el16_exit_flags_balances_and_limits_final_payroll(self):
        loan = self._active_loan(amount=6000, months=6)
        advance = self._advance(1000)
        self.employee.departure_date = date(Y, 2, 28)
        self.assertTrue(loan.exit_flagged and advance.exit_flagged)
        self.assertEqual(self.employee.ddfsc_loan_liability, 7000)
        exit_file = self.env["ddfsc.loan.exit.settlement"].create({
            "employee_id": self.employee.id, "departure_date": date(Y, 2, 28), "method": "final_payroll"})
        self.assertEqual(exit_file.total_outstanding, 7000)
        self.assertAlmostEqual(exit_file.recovery_limit, 1999.8, places=2)
        with self.assertRaises(ValidationError):
            exit_file.action_approve()  # 7000 is above one third of 6000
        exit_file.write({"method": "both"})
        for line in exit_file.line_ids:
            line.write({"payroll_amount": 1000 if line.loan_id == loan else 500,
                        "manual_amount": 0 if line.loan_id == loan else 500})
        exit_file.action_approve()
        self.assertTrue(all(line.state in ("cancelled", "paid") for line in loan.repayment_ids.filtered(
            lambda item: item.kind == "installment")))
        slip = self._confirm(self._payslip(2))
        self.assertEqual(self._input(slip).amount, 1000)
        self.assertEqual(self._input(slip, "ADV_REC").amount, 500)
        self.assertEqual(loan.outstanding_balance, 5000, "unrecovered balance stays visible")
        exit_file.action_record_manual()
        manual = exit_file.line_ids.settlement_id
        manual.write({"reference": "CASH-EXIT"})
        manual.action_submit(); manual.action_approve()
        self.assertEqual(advance.state, "settled")
        exit_file.action_reconcile()
        self.assertEqual(exit_file.state, "done")
        self.assertEqual(exit_file.total_unrecovered, 5000)
        self.assertEqual(loan.state, "disbursed", "only Finance can close or write off the rest")

    def test_el17_override_reason_allows_recovery_above_limit(self):
        self._active_loan(amount=3000, months=3)
        exit_file = self.env["ddfsc.loan.exit.settlement"].create({
            "employee_id": self.employee.id, "departure_date": date(Y, 2, 28), "method": "final_payroll",
            "override_reason": "Employee signed consent; Legal confirmed."})
        exit_file.action_approve()
        self.assertEqual(exit_file.state, "approved")
        report = self.env["ir.actions.report"]._render_qweb_html("ddfsc_payroll.report_loan_liability", exit_file.ids)
        self.assertIn("Liability Statement", str(report[0]))

    # ------------------------------------------------------------------ EL-18 record access
    def test_el18_employee_sees_only_own_records(self):
        own = self._loan().with_user(self.employee_user)
        other = self._loan(employee_id=self.other_employee.id)
        Loan = self.env["ddfsc.employee.loan"].with_user(self.employee_user)
        self.assertEqual(Loan.search([]), own)
        with self.assertRaises(AccessError):
            other.with_user(self.employee_user).read(["amount"])
        # Employees do not request loans themselves: HR or Payroll records them.
        with self.assertRaises(AccessError):
            Loan.create({"employee_id": self.employee.id, "transaction_type": "employee_loan",
                         "loan_type_id": self.loan_type.id, "amount": 100, "term_months": 1,
                         "purpose": "Self-service"})
        for action in ("action_submit", "action_cancel", "action_finance_approve"):
            with self.assertRaises(AccessError):
                getattr(own, action)()
        with self.assertRaises(AccessError):
            own.write({"amount": 200})
        recorded = self.env["ddfsc.employee.loan"].with_user(self.finance_1).create({
            "employee_id": self.employee.id, "transaction_type": "employee_loan",
            "loan_type_id": self.loan_type.id, "amount": 100, "term_months": 1, "purpose": "Recorded by HR"})
        recorded.action_submit()
        self.assertEqual(recorded.employee_id, self.employee)
        self.assertIn(recorded, Loan.search([]))
        self.assertFalse(self.env["ddfsc.loan.transaction"].with_user(self.other_user).search([
            ("loan_id", "=", own.id)]))

    # ------------------------------------------------------------------ batch generation and recovery plans
    def test_el19_batch_generated_payslip_carries_loan_inputs(self):
        """The batch wizard builds payslips from an empty recordset; the loan input must still appear."""
        self._active_loan(amount=3000, months=3)
        values = self.env["hr.payslip"].get_payslip_vals(
            date(Y, 2, 1), date(Y, 2, 28), self.employee.id, contract_id=False)["value"]  # as the wizard calls it
        amounts = {line.get("code"): line.get("amount") for line in values.get("input_line_ids", [])
                   if isinstance(line, dict)}
        self.assertEqual(amounts.get("LOAN_DED"), 1000)

    def test_el20_approved_recovery_plan_is_not_overdue(self):
        """An advance past its deadline is not overdue while an approved payroll recovery covers the balance."""
        advance = self._advance(1000, when=date(2026, 1, 5))
        advance._refresh_state()
        self.assertEqual(advance.state, "overdue")
        settlement = self.env["ddfsc.loan.settlement"].create({
            "loan_id": advance.id, "settlement_type": "payroll_recovery", "amount": 1000,
            "recovery_start_date": date(Y, 2, 1), "recovery_months": 2})
        settlement.action_submit()
        settlement.action_approve()
        self.assertNotEqual(advance.state, "overdue")
