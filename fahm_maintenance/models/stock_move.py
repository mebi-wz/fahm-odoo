from odoo import fields, models


class StockMove(models.Model):
    _inherit = "stock.move"

    maint_part_id = fields.Many2one("fahm.maint.part", string="Maintenance Material Line", index="btree_not_null",
                                    ondelete="set null", copy=False)
    maint_move_type = fields.Selection(
        [("return", "Returned from Maintenance"), ("expense", "Expensed by Maintenance")], copy=False)
