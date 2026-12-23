from odoo import models, fields, api, _
from odoo.exceptions import UserError
from odoo.tools import float_compare


class WorkshopUsedPartVoucher(models.AbstractModel):
    """Common structure for the used-part reception and issuance vouchers.

    The two documents were byte-for-byte identical apart from the sequence code,
    the line relation and the direction of the stock adjustment.
    """
    _name = 'workshop.used.part.voucher'
    _description = 'Used Part Voucher'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'workshop.approval.mixin']

    _sequence_code = None

    name = fields.Char(string='Reference', required=True, copy=False, readonly=True, default=lambda self: _('New'))
    date = fields.Date(string='Date', default=fields.Date.context_today, required=True)
    job_id = fields.Many2one('workshop.order', string='Job Order', required=True)
    branch_id = fields.Many2one('account.analytic.account', string='Branch', related='job_id.branch_id', store=True, readonly=True)
    company_id = fields.Many2one('res.company', string='Company', default=lambda self: self.env.company)

    # Voucher fields
    plate_no = fields.Char(string="Plate No", related='job_id.vehicle_id.name', readonly=True)
    customer_id = fields.Many2one('res.partner', string="Customer", related='job_id.customer_id', readonly=True)

    state = fields.Selection([
        ('draft', 'Draft'),
        ('pending', 'Pending Approval'),
        ('approved', 'Approved'),
        ('confirmed', 'Confirmed'),
        ('rejected', 'Rejected')
    ], string='Status', default='draft', tracking=True)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code(self._sequence_code) or _('New')
        return super().create(vals_list)

    def _check_before_submit(self):
        self.ensure_one()
        if not self.line_ids:
            raise UserError(_("Add at least one part before submitting this voucher."))

    def _lock_parts(self):
        """Take a row lock on the parts touched by this voucher.

        Confirmation does a read-modify-write on ``workshop.used.part.quantity``;
        without the lock two concurrent confirmations can both read the same
        starting balance and one of the adjustments is silently lost.
        """
        self.ensure_one()
        part_ids = self.line_ids.part_id.ids
        if part_ids:
            self.env.cr.execute(
                "SELECT id FROM workshop_used_part WHERE id IN %s FOR NO KEY UPDATE",
                (tuple(part_ids),),
            )
            self.line_ids.part_id.invalidate_recordset(['quantity'])

    def _apply_stock_adjustment(self):
        """Move the used-part balances. Implemented per direction."""
        raise NotImplementedError

    def action_confirm(self):
        for rec in self:
            if rec.state != 'approved':
                raise UserError(_("This record must be approved before confirmation."))
            rec._apply_stock_adjustment()
            rec.state = 'confirmed'


class WorkshopUsedPartStore(models.Model):
    _name = 'workshop.used.part.store'
    _description = 'Used Part Store'

    name = fields.Char(string='Store Name', required=True)
    branch_id = fields.Many2one('account.analytic.account', string='Branch', required=True)
    description = fields.Text(string='Description')

class WorkshopUsedPart(models.Model):
    _name = 'workshop.used.part'
    _description = 'Used Part Inventory'
    _rec_name = 'name'

    name = fields.Char(string='Part Name', required=True)
    code = fields.Char(string='Part Code')
    quantity = fields.Float(string='Available Quantity', default=0.0, readonly=True)
    store_id = fields.Many2one('workshop.used.part.store', string='Store', required=True)
    uom_id = fields.Many2one('uom.uom', string='Unit of Measure', required=True)
    branch_id = fields.Many2one('account.analytic.account', string='Branch', related='store_id.branch_id', store=True, readonly=True)

class WorkshopUsedPartReceive(models.Model):
    _name = 'workshop.used.part.receive'
    _description = 'Used Part Reception'
    _inherit = ['workshop.used.part.voucher']

    _sequence_code = 'workshop.used.part.receive'

    received_by_id = fields.Many2one('res.users', string='Received By', default=lambda self: self.env.user, required=True)
    line_ids = fields.One2many('workshop.used.part.receive.line', 'receive_id', string='Parts Received')

    def _apply_stock_adjustment(self):
        self.ensure_one()
        self._lock_parts()
        for line in self.line_ids:
            line.part_id.quantity += line.quantity


class WorkshopUsedPartReceiveLine(models.Model):
    _name = 'workshop.used.part.receive.line'
    _description = 'Used Part Reception Line'

    receive_id = fields.Many2one('workshop.used.part.receive', string='Reception', ondelete='cascade')
    part_id = fields.Many2one('workshop.used.part', string='Part', required=True)
    quantity = fields.Float(string='Quantity Issued', default=1.0, required=True)
    quantity_requested = fields.Float(string='Quantity Requested', default=1.0)
    uom_id = fields.Many2one('uom.uom', string='Unit', related='part_id.uom_id', readonly=True)
    remark = fields.Char(string='Remark')

class WorkshopUsedPartIssue(models.Model):
    _name = 'workshop.used.part.issue'
    _description = 'Used Part Issuance'
    _inherit = ['workshop.used.part.voucher']

    _sequence_code = 'workshop.used.part.issue'

    issued_by_id = fields.Many2one('res.users', string='Issued By', default=lambda self: self.env.user, required=True)
    line_ids = fields.One2many('workshop.used.part.issue.line', 'issue_id', string='Parts Issued')

    def _apply_stock_adjustment(self):
        self.ensure_one()
        self._lock_parts()
        for line in self.line_ids:
            part = line.part_id
            rounding = part.uom_id.rounding or 0.01
            if float_compare(part.quantity, line.quantity, precision_rounding=rounding) < 0:
                raise UserError(_(
                    "Insufficient quantity for part %(part)s in store "
                    "(available %(available)s, requested %(requested)s).",
                    part=part.display_name, available=part.quantity, requested=line.quantity,
                ))
            part.quantity -= line.quantity


class WorkshopUsedPartIssueLine(models.Model):
    _name = 'workshop.used.part.issue.line'
    _description = 'Used Part Issuance Line'

    issue_id = fields.Many2one('workshop.used.part.issue', string='Issuance', ondelete='cascade')
    part_id = fields.Many2one('workshop.used.part', string='Part', required=True)
    quantity = fields.Float(string='Quantity Issued', default=1.0, required=True)
    quantity_requested = fields.Float(string='Quantity Requested', default=1.0)
    uom_id = fields.Many2one('uom.uom', string='Unit', related='part_id.uom_id', readonly=True)
    remark = fields.Char(string='Remark')
