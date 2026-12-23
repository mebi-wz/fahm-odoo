from odoo import fields, models


class StockLocation(models.Model):
    _inherit = "stock.location"

    fahm_is_promotion = fields.Boolean(
        string="Promotion Location",
        help="Goods moved here were given away free for promotion. Stock reports show them as promotion.")
