from odoo import fields, models


class ProductTemplate(models.Model):
    _inherit = "product.template"

    fahm_reject_standard = fields.Float(
        string="Standard Reject (%)", digits=(16, 2),
        help="Reject allowed for this material in production, as a percentage of the quantity used "
             "(consumed + rejected). The Daily Reject Report shows in red the materials above it.")
