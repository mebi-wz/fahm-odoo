from odoo import models, fields, api


class StockPickingType(models.Model):
    _inherit = 'stock.picking.type'

    show_picking_type = fields.Boolean(compute='_compute_show_picking_type')

    # Explicit flags rather than a substring match on the display name. The old
    # compute derived both from `name`, and because 'MRV' is a substring of
    # 'MRCV' every MRCV picking type was also flagged as an MRV one.
    is_mrcv = fields.Boolean(string="Is MRCV", default=False, copy=False)
    is_mrv = fields.Boolean(string="Is MRV", default=False, copy=False)

    @api.depends('code')
    def _compute_show_picking_type(self):
        super()._compute_show_picking_type()
        workshop_codes = ('exhibition_request', 'exhibition_receive', 'internal_issue')
        for record in self:
            if record.code in workshop_codes:
                record.show_picking_type = True
