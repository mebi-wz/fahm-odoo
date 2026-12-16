"""Employee loans and purchase advances.

One record (``ddfsc.employee.loan``) holds either an interest-free employee loan
or a purchase advance. Its balance is never typed in: it is derived from the
confirmed transactions in ``ddfsc.loan.transaction`` (disbursement, payroll
deductions, direct repayments, approved receipts, returned cash, write-offs and
their reversals).
"""
from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import float_compare, float_is_zero

TRANSACTION_TYPES = [
    ("employee_loan", "Employee Loan"),
    ("purchase_advance", "Purchase Advance"),
]

APPROVAL_ROUTES = [
    ("manager_hr_finance", "Manager → HR → Finance"),
    ("hr_finance", "HR → Finance"),
    ("finance", "Finance only"),
]

# Ledger movement types. Disbursement raises the balance; every other type lowers it.
LEDGER_TYPES = [
    ("disbursement", "Disbursement"),
    ("payroll_repayment", "Payroll Deduction"),
    ("direct_repayment", "Direct Repayment"),
    ("expense_settlement", "Approved Expense"),
    ("cash_return", "Returned Funds"),
    ("payroll_recovery", "Payroll Recovery"),
    ("writeoff", "Write-off"),
]


def _is_manager(env, group):
    return env.su or env.user.has_group(group)


class DdfscLoanType(models.Model):
    _name = "ddfsc.loan.type"
    _description = "Employee Loan / Advance Category"
    _order = "transaction_type, name"

    name = fields.Char(required=True)
    code = fields.Char(required=True)
    transaction_type = fields.Selection(TRANSACTION_TYPES, required=True, default="employee_loan")
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related="company_id.currency_id")
    approval_route = fields.Selection(APPROVAL_ROUTES, required=True, default="manager_hr_finance")

    # Amount limits (0 = no limit)
    min_amount = fields.Monetary(string="Minimum Amount")
    max_amount = fields.Monetary(string="Maximum Amount")
    maximum_months_basic = fields.Float(
        string="Maximum (months of basic salary)", default=3.0,
        help="Upper limit as a multiple of the employee's basic salary. 0 = no salary-based limit.")

    # Loan repayment
    maximum_term_months = fields.Integer(
        string="Maximum Repayment Period (months)", default=12, help="0 = no limit.")
    allow_custom_installments = fields.Boolean(default=True)
    min_installment_amount = fields.Monetary(string="Minimum Installment Amount")
    max_installment_amount = fields.Monetary(string="Maximum Installment Amount")
    maximum_net_deduction_percent = fields.Float(
        string="Payroll Deduction Limit (% of basic)", default=30.0, required=True,
        help="Most that payroll deducts for this category in one payslip, as a % of basic salary. "
             "Any unpaid part is carried forward by the shortfall policy.")
    shortfall_policy = fields.Selection([
        ("next_installment", "Add the unpaid part to the next installment"),
        ("new_installment", "Add a new installment after the last one"),
    ], default="next_installment", required=True)
    interest_rate = fields.Float(default=0.0, help="Loans are interest-free; must stay 0.")

    # Purchase advance settlement policy
    settlement_days = fields.Integer(string="Settlement Period (days)", default=7)
    deadline_basis = fields.Selection([
        ("disbursement", "Disbursement date"),
        ("purchase", "Purchase date"),
        ("return", "Return date (travel)"),
    ], default="disbursement", required=True)
    reminder_days_before = fields.Integer(string="Remind (days before deadline)", default=2)
    reminder_interval_days = fields.Integer(string="Repeat reminder every (days)", default=3)
    escalation_user_id = fields.Many2one("res.users", string="Escalate Overdue To")
    overdue_policy = fields.Selection([
        ("notify", "Remind the employee and escalate"),
        ("block", "Also block new advances until settled"),
    ], default="notify", required=True)

    # Accounting (optional: when the journal and receivable account are set, entries are posted)
    journal_id = fields.Many2one(
        "account.journal", string="Payment Journal", domain="[('type', 'in', ('bank', 'cash'))]",
        help="Cash or bank journal used to pay out and receive money.")
    receivable_account_id = fields.Many2one(
        "account.account", string="Employee Receivable Account",
        help="Loan receivable or employee advance receivable account.")
    expense_account_id = fields.Many2one(
        "account.account", string="Default Expense Account", help="Used for approved purchase receipts.")
    writeoff_account_id = fields.Many2one("account.account", string="Write-off Account")

    _code_company_unique = models.Constraint("unique(code, company_id)", "Loan type code must be unique per company.")

    @api.constrains("maximum_months_basic", "maximum_net_deduction_percent", "maximum_term_months", "interest_rate",
                    "min_amount", "max_amount", "min_installment_amount", "max_installment_amount", "settlement_days")
    def _check_limits(self):
        for record in self:
            if record.interest_rate:
                raise ValidationError(_("Employee loans and advances are interest-free: the interest rate must be 0."))
            if min(record.maximum_months_basic, record.maximum_term_months, record.min_amount, record.max_amount,
                   record.min_installment_amount, record.max_installment_amount, record.settlement_days) < 0:
                raise ValidationError(_("Limits cannot be negative."))
            if not 0 < record.maximum_net_deduction_percent <= 100:
                raise ValidationError(_("The payroll deduction limit must be between 0 and 100%."))
            if record.max_amount and record.min_amount > record.max_amount:
                raise ValidationError(_("The minimum amount cannot be above the maximum amount."))
            if record.max_installment_amount and record.min_installment_amount > record.max_installment_amount:
                raise ValidationError(_("The minimum installment cannot be above the maximum installment."))

    def _accounting_enabled(self):
        self.ensure_one()
        return bool(self.journal_id and self.receivable_account_id)


class DdfscEmployeeLoan(models.Model):
    _name = "ddfsc.employee.loan"
    _description = "Employee Loan / Purchase Advance"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "requested_date desc, id desc"

    name = fields.Char(string="Reference", readonly=True, copy=False, default=lambda self: _("New"))
    transaction_type = fields.Selection(TRANSACTION_TYPES, required=True, default="employee_loan", tracking=True)
    employee_id = fields.Many2one("hr.employee", required=True, ondelete="restrict", tracking=True)
    department_id = fields.Many2one(related="employee_id.department_id", store=True)
    loan_type_id = fields.Many2one(
        "ddfsc.loan.type", string="Category", required=True, ondelete="restrict",
        domain="[('transaction_type', '=', transaction_type), ('company_id', '=', company_id)]")
    approval_route = fields.Selection(related="loan_type_id.approval_route")
    interest_type = fields.Selection([("interest_free", "Interest-free")], default="interest_free", readonly=True)
    amount = fields.Monetary(string="Requested Amount", required=True, tracking=True)
    approved_amount = fields.Monetary(tracking=True, copy=False)
    disbursed_amount = fields.Monetary(compute="_compute_ledger", store=True)
    outstanding_balance = fields.Monetary(string="Outstanding", compute="_compute_ledger", store=True)
    repaid_amount = fields.Monetary(string="Repaid / Settled", compute="_compute_ledger", store=True)
    term_months = fields.Integer(string="Requested Period (months)",
                                 help="Used to propose an equal schedule; installments can then be edited.")
    purpose = fields.Text(required=True)
    requested_date = fields.Date(default=fields.Date.context_today, required=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related="company_id.currency_id")
    state = fields.Selection([
        ("draft", "Draft"),
        ("submitted", "Pending Manager"),
        ("manager", "Pending HR"),
        ("hr", "Pending Finance"),
        ("approved", "Approved — Awaiting Disbursement"),
        ("disbursed", "Disbursed"),
        ("partially_settled", "Partially Settled"),
        ("overdue", "Overdue"),
        ("closed", "Closed"),
        ("settled", "Settled"),
        ("written_off", "Written Off"),
        ("rejected", "Rejected"),
        ("cancelled", "Cancelled"),
    ], default="draft", required=True, tracking=True, copy=False)
    rejection_reason = fields.Text(copy=False)

    # Disbursement
    disbursement_date = fields.Date(copy=False, tracking=True)
    disbursement_reference = fields.Char(copy=False)
    disbursement_amount = fields.Monetary(string="Amount to Disburse", copy=False,
                                          help="Defaults to the approved amount.")
    repayment_method = fields.Selection([
        ("payroll", "Payroll"), ("direct", "Direct"), ("mixed", "Mixed"), ("expense", "Expense Settlement"),
    ], default="payroll")

    # Loan repayment
    repayment_ids = fields.One2many("ddfsc.loan.repayment", "loan_id", string="Installments")
    scheduled_total = fields.Monetary(compute="_compute_scheduled_total", store=True)
    installment_amount = fields.Monetary(string="First Installment", compute="_compute_scheduled_total", store=True)
    repayment_start_date = fields.Date(compute="_compute_scheduled_total", store=True)

    # Purchase advance
    purchase_date = fields.Date()
    return_date = fields.Date(string="Return Date (travel)")
    settlement_deadline = fields.Date(tracking=True, copy=False)
    last_reminder_date = fields.Date(copy=False)
    expense_ids = fields.One2many("ddfsc.advance.expense", "advance_id", string="Receipts")
    approved_expense_amount = fields.Monetary(compute="_compute_ledger", store=True)
    returned_amount = fields.Monetary(compute="_compute_ledger", store=True)
    payroll_recovery_amount = fields.Monetary(compute="_compute_ledger", store=True)
    extension_ids = fields.One2many("ddfsc.loan.deadline.extension", "loan_id", string="Deadline Extensions")

    # Ledger, settlements, history
    transaction_ids = fields.One2many("ddfsc.loan.transaction", "loan_id", string="Transactions")
    settlement_ids = fields.One2many("ddfsc.loan.settlement", "loan_id", string="Settlements")
    revision_ids = fields.One2many("ddfsc.loan.schedule.revision", "loan_id", string="Schedule Changes")
    account_move_ids = fields.Many2many("account.move", compute="_compute_account_moves", string="Journal Entries")
    writeoff_amount = fields.Monetary(compute="_compute_ledger", store=True)
    exit_flagged = fields.Boolean(string="Employee Leaving", copy=False, tracking=True)

    # Legacy fields kept for records created before the ledger existed.
    settlement_date = fields.Date(copy=False)
    settlement_reference = fields.Char(copy=False)
    settlement_amount = fields.Monetary(copy=False)

    # ------------------------------------------------------------------ compute
    @api.depends("transaction_ids.amount", "transaction_ids.ledger_type", "transaction_ids.reversed")
    def _compute_ledger(self):
        for loan in self:
            totals = dict.fromkeys(dict(LEDGER_TYPES), 0.0)
            for tx in loan.transaction_ids.filtered(lambda t: not t.reversed and not t.reversal_of_id):
                totals[tx.ledger_type] += tx.amount
            credits = sum(amount for key, amount in totals.items() if key != "disbursement")
            loan.disbursed_amount = totals["disbursement"]
            loan.repaid_amount = credits
            loan.outstanding_balance = totals["disbursement"] - credits
            loan.approved_expense_amount = totals["expense_settlement"]
            loan.returned_amount = totals["cash_return"] + totals["direct_repayment"]
            loan.payroll_recovery_amount = totals["payroll_recovery"]
            loan.writeoff_amount = totals["writeoff"]

    @api.depends("repayment_ids.total_due", "repayment_ids.state", "repayment_ids.due_date")
    def _compute_scheduled_total(self):
        for loan in self:
            lines = loan.repayment_ids.filtered(lambda line: line.state != "cancelled" and line.kind == "installment")
            loan.scheduled_total = sum(lines.mapped("total_due"))
            first = lines.sorted(lambda line: (line.due_date, line.sequence))[:1]
            loan.installment_amount = first.total_due
            loan.repayment_start_date = first.due_date

    def _compute_account_moves(self):
        for loan in self:
            loan.account_move_ids = loan.transaction_ids.mapped("account_move_id") | loan.expense_ids.mapped(
                "transaction_id.account_move_id")

    # ------------------------------------------------------------------ ORM
    @api.model_create_multi
    def create(self, vals_list):
        if not self._is_officer():
            raise AccessError(_("Loans and advances are recorded by HR or Payroll. Please contact HR."))
        for vals in vals_list:
            if vals.get("name", _("New")) == _("New"):
                code = "ddfsc.purchase.advance" if vals.get("transaction_type") == "purchase_advance" \
                    else "ddfsc.employee.loan"
                vals["name"] = self.env["ir.sequence"].next_by_code(code) or _("New")
        return super().create(vals_list)

    # Employees only follow and comment on their own loans; HR or Payroll records and changes them.
    _CHATTER_FIELDS = {"message_follower_ids", "activity_ids", "message_ids"}

    def write(self, vals):
        if not self._is_officer() and set(vals) - self._CHATTER_FIELDS:
            raise AccessError(_("Only HR, Payroll or Finance can change loans and advances."))
        result = super().write(vals)
        if "return_date" in vals or "purchase_date" in vals:
            self.filtered(lambda loan: not loan.settlement_deadline)._set_settlement_deadline()
        return result

    @api.ondelete(at_uninstall=False)
    def _unlink_only_drafts(self):
        if self.filtered(lambda loan: loan.state not in ("draft", "cancelled") or loan.transaction_ids):
            raise UserError(_("Only draft or cancelled requests without transactions can be deleted."))

    def _is_officer(self):
        user = self.env.user
        return self.env.su or user.has_group("hr.group_hr_user") or user.has_group("payroll.group_payroll_user")

    def _check_blocked_by_overdue(self):
        for loan in self.filtered(lambda record: record.transaction_type == "purchase_advance"):
            blocked = self.search([
                ("id", "!=", loan.id), ("employee_id", "=", loan.employee_id.id),
                ("transaction_type", "=", "purchase_advance"), ("state", "=", "overdue"),
                ("loan_type_id.overdue_policy", "=", "block"),
            ], limit=1)
            if blocked:
                raise UserError(_("%(employee)s has an overdue advance (%(advance)s). Settle it before requesting "
                                  "a new one.", employee=loan.employee_id.name, advance=blocked.name))

    # ------------------------------------------------------------------ validation
    @api.constrains("amount", "employee_id", "loan_type_id", "transaction_type")
    def _check_eligibility(self):
        for loan in self:
            if float_compare(loan.amount, 0.0, precision_rounding=loan.currency_id.rounding or 0.01) <= 0:
                raise ValidationError(_("The requested amount must be greater than zero."))
            if loan.loan_type_id.transaction_type != loan.transaction_type:
                raise ValidationError(_("The category does not match the request type."))
            category = loan.loan_type_id
            if category.min_amount and loan.amount < category.min_amount:
                raise ValidationError(_("The minimum amount for %(type)s is %(amount).2f.",
                                        type=category.name, amount=category.min_amount))
            if category.max_amount and loan.amount > category.max_amount:
                raise ValidationError(_("The maximum amount for %(type)s is %(amount).2f.",
                                        type=category.name, amount=category.max_amount))
            if loan.transaction_type == "employee_loan" and category.maximum_months_basic:
                wage = loan.employee_id.sudo().version_id.wage
                if loan.amount > wage * category.maximum_months_basic:
                    raise ValidationError(_("Requested amount exceeds the employee's loan limit based on basic salary."))

    def _check_schedule(self):
        """Validate custom installments against the principal and the category limits."""
        for loan in self.filtered(lambda record: record.transaction_type == "employee_loan"):
            lines = loan.repayment_ids.filtered(lambda line: line.state != "cancelled" and line.kind == "installment")
            rounding = loan.currency_id.rounding or 0.01
            principal = loan.approved_amount or loan.amount
            if not lines:
                raise ValidationError(_("Define the repayment installments for %s before approval.") % loan.name)
            if any(float_compare(line.total_due, 0.0, precision_rounding=rounding) <= 0 for line in lines):
                raise ValidationError(_("Every installment must be greater than zero."))
            if any(not line.due_date for line in lines):
                raise ValidationError(_("Every installment needs a due date."))
            if float_compare(sum(lines.mapped("total_due")), principal, precision_rounding=rounding):
                raise ValidationError(_(
                    "The installments total %(total).2f but the loan principal is %(principal).2f. "
                    "They must be equal.", total=sum(lines.mapped("total_due")), principal=principal))
            category = loan.loan_type_id
            if not category.allow_custom_installments and len(set(lines.mapped("total_due")[:-1])) > 1:
                raise ValidationError(_("%s requires equal installments.") % category.name)
            ordered = lines.sorted(lambda line: (line.due_date, line.sequence))
            if loan.disbursement_date and ordered[0].due_date < loan.disbursement_date:
                raise ValidationError(_("An installment cannot be due before the disbursement date."))
            if category.maximum_term_months:
                start = ordered[0].due_date.replace(day=1)
                months = (ordered[-1].due_date.year - start.year) * 12 + ordered[-1].due_date.month - start.month + 1
                if months > category.maximum_term_months:
                    raise ValidationError(_("The schedule runs %(months)s months; %(type)s allows at most %(max)s.",
                                            months=months, type=category.name, max=category.maximum_term_months))
            for line in ordered:
                if category.max_installment_amount and line.total_due > category.max_installment_amount:
                    raise ValidationError(_("Installment %(n)s is above the maximum installment of %(max).2f.",
                                            n=line.sequence, max=category.max_installment_amount))
                if category.min_installment_amount and line.total_due < category.min_installment_amount \
                        and line != ordered[-1]:
                    raise ValidationError(_("Installment %(n)s is below the minimum installment of %(min).2f.",
                                            n=line.sequence, min=category.min_installment_amount))

    # ------------------------------------------------------------------ schedule helpers
    def action_generate_equal_schedule(self):
        """Propose equal monthly installments; Finance can then edit amounts and dates."""
        for loan in self:
            if loan.transaction_type != "employee_loan" or loan.state not in ("draft", "submitted", "manager", "hr"):
                raise UserError(_("A schedule can only be proposed for a loan that is not approved yet."))
            if loan.term_months <= 0:
                raise UserError(_("Enter the requested period in months first."))
            principal = loan.approved_amount or loan.amount
            installment = loan.currency_id.round(principal / loan.term_months)
            start = (loan.disbursement_date or loan.requested_date) + relativedelta(months=1)
            lines, remaining = [], principal
            for number in range(1, loan.term_months + 1):
                due = installment if number < loan.term_months else loan.currency_id.round(remaining)
                lines.append((0, 0, {"sequence": number, "due_date": start + relativedelta(months=number - 1),
                                     "total_due": due}))
                remaining -= due
            loan.repayment_ids.unlink()
            loan.write({"repayment_ids": lines})
        return True

    # ------------------------------------------------------------------ approval workflow
    def _require(self, group, message):
        if not _is_manager(self.env, group):
            raise AccessError(message)

    def _require_payroll_manager(self):
        self._require("payroll.group_payroll_manager", _("Only a Payroll Manager or Finance approver can do this."))

    def _next_approval_state(self, current):
        route = self.loan_type_id.approval_route
        steps = {"manager_hr_finance": ["submitted", "manager", "hr"], "hr_finance": ["manager", "hr"],
                 "finance": ["hr"]}[route]
        if current == "draft":
            return steps[0]
        return steps[steps.index(current) + 1] if current in steps[:-1] else "approved"

    def action_submit(self):
        if not self._is_officer():
            raise AccessError(_("HR or Payroll submits loans and advances for approval."))
        for loan in self:
            if loan.state != "draft":
                raise UserError(_("Only a draft request can be submitted."))
            loan._check_blocked_by_overdue()
            loan.sudo().write({"state": loan._next_approval_state("draft")})
        return True

    def action_manager_approve(self):
        for loan in self:
            if loan.state != "submitted":
                raise UserError(_("Only submitted requests can be manager-approved."))
            manager_user = loan.employee_id.parent_id.user_id
            if not (self.env.su or self.env.user == manager_user or self.env.user.has_group("hr.group_hr_manager")):
                raise AccessError(_("Only the employee's manager or an HR Manager can approve this step."))
            loan.sudo().state = loan._next_approval_state("submitted")
        return True

    def action_hr_approve(self):
        self._require("hr.group_hr_manager", _("Only an HR Manager can approve this step."))
        for loan in self:
            if loan.state != "manager":
                raise UserError(_("Only manager-approved requests can be HR-approved."))
            loan.state = loan._next_approval_state("manager")
        return True

    def action_finance_approve(self):
        self._require_payroll_manager()
        for loan in self:
            if loan.state != "hr":
                raise UserError(_("Only HR-approved requests can be Finance-approved."))
            if not loan.approved_amount:
                loan.approved_amount = loan.amount
            if loan.approved_amount > loan.amount:
                raise ValidationError(_("The approved amount cannot exceed the requested amount."))
            if loan.transaction_type == "employee_loan":
                active = self.search_count([
                    ("employee_id", "=", loan.employee_id.id), ("id", "!=", loan.id),
                    ("transaction_type", "=", "employee_loan"),
                    ("state", "in", ("approved", "disbursed", "overdue")),
                ])
                if active:
                    raise UserError(_("This employee already has an approved or disbursed loan. "
                                      "Close it before approving another loan."))
                if not loan.repayment_ids and loan.term_months:
                    loan.action_generate_equal_schedule()
                loan._check_schedule()
            loan.state = "approved"
        return True

    def action_reject(self):
        for loan in self:
            if loan.state not in ("submitted", "manager", "hr"):
                raise UserError(_("Only a request in an approval step can be rejected."))
            if not self._is_officer() and not self.env.user == loan.employee_id.parent_id.user_id:
                raise AccessError(_("Only an approver can reject a request."))
            loan.sudo().state = "rejected"
        return True

    def action_cancel(self):
        for loan in self:
            if loan.state not in ("draft", "submitted", "manager", "hr", "approved"):
                raise UserError(_("Only a request that has not been disbursed can be cancelled."))
            if not self._is_officer():
                raise AccessError(_("Only HR or Payroll can cancel a loan or advance."))
            loan.sudo().state = "cancelled"
        return True

    def action_reset_to_draft(self):
        for loan in self:
            if loan.state not in ("rejected", "cancelled"):
                raise UserError(_("Only rejected or cancelled requests can be reset to draft."))
            if not self._is_officer():
                raise AccessError(_("Only HR or Payroll can reopen a loan or advance."))
            loan.sudo().state = "draft"
        return True

    # ------------------------------------------------------------------ installment allocation
    def _open_installments(self, kinds=("installment", "recovery")):
        self.ensure_one()
        return self.repayment_ids.filtered(
            lambda line: line.kind in kinds and line.state in ("scheduled", "partial", "overdue")
            and line.remaining_amount > 0
        ).sorted(lambda line: (line.due_date, line.sequence, line.id))

    def _allocate(self, ledger_type, amount, date, reference, installments=None, **values):
        """Post ``amount`` against open installments (oldest first); the rest unlinked.

        Returns the created transactions. Installments that end up paid are marked paid.
        """
        self.ensure_one()
        rounding = self.currency_id.rounding or 0.01
        transactions = self.env["ddfsc.loan.transaction"]
        left = amount
        for line in (installments if installments is not None else self._open_installments()):
            if float_compare(left, 0.0, precision_rounding=rounding) <= 0:
                break
            part = min(left, line.remaining_amount)
            if float_compare(part, 0.0, precision_rounding=rounding) <= 0:
                continue
            transactions |= self._post_transaction(ledger_type, part, date, reference, installment_id=line.id, **values)
            left -= part
        if float_compare(left, 0.0, precision_rounding=rounding) > 0:
            if installments is not None:
                raise ValidationError(_("%(amount).2f is more than the installments still due on %(ref)s.",
                                        amount=amount, ref=self.name))
            transactions |= self._post_transaction(ledger_type, left, date, reference, **values)
        return transactions

    def _close_open_installments(self):
        """After a full settlement or write-off nothing more is collected through payroll."""
        for line in self.repayment_ids.filtered(lambda record: record.state in ("draft", "scheduled", "partial",
                                                                                 "overdue", "shortfall")):
            values = {"state": "cancelled"} if not line.paid_amount else {
                "original_amount": line.original_amount or line.total_due, "total_due": line.paid_amount,
                "state": "paid"}
            line.with_context(ddfsc_schedule_revision=True).write(values)

    # ------------------------------------------------------------------ disbursement
    def action_disburse(self):
        self._require_payroll_manager()
        for loan in self:
            if loan.state != "approved" or not loan.disbursement_date or not (loan.disbursement_reference or "").strip():
                raise UserError(_("Enter the disbursement date and payment reference for an approved request."))
            amount = loan.disbursement_amount or loan.approved_amount or loan.amount
            if amount > (loan.approved_amount or loan.amount):
                raise ValidationError(_("You cannot disburse more than the approved amount."))
            if loan.transaction_type == "employee_loan":
                if float_compare(amount, loan.approved_amount or loan.amount,
                                 precision_rounding=loan.currency_id.rounding) != 0:
                    raise ValidationError(_("A loan is disbursed in full; change the approved amount instead."))
                loan._check_schedule()
            loan._post_transaction("disbursement", amount, loan.disbursement_date, loan.disbursement_reference)
            loan.write({"state": "disbursed", "disbursement_amount": amount})
            loan.repayment_ids.filtered(lambda line: line.state == "draft").write({"state": "scheduled"})
            if loan.transaction_type == "purchase_advance":
                loan._set_settlement_deadline()
        return True

    def _settlement_base_date(self):
        self.ensure_one()
        basis = self.loan_type_id.deadline_basis
        return {"disbursement": self.disbursement_date, "purchase": self.purchase_date or self.disbursement_date,
                "return": self.return_date}[basis]

    def _set_settlement_deadline(self):
        """Store the deadline on the advance: later policy changes do not move it."""
        for loan in self.filtered(lambda record: record.transaction_type == "purchase_advance"
                                  and record.disbursement_date and not record.settlement_deadline):
            base = loan._settlement_base_date()
            if base:
                loan.settlement_deadline = base + relativedelta(days=loan.loan_type_id.settlement_days)

    # ------------------------------------------------------------------ ledger
    def _post_transaction(self, ledger_type, amount, date, reference, **values):
        """Record one confirmed movement and its journal entry; returns the transaction."""
        self.ensure_one()
        rounding = self.currency_id.rounding or 0.01
        if float_compare(amount, 0.0, precision_rounding=rounding) <= 0:
            raise ValidationError(_("Transaction amounts must be greater than zero."))
        if ledger_type != "disbursement" and float_compare(
                amount, self.outstanding_balance, precision_rounding=rounding) > 0:
            raise ValidationError(_(
                "%(amount).2f is more than the outstanding balance of %(balance).2f on %(ref)s. "
                "Over-settlement is not allowed.", amount=amount, balance=self.outstanding_balance, ref=self.name))
        expense_account = values.pop("expense_account_id", False)
        transaction = self.env["ddfsc.loan.transaction"].sudo().create(dict(values, **{
            "loan_id": self.id, "ledger_type": ledger_type, "amount": amount, "date": date,
            "reference": reference, "approved_by": self.env.user.id, "approval_date": fields.Datetime.now(),
        }))
        transaction._post_account_move(expense_account)
        self._refresh_state()
        return transaction

    def _refresh_state(self):
        today = fields.Date.context_today(self)
        for loan in self:
            if loan.state not in ("disbursed", "partially_settled", "overdue", "closed", "settled", "written_off"):
                continue
            loan.invalidate_recordset(["outstanding_balance", "repaid_amount", "writeoff_amount"])
            rounding = loan.currency_id.rounding or 0.01
            if float_is_zero(loan.outstanding_balance, precision_rounding=rounding):
                if loan.writeoff_amount:
                    state = "written_off"
                else:
                    state = "closed" if loan.transaction_type == "employee_loan" else "settled"
            elif loan.transaction_type == "purchase_advance":
                # A Finance-approved payroll recovery covering the balance is a settlement plan, not a default.
                planned = sum(loan.repayment_ids.filtered(
                    lambda line: line.kind == "recovery" and line.state in ("scheduled", "partial", "overdue")
                ).mapped("remaining_amount"))
                covered = float_compare(planned, loan.outstanding_balance, precision_rounding=rounding) >= 0
                if loan.settlement_deadline and loan.settlement_deadline < today and not covered:
                    state = "overdue"
                elif loan.repaid_amount:
                    state = "partially_settled"
                else:
                    state = "disbursed"
            else:
                state = "disbursed"
            if state != loan.state:
                loan.sudo().state = state
            loan.repayment_ids._refresh_state()
            if state in ("closed", "settled", "written_off"):
                loan._close_open_installments()

    def action_close_settled(self):
        """Kept for compatibility: a loan closes by itself once its balance reaches zero."""
        self._require_payroll_manager()
        for loan in self:
            if loan.outstanding_balance:
                raise UserError(_("All repayment installments must be paid before closing this loan."))
            loan._refresh_state()
        return True

    # ------------------------------------------------------------------ actions opening helpers
    def _open(self, model, name, context=None, res_id=False):
        return {"type": "ir.actions.act_window", "res_model": model, "name": name,
                "view_mode": "form", "target": "new", "res_id": res_id, "context": context or {}}

    def action_new_settlement(self):
        self.ensure_one()
        if self.state not in ("disbursed", "partially_settled", "overdue"):
            raise UserError(_("Settlements can only be recorded on a disbursed loan or advance."))
        default = "direct_repayment" if self.transaction_type == "employee_loan" else "cash_return"
        return self._open("ddfsc.loan.settlement", _("Record Settlement"), {
            "default_loan_id": self.id, "default_settlement_type": default,
            "default_amount": self.outstanding_balance})

    def action_reschedule(self):
        self.ensure_one()
        if self.transaction_type != "employee_loan" or self.state not in ("approved", "disbursed", "overdue"):
            raise UserError(_("Only an approved or disbursed loan can be rescheduled."))
        revision = self.env["ddfsc.loan.schedule.revision"].create({"loan_id": self.id})
        return self._open("ddfsc.loan.schedule.revision", _("Change Repayment Schedule"), res_id=revision.id)

    def action_extend_deadline(self):
        self.ensure_one()
        if self.transaction_type != "purchase_advance" or not self.settlement_deadline:
            raise UserError(_("Only a disbursed purchase advance has a settlement deadline to extend."))
        return self._open("ddfsc.loan.deadline.extension", _("Extend Settlement Deadline"), {
            "default_loan_id": self.id, "default_new_deadline": self.settlement_deadline})

    # ------------------------------------------------------------------ scheduled job
    @api.model
    def _cron_overdue_and_reminders(self):
        """Daily: mark overdue installments and advances, remind employees, escalate."""
        today = fields.Date.context_today(self)
        self.env["ddfsc.loan.repayment"].search([
            ("state", "in", ("scheduled", "partial")), ("due_date", "<", today),
        ])._refresh_state()
        advances = self.search([
            ("transaction_type", "=", "purchase_advance"),
            ("state", "in", ("disbursed", "partially_settled", "overdue")),
            ("settlement_deadline", "!=", False),
        ])
        for advance in advances:
            was_overdue = advance.state == "overdue"
            advance._refresh_state()
            category = advance.loan_type_id
            partner = advance.employee_id.work_contact_id
            if advance.state == "overdue" and not was_overdue:
                body = _("Advance %(ref)s passed its settlement deadline (%(date)s) with %(amount).2f outstanding.",
                         ref=advance.name, date=advance.settlement_deadline, amount=advance.outstanding_balance)
                advance.message_post(body=body, partner_ids=partner.ids)
                escalate = category.escalation_user_id or advance.employee_id.parent_id.user_id
                if escalate:
                    advance.activity_schedule("mail.mail_activity_data_todo", user_id=escalate.id,
                                              summary=_("Overdue purchase advance"), note=body)
                continue
            remind_from = advance.settlement_deadline - relativedelta(days=category.reminder_days_before)
            interval = max(category.reminder_interval_days, 1)
            due_reminder = today >= remind_from and (
                not advance.last_reminder_date or (today - advance.last_reminder_date).days >= interval)
            if due_reminder:
                advance.message_post(partner_ids=partner.ids, body=_(
                    "Reminder: settle advance %(ref)s by %(date)s (outstanding %(amount).2f). Submit your receipts "
                    "or return the unused funds.", ref=advance.name, date=advance.settlement_deadline,
                    amount=advance.outstanding_balance))
                advance.last_reminder_date = today


class DdfscLoanRepayment(models.Model):
    _name = "ddfsc.loan.repayment"
    _description = "Loan Installment"
    _order = "due_date, sequence, id"

    loan_id = fields.Many2one("ddfsc.employee.loan", required=True, ondelete="cascade", index=True)
    employee_id = fields.Many2one(related="loan_id.employee_id", store=True)
    kind = fields.Selection([
        ("installment", "Loan Installment"),
        ("recovery", "Payroll Recovery"),
    ], default="installment", required=True)
    sequence = fields.Integer(string="No.", required=True, default=1)
    due_date = fields.Date(required=True)
    payroll_period = fields.Char(compute="_compute_payroll_period", store=True)
    total_due = fields.Monetary(string="Scheduled Amount", required=True)
    original_amount = fields.Monetary(readonly=True, copy=False,
                                      help="Scheduled amount before an automatic carry-forward changed it.")
    principal_due = fields.Monetary(compute="_compute_principal", store=True)
    interest_due = fields.Monetary(default=0)
    paid_amount = fields.Monetary(compute="_compute_paid", store=True)
    remaining_amount = fields.Monetary(compute="_compute_paid", store=True)
    state = fields.Selection([
        ("draft", "Draft"), ("scheduled", "Scheduled"), ("partial", "Partially Paid"), ("paid", "Paid"),
        ("overdue", "Overdue"), ("cancelled", "Cancelled"), ("shortfall", "Shortfall"),
    ], default="draft", required=True)
    payment_source = fields.Selection([
        ("payroll", "Payroll"), ("direct", "Direct Payment"), ("adjustment", "Adjustment"),
    ], compute="_compute_paid", store=True)
    transaction_ids = fields.One2many("ddfsc.loan.transaction", "installment_id")
    paid_payslip_id = fields.Many2one("hr.payslip", string="Payslip", compute="_compute_paid", store=True)
    paid_date = fields.Date(compute="_compute_paid", store=True)
    company_id = fields.Many2one(related="loan_id.company_id", store=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    component_id = fields.Many2one("ddfsc.employee.payroll.component", readonly=True, copy=False, ondelete="set null")
    settlement_id = fields.Many2one("ddfsc.loan.settlement", readonly=True, ondelete="set null")
    exit_settlement_id = fields.Many2one("ddfsc.loan.exit.settlement", readonly=True, ondelete="set null")
    payslip_input_ids = fields.Many2many("hr.payslip.input", "ddfsc_installment_payslip_input_rel", "installment_id", "input_id", readonly=True)

    _loan_sequence_unique = models.Constraint("unique(loan_id, kind, sequence)",
                                              "Each installment number must be unique on a loan.")

    @api.depends("due_date")
    def _compute_payroll_period(self):
        for line in self:
            line.payroll_period = line.due_date.strftime("%Y-%m") if line.due_date else False

    @api.depends("total_due", "interest_due")
    def _compute_principal(self):
        for line in self:
            line.principal_due = line.total_due - line.interest_due

    @api.depends("total_due", "transaction_ids.amount", "transaction_ids.reversed")
    def _compute_paid(self):
        for line in self:
            live = line.transaction_ids.filtered(lambda tx: not tx.reversed and not tx.reversal_of_id)
            line.paid_amount = sum(live.mapped("amount"))
            line.remaining_amount = line.total_due - line.paid_amount
            last = live.sorted(lambda tx: (tx.date, tx.id))[-1:]
            line.payment_source = {"payroll_repayment": "payroll", "payroll_recovery": "payroll",
                                   "direct_repayment": "direct", "cash_return": "direct"}.get(
                last.ledger_type, "adjustment") if last else False
            line.paid_payslip_id = last.payslip_id
            line.paid_date = last.date

    def _refresh_state(self):
        today = fields.Date.context_today(self)
        for line in self.filtered(lambda record: record.state not in ("draft", "cancelled", "shortfall")):
            rounding = line.currency_id.rounding or 0.01
            line.invalidate_recordset(["paid_amount", "remaining_amount"])
            if float_compare(line.remaining_amount, 0.0, precision_rounding=rounding) <= 0:
                state = "paid"
            elif line.due_date < today:
                state = "overdue"
            elif line.paid_amount:
                state = "partial"
            else:
                state = "scheduled"
            if line.state != state:
                super(DdfscLoanRepayment, line).write({"state": state})

    _LOCKED_FIELDS = {"total_due", "due_date", "sequence", "loan_id", "kind"}

    def write(self, vals):
        if self._LOCKED_FIELDS & set(vals) and not self.env.context.get("ddfsc_schedule_revision"):
            for line in self:
                if line.paid_amount:
                    raise UserError(_("Installment %s is already (partly) paid and cannot be changed.") % line.sequence)
                if line.loan_id.state not in ("draft", "submitted", "manager", "hr"):
                    raise UserError(_("The schedule of %s is approved. Use 'Change Schedule' so the change is "
                                      "authorized and the previous schedule is kept.") % line.loan_id.name)
        return super().write(vals)

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        if not self.env.context.get("ddfsc_schedule_revision"):
            for line in lines.filtered(lambda record: record.kind == "installment"):
                if line.loan_id.state not in ("draft", "submitted", "manager", "hr"):
                    raise UserError(_("The schedule of %s is approved. Use 'Change Schedule'.") % line.loan_id.name)
        return lines

    @api.ondelete(at_uninstall=False)
    def _unlink_unpaid_draft_only(self):
        for line in self:
            if line.transaction_ids or (line.loan_id.state not in ("draft", "submitted", "manager", "hr")
                                        and not self.env.context.get("ddfsc_schedule_revision")):
                raise UserError(_("Approved or paid installments cannot be deleted."))

    def _carry_forward_shortfall(self, date):
        """Payroll could not deduct the full installment: move the unpaid part forward.

        The category's shortfall policy decides whether it is added to the next
        installment or becomes a new installment after the last one.
        """
        Repayment = self.with_context(ddfsc_schedule_revision=True).sudo()
        for line in self.sudo():
            loan = line.loan_id
            unpaid = line.remaining_amount
            if unpaid <= 0:
                continue
            line.with_context(ddfsc_schedule_revision=True).write({
                "original_amount": line.original_amount or line.total_due,
                "total_due": line.paid_amount,
                "state": "paid" if line.paid_amount else "shortfall",
            })
            same_kind = loan.repayment_ids.filtered(lambda item: item.kind == line.kind)
            following = same_kind.filtered(
                lambda item: item.due_date > date and item.state in ("draft", "scheduled", "partial", "overdue")
            ).sorted(lambda item: (item.due_date, item.sequence))[:1]
            if line.kind == "installment" and loan.loan_type_id.shortfall_policy == "next_installment" and following:
                following.with_context(ddfsc_schedule_revision=True).write({
                    "original_amount": following.original_amount or following.total_due,
                    "total_due": following.total_due + unpaid,
                })
                note = _("added to installment %s") % following.sequence
            else:
                last_due = max(same_kind.mapped("due_date") + [date])
                new_line = Repayment.create({
                    "loan_id": loan.id, "kind": line.kind, "sequence": max(same_kind.mapped("sequence")) + 1,
                    "due_date": last_due + relativedelta(months=1), "total_due": unpaid, "state": "scheduled",
                    "exit_settlement_id": line.exit_settlement_id.id, "settlement_id": line.settlement_id.id,
                })
                note = _("moved to new installment %s") % new_line.sequence
            loan.message_post(body=_("Payroll could not deduct %(amount).2f of installment %(n)s; %(note)s.",
                                     amount=unpaid, n=line.sequence, note=note))

    def action_mark_shortfall(self):
        self.filtered(lambda line: line.state == "scheduled").write({"state": "shortfall"})
        return True


class DdfscLoanTransaction(models.Model):
    """Confirmed financial movement on a loan or advance. Never edited; reversed by a new line."""
    _name = "ddfsc.loan.transaction"
    _description = "Loan / Advance Transaction"
    _order = "date, id"

    loan_id = fields.Many2one("ddfsc.employee.loan", required=True, ondelete="restrict", index=True)
    employee_id = fields.Many2one(related="loan_id.employee_id", store=True)
    company_id = fields.Many2one(related="loan_id.company_id", store=True)
    currency_id = fields.Many2one(related="loan_id.currency_id")
    ledger_type = fields.Selection(LEDGER_TYPES, string="Type", required=True)
    amount = fields.Monetary(required=True)
    date = fields.Date(required=True)
    reference = fields.Char()
    installment_id = fields.Many2one("ddfsc.loan.repayment", ondelete="restrict", index=True)
    payslip_id = fields.Many2one("hr.payslip", ondelete="restrict", index=True)
    expense_id = fields.Many2one("ddfsc.advance.expense", ondelete="restrict")
    settlement_id = fields.Many2one("ddfsc.loan.settlement", ondelete="restrict")
    account_move_id = fields.Many2one("account.move", readonly=True, ondelete="restrict")
    approved_by = fields.Many2one("res.users", readonly=True)
    approval_date = fields.Datetime(readonly=True)
    reversed = fields.Boolean(readonly=True, help="Cancelled by a reversal transaction.")
    reversal_of_id = fields.Many2one("ddfsc.loan.transaction", string="Reverses", readonly=True)
    note = fields.Char()

    _payroll_once = models.UniqueIndex(
        "(payslip_id, installment_id) WHERE payslip_id IS NOT NULL AND installment_id IS NOT NULL "
        "AND reversal_of_id IS NULL AND reversed IS NOT TRUE",
        "A payslip can deduct an installment only once.")

    def write(self, vals):
        if set(vals) - {"reversed", "account_move_id"}:
            raise UserError(_("Confirmed loan transactions cannot be changed; reverse them instead."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_never(self):
        raise UserError(_("Confirmed loan transactions cannot be deleted; reverse them instead."))

    def _post_account_move(self, expense_account=None):
        """Journal entry for movements that do not go through a payslip."""
        for tx in self.filtered(lambda record: record.ledger_type not in ("payroll_repayment", "payroll_recovery")):
            category = tx.loan_id.loan_type_id
            if not category._accounting_enabled():
                continue
            receivable = category.receivable_account_id
            cash = category.journal_id.default_account_id
            if tx.ledger_type == "disbursement":
                debit, credit = receivable, cash
            elif tx.ledger_type in ("direct_repayment", "cash_return"):
                debit, credit = cash, receivable
            elif tx.ledger_type == "expense_settlement":
                debit = self.env["account.account"].browse(expense_account) if expense_account \
                    else category.expense_account_id
                credit = receivable
            else:  # writeoff
                debit, credit = category.writeoff_account_id, receivable
            if not debit or not credit:
                raise UserError(_("Set the accounts on category %s to post this entry.") % category.name)
            partner = tx.employee_id.work_contact_id
            label = "%s — %s" % (tx.loan_id.name, dict(LEDGER_TYPES)[tx.ledger_type])
            move = self.env["account.move"].sudo().create({
                "move_type": "entry", "journal_id": category.journal_id.id, "date": tx.date,
                "ref": tx.reference or label, "company_id": tx.company_id.id,
                "line_ids": [
                    (0, 0, {"account_id": debit.id, "debit": tx.amount, "credit": 0.0, "partner_id": partner.id,
                            "name": label}),
                    (0, 0, {"account_id": credit.id, "debit": 0.0, "credit": tx.amount, "partner_id": partner.id,
                            "name": label}),
                ],
            })
            move.action_post()
            tx.account_move_id = move

    def _reverse(self, date, reference):
        """Undo confirmed transactions (e.g. a reversed payslip) while keeping their history."""
        reversals = self.browse()
        for tx in self.filtered(lambda record: not record.reversed and not record.reversal_of_id):
            reversal = self.sudo().create({
                "loan_id": tx.loan_id.id, "ledger_type": tx.ledger_type, "amount": tx.amount, "date": date,
                "reference": reference, "installment_id": tx.installment_id.id, "payslip_id": tx.payslip_id.id,
                "reversal_of_id": tx.id, "approved_by": self.env.user.id, "approval_date": fields.Datetime.now(),
                "note": _("Reversal of %s") % (tx.reference or tx.id),
            })
            if tx.account_move_id and tx.account_move_id.state == "posted":
                moves = tx.account_move_id._reverse_moves([{"date": date, "ref": reference}])
                moves.action_post()
                reversal.account_move_id = moves[:1]
            tx.sudo().write({"reversed": True})
            reversals |= reversal
        loans = self.mapped("loan_id")
        loans.invalidate_recordset()
        if loans:
            for loan in loans:
                if loan.state in ("closed", "settled", "written_off") and loan.outstanding_balance:
                    loan.state = "disbursed"
            loans._refresh_state()
            self.mapped("installment_id")._refresh_state()
        return reversals
