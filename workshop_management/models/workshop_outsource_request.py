import logging
from odoo import models, fields, api, _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class WorkshopOutsourceRequest(models.Model):
    _name = 'workshop.outsource.request'
    _description = 'Workshop Outsource Request'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'workshop.approval.mixin']

    name = fields.Char(string="Request Reference", required=True, default='New', copy=False, readonly=True)
    workshop_order_id = fields.Many2one(
        'workshop.order',
        string="Workshop Job Order",
        required=True,
        tracking=True
    )
    task_id = fields.Many2one(
        'workshop.task',
        string="Related Task",
        tracking=True
    )
    requester_id = fields.Many2one(
        'res.users',
        string="Requested By",
        default=lambda self: self.env.user,
        required=True,
        tracking=True
    )
    date = fields.Datetime(
        string="Request Date",
        default=fields.Datetime.now,
        required=True,
        tracking=True
    )
    reason = fields.Text(
        string="Reason for Outsourcing",
        required=True,
        tracking=True
    )
    estimated_cost = fields.Float(
        string="Estimated Outsource Cost (ETB)",
        tracking=True
    )
    attachment = fields.Binary(
        string="Attachment / Quote",
        attachment=True
    )
    attachment_filename = fields.Char(
        string="Attachment Filename"
    )
    branch_id = fields.Many2one(
        'account.analytic.account',
        string="Branch",
        related='workshop_order_id.branch_id',
        store=True
    )
    company_id = fields.Many2one(
        'res.company',
        string="Company",
        default=lambda self: self.env.company,
        required=True,
        tracking=True
    )
    state = fields.Selection([
        ('draft', 'Draft'),
        ('submitted', 'Submitted'),
        ('pending', 'Pending Approval'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected')
    ], default='draft', string='Status', tracking=True)

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.is_superuser() and not self.env.user.has_group('workshop_management.group_workshop_mechanic'):
            raise UserError(_("Only mechanics are authorized to create Outsource Requests."))
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                seq_val = self.env['ir.sequence'].next_by_code('workshop.outsource.request') or '00001'
                vals['name'] = f"OSR-{seq_val}" if not seq_val.startswith('OSR') else seq_val
        return super().create(vals_list)

    @api.model
    def action_create_from_mobile(
        self, job_id, task_id, reason, estimated_cost=0.0
    ):
        """Create and submit a mechanic's outsource request atomically.

        A failed approval setup rolls back the request instead of leaving a
        misleading draft behind. The explicit task/job check also prevents a
        client from associating a request with an unrelated task.
        """
        reason = (reason or '').strip()
        if not reason:
            raise UserError(_("Please provide a reason for outsourcing."))

        job = self.env['workshop.order'].browse(int(job_id or 0))
        task = self.env['workshop.task'].browse(int(task_id or 0))
        if not job.exists() or not task.exists() or task.job_id != job:
            raise UserError(_("The selected task does not belong to this Job Order."))

        request = self.create({
            'workshop_order_id': job.id,
            'task_id': task.id,
            'reason': reason,
            'estimated_cost': max(float(estimated_cost or 0.0), 0.0),
        })
        request.action_submit()
        return {
            'id': request.id,
            'name': request.name,
            'state': request.state,
        }

    @api.constrains('workshop_order_id')
    def _check_workshop_order_assigned(self):
        is_manager = any(self.env.user.has_group(g) for g in [
            'workshop_management.group_workshop_manager',
            'workshop_management.group_workshop_tech_manager',
            'workshop_management.group_workshop_general_manager'
        ])
        for rec in self:
            if not is_manager and rec.workshop_order_id:
                user_assigned_tasks = rec.workshop_order_id.task_ids.filtered(
                    lambda t: t.technician_id and t.technician_id.user_id == self.env.user
                )
                if not user_assigned_tasks:
                    raise UserError(_(
                        "You can only request outsourcing for Job Orders that have tasks assigned to you (%s is not assigned to you)."
                    ) % rec.workshop_order_id.name)

    @api.onchange('workshop_order_id')
    def _onchange_workshop_order_id(self):
        if not self.workshop_order_id:
            return {'domain': {'task_id': [('id', '=', False)]}}
        
        is_manager = any(self.env.user.has_group(g) for g in [
            'workshop_management.group_workshop_manager',
            'workshop_management.group_workshop_tech_manager',
            'workshop_management.group_workshop_general_manager'
        ])
        if not is_manager:
            user_tasks = self.workshop_order_id.task_ids.filtered(
                lambda t: t.technician_id and t.technician_id.user_id == self.env.user
            )
            return {'domain': {'task_id': [('id', 'in', user_tasks.ids)]}}
        else:
            return {'domain': {'task_id': [('job_id', '=', self.workshop_order_id.id)]}}

    def _check_before_submit(self):
        self.ensure_one()
        if not self.reason:
            raise UserError(_("Please provide a reason for outsourcing."))

    def _on_approval_approved(self):
        self.ensure_one()
        margin = self.env.company.workshop_outsource_margin or 15.0
        self.workshop_order_id.write({
            'is_outsourced': True,
            'is_outsource_requested': True,
            'outsource_status': 'approved',
            'outsourced_cost': self.estimated_cost or self.workshop_order_id.outsourced_cost,
            'outsource_margin': margin,
            'outsource_attachment': self.attachment or self.workshop_order_id.outsource_attachment,
            'outsource_attachment_filename': self.attachment_filename or self.workshop_order_id.outsource_attachment_filename,
            'outsource_request_reason': self.reason,
            'outsource_requested_by': self.requester_id.id,
            'outsource_request_date': self.date,
        })
        self.workshop_order_id.message_post(
            body=_("✅ <strong>Outsource Request Approved (%s)</strong> via Approval Flow.") % self.name
        )

    def _on_approval_rejected(self):
        self.ensure_one()
        self.workshop_order_id.write({
            'outsource_status': 'rejected',
        })
        self.workshop_order_id.message_post(
            body=_("❌ <strong>Outsource Request Rejected (%s)</strong> via Approval Flow.") % self.name
        )
