from collections import defaultdict

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_compare


class HrPayslipInput(models.Model):
    _inherit = "hr.payslip.input"

    component_ids = fields.Many2many(
        "ddfsc.employee.payroll.component", "ddfsc_component_payslip_input_rel",
        "input_id", "component_id", string="Source Components", readonly=True,
    )
    overtime_ids = fields.Many2many(
        "ddfsc.overtime.request", "ddfsc_overtime_payslip_input_rel", "input_id", "overtime_id",
        string="Approved Overtime", readonly=True,
    )
    loan_installment_ids = fields.Many2many(
        "ddfsc.loan.repayment", "ddfsc_installment_payslip_input_rel", "input_id", "installment_id",
        string="Loan / Advance Installments", readonly=True,
    )


class HrPayslip(models.Model):
    _inherit = "hr.payslip"

    ddfsc_basic_pay = fields.Monetary(string="Basic Pay", compute="_compute_ddfsc_payroll_breakdown", currency_field="ddfsc_payroll_currency_id")
    ddfsc_taxable_earnings = fields.Monetary(string="Taxable Earnings", compute="_compute_ddfsc_payroll_breakdown", currency_field="ddfsc_payroll_currency_id")
    ddfsc_non_taxable_earnings = fields.Monetary(string="Non-taxable Earnings", compute="_compute_ddfsc_payroll_breakdown", currency_field="ddfsc_payroll_currency_id")
    ddfsc_total_deductions = fields.Monetary(string="Total Deductions", compute="_compute_ddfsc_payroll_breakdown", currency_field="ddfsc_payroll_currency_id")
    ddfsc_income_tax = fields.Monetary(string="Income Tax", compute="_compute_ddfsc_payroll_breakdown", currency_field="ddfsc_payroll_currency_id")
    ddfsc_employee_pension = fields.Monetary(string="Employee Pension", compute="_compute_ddfsc_payroll_breakdown", currency_field="ddfsc_payroll_currency_id")
    ddfsc_net_pay = fields.Monetary(string="Net Pay", compute="_compute_ddfsc_payroll_breakdown", currency_field="ddfsc_payroll_currency_id")
    ddfsc_employer_pension = fields.Monetary(string="Employer Pension", compute="_compute_ddfsc_payroll_breakdown", currency_field="ddfsc_payroll_currency_id")
    ddfsc_payroll_currency_id = fields.Many2one(
        related="company_id.currency_id", readonly=True, string="Payroll Currency"
    )

    @api.depends("line_ids.code", "line_ids.total", "line_ids.category_id")
    def _compute_ddfsc_payroll_breakdown(self):
        """Present the computed salary rules as a concise gross-to-net summary.

        The values are derived from payslip lines, never manually entered, so the
        summary always remains consistent with the detailed computation lines.
        """
        for payslip in self:
            totals = {line.code: line.total for line in payslip.line_ids}
            deductions = sum(
                line.total for line in payslip.line_ids if line.category_id.code == "DED"
            )
            payslip.ddfsc_basic_pay = totals.get("BASIC", 0.0)
            payslip.ddfsc_taxable_earnings = totals.get("GROSS", 0.0)
            payslip.ddfsc_non_taxable_earnings = totals.get("NONTAX_ALLOW", 0.0)
            payslip.ddfsc_total_deductions = abs(deductions)
            payslip.ddfsc_income_tax = abs(totals.get("ET_PAYE", 0.0))
            payslip.ddfsc_employee_pension = abs(totals.get("ET_PENSION_EE", 0.0))
            payslip.ddfsc_net_pay = totals.get("NET", 0.0)
            payslip.ddfsc_employer_pension = totals.get("ET_PENSION_ER", 0.0)

    def get_ethiopian_monthly_tax(self, taxable_income):
        """Salary-rule helper for PAY-003.

        Example rule expression: result = payslip.get_ethiopian_monthly_tax(categories.TAXABLE)
        """
        self.ensure_one()
        return self.env["ddfsc.ethiopian.tax.band"].calculate_monthly_tax(
            taxable_income, self.date_to or self.date_from, self.company_id
        )

    def get_effective_basic_salary(self, contract):
        """Return the approved salary in force at the end of this payroll period.

        A later contract wage must never rewrite an already historical payroll
        period.  The compensation-history record is authoritative where one
        exists; the contract wage remains the safe fallback for employees with
        no approved revision history.
        """
        self.ensure_one()
        effective_date = self.date_to or self.date_from or fields.Date.context_today(self)
        history = self.env["ddfsc.compensation.history"].search([
            ("employee_id", "=", contract.employee_id.id),
            ("company_id", "=", self.company_id.id),
            ("date_from", "<=", effective_date),
            "|", ("date_to", "=", False), ("date_to", ">=", effective_date),
        ], order="date_from desc, id desc", limit=1)
        return history.basic_salary if history else contract.wage

    def get_ethiopian_pension(self, pension_salary):
        """Salary-rule helper for PAY-004; returns employee/employer amounts."""
        self.ensure_one()
        return self.env["ddfsc.ethiopian.pension.config"].calculate_contributions(
            pension_salary, self.date_to or self.date_from, self.company_id
        )

    def get_approved_overtime_payment(self, approved_hours, monthly_wage):
        self.ensure_one()
        return self.env["ddfsc.overtime.pay.rate"].calculate_payment(
            approved_hours, monthly_wage, self.date_to or self.date_from, self.company_id
        )

    def action_payslip_done(self):
        result = super().action_payslip_done()
        self.filtered(lambda payslip: not payslip.credit_note)._ddfsc_post_loan_deductions()
        return result

    def refund_sheet(self):
        transactions = self._ddfsc_loan_transactions()
        result = super().refund_sheet()
        for payslip in self:
            transactions.filtered(lambda tx: tx.payslip_id == payslip)._reverse(
                payslip.refunded_id.date_to or fields.Date.context_today(payslip),
                payslip.refunded_id.number or self.env._("Payslip reversal"))
        return result

    def action_payslip_cancel(self):
        transactions = self.filtered(lambda payslip: payslip.state == "done")._ddfsc_loan_transactions()
        result = super().action_payslip_cancel()
        for payslip in self:
            transactions.filtered(lambda tx: tx.payslip_id == payslip)._reverse(
                fields.Date.context_today(payslip), self.env._("Cancelled %s") % (payslip.number or payslip.name))
        return result

    def _ddfsc_loan_transactions(self):
        return self.env["ddfsc.loan.transaction"].sudo().search([
            ("payslip_id", "in", self.ids), ("reversed", "=", False), ("reversal_of_id", "=", False),
        ])

    # ------------------------------------------------------------------ loans and advances
    def _ddfsc_due_installments(self, date_to):
        self.ensure_one()
        return self.env["ddfsc.loan.repayment"].sudo().search([
            ("employee_id", "=", self.employee_id.id), ("company_id", "=", self.company_id.id),
            ("state", "in", ("scheduled", "partial", "overdue")), ("due_date", "<=", date_to),
            ("loan_id.state", "in", ("disbursed", "partially_settled", "overdue")),
        ]).filtered(lambda line: line.remaining_amount > 0).sorted(
            lambda line: (line.due_date, line.loan_id.id, line.sequence))

    def _ddfsc_plan_loan_deductions(self, installments, basic):
        """Amount to deduct per installment, within each category's payroll limit.

        Final-payroll recoveries of an approved exit settlement were limited when
        they were approved, so they are not limited again here.
        """
        plan, used_by_category, left_by_loan = {}, {}, {}
        for line in installments:
            loan = line.loan_id
            left_by_loan.setdefault(loan.id, loan.outstanding_balance)
            amount = min(line.remaining_amount, left_by_loan[loan.id])
            if not line.exit_settlement_id:
                category = loan.loan_type_id
                cap = loan.currency_id.round(basic * category.maximum_net_deduction_percent / 100.0)
                amount = min(amount, cap - used_by_category.get(category.id, 0.0))
                if amount > 0:
                    used_by_category[category.id] = used_by_category.get(category.id, 0.0) + amount
            if amount > 0:
                plan[line] = amount
                left_by_loan[loan.id] -= amount
        return plan

    def _ddfsc_loan_input_lines(self, contract, date_to):
        installments = self._ddfsc_due_installments(date_to)
        if not installments:
            return []
        plan = self._ddfsc_plan_loan_deductions(installments, self.get_effective_basic_salary(contract))
        lines = []
        for code, label, kind in (("LOAN_DED", self.env._("Loan repayment"), "employee_loan"),
                                  ("ADV_REC", self.env._("Advance recovery"), "purchase_advance")):
            chosen = {line: amount for line, amount in plan.items() if line.loan_id.transaction_type == kind}
            if not chosen:
                continue
            refs = {}
            for line in chosen:
                refs.setdefault(line.loan_id.name, []).append("#%s" % line.sequence)
            lines.append({
                "name": "%s: %s" % (label, ", ".join("%s %s" % (ref, " ".join(numbers))
                                                     for ref, numbers in refs.items())),
                "code": code, "amount": sum(chosen.values()), "contract_id": contract.id,
                "loan_installment_ids": [(6, 0, [line.id for line in chosen])],
            })
        return lines

    def _ddfsc_post_loan_deductions(self):
        """Turn the confirmed payslip's loan inputs into ledger transactions, once."""
        Transaction = self.env["ddfsc.loan.transaction"].sudo()
        for payslip in self:
            date = payslip.date_to or fields.Date.context_today(payslip)
            reference = payslip.number or payslip.name
            rounding = payslip.company_id.currency_id.rounding
            for input_line in payslip.input_line_ids.filtered("loan_installment_ids"):
                installments = input_line.loan_installment_ids.sudo().sorted(
                    lambda line: (line.due_date, line.loan_id.id, line.sequence))
                if Transaction.search_count([
                    ("payslip_id", "=", payslip.id), ("installment_id", "in", installments.ids),
                    ("reversed", "=", False), ("reversal_of_id", "=", False),
                ]):
                    continue  # already posted: confirming again must not deduct twice
                left = input_line.amount
                plan = payslip._ddfsc_plan_loan_deductions(
                    installments.filtered(lambda line: line.remaining_amount > 0),
                    payslip.get_effective_basic_salary(payslip.contract_id))
                for line in installments:
                    part = min(left, plan.get(line, 0.0))
                    if part > 0:
                        payslip._ddfsc_post_installment(line, part, date, reference)
                        left -= part
                for line in installments:  # an amount raised by hand on the payslip
                    line.invalidate_recordset(["remaining_amount"])
                    part = min(left, line.remaining_amount, line.loan_id.outstanding_balance)
                    if part > 0:
                        payslip._ddfsc_post_installment(line, part, date, reference)
                        left -= part
                if float_compare(left, 0.0, precision_rounding=rounding) > 0:
                    raise UserError(self.env._(
                        "%(payslip)s deducts %(amount).2f more than is due on %(loans)s. The installments may "
                        "already have been deducted on another payslip; recompute this payslip.",
                        payslip=reference, amount=left, loans=", ".join(installments.loan_id.mapped("name"))))
                installments.invalidate_recordset(["paid_amount", "remaining_amount"])
                installments.filtered(lambda line: line.state not in ("paid", "cancelled")
                                      and line.remaining_amount > 0)._carry_forward_shortfall(date)

    def _ddfsc_post_installment(self, installment, amount, date, reference):
        ledger = "payroll_repayment" if installment.loan_id.transaction_type == "employee_loan" \
            else "payroll_recovery"
        installment.loan_id.sudo()._post_transaction(
            ledger, amount, date, reference, installment_id=installment.id, payslip_id=self.id)

    @api.model
    def get_payslip_vals(self, date_from, date_to, employee_id=False, contract_id=False, struct_id=False):
        """Batch generation calls this on an empty recordset, so get_inputs had no
        employee or structure: allowances, overtime and loan deductions were missing
        from batch payslips. Rebuild the inputs on an unsaved payslip."""
        result = super().get_payslip_vals(date_from, date_to, employee_id=employee_id,
                                          contract_id=contract_id, struct_id=struct_id)
        values = result.get("value", {})
        if not self and employee_id and values.get("struct_id") and values.get("contract_id"):
            employee = self.env["hr.employee"].browse(employee_id)
            draft = self.new({
                "employee_id": employee.id, "struct_id": values["struct_id"], "contract_id": values["contract_id"],
                "date_from": date_from, "date_to": date_to, "company_id": employee.company_id.id,
            })
            values["input_line_ids"] = draft.get_inputs(
                self.env["hr.version"].browse(values["contract_id"]), date_from, date_to)
        return result

    @api.model
    def get_inputs(self, contracts, date_from, date_to):
        result = super().get_inputs(contracts, date_from, date_to)
        if not contracts or not self.employee_id or not self._ddfsc_payroll_allowed():
            return result
        components = self.env["ddfsc.employee.payroll.component"].search([
            ("employee_id", "=", self.employee_id.id), ("company_id", "=", self.company_id.id),
            ("state", "=", "approved"), ("date_from", "<=", date_to),
            "|", ("date_to", "=", False), ("date_to", ">=", date_from),
        ])
        one_off = components.filtered(lambda component: component.recurrence == "one_off")
        if one_off:
            used_ids = set(self.env["hr.payslip.input"].search([
                ("component_ids", "in", one_off.ids), ("payslip_id.state", "=", "done"),
                ("payslip_id.id", "!=", self._origin.id or 0),
            ]).mapped("component_ids").ids)
            components = components.filtered(lambda component: component.id not in used_ids)

        grouped = defaultdict(lambda: {"amount": 0.0, "ids": [], "type": False})
        for component in components:
            grouped[component.code]["amount"] += component.amount
            grouped[component.code]["ids"].append(component.id)
            grouped[component.code]["type"] = component.component_type_id
        contract = contracts[:1]
        for loan_values in (self._ddfsc_loan_input_lines(contract, date_to) if contract else []):
            existing = next((line for line in result if line.get("code") == loan_values["code"]), None)
            if existing:
                existing.update(loan_values)
            else:
                result.append(loan_values)
        for code, values in grouped.items():
            vals = {
                "name": values["type"].name, "code": code, "amount": values["amount"],
                "contract_id": contract.id, "component_ids": [(6, 0, values["ids"])],
            }
            existing = next((line for line in result if line.get("code") == code), None)
            if existing:
                existing.update(vals)
            else:
                result.append(vals)
        approved_overtime = self.env["ddfsc.overtime.request"].search([
            ("employee_id", "=", self.employee_id.id), ("company_id", "=", self.company_id.id),
            ("state", "=", "approved"), ("work_date", ">=", date_from), ("work_date", "<=", date_to),
        ])
        used_overtime = self.env["hr.payslip.input"].search([
            ("overtime_ids", "in", approved_overtime.ids), ("payslip_id.state", "=", "done"),
            ("payslip_id.id", "!=", self._origin.id or 0),
        ]).mapped("overtime_ids")
        approved_overtime -= used_overtime
        if approved_overtime:
            contract = contracts[:1]
            if not contract:
                return result
            # Overtime is paid on the salary in force for the period (promotions
            # and revisions in the compensation history), not the raw contract wage.
            # Art. 68 rates: day 1.5x, night 1.75x, rest day 2x, public holiday 2.5x.
            amount = self.env["ddfsc.overtime.pay.rate"].calculate_split_payment(
                approved_overtime._ddfsc_hours_split(), self.get_effective_basic_salary(contract),
                self.date_to or self.date_from, self.company_id,
            )
            overtime_values = {
                "name": self.env._("Approved Overtime"), "code": "OT_PAY", "amount": amount,
                "contract_id": contract.id, "overtime_ids": [(6, 0, approved_overtime.ids)],
            }
            existing = next((line for line in result if line.get("code") == "OT_PAY"), None)
            if existing:
                existing.update(overtime_values)
            else:
                result.append(overtime_values)
        return result

    def write(self, vals):
        # Posting a confirmed payslip to accounting later only links its journal entry.
        accounting_only = self.env.context.get("ddfsc_post_accounting") and set(vals) <= {
            "journal_id", "move_id", "date", "state"} and vals.get("state", "done") == "done"
        if not accounting_only and any(payslip.payslip_run_id.state == "close" for payslip in self):
            raise UserError(self.env._("Payslips in a closed payroll batch are locked. Reopen the batch with a documented reason before changing them."))
        return super().write(vals)

    def unlink(self):
        if any(payslip.payslip_run_id.state == "close" for payslip in self):
            raise UserError(self.env._("Payslips in a closed payroll batch are locked and cannot be deleted."))
        return super().unlink()

