from odoo import fields, models


class ProductTemplate(models.Model):
    _inherit = "product.template"

    is_spare_part = fields.Boolean(
        string="Maintenance Spare Part", copy=False,
        help="Tick it for the spare parts and materials used to maintain machines and vehicles. "
             "Only these products can be requested on a maintenance order.")


class ProductProduct(models.Model):
    _inherit = "product.product"

    is_spare_part = fields.Boolean(related="product_tmpl_id.is_spare_part", readonly=False, search="_search_is_spare_part")

    def _search_is_spare_part(self, operator, value):
        return [("product_tmpl_id.is_spare_part", operator, value)]
