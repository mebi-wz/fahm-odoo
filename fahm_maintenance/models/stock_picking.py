from odoo import fields, models


class StockPicking(models.Model):
    _inherit = "stock.picking"

    maint_return_request_id = fields.Many2one("fahm.maint.request", string="Maintenance Return of", copy=False)
    maint_request_ids = fields.One2many("fahm.maint.request", "picking_id", string="Maintenance Requests")

    def _action_done(self):
        res = super()._action_done()
        # the store validated the transfer in Inventory: the material request is issued
        self.sudo().maint_request_ids._mark_issued()
        return res
