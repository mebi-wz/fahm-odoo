"""Journal entries for confirmed payslips.

OCA payroll_account posts a payslip line only when its salary rule carries a
debit and/or credit account. The DDFSC rules ship without accounts (charts of
accounts differ per database), so Finance sets them once in Payroll settings and
saving writes them onto the rules.

Entry for one payslip (amounts are the payslip lines):
    Dr Salary expense            BASIC + allowances + overtime + shift
    Dr Employer pension expense  ET_PENSION_ER
        Cr Pension payable       ET_PENSION_EE + ET_PENSION_ER
        Cr Income tax payable    ET_PAYE
        Cr Loan / advance receivable   LOAN_DED / ADV_REC (from the loan category)
        Cr Other deductions      OTHER_DED
        Cr Salary payable        NET
"""
from odoo import api, fields, models
from odoo.exceptions import UserError

EARNING_RULES = (
    "rule_basic_salary", "rule_taxable_allowance", "rule_pensionable_allowance", "rule_non_taxable_allowance",
    "rule_nontaxable_excess", "rule_overtime_pay", "rule_shift_differential",
)
# Fallback account codes of Odoo's generic chart, used only to pre-fill empty settings.
DEFAULT_CODES = {
    "ddfsc_salary_expense_account_id": "630000",
    "ddfsc_employer_pension_expense_account_id": "630000",
    "ddfsc_salary_payable_account_id": "230000",
    "ddfsc_income_tax_payable_account_id": "230100",
    "ddfsc_pension_payable_account_id": "230200",
    "ddfsc_other_deduction_account_id": "630000",
}
ACCOUNT_FIELDS = tuple(DEFAULT_CODES)


class ResCompany(models.Model):
    _inherit = "res.company"

    ddfsc_payroll_journal_id = fields.Many2one(
        "account.journal", string="Salary Journal", domain="[('type', '=', 'general'), ('company_id', '=', id)]")
    ddfsc_salary_expense_account_id = fields.Many2one(
        "account.account", string="Salary Expense", help="Basic salary, allowances, overtime and shift pay.")
    ddfsc_employer_pension_expense_account_id = fields.Many2one(
        "account.account", string="Employer Pension Expense", help="The company's pension contribution (11%).")
    ddfsc_salary_payable_account_id = fields.Many2one(
        "account.account", string="Salary Payable", help="Net pay owed to employees until it is paid by bank.")
    ddfsc_income_tax_payable_account_id = fields.Many2one(
        "account.account", string="Income Tax Payable (PAYE)", help="Employment income tax withheld, owed to the tax office.")
    ddfsc_pension_payable_account_id = fields.Many2one(
        "account.account", string="Pension Payable",
        help="Employee and employer pension contributions owed to the Private Organizations Employees' Social Security Agency.")
    ddfsc_other_deduction_account_id = fields.Many2one(
        "account.account", string="Other Deductions",
        help="Approved payroll deductions such as uniform or damage recoveries.")

    def _ddfsc_prefill_payroll_accounting(self):
        """Fill empty settings from the chart's usual accounts; never overwrite a choice."""
        for company in self:
            vals = {}
            for field_name, code in DEFAULT_CODES.items():
                if not company[field_name]:
                    account = self.env["account.account"].with_company(company).search([
                        ("code", "=", code), ("company_ids", "in", company.id)], limit=1)
                    if account:
                        vals[field_name] = account.id
            if not company.ddfsc_payroll_journal_id:
                journal = self.env["account.journal"].search([
                    ("company_id", "=", company.id), ("type", "=", "general")], order="sequence, id", limit=1)
                if journal:
                    vals["ddfsc_payroll_journal_id"] = journal.id
            if vals:
                company.write(vals)
            company._ddfsc_apply_payroll_accounts(only_empty=True)

    def _ddfsc_payroll_rule_accounts(self):
        """{rule xmlid: (debit account, credit account)} from this company's settings."""
        self.ensure_one()
        ref = lambda xmlid: self.env.ref("ddfsc_payroll.%s" % xmlid, raise_if_not_found=False)
        staff_loan, advance = ref("loan_type_staff"), ref("loan_type_purchase_advance")
        Account = self.env["account.account"]
        mapping = {xmlid: (self.ddfsc_salary_expense_account_id, Account) for xmlid in EARNING_RULES}
        mapping.update({
            # Deductions are negative lines: OCA turns a negative debit into a credit.
            "rule_employee_pension": (self.ddfsc_pension_payable_account_id, Account),
            "rule_income_tax": (self.ddfsc_income_tax_payable_account_id, Account),
            "rule_approved_deduction": (self.ddfsc_other_deduction_account_id, Account),
            "rule_loan_repayment": (staff_loan.receivable_account_id if staff_loan else Account, Account),
            "rule_advance_recovery": (advance.receivable_account_id if advance else Account, Account),
            "rule_net_pay": (Account, self.ddfsc_salary_payable_account_id),
            "rule_employer_pension": (self.ddfsc_employer_pension_expense_account_id,
                                      self.ddfsc_pension_payable_account_id),
        })
        return mapping

    def _ddfsc_apply_payroll_accounts(self, only_empty=False):
        self.ensure_one()
        for xmlid, (debit, credit) in self._ddfsc_payroll_rule_accounts().items():
            rule = self.env.ref("ddfsc_payroll.%s" % xmlid, raise_if_not_found=False)
            if not rule:
                continue
            if only_empty and (rule.account_debit or rule.account_credit):
                continue
            vals = {}
            if debit and rule.account_debit != debit:
                vals["account_debit"] = debit.id
            if credit and rule.account_credit != credit:
                vals["account_credit"] = credit.id
            if vals:
                rule.sudo().write(vals)


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    ddfsc_payroll_journal_id = fields.Many2one(related="company_id.ddfsc_payroll_journal_id", readonly=False)
    ddfsc_salary_expense_account_id = fields.Many2one(related="company_id.ddfsc_salary_expense_account_id", readonly=False)
    ddfsc_employer_pension_expense_account_id = fields.Many2one(
        related="company_id.ddfsc_employer_pension_expense_account_id", readonly=False)
    ddfsc_salary_payable_account_id = fields.Many2one(related="company_id.ddfsc_salary_payable_account_id", readonly=False)
    ddfsc_income_tax_payable_account_id = fields.Many2one(
        related="company_id.ddfsc_income_tax_payable_account_id", readonly=False)
    ddfsc_pension_payable_account_id = fields.Many2one(related="company_id.ddfsc_pension_payable_account_id", readonly=False)
    ddfsc_other_deduction_account_id = fields.Many2one(related="company_id.ddfsc_other_deduction_account_id", readonly=False)

    def set_values(self):
        super().set_values()
        self.company_id._ddfsc_apply_payroll_accounts()


def _default_salary_journal(records):
    company = records.env.company
    return company.ddfsc_payroll_journal_id or records.env["account.journal"].search(
        [("type", "=", "general"), ("company_id", "=", company.id)], limit=1)


class HrPayslipRun(models.Model):
    _inherit = "hr.payslip.run"

    journal_id = fields.Many2one(default=_default_salary_journal)


class HrPayslip(models.Model):
    _inherit = "hr.payslip"

    journal_id = fields.Many2one(default=_default_salary_journal)

    def _prepare_debit_line(self, line, amount, date, debit_account_id, move_line_analytic_ids):
        """Credit a loan or advance to the receivable of its own category, when it has one."""
        vals = super()._prepare_debit_line(line, amount, date, debit_account_id, move_line_analytic_ids)
        account = line.slip_id._ddfsc_loan_receivable(line.salary_rule_id.code)
        if account:
            vals["account_id"] = account.id
            vals["partner_id"] = line.slip_id.employee_id.work_contact_id.id
        return vals

    def action_payslip_done(self):
        for slip in self:
            if not slip.struct_id.rule_ids.filtered(lambda rule: rule.code == "NET").account_credit:
                continue  # payroll accounting not configured: OCA posts nothing
            for line in slip.line_ids.filtered(lambda item: item.code in ("LOAN_DED", "ADV_REC") and item.total):
                if not (line.salary_rule_id.account_debit or slip._ddfsc_loan_receivable(line.code)):
                    categories = slip.input_line_ids.filtered(lambda item: item.code == line.code) \
                        .loan_installment_ids.loan_id.loan_type_id
                    raise UserError(self.env._(
                        "%(slip)s deducts %(what)s but no receivable account is set. Set it on the category "
                        "%(categories)s (Payroll → Configuration → Loan & Advance Categories).",
                        slip=slip.number or slip.employee_id.name, what=line.name,
                        categories=", ".join(categories.mapped("name")) or "-"))
        return super().action_payslip_done()

    def _ddfsc_loan_receivable(self, code):
        if code not in ("LOAN_DED", "ADV_REC"):
            return False
        installments = self.input_line_ids.filtered(lambda item: item.code == code).loan_installment_ids
        accounts = installments.loan_id.loan_type_id.receivable_account_id
        return accounts if len(accounts) == 1 else False

    def action_ddfsc_post_accounting(self):
        """Post confirmed payslips that finished without a journal entry (e.g. before accounts were set)."""
        slips = self.filtered(lambda slip: slip.state == "done" and not slip.move_id)
        if not slips:
            raise UserError(self.env._("Select confirmed payslips that have no accounting entry yet."))
        unset = slips.struct_id.rule_ids.filtered(lambda rule: rule.code == "NET" and not rule.account_credit)
        if unset:
            raise UserError(self.env._(
                "Set the payroll accounts first: Payroll → Configuration → Settings → Payroll Accounting."))
        for slip in slips.with_context(without_compute_sheet=True, ddfsc_post_accounting=True):
            journal = slip.company_id.ddfsc_payroll_journal_id
            if journal and slip.journal_id != journal:
                slip.journal_id = journal
            # Confirming again is safe: loan deductions are posted once per payslip.
            slip.action_payslip_done()
        return True

    @api.model
    def _ddfsc_init_payroll_accounting(self):
        self.env["res.company"].search([])._ddfsc_prefill_payroll_accounting()
