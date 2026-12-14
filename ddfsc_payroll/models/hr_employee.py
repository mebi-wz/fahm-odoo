from odoo import _, api, fields, models

OPEN_LOAN_STATES = ("approved", "disbursed", "partially_settled", "overdue")


class HrEmployee(models.Model):
    _inherit = "hr.employee"

    payroll_component_ids = fields.One2many(
        "ddfsc.employee.payroll.component", "employee_id", string="Payroll Components"
    )
    ddfsc_loan_ids = fields.One2many("ddfsc.employee.loan", "employee_id", string="Loans & Advances")
    ddfsc_loan_count = fields.Integer(compute="_compute_ddfsc_loan_liability", groups="hr.group_hr_user")
    ddfsc_loan_liability = fields.Monetary(
        string="Outstanding Loans & Advances", compute="_compute_ddfsc_loan_liability",
        currency_field="currency_id", groups="hr.group_hr_user")

    def _compute_ddfsc_loan_liability(self):
        Loan = self.env["ddfsc.employee.loan"].sudo()
        for employee in self:
            loans = Loan.search([("employee_id", "=", employee.id)])
            employee.ddfsc_loan_count = len(loans)
            employee.ddfsc_loan_liability = sum(
                loans.filtered(lambda loan: loan.state in OPEN_LOAN_STATES).mapped("outstanding_balance"))

    def action_open_ddfsc_loans(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id("ddfsc_payroll.loan_action")
        action.update({"domain": [("employee_id", "=", self.id)],
                       "context": {"default_employee_id": self.id, "search_default_open": 1}})
        return action

    def write(self, vals):
        result = super().write(vals)
        if vals.get("departure_date") or vals.get("active") is False:
            self._ddfsc_flag_exit_liabilities()
        return result

    def _ddfsc_flag_exit_liabilities(self):
        """An employee is leaving: flag every open loan/advance and tell Finance."""
        loans = self.env["ddfsc.employee.loan"].sudo().search([
            ("employee_id", "in", self.ids), ("state", "in", OPEN_LOAN_STATES), ("exit_flagged", "=", False),
        ])
        if not loans:
            return
        loans.write({"exit_flagged": True})
        finance = self.env.ref("payroll.group_payroll_manager").sudo().all_user_ids.filtered(lambda user: user.active and not user.share)
        for loan in loans:
            loan.activity_schedule(
                "mail.mail_activity_data_todo", user_id=(finance[:1] or self.env.user).id,
                summary=_("Employee leaving: settle %s") % loan.name,
                note=_("%(employee)s is leaving with %(amount).2f outstanding on %(ref)s. Prepare the exit "
                       "settlement (final payroll recovery or manual settlement).",
                       employee=loan.employee_id.name, amount=loan.outstanding_balance, ref=loan.name))


class ResCompany(models.Model):
    _inherit = "res.company"

    ddfsc_exit_recovery_percent = fields.Float(
        string="Final Payroll Recovery Limit (% of basic)", default=33.33,
        help="Most that the final payslip may recover for loans and advances without an authorized override. "
             "Ethiopian Labour Proclamation 1156/2019 Art. 59 limits deductions to one third of wages; "
             "confirm the figure with Legal.")


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    ddfsc_exit_recovery_percent = fields.Float(related="company_id.ddfsc_exit_recovery_percent", readonly=False)
