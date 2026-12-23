from odoo import models, fields, api, _
from odoo.exceptions import UserError


class WorkshopApprovalMixin(models.AbstractModel):
    """Shared approval-flow plumbing for workshop documents.

    MRCV, MRV, job requests and both used-part vouchers previously each carried
    their own near-identical copy of submit/approve/reject/sync. Consumers must
    also inherit ``mail.thread`` and expose a Selection state field whose values
    include draft/pending/approved/rejected.
    """
    _name = 'workshop.approval.mixin'
    _description = 'Workshop Approval Mixin'

    # Name of the Selection field holding the document state. Override in models
    # that call it something other than "state".
    _approval_state_field = 'state'

    approval_request_id = fields.Many2one(
        'approval.request', string="Approval Request", readonly=True, copy=False, tracking=True
    )
    step_progress = fields.Html(string="Approval Progress", compute='_compute_step_progress')
    is_approver = fields.Boolean(string="Is Approver", compute='_compute_is_approver')
    approver_ids = fields.Many2many(
        'res.users', related='approval_request_id.approver_ids',
        string="Current Approvers", readonly=True
    )

    @api.depends('approval_request_id', 'approval_request_id.approver_ids')
    def _compute_is_approver(self):
        for rec in self:
            rec.is_approver = self.env.user in rec.approval_request_id.approver_ids

    @api.depends('approval_request_id', 'approval_request_id.step_progress')
    def _compute_step_progress(self):
        for rec in self:
            rec.step_progress = (
                rec.approval_request_id.step_progress
                if rec.approval_request_id
                else "<span>%s</span>" % _("No approval steps yet.")
            )

    # ------------------------------------------------------------------
    # Hooks
    # ------------------------------------------------------------------
    def _on_approval_approved(self):
        """Called once when the approval flow reaches the approved status."""
        return

    def _on_approval_rejected(self):
        """Called once when the approval flow reaches the rejected status."""
        return

    def _approval_document_state(self):
        self.ensure_one()
        return self[self._approval_state_field]

    def _set_approval_document_state(self, value):
        self.ensure_one()
        self[self._approval_state_field] = value

    # ------------------------------------------------------------------
    # Workflow
    # ------------------------------------------------------------------
    def action_submit(self):
        self.ensure_one()
        self._check_before_submit()

        # Guard against a double click creating a second approval.request: the
        # previous per-model checks tested for a state the submit path never set.
        if self._approval_document_state() != 'draft' or self.approval_request_id:
            raise UserError(_("This document has already been submitted for approval."))

        flow = self.env['approval.flow'].search([
            ('request_model_id.model', '=', self._name),
            ('active', '=', True),
            '|', ('company_id', '=', False), ('company_id', '=', self.company_id.id),
        ], limit=1)
        if not flow:
            raise UserError(_("No approval flow defined for %s!") % self._description)

        first_step = self.env['approval.step'].search(
            [('flow_id', '=', flow.id)], order='sequence asc', limit=1
        )
        if not first_step:
            raise UserError(_("No steps defined for this approval flow."))

        approval_req = self.env['approval.request'].create({
            'flow_id': flow.id,
            'res_model': self._name,
            'module_name': 'workshop_management',
            'res_id': self.id,
            'current_step_id': first_step.id,
            'status': 'pending',
        })

        self.with_context(skip_readonly_check=True).write({
            self._approval_state_field: 'pending',
            'approval_request_id': approval_req.id,
        })
        approval_req.process_action()
        self.message_post(body=_("%s submitted for approval.") % self._description)

    def _check_before_submit(self):
        """Model specific validation to run before an approval request is created."""
        return

    def action_approve(self, comment=''):
        # Authorisation is left to approval.request.process_action(), which also
        # accounts for delegated approvers that approver_ids does not list.
        self.ensure_one()
        if not self.approval_request_id:
            raise UserError(_("No approval request linked to this document."))
        self.approval_request_id.with_context(action_type='approve', comment=comment).process_action()
        self._sync_state_from_approval()
        self.message_post(body=_("%(doc)s approved by %(user)s",
                                 doc=self._description, user=self.env.user.name))

    def action_reject(self, comment=''):
        self.ensure_one()
        if not self.approval_request_id:
            raise UserError(_("No approval request linked to this document."))
        self.approval_request_id.with_context(action_type='reject', comment=comment).process_action()
        self._sync_state_from_approval()
        self.message_post(body=_("%(doc)s rejected by %(user)s",
                                 doc=self._description, user=self.env.user.name))

    def _sync_state_from_approval(self):
        for rec in self:
            if not rec.approval_request_id:
                continue
            status = rec.approval_request_id.status
            previous = rec._approval_document_state()
            if status == 'approved':
                rec._set_approval_document_state('approved')
                # Only fire the side effect on the transition, never on a re-sync.
                if previous != 'approved':
                    rec._on_approval_approved()
            elif status == 'rejected':
                rec._set_approval_document_state('rejected')
                if previous != 'rejected':
                    rec._on_approval_rejected()
            elif status == 'pending':
                rec._set_approval_document_state('pending')
            else:
                rec._set_approval_document_state('draft')
