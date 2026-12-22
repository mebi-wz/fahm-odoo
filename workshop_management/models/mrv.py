import logging
from collections import defaultdict

from odoo import models, fields, api, _
from odoo.exceptions import UserError
from odoo.tools import float_compare

_logger = logging.getLogger(__name__)

class MRVHeader(models.Model):
    _name = 'mrv.header'
    _description = 'Material Receiving Voucher'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'workshop.approval.mixin']

    name = fields.Char(
        string="MRV Reference",
        required=True,
        default='New',
        copy=False,
        readonly=True,
        tracking=True
    )
    date = fields.Date(string="Date", default=fields.Date.today, tracking=True)
    mrcv_id = fields.Many2one('mrcv.header', string="Related MRCV", tracking=True)
    receiver_id = fields.Many2one('res.users', string="Received By", default=lambda self: self.env.user, tracking=True)
    requester_branch_id = fields.Many2one(
        'account.analytic.account',
        string='Branch',
        domain=[('plan_id', '=', 'Branch')],
        default=lambda self: self.env.user.default_branch_id,
        tracking=True
    )
    job_id = fields.Many2one('workshop.order', string='Job')
    receiving_picking_id = fields.Many2one('stock.picking', string="Receiving Picking", tracking=True)
    state = fields.Selection([
        ('draft', 'Draft'),
        ('submitted', 'Submitted'),
        ('pending','Pending'),
        ('approved', 'Approved'),
        ('issued', 'Issued'),
        ('rejected', 'Rejected')
    ], default='draft', string='Status', tracking=True)
    line_ids = fields.One2many('mrv.line', 'mrv_id', string="Items", tracking=False)
    issuer_warehouse = fields.Many2one('stock.warehouse', string="Issuing Warehouse", tracking=True)
    company_id = fields.Many2one('res.company', string="Company", default=lambda self: self.env.company, tracking=True)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                seq_val = self.env['ir.sequence'].next_by_code('mrv.header') or '0000001'

                branch_id = vals.get('requester_branch_id')
                branch = self.env['account.analytic.account'].browse(branch_id) if branch_id else self.env.user.default_branch_id
                b_code = (branch.code or (branch.name or '00')[:2] or '00').upper()

                if len(seq_val) >= 7:
                    year_prefix = seq_val[:2]
                    counter = seq_val[2:]
                    vals['name'] = f"MRV{b_code}{year_prefix}{counter}"
                else:
                    vals['name'] = seq_val

            # If an MRCV is linked, use its job_id
            if vals.get('mrcv_id'):
                mrcv = self.env['mrcv.header'].browse(vals['mrcv_id'])
                if mrcv and mrcv.workshop_order_id:
                    vals['job_id'] = mrcv.workshop_order_id.id

        records = super().create(vals_list)
        for rec in records:
            rec.message_post(body=_("MRV created."))
        return records

    def _check_before_submit(self):
        self.ensure_one()
        if not self.line_ids:
            raise UserError(_("Add at least one item before submitting this MRV."))
        self._check_mrcv_quantities()

    def _check_mrcv_quantities(self):
        """Refuse to return more than the source MRCV covers, per product."""
        for rec in self:
            if not rec.mrcv_id:
                continue

            # Quantity the MRCV authorises, per product.
            authorised = defaultdict(float)
            for line in rec.mrcv_id.line_ids:
                authorised[line.product_id.id] += line.quantity

            # Quantity already covered by other non-rejected MRVs, per product.
            already_returned = defaultdict(float)
            other_mrvs = self.env['mrv.header'].search([
                ('mrcv_id', '=', rec.mrcv_id.id),
                ('state', '!=', 'rejected'),
                ('id', '!=', rec.id),
            ])
            for line in other_mrvs.line_ids:
                already_returned[line.product_id.id] += line.quantity

            for line in rec.line_ids:
                product = line.product_id
                rounding = product.uom_id.rounding or 0.01
                total = already_returned[product.id] + line.quantity
                if float_compare(total, authorised[product.id], precision_rounding=rounding) > 0:
                    raise UserError(_(
                        "Product '%(product)s' is already fully received against MRCV %(mrcv)s "
                        "(authorised %(authorised)s, would become %(total)s).",
                        product=product.display_name, mrcv=rec.mrcv_id.name,
                        authorised=authorised[product.id], total=total,
                    ))

    def _on_approval_approved(self):
        self.ensure_one()
        if not self.receiving_picking_id:
            # Deliberately not caught: if the transfer cannot be created the whole
            # approval must roll back rather than leave an approved MRV with no
            # stock movement behind it.
            self._create_receiving_transfer()

    # Fields the system is allowed to update on a non-draft document.
    _EDITABLE_AFTER_DRAFT = (
        'state', 'message_main_attachment_id', 'receiving_picking_id', 'approval_request_id',
    )

    def write(self, vals):
        if not self.env.context.get('skip_readonly_check'):
            blocked = set(vals) - set(self._EDITABLE_AFTER_DRAFT)
            if blocked:
                for rec in self:
                    if rec.state != 'draft':
                        raise UserError(_("You can only edit this document in Draft state."))
        return super().write(vals)

    def action_validate(self):
        self.ensure_one()
        if not self.receiving_picking_id:
            raise UserError(_("No picking to validate."))
        if self.receiving_picking_id.state == 'done':
            self.with_context(skip_readonly_check=True).state = 'issued'
            return True
        # button_validate may return a wizard action; pass it back to the client.
        return self.receiving_picking_id.sudo().with_context(skip_readonly_check=True).button_validate()

    def _create_receiving_transfer(self):
        """Create stock picking and validate to update inventory."""
        self = self.sudo()
        if not self.issuer_warehouse:
            raise UserError(_("Missing Issuer Warehouse on MRV."))

        picking_type = self.env['stock.picking.type'].sudo().search([
            ('is_mrv', '=', True),
            ('warehouse_id', '=', self.issuer_warehouse.id)
        ], limit=1)

        if not picking_type:
            wh_code = self.issuer_warehouse.code or self.issuer_warehouse.name[:4].upper()
            sequence = self.env['ir.sequence'].sudo().create({
                'name': f'MRV - {self.issuer_warehouse.name}',
                'code': f'stock.picking.{wh_code.lower()}.mrv',
                'prefix': f'{wh_code}/MRV/',
                'padding': 5,
                'company_id': self.company_id.id,
                'implementation': 'no_gap',
            })
            picking_type = self.env['stock.picking.type'].sudo().create({
                'name': 'MRV',
                'code': 'internal',
                'sequence_code': 'MRV',
                'sequence_id': sequence.id,
                'is_mrv': True,
                'warehouse_id': self.issuer_warehouse.id,
                'company_id': self.company_id.id,
            })

        workshop_warehouse = self.env['stock.warehouse'].search([
            ('branch_id', '=', self.requester_branch_id.id),
            ('is_workshop', '=', True),
            ('company_id', '=', self.company_id.id),
        ], limit=1)

        if not workshop_warehouse:
            raise UserError(_("No workshop warehouse found for branch %s") % self.requester_branch_id.name)

        source_location = workshop_warehouse.lot_stock_id

        destination_location_id = self.issuer_warehouse.lot_stock_id.id
        if self.mrcv_id and self.mrcv_id.feeding_picking_id and self.mrcv_id.feeding_picking_id.location_id:
            destination_location_id = self.mrcv_id.feeding_picking_id.location_id.id

        moves = []
        for line in self.line_ids:
            if not line.product_id or not line.quantity:
                continue
            moves.append((0, 0, {
                'product_id': line.product_id.id,
                'name': line.product_id.display_name,
                'product_uom': line.uom_id.id or line.product_id.uom_id.id,
                'product_uom_qty': line.quantity,
                'location_id': source_location.id,
                'location_dest_id': destination_location_id,
            }))

        if not moves:
            raise UserError(_("No valid MRV lines to create receiving transfer."))

        picking_vals = {
            'picking_type_id': picking_type.id,
            'origin': self.name,
            'location_id': source_location.id,
            'location_dest_id': destination_location_id,
            'company_id': self.company_id.id,
            'scheduled_date': fields.Datetime.now(),
            'move_ids_without_package': moves,
        }

        picking = self.env['stock.picking'].sudo().create(picking_vals)
        picking.action_confirm()
        picking.action_assign()
        self.receiving_picking_id = picking

        # The picking is confirmed and reserved but NOT validated here, so stock
        # has not actually moved yet -- the storekeeper still has to validate it.
        self.message_post(body=_(
            "Receiving Picking %s created and awaiting validation."
        ) % picking.name)
        _logger.info("MRV receiving picking created: %s", picking.name)
        return picking


class MRVLine(models.Model):
    _name = 'mrv.line'
    _description = 'MRV Line'
    _inherit = ['mail.thread']

    mrv_id = fields.Many2one('mrv.header', string="MRV", ondelete='cascade', index=True, tracking=False)
    product_id = fields.Many2one('product.product', string="Product", required=True, tracking=True)
    quantity = fields.Float(string="Quantity", required=True, tracking=True)
    uom_id = fields.Many2one('uom.uom', string="UoM", tracking=True)
    mrcv_line_id = fields.Many2one('mrcv.line', string="Related MRCV Line")
    @api.onchange('product_id')
    def _onchange_product_id(self):
        if self.product_id and self.product_id.uom_id:
            self.uom_id = self.product_id.uom_id.id
        else:
            self.uom_id = False
