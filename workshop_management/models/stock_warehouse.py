from odoo import models, fields

class StockWarehouse(models.Model):
    _inherit = 'stock.warehouse'

    is_workshop = fields.Boolean(
        string='Is Workshop Warehouse',
        help="Check this if this warehouse is used for workshop operations.",
        default=False
    )
