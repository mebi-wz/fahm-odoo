from odoo import models, fields, api, _
from odoo.exceptions import UserError, ValidationError

class WorkshopJobRequest(models.Model):
    _name = 'workshop.job.request'
    _description = 'Workshop Job Request'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'workshop.approval.mixin']
    _order = 'date_request desc, id desc'

    # This model calls its state field "status" rather than "state".
    _approval_state_field = 'status'

    name = fields.Char(string='Request Number', required=True, copy=False, readonly=True, default=lambda self: _('New'))
    partner_id = fields.Many2one('res.partner', string='Customer', required=True, tracking=True)
    vehicle_id = fields.Many2one('workshop.vehicle', string='Vehicle / Machine', tracking=True, domain="[('customer_id', '=', partner_id)]")
    vehicle_type = fields.Selection(related='vehicle_id.vehicle_type', string="Vehicle Type", readonly=True)
    vehicle_meter_type = fields.Selection([
        ('odometer', 'Odometer (KM)'),
        ('hours', 'Operating Hours (hrs)'),
    ], string="Meter Type", compute="_compute_vehicle_meter_type", store=True)

    @api.depends('vehicle_id.vehicle_type')
    def _compute_vehicle_meter_type(self):
        for rec in self:
            if rec.vehicle_id and rec.vehicle_id.vehicle_type == 'machine':
                rec.vehicle_meter_type = 'hours'
            else:
                rec.vehicle_meter_type = 'odometer'
    description = fields.Text(string='Problem Description', required=True, tracking=True)
    date_request = fields.Date(string='Request Date', default=fields.Date.context_today, required=True, tracking=True)
    status = fields.Selection([
        ('draft', 'Draft'),
        ('submitted', 'Submitted'),
        ('pending', 'Pending'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
        ('cancelled', 'Cancelled')
    ], string='Status', default='draft', tracking=True)
    workshop_order_id = fields.Many2one('workshop.order', string='Related Job Order', readonly=True, copy=False)
    company_id = fields.Many2one('res.company', string='Company', default=lambda self: self.env.company)
    branch_id = fields.Many2one('account.analytic.account', string='Branch', domain=[('plan_id', '=', 'Branch')], default=lambda self: self.env.user.default_branch_id)

    libre_attachment = fields.Binary(string='Libre Attachment', tracking=True)
    letter_attachment = fields.Binary(string='Letter Attachment', tracking=True)
    odometer = fields.Integer(string='Odometer (KM)', tracking=True)
    machine_hours = fields.Float(string='Machine Working Hours', tracking=True)

    @api.constrains('libre_attachment', 'letter_attachment')
    def _check_attachments(self):
        for rec in self:
            if not rec.libre_attachment and not rec.letter_attachment:
                raise ValidationError(_("Please attach either the Libre or the Letter to proceed."))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                seq_val = self.env['ir.sequence'].next_by_code('workshop.job.request') or '0000001'

                branch_id = vals.get('branch_id')
                branch = self.env['account.analytic.account'].browse(branch_id) if branch_id else self.env.user.default_branch_id
                b_code = (branch.code or (branch.name or '00')[:2] or '00').upper()

                # Raw seq_val is year+counter e.g. 2400001 (prefix was set to %(y)s)
                if len(seq_val) >= 7:
                    year_prefix = seq_val[:2]
                    counter = seq_val[2:]
                    vals['name'] = f"JR{b_code}{year_prefix}{counter}"
                else:
                    vals['name'] = seq_val
        return super().create(vals_list)

    def action_cancel(self):
        for rec in self:
            rec.status = 'cancelled'
            rec.message_post(body=_("Job Request cancelled by %s") % self.env.user.name)

    def action_draft(self):
        for rec in self:
            rec.status = 'draft'

    _EDITABLE_AFTER_DRAFT = (
        'status', 'message_main_attachment_id', 'approval_request_id', 'workshop_order_id',
    )

    def write(self, vals):
        if not self.env.context.get('skip_readonly_check'):
            blocked = set(vals) - set(self._EDITABLE_AFTER_DRAFT)
            if blocked:
                for rec in self:
                    if rec.status not in ('draft', 'cancelled'):
                        raise UserError(_("You can only edit this request in Draft state."))
        return super().write(vals)

    def action_create_job_order(self):
        self.ensure_one()
        if not self.env.user.has_group(
                'workshop_management.group_workshop_customer_service'):
            raise UserError(_(
                "Only Customer Service users can create a Job Order from an approved request."
            ))
        if self.status != 'approved':
            raise UserError(_("You can only create a Job Order from an Approved request."))
        if self.workshop_order_id:
            raise UserError(_("A Job Order has already been created for this request."))

        Order = self.env['workshop.order']
        order_vals = {
            # create() skips onchanges, so load vehicle/customer details explicitly.
            **Order._prepare_customer_vals(self.partner_id),
            **Order._prepare_vehicle_vals(self.vehicle_id),
            'customer_id': self.partner_id.id,
            'vehicle_id': self.vehicle_id.id,
            'description': self.description,
            'reading_km': self.odometer,
            'machine_hours': self.machine_hours,
            'status': 'created',
            'branch_id': self.branch_id.id,
            'company_id': self.company_id.id,
        }
        order = Order.create(order_vals)
        self.with_context(skip_readonly_check=True).write({
            'workshop_order_id': order.id,
        })

        return {
            'name': _('Job Order'),
            'type': 'ir.actions.act_window',
            'res_model': 'workshop.order',
            'view_mode': 'form',
            'res_id': order.id,
            'target': 'current',
        }
