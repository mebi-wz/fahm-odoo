from odoo import models, fields, api, _
from odoo.exceptions import UserError

class WorkshopEstimation(models.Model):
    _name = 'workshop.estimation'
    _description = 'Workshop Estimation'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'date_estimation desc, id desc'

    name = fields.Char(string='Estimation Reference', required=True, copy=False, readonly=True, default=lambda self: _('New'))
    workshop_order_id = fields.Many2one('workshop.order', string='Job Order', required=True, tracking=True)
    partner_id = fields.Many2one('res.partner', string='Customer', related='workshop_order_id.customer_id', store=True, readonly=True)
    vehicle_id = fields.Many2one('workshop.vehicle', string='Vehicle', related='workshop_order_id.vehicle_id', store=True, readonly=True)
    date_estimation = fields.Date(string='Estimation Date', default=fields.Date.context_today, required=True, tracking=True)
    validity_date = fields.Date(string='Validity', help="Validity date of the estimation", tracking=True)
    payment_term_id = fields.Many2one('account.payment.term', string='Payment Terms', tracking=True)
    user_id = fields.Many2one('res.users', string='Salesperson', default=lambda self: self.env.user, tracking=True)
    
    estimation_line_ids = fields.One2many('workshop.estimation.line', 'estimation_id', string='Estimation Lines', copy=True)

    # The form binds monetary widgets to currency_id; without this field they
    # rendered without a currency.
    currency_id = fields.Many2one(
        'res.currency', string='Currency',
        related='company_id.currency_id', store=True, readonly=True,
    )
    amount_untaxed = fields.Monetary(string='Untaxed Amount', compute='_compute_amounts', store=True, currency_field='currency_id')
    amount_tax = fields.Monetary(string='Taxes', compute='_compute_amounts', store=True, currency_field='currency_id')
    amount_total = fields.Monetary(string='Total', compute='_compute_amounts', store=True, currency_field='currency_id')

    state = fields.Selection([
        ('draft', 'Draft'),
        ('confirmed', 'Confirmed (Frozen)'),
        ('cancelled', 'Cancelled')
    ], string='Status', default='draft', tracking=True)
    company_id = fields.Many2one('res.company', string='Company', default=lambda self: self.env.company)
    branch_id = fields.Many2one('account.analytic.account', string='Branch', related='workshop_order_id.branch_id', store=True)

    @api.depends('estimation_line_ids.price_subtotal', 'estimation_line_ids.price_tax')
    def _compute_amounts(self):
        for rec in self:
            rec.amount_untaxed = sum(rec.estimation_line_ids.mapped('price_subtotal'))
            rec.amount_tax = sum(rec.estimation_line_ids.mapped('price_tax'))
            rec.amount_total = rec.amount_untaxed + rec.amount_tax

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('workshop.estimation') or _('New')
        return super(WorkshopEstimation, self).create(vals_list)

    def action_confirm(self):
        for rec in self:
            if not rec.estimation_line_ids:
                raise UserError(_("Add at least one line before confirming estimation %s.") % rec.name)
            if rec.state == 'draft':
                rec.state = 'confirmed'

    def action_cancel(self):
        for rec in self:
            rec.state = 'cancelled'

    def action_draft(self):
        for rec in self:
            rec.state = 'draft'

    _EDITABLE_AFTER_DRAFT = ('state', 'message_main_attachment_id')

    def write(self, vals):
        # The 'confirmed' state is labelled "Frozen"; actually enforce it.
        if not self.env.context.get('skip_readonly_check'):
            blocked = set(vals) - set(self._EDITABLE_AFTER_DRAFT)
            if blocked:
                for rec in self:
                    if rec.state == 'confirmed':
                        raise UserError(_(
                            "Estimation %s is confirmed and frozen. Reset it to draft to edit it."
                        ) % rec.name)
        return super().write(vals)

class WorkshopEstimationLine(models.Model):
    _name = 'workshop.estimation.line'
    _description = 'Workshop Estimation Line'

    estimation_id = fields.Many2one('workshop.estimation', string='Estimation', ondelete='cascade', index=True, required=True)
    product_id = fields.Many2one('product.product', string='Product/Service', required=True)
    name = fields.Text(string='Description', required=True)
    product_uom_qty = fields.Float(string='Quantity', default=1.0, required=True)
    product_uom_id = fields.Many2one('uom.uom', string='Unit of Measure', related='product_id.uom_id', readonly=True)
    price_unit = fields.Float(string='Unit Price', required=True)
    tax_ids = fields.Many2many('account.tax', string='Taxes')
    currency_id = fields.Many2one(related='estimation_id.currency_id', store=True, readonly=True)
    price_subtotal = fields.Monetary(string='Subtotal', compute='_compute_price_details', store=True, currency_field='currency_id')
    price_tax = fields.Monetary(string='Tax Amount', compute='_compute_price_details', store=True, currency_field='currency_id')
    price_total = fields.Monetary(string='Total Amount', compute='_compute_price_details', store=True, currency_field='currency_id')

    @api.depends('product_uom_qty', 'price_unit', 'tax_ids', 'currency_id')
    def _compute_price_details(self):
        for line in self:
            taxes = line.tax_ids.compute_all(
                line.price_unit,
                line.currency_id or line.estimation_id.company_id.currency_id,
                line.product_uom_qty,
                product=line.product_id,
                partner=line.estimation_id.partner_id,
            )
            line.price_subtotal = taxes['total_excluded']
            line.price_tax = taxes['total_included'] - taxes['total_excluded']
            line.price_total = taxes['total_included']

    @api.onchange('product_id')
    def _onchange_product_id(self):
        if self.product_id:
            self.name = self.product_id.display_name
            self.price_unit = self.product_id.list_price
            self.tax_ids = self.product_id.taxes_id

