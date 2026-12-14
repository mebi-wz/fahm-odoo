"""Settlement documents for loans and purchase advances.

* ``ddfsc.advance.expense``          receipts submitted against an advance, reviewed one by one
* ``ddfsc.loan.settlement``          direct repayment, returned funds, payroll recovery or write-off
* ``ddfsc.loan.deadline.extension``  authorized change of an advance's settlement deadline
* ``ddfsc.loan.schedule.revision``   authorized change of an approved repayment schedule
* ``ddfsc.loan.exit.settlement``     outstanding balances when an employee leaves
"""
import json

from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import float_compare

PAYROLL_MANAGER = "payroll.group_payroll_manager"


def _require_finance(env, message=None):
    if not (env.su or env.user.has_group(PAYROLL_MANAGER)):
        raise AccessError(message or _("Only Finance (Payroll Manager) can do this."))


class DdfscAdvanceExpense(models.Model):
    _name = "ddfsc.advance.expense"
    _description = "Purchase Advance Receipt"
    _inherit = ["mail.thread"]
    _order = "date desc, id desc"

    advance_id = fields.Many2one("ddfsc.employee.loan", string="Advance", required=True, ondelete="restrict",
                                 index=True, domain="[('transaction_type', '=', 'purchase_advance')]")
    employee_id = fields.Many2one(related="advance_id.employee_id", store=True)
    company_id = fields.Many2one(related="advance_id.company_id", store=True)
    currency_id = fields.Many2one(related="advance_id.currency_id")
    date = fields.Date(string="Receipt Date", required=True, default=fields.Date.context_today)
    vendor = fields.Char(string="Supplier")
    receipt_number = fields.Char()
    description = fields.Char(required=True)
    amount = fields.Monetary(required=True)
    expense_account_id = fields.Many2one("account.account", string="Expense Account",
                                         help="Defaults to the category's expense account.")
    attachment_ids = fields.Many2many("ir.attachment", string="Receipt Evidence")
    state = fields.Selection([
        ("draft", "Draft"), ("submitted", "Under Review"), ("approved", "Approved"), ("rejected", "Rejected"),
    ], default="draft", required=True, tracking=True, copy=False)
    reviewed_by = fields.Many2one("res.users", readonly=True, copy=False)
    review_date = fields.Datetime(readonly=True, copy=False)
    rejection_reason = fields.Text(copy=False)
    transaction_id = fields.Many2one("ddfsc.loan.transaction", readonly=True, copy=False)

    @api.constrains("amount")
    def _check_amount(self):
        if any(float_compare(record.amount, 0.0, precision_rounding=0.01) <= 0 for record in self):
            raise ValidationError(_("The receipt amount must be greater than zero."))

    def _check_owner(self):
        for record in self:
            if not record.advance_id._is_officer() and record.employee_id.user_id != self.env.user:
                raise AccessError(_("You can only submit receipts for your own advances."))

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._check_owner()
        return records

    def write(self, vals):
        review_notes = {"rejection_reason", "expense_account_id"}
        finance_review = self.env.user.has_group(PAYROLL_MANAGER) and not set(vals) - review_notes \
            and not self.filtered(lambda record: record.state != "submitted")
        if not self.env.su and not finance_review and set(vals) - {"message_main_attachment_id"}:
            reviewing = set(vals) & {"state", "reviewed_by", "review_date", "transaction_id"}
            if reviewing or self.filtered(lambda record: record.state not in ("draft", "rejected")):
                raise UserError(_("A receipt under review or approved cannot be changed."))
            self._check_owner()
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_drafts_only(self):
        if self.filtered(lambda record: record.state not in ("draft", "rejected")):
            raise UserError(_("Only draft or rejected receipts can be deleted."))

    def _pending_total(self):
        self.ensure_one()
        return sum((self.advance_id.expense_ids - self).filtered(lambda record: record.state == "submitted")
                   .mapped("amount"))

    def action_submit(self):
        for record in self:
            record._check_owner()
            if record.state not in ("draft", "rejected"):
                raise UserError(_("Only draft or rejected receipts can be submitted."))
            if record.advance_id.state not in ("disbursed", "partially_settled", "overdue"):
                raise UserError(_("Receipts can only be submitted against a disbursed advance."))
            if not record.attachment_ids:
                raise ValidationError(_("Attach the receipt before submitting it."))
            available = record.advance_id.outstanding_balance - record._pending_total()
            if float_compare(record.amount, available, precision_rounding=record.currency_id.rounding) > 0:
                raise ValidationError(_(
                    "This receipt (%(amount).2f) is more than what is still unsettled on %(ref)s (%(left).2f, "
                    "after receipts already under review). Over-settlement is not allowed.",
                    amount=record.amount, ref=record.advance_id.name, left=available))
            record.sudo().write({"state": "submitted", "rejection_reason": False})
        return True

    def action_approve(self):
        _require_finance(self.env)
        for record in self:
            if record.state != "submitted":
                raise UserError(_("Only receipts under review can be approved."))
            transaction = record.advance_id._post_transaction(
                "expense_settlement", record.amount, record.date,
                record.receipt_number or record.description, expense_id=record.id,
                expense_account_id=record.expense_account_id.id or False,
            )
            record.sudo().write({"state": "approved", "transaction_id": transaction.id,
                                 "reviewed_by": self.env.user.id, "review_date": fields.Datetime.now()})
        return True

    def action_reject(self):
        _require_finance(self.env)
        for record in self:
            if record.state != "submitted":
                raise UserError(_("Only receipts under review can be rejected."))
            if not (record.rejection_reason or "").strip():
                raise ValidationError(_("Give the reason for rejecting the receipt."))
            record.sudo().write({"state": "rejected", "reviewed_by": self.env.user.id,
                                 "review_date": fields.Datetime.now()})
        return True


class DdfscLoanSettlement(models.Model):
    _name = "ddfsc.loan.settlement"
    _description = "Loan / Advance Settlement"
    _inherit = ["mail.thread"]
    _order = "date desc, id desc"

    name = fields.Char(compute="_compute_name")
    loan_id = fields.Many2one("ddfsc.employee.loan", required=True, ondelete="restrict", index=True)
    transaction_type = fields.Selection(related="loan_id.transaction_type")
    employee_id = fields.Many2one(related="loan_id.employee_id", store=True)
    company_id = fields.Many2one(related="loan_id.company_id", store=True)
    currency_id = fields.Many2one(related="loan_id.currency_id")
    settlement_type = fields.Selection([
        ("direct_repayment", "Direct Repayment"),
        ("cash_return", "Return of Unused Funds"),
        ("payroll_recovery", "Payroll Recovery"),
        ("writeoff", "Write-off"),
    ], required=True, tracking=True)
    amount = fields.Monetary(required=True, tracking=True)
    date = fields.Date(required=True, default=fields.Date.context_today)
    reference = fields.Char(string="Payment / Receipt Reference")
    reason = fields.Text()
    attachment_ids = fields.Many2many("ir.attachment", string="Evidence")
    recovery_start_date = fields.Date(string="First Payroll Month",
                                      help="Payroll recovery: the first payroll period that deducts.")
    recovery_months = fields.Integer(string="Number of Months", default=1)
    state = fields.Selection([
        ("draft", "Draft"), ("submitted", "Waiting Approval"), ("posted", "Posted"), ("rejected", "Rejected"),
    ], default="draft", required=True, tracking=True, copy=False)
    requested_by = fields.Many2one("res.users", default=lambda self: self.env.user, readonly=True)
    approved_by = fields.Many2one("res.users", readonly=True, copy=False)
    approval_date = fields.Datetime(readonly=True, copy=False)
    transaction_ids = fields.One2many("ddfsc.loan.transaction", "settlement_id", readonly=True)
    installment_ids = fields.One2many("ddfsc.loan.repayment", "settlement_id", readonly=True)

    @api.depends("loan_id", "settlement_type")
    def _compute_name(self):
        labels = dict(self._fields["settlement_type"].selection)
        for record in self:
            record.name = "%s — %s" % (record.loan_id.name or "", labels.get(record.settlement_type, ""))

    @api.constrains("amount", "recovery_months", "settlement_type", "loan_id")
    def _check_values(self):
        for record in self:
            if float_compare(record.amount, 0.0, precision_rounding=record.currency_id.rounding or 0.01) <= 0:
                raise ValidationError(_("The settlement amount must be greater than zero."))
            if record.settlement_type == "payroll_recovery" and record.recovery_months < 1:
                raise ValidationError(_("Payroll recovery needs at least one month."))
            if record.settlement_type == "cash_return" and record.transaction_type != "purchase_advance":
                raise ValidationError(_("Returned funds apply to purchase advances; use Direct Repayment for loans."))

    def _available(self):
        """Balance not yet covered by pending payroll recovery installments."""
        self.ensure_one()
        loan = self.loan_id
        pending = sum(loan.repayment_ids.filtered(
            lambda line: line.kind == "recovery" and line.state in ("scheduled", "partial", "overdue")
        ).mapped("remaining_amount"))
        return loan.outstanding_balance - pending

    def action_submit(self):
        for record in self:
            if not record.loan_id._is_officer():
                raise AccessError(_("Settlements are recorded by HR, Payroll or Finance."))
            if record.state != "draft":
                raise UserError(_("Only a draft settlement can be submitted."))
            if record.loan_id.state not in ("disbursed", "partially_settled", "overdue"):
                raise UserError(_("%s has no open balance to settle.") % record.loan_id.name)
            if float_compare(record.amount, record._available(),
                             precision_rounding=record.currency_id.rounding) > 0:
                raise ValidationError(_("%(amount).2f is more than the open balance of %(left).2f. "
                                        "Over-settlement is not allowed.",
                                        amount=record.amount, left=record._available()))
            if record.settlement_type in ("direct_repayment", "cash_return") and not (record.reference or "").strip():
                raise ValidationError(_("Enter the payment or receipt reference."))
            if record.settlement_type == "writeoff":
                if not (record.reason or "").strip():
                    raise ValidationError(_("A write-off needs a reason."))
                if not record.attachment_ids:
                    raise ValidationError(_("A write-off needs supporting evidence (attach a document)."))
            record.state = "submitted"
        return True

    def action_approve(self):
        _require_finance(self.env)
        for record in self:
            if record.state != "submitted":
                raise UserError(_("Only a submitted settlement can be approved."))
            if record.settlement_type == "writeoff" and record.requested_by == self.env.user and not self.env.su:
                raise AccessError(_("A write-off must be authorized by a different Finance user than the one who "
                                    "requested it."))
            if float_compare(record.amount, record._available(),
                             precision_rounding=record.currency_id.rounding) > 0:
                raise ValidationError(_("The balance changed: %(amount).2f is now more than the open balance of "
                                        "%(left).2f.", amount=record.amount, left=record._available()))
            loan = record.loan_id
            reference = record.reference or record.name
            if record.settlement_type == "payroll_recovery":
                record._create_recovery_installments()
                loan._refresh_state()
            elif loan.transaction_type == "employee_loan":
                ledger = "writeoff" if record.settlement_type == "writeoff" else "direct_repayment"
                loan._allocate(ledger, record.amount, record.date, reference, settlement_id=record.id)
            else:
                ledger = {"cash_return": "cash_return", "direct_repayment": "cash_return",
                          "writeoff": "writeoff"}[record.settlement_type]
                loan._post_transaction(ledger, record.amount, record.date, reference, settlement_id=record.id)
            record.write({"state": "posted", "approved_by": self.env.user.id,
                          "approval_date": fields.Datetime.now()})
            loan.message_post(body=_("%(name)s approved: %(amount).2f.", name=record.name, amount=record.amount))
        return True

    def action_reject(self):
        _require_finance(self.env)
        self.filtered(lambda record: record.state == "submitted").write({"state": "rejected"})
        return True

    def _create_recovery_installments(self):
        self.ensure_one()
        loan = self.loan_id
        start = self.recovery_start_date or fields.Date.context_today(self)
        months = self.recovery_months
        part = loan.currency_id.round(self.amount / months)
        last_number = max(loan.repayment_ids.filtered(lambda line: line.kind == "recovery").mapped("sequence") or [0])
        values, left = [], self.amount
        for index in range(months):
            amount = part if index < months - 1 else loan.currency_id.round(left)
            values.append({
                "loan_id": loan.id, "kind": "recovery", "sequence": last_number + index + 1,
                "due_date": start + relativedelta(months=index), "total_due": amount, "state": "scheduled",
                "settlement_id": self.id,
            })
            left -= amount
        self.env["ddfsc.loan.repayment"].with_context(ddfsc_schedule_revision=True).sudo().create(values)


class DdfscLoanDeadlineExtension(models.Model):
    _name = "ddfsc.loan.deadline.extension"
    _description = "Advance Settlement Deadline Extension"
    _order = "id desc"

    loan_id = fields.Many2one("ddfsc.employee.loan", required=True, ondelete="cascade", index=True)
    employee_id = fields.Many2one(related="loan_id.employee_id", store=True)
    company_id = fields.Many2one(related="loan_id.company_id", store=True)
    old_deadline = fields.Date(readonly=True)
    new_deadline = fields.Date(required=True)
    reason = fields.Text(required=True)
    approved_by = fields.Many2one("res.users", readonly=True)
    approval_date = fields.Datetime(readonly=True)
    state = fields.Selection([("draft", "Draft"), ("approved", "Approved")], default="draft", required=True)

    def action_approve(self):
        if not (self.env.su or self.env.user.has_group(PAYROLL_MANAGER) or self.env.user.has_group("hr.group_hr_manager")):
            raise AccessError(_("Only Finance or an HR Manager can extend a settlement deadline."))
        for record in self.filtered(lambda line: line.state == "draft"):
            loan = record.loan_id
            if loan.transaction_type != "purchase_advance" or loan.state not in (
                    "disbursed", "partially_settled", "overdue"):
                raise UserError(_("Only an open purchase advance can get a new deadline."))
            if not (record.reason or "").strip():
                raise ValidationError(_("Give the reason for the extension."))
            if loan.settlement_deadline and record.new_deadline <= loan.settlement_deadline:
                raise ValidationError(_("The new deadline must be later than the current one (%s).")
                                      % loan.settlement_deadline)
            record.write({"old_deadline": loan.settlement_deadline, "state": "approved",
                          "approved_by": self.env.user.id, "approval_date": fields.Datetime.now()})
            loan.sudo().write({"settlement_deadline": record.new_deadline, "last_reminder_date": False})
            loan.message_post(body=_("Settlement deadline extended from %(old)s to %(new)s. Reason: %(reason)s",
                                     old=record.old_deadline, new=record.new_deadline, reason=record.reason))
            loan._refresh_state()
        return {"type": "ir.actions.act_window_close"}


class DdfscLoanScheduleRevision(models.Model):
    _name = "ddfsc.loan.schedule.revision"
    _description = "Loan Schedule Change"
    _order = "id desc"

    loan_id = fields.Many2one("ddfsc.employee.loan", required=True, ondelete="cascade", index=True)
    employee_id = fields.Many2one(related="loan_id.employee_id", store=True)
    company_id = fields.Many2one(related="loan_id.company_id", store=True)
    currency_id = fields.Many2one(related="loan_id.currency_id")
    reason = fields.Text()
    line_ids = fields.One2many("ddfsc.loan.schedule.revision.line", "revision_id", string="New Installments")
    amount_to_schedule = fields.Monetary(compute="_compute_totals")
    new_total = fields.Monetary(compute="_compute_totals")
    previous_schedule = fields.Text(readonly=True, help="Snapshot of the schedule before this change (JSON).")
    previous_schedule_display = fields.Html(compute="_compute_previous_display")
    state = fields.Selection([("draft", "Draft"), ("approved", "Approved"), ("cancelled", "Cancelled")],
                             default="draft", required=True)
    requested_by = fields.Many2one("res.users", default=lambda self: self.env.user, readonly=True)
    approved_by = fields.Many2one("res.users", readonly=True)
    approval_date = fields.Datetime(readonly=True)

    def _open_lines(self):
        return self.loan_id.repayment_ids.filtered(
            lambda line: line.kind == "installment" and line.state in ("draft", "scheduled", "partial", "overdue",
                                                                        "shortfall"))

    @api.depends("line_ids.amount", "loan_id.outstanding_balance", "loan_id.state")
    def _compute_totals(self):
        for record in self:
            loan = record.loan_id
            if loan.state == "approved":
                record.amount_to_schedule = loan.approved_amount or loan.amount
            else:
                recovery = sum(loan.repayment_ids.filtered(
                    lambda line: line.kind == "recovery" and line.state in ("scheduled", "partial", "overdue")
                ).mapped("remaining_amount"))
                record.amount_to_schedule = loan.outstanding_balance - recovery
            record.new_total = sum(record.line_ids.mapped("amount"))

    @api.depends("previous_schedule")
    def _compute_previous_display(self):
        for record in self:
            rows = json.loads(record.previous_schedule or "[]")
            body = "".join("<tr><td>%s</td><td>%s</td><td>%.2f</td><td>%.2f</td><td>%s</td></tr>" % (
                row["sequence"], row["due_date"], row["total_due"], row["paid_amount"], row["state"]) for row in rows)
            record.previous_schedule_display = (
                "<table class='table table-sm'><tr><th>No.</th><th>Due</th><th>Amount</th><th>Paid</th>"
                "<th>Status</th></tr>%s</table>" % body) if rows else False

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        for record in records.filtered(lambda revision: not revision.line_ids):
            record.write({"line_ids": [(0, 0, {"due_date": line.due_date, "amount": line.remaining_amount})
                                       for line in record._open_lines() if line.remaining_amount > 0]})
        return records

    def action_approve(self):
        _require_finance(self.env, _("Only Finance (Payroll Manager) can authorize a schedule change."))
        for record in self.filtered(lambda revision: revision.state == "draft"):
            loan = record.loan_id
            rounding = loan.currency_id.rounding or 0.01
            if not (record.reason or "").strip():
                raise ValidationError(_("Give the reason for changing the schedule."))
            if not record.line_ids or any(float_compare(line.amount, 0.0, precision_rounding=rounding) <= 0
                                          or not line.due_date for line in record.line_ids):
                raise ValidationError(_("Every new installment needs a date and an amount above zero."))
            if float_compare(record.new_total, record.amount_to_schedule, precision_rounding=rounding):
                raise ValidationError(_("The new installments total %(new).2f but %(due).2f remains to be repaid. "
                                        "They must be equal.", new=record.new_total, due=record.amount_to_schedule))
            paid_dates = loan.repayment_ids.filtered(lambda line: line.paid_amount).mapped("paid_date")
            if paid_dates and min(record.line_ids.mapped("due_date")) < max(paid_dates):
                raise ValidationError(_("New installments cannot fall before the last payment (%s).")
                                      % max(paid_dates))
            snapshot = [{"sequence": line.sequence, "due_date": str(line.due_date), "total_due": line.total_due,
                         "paid_amount": line.paid_amount, "state": line.state}
                        for line in loan.repayment_ids.filtered(lambda item: item.kind == "installment")]
            Repayment = self.env["ddfsc.loan.repayment"].with_context(ddfsc_schedule_revision=True).sudo()
            for line in record._open_lines():
                if line.paid_amount:
                    line.with_context(ddfsc_schedule_revision=True).sudo().write({
                        "original_amount": line.original_amount or line.total_due,
                        "total_due": line.paid_amount, "state": "paid"})
                else:
                    line.with_context(ddfsc_schedule_revision=True).sudo().write({"state": "cancelled"})
            number = max(loan.repayment_ids.filtered(lambda item: item.kind == "installment").mapped("sequence") or [0])
            new_state = "draft" if loan.state == "approved" else "scheduled"
            for offset, line in enumerate(record.line_ids.sorted("due_date"), start=1):
                Repayment.create({"loan_id": loan.id, "sequence": number + offset, "due_date": line.due_date,
                                  "total_due": line.amount, "state": new_state})
            record.write({"state": "approved", "previous_schedule": json.dumps(snapshot),
                          "approved_by": self.env.user.id, "approval_date": fields.Datetime.now()})
            loan.message_post(body=_("Repayment schedule changed (%(count)s installments). Reason: %(reason)s",
                                     count=len(record.line_ids), reason=record.reason))
            loan.repayment_ids._refresh_state()
        return {"type": "ir.actions.act_window_close"}

    def action_cancel(self):
        self.filtered(lambda revision: revision.state == "draft").write({"state": "cancelled"})
        return {"type": "ir.actions.act_window_close"}


class DdfscLoanScheduleRevisionLine(models.Model):
    _name = "ddfsc.loan.schedule.revision.line"
    _description = "New Installment"
    _order = "due_date, id"

    revision_id = fields.Many2one("ddfsc.loan.schedule.revision", required=True, ondelete="cascade")
    currency_id = fields.Many2one(related="revision_id.currency_id")
    due_date = fields.Date(required=True)
    amount = fields.Monetary(required=True)


class DdfscLoanExitSettlement(models.Model):
    _name = "ddfsc.loan.exit.settlement"
    _description = "Employee Exit — Loan and Advance Settlement"
    _inherit = ["mail.thread"]
    _order = "id desc"

    name = fields.Char(compute="_compute_name", store=True)
    employee_id = fields.Many2one("hr.employee", required=True, ondelete="restrict", tracking=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related="company_id.currency_id")
    departure_date = fields.Date(required=True)
    method = fields.Selection([
        ("final_payroll", "Recover through final payroll"),
        ("manual", "Manual settlement by Finance"),
        ("both", "Final payroll and manual settlement"),
    ], required=True, default="final_payroll", tracking=True)
    line_ids = fields.One2many("ddfsc.loan.exit.settlement.line", "exit_id", string="Outstanding Balances")
    total_outstanding = fields.Monetary(compute="_compute_totals")
    total_payroll = fields.Monetary(string="Final Payroll Recovery", compute="_compute_totals")
    total_manual = fields.Monetary(string="Manual Settlement", compute="_compute_totals")
    total_unrecovered = fields.Monetary(string="Unrecovered", compute="_compute_totals")
    final_basic_salary = fields.Monetary(compute="_compute_limit")
    recovery_limit_percent = fields.Float(compute="_compute_limit")
    recovery_limit = fields.Monetary(string="Payroll Recovery Limit", compute="_compute_limit")
    override_reason = fields.Text(string="Reason to Exceed the Limit",
                                  help="Needed when the final payroll recovery is above the configured limit. "
                                       "Confirm with Legal that the deduction is allowed.")
    note = fields.Text()
    attachment_ids = fields.Many2many("ir.attachment", string="Evidence")
    state = fields.Selection([("draft", "Draft"), ("approved", "Approved"), ("done", "Reconciled"),
                              ("cancelled", "Cancelled")], default="draft", required=True, tracking=True)
    approved_by = fields.Many2one("res.users", readonly=True)
    approval_date = fields.Datetime(readonly=True)

    @api.depends("employee_id", "departure_date")
    def _compute_name(self):
        for record in self:
            record.name = _("Exit settlement — %s") % (record.employee_id.name or "")

    @api.depends("line_ids.outstanding", "line_ids.payroll_amount", "line_ids.manual_amount")
    def _compute_totals(self):
        for record in self:
            record.total_outstanding = sum(record.line_ids.mapped("outstanding"))
            record.total_payroll = sum(record.line_ids.mapped("payroll_amount"))
            record.total_manual = sum(record.line_ids.mapped("manual_amount"))
            record.total_unrecovered = sum(record.line_ids.mapped("loan_id.outstanding_balance"))

    @api.depends("employee_id", "company_id")
    def _compute_limit(self):
        for record in self:
            wage = record.employee_id.version_id.wage if record.employee_id else 0.0
            percent = record.company_id.ddfsc_exit_recovery_percent
            record.final_basic_salary = wage
            record.recovery_limit_percent = percent
            record.recovery_limit = record.currency_id.round(wage * percent / 100.0) if record.currency_id else 0.0

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records.filtered(lambda record: not record.line_ids).action_load_balances()
        return records

    def action_load_balances(self):
        for record in self.filtered(lambda line: line.state == "draft"):
            loans = self.env["ddfsc.employee.loan"].search([
                ("employee_id", "=", record.employee_id.id),
                ("state", "in", ("approved", "disbursed", "partially_settled", "overdue")),
            ])
            record.line_ids.unlink()
            record.write({"line_ids": [(0, 0, {
                "loan_id": loan.id,
                "payroll_amount": loan.outstanding_balance if record.method != "manual" else 0.0,
                "manual_amount": loan.outstanding_balance if record.method == "manual" else 0.0,
            }) for loan in loans]})
        return True

    def action_approve(self):
        _require_finance(self.env)
        for record in self.filtered(lambda line: line.state == "draft"):
            rounding = record.currency_id.rounding or 0.01
            for line in record.line_ids:
                if float_compare(line.payroll_amount + line.manual_amount, line.loan_id.outstanding_balance,
                                 precision_rounding=rounding) > 0:
                    raise ValidationError(_("The amounts for %s are more than its outstanding balance.")
                                          % line.loan_id.name)
                if line.payroll_amount < 0 or line.manual_amount < 0:
                    raise ValidationError(_("Amounts cannot be negative."))
            if record.method == "manual" and record.total_payroll:
                raise ValidationError(_("The manual method does not recover through payroll."))
            if record.method == "final_payroll" and record.total_manual:
                raise ValidationError(_("Choose 'Final payroll and manual settlement' to record manual amounts."))
            if float_compare(record.total_payroll, record.recovery_limit, precision_rounding=rounding) > 0 \
                    and not (record.override_reason or "").strip():
                raise ValidationError(_(
                    "The final payroll recovery (%(amount).2f) is above the limit of %(limit).2f "
                    "(%(percent)s%% of basic salary). Lower it, settle the rest manually, or give the "
                    "authorized reason to exceed the limit.", amount=record.total_payroll,
                    limit=record.recovery_limit, percent=record.recovery_limit_percent))
            for line in record.line_ids.filtered("payroll_amount"):
                loan = line.loan_id
                # Final payroll replaces the remaining monthly schedule.
                loan._close_open_installments()
                number = max(loan.repayment_ids.filtered(lambda item: item.kind == "recovery")
                             .mapped("sequence") or [0])
                self.env["ddfsc.loan.repayment"].with_context(ddfsc_schedule_revision=True).sudo().create({
                    "loan_id": loan.id, "kind": "recovery", "sequence": number + 1,
                    "due_date": record.departure_date, "total_due": line.payroll_amount, "state": "scheduled",
                    "exit_settlement_id": record.id,
                })
            record.write({"state": "approved", "approved_by": self.env.user.id,
                          "approval_date": fields.Datetime.now()})
            for loan in record.line_ids.mapped("loan_id"):
                loan.message_post(body=_("Exit settlement approved (%s).")
                                  % dict(self._fields["method"].selection)[record.method])
        return True

    def action_record_manual(self):
        """Open a settlement for each line with a manual amount (Finance records the payment details)."""
        self.ensure_one()
        lines = self.line_ids.filtered(lambda line: line.manual_amount and not line.settlement_id)
        for line in lines:
            line.settlement_id = self.env["ddfsc.loan.settlement"].create({
                "loan_id": line.loan_id.id, "amount": line.manual_amount, "date": self.departure_date,
                "settlement_type": "direct_repayment" if line.loan_id.transaction_type == "employee_loan"
                else "cash_return",
            })
        return {"type": "ir.actions.act_window", "res_model": "ddfsc.loan.settlement", "name": _("Settlements"),
                "view_mode": "list,form", "domain": [("id", "in", self.line_ids.mapped("settlement_id").ids)]}

    def action_reconcile(self):
        """Close the exit file once Finance has checked every balance. Unrecovered amounts stay on the loans."""
        _require_finance(self.env)
        for record in self:
            if record.state != "approved":
                raise UserError(_("Approve the exit settlement first."))
            record.state = "done"
            if record.total_unrecovered:
                record.message_post(body=_("Reconciled with %.2f still unrecovered; it stays on the loans and "
                                           "advances until Finance settles or writes it off.")
                                    % record.total_unrecovered)
        return True

    def action_cancel(self):
        _require_finance(self.env)
        self.filtered(lambda record: record.state == "draft").write({"state": "cancelled"})
        return True

    def action_print_statement(self):
        return self.env.ref("ddfsc_payroll.action_report_loan_liability").report_action(self)


class DdfscLoanExitSettlementLine(models.Model):
    _name = "ddfsc.loan.exit.settlement.line"
    _description = "Exit Settlement Balance"

    exit_id = fields.Many2one("ddfsc.loan.exit.settlement", required=True, ondelete="cascade")
    loan_id = fields.Many2one("ddfsc.employee.loan", required=True, ondelete="restrict")
    transaction_type = fields.Selection(related="loan_id.transaction_type")
    currency_id = fields.Many2one(related="exit_id.currency_id")
    outstanding = fields.Monetary(related="loan_id.outstanding_balance")
    payroll_amount = fields.Monetary(string="Final Payroll")
    manual_amount = fields.Monetary(string="Manual")
    settlement_id = fields.Many2one("ddfsc.loan.settlement", readonly=True)
