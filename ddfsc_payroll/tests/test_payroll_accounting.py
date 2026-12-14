"""A confirmed payslip posts a balanced salary entry to the configured accounts."""
from datetime import date

from odoo.tests.common import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestPayrollAccounting(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        Account = cls.env["account.account"]

        def account(code, name, kind):
            return Account.create({"code": code, "name": name, "account_type": kind})

        cls.expense = account("TPA610", "Test salary expense", "expense")
        cls.er_expense = account("TPA611", "Test employer pension expense", "expense")
        cls.payable = account("TPA220", "Test salary payable", "liability_current")
        cls.paye = account("TPA221", "Test PAYE payable", "liability_current")
        cls.pension = account("TPA222", "Test pension payable", "liability_current")
        cls.other = account("TPA223", "Test other deductions", "liability_current")
        cls.journal = cls.env["account.journal"].create({"name": "Test Salaries", "code": "TSAL", "type": "general"})
        cls.structure = cls.env.ref("ddfsc_payroll.structure_ethiopian_monthly")
        cls.employee = cls.env["hr.employee"].create({"name": "Accounting Test Employee"})
        cls.employee.version_id.write({"contract_date_start": date(2026, 1, 1), "wage": 10000.0,
                                       "struct_id": cls.structure.id})

    def _configure(self):
        settings = self.env["res.config.settings"].create({
            "ddfsc_payroll_journal_id": self.journal.id,
            "ddfsc_salary_expense_account_id": self.expense.id,
            "ddfsc_employer_pension_expense_account_id": self.er_expense.id,
            "ddfsc_salary_payable_account_id": self.payable.id,
            "ddfsc_income_tax_payable_account_id": self.paye.id,
            "ddfsc_pension_payable_account_id": self.pension.id,
            "ddfsc_other_deduction_account_id": self.other.id,
        })
        settings.execute()

    def _payslip(self, month):
        slip = self.env["hr.payslip"].create({
            "employee_id": self.employee.id, "contract_id": self.employee.version_id.id,
            "struct_id": self.structure.id, "date_from": date(2027, month, 1), "date_to": date(2027, month, 28),
            "journal_id": self.journal.id,
        })
        inputs = slip.get_inputs(self.employee.version_id, slip.date_from, slip.date_to)
        slip.write({"input_line_ids": [(0, 0, line) for line in inputs]})
        slip.compute_sheet()
        return slip

    def _balance(self, move, account):
        lines = move.line_ids.filtered(lambda line: line.account_id == account)
        return sum(lines.mapped("debit")) - sum(lines.mapped("credit"))

    def test_confirmed_payslip_posts_balanced_salary_entry(self):
        self._configure()
        slip = self._payslip(1)
        slip.action_payslip_done()
        move = slip.move_id
        self.assertEqual(move.state, "posted")
        self.assertEqual(move.journal_id, self.journal)
        self.assertAlmostEqual(sum(move.line_ids.mapped("debit")), sum(move.line_ids.mapped("credit")), 2)
        self.assertAlmostEqual(self._balance(move, self.expense), 10000.0, 2)   # basic salary
        self.assertAlmostEqual(self._balance(move, self.er_expense), 1100.0, 2)  # employer pension 11%
        self.assertAlmostEqual(self._balance(move, self.pension), -1800.0, 2)   # 7% + 11%
        self.assertAlmostEqual(self._balance(move, self.paye), -1650.0, 2)     # 10,000 x 25% - 850
        self.assertAlmostEqual(self._balance(move, self.payable), -7650.0, 2)  # net pay
        self.assertFalse(move.line_ids.filtered(lambda line: "Adjustment" in (line.name or "")))

    def test_payslip_confirmed_before_setup_can_be_posted_later(self):
        rules = self.structure.rule_ids
        rules.write({"account_debit": False, "account_credit": False})
        slip = self._payslip(2)
        slip.action_payslip_done()
        self.assertFalse(slip.move_id)
        run = self.env["hr.payslip.run"].create({"name": "Closed test batch", "date_start": slip.date_from,
                                                 "date_end": slip.date_to})
        slip.payslip_run_id = run
        run.write({"state": "close"})
        self._configure()
        slip.action_ddfsc_post_accounting()
        self.assertEqual(slip.move_id.state, "posted")
        self.assertAlmostEqual(self._balance(slip.move_id, self.payable), -7650.0, 2)

    def test_one_live_payslip_per_employee_and_period(self):
        from odoo.exceptions import ValidationError
        first = self._payslip(3)
        with self.assertRaises(ValidationError):
            self._payslip(3)
        # Refunding the first payslip frees the period for a corrected one.
        first.action_payslip_done()
        first.refund_sheet()
        corrected = self._payslip(3)
        self.assertEqual(corrected.state, "verify")

    def test_batch_generation_skips_employees_already_paid(self):
        existing = self._payslip(4)
        run = self.env["hr.payslip.run"].create({"name": "April batch", "date_start": existing.date_from,
                                                 "date_end": existing.date_to})
        other = self.env["hr.employee"].create({"name": "Second Accounting Employee"})
        other.version_id.write({"contract_date_start": date(2026, 1, 1), "wage": 5000.0, "struct_id": self.structure.id})
        self.env["hr.payslip.employees"].with_context(active_id=run.id).create(
            {"employee_ids": [(6, 0, [self.employee.id, other.id])]}).compute_sheet()
        self.assertEqual(run.slip_ids.employee_id, other)

    def test_confirm_all_payslips_of_an_approved_batch(self):
        from odoo.exceptions import UserError
        self._configure()
        slip = self._payslip(5)
        run = self.env["hr.payslip.run"].create({"name": "May batch", "date_start": slip.date_from,
                                                 "date_end": slip.date_to})
        slip.payslip_run_id = run
        with self.assertRaises(UserError):  # not validated and approved yet
            run.action_confirm_payslips()
        run.action_validate_batch()
        run.action_approve_batch()
        run.action_confirm_payslips()
        self.assertEqual(slip.state, "done")
        self.assertEqual(slip.move_id.state, "posted")
        run.close_payslip_run()
        self.assertEqual(run.state, "close")

    def test_view_only_loan_menus_hide_new(self):
        for xmlid in ("loan_overdue_action", "loan_reporting_action", "advance_expense_action",
                      "loan_settlement_action"):
            action = self.env.ref("ddfsc_payroll.%s" % xmlid)
            for view_id, mode in action.views:
                if mode in ("list", "form"):
                    arch = self.env[action.res_model].get_views([(view_id, mode)])["views"][mode]["arch"]
                    self.assertIn('create="0"', arch.replace("'", '"'), "%s %s" % (xmlid, mode))
        # The request menu keeps its New button.
        loans = self.env.ref("ddfsc_payroll.loan_action")
        arch = self.env["ddfsc.employee.loan"].get_views([(False, "list")])["views"]["list"]["arch"]
        self.assertNotIn('create="0"', arch)
        self.assertFalse(loans.view_ids)
