from odoo import api, fields, models
from odoo.exceptions import ValidationError

# products made with the step-by-step water flow: filled water and blown bottles
WATER_FLOW_TYPES = ("finished_water", "bottle")

WATER_TYPES = [
    ("finished_water", "Finished Water"),
    ("treated_water", "Treated Water"),
    ("preform", "PET Preform"),
    ("bottle", "Empty Bottle"),
    ("cap", "Cap / Closure"),
    ("label", "Label"),
    ("shrink_film", "Shrink Film / Polysheet"),
    ("handle", "Handle"),
    ("carton", "Carton / Tray"),
    ("jar", "20 L Jar"),
    ("chemical", "Treatment Chemical / Mineral"),
    ("other", "Other"),
]


class ProductTemplate(models.Model):
    _inherit = "product.template"

    fahm_water_type = fields.Selection(
        WATER_TYPES,
        string="Water Plant Type",
        help="Classifies the product for the water plant (finished water, packaging material, ...).",
    )
    fahm_volume_per_unit = fields.Float(
        string="Litres per Unit",
        digits=(16, 3),
        help="Litres of water contained in one unit of this product's unit of measure. "
             "For a pack of 24 × 0.5 L bottles, enter 12.",
    )
    fahm_units_per_pack = fields.Integer(
        string="Bottles per Pack",
        default=1,
        help="Number of bottles or jars contained in one unit of this product.",
    )
    fahm_unit_cost = fields.Float(
        string="Water Plant Average Cost", digits="Product Price", copy=False,
        help="Running average cost per unit, kept by the water plant: treated water from "
             "treatment batches, empty bottles from blowing orders and purchase receipts. "
             "Used for production cost reports. 0 means the product cost is used.")
    fahm_qc_required = fields.Boolean(
        string="QC Release Required",
        help="Manufacturing orders for this product can only be marked as done "
             "after a finished-product QC check has passed.",
    )

    fahm_qc_test_id = fields.Many2one(
        "qc.test", string="Release Test",
        domain="[('fahm_stage', '=', 'finished_product')]",
        help="Quality test used for the batch release inspection of this product. "
             "Leave empty to use the default Finished Product Release Test.",
    )

    @api.constrains("fahm_volume_per_unit", "fahm_units_per_pack")
    def _check_fahm_quantities(self):
        for product in self:
            if product.fahm_volume_per_unit < 0:
                raise ValidationError(self.env._("Litres per unit cannot be negative."))
            if product.fahm_units_per_pack < 0:
                raise ValidationError(self.env._("Bottles per pack cannot be negative."))

    def write(self, vals):
        res = super().write(vals)
        if vals.get("fahm_water_type") in WATER_FLOW_TYPES:
            self.bom_ids._fahm_set_water_operation()
        return res

    @api.onchange("fahm_water_type")
    def _onchange_fahm_water_type(self):
        if self.fahm_water_type == "finished_water":
            self.fahm_qc_required = True


class ProductProduct(models.Model):
    _inherit = "product.product"

    def _fahm_unit_cost(self):
        """Cost per unit (product unit of measure) used by the water plant cost reports."""
        self.ensure_one()
        return self.product_tmpl_id.fahm_unit_cost or self.standard_price

    def _fahm_add_to_average(self, qty_added, unit_cost):
        """Blend new units into the running average cost.
        Call after the stock move is done: on hand already includes qty_added."""
        for product in self:
            if qty_added <= 0 or unit_cost < 0:
                continue
            quants = self.env["stock.quant"].sudo().search([
                ("product_id", "=", product.id), ("location_id.usage", "=", "internal")])
            on_hand_after = sum(quants.mapped("quantity"))
            before = max(on_hand_after - qty_added, 0.0)
            old_cost = product._fahm_unit_cost()
            total = before + qty_added
            new_cost = ((before * old_cost) + (qty_added * unit_cost)) / total if total else unit_cost
            product.product_tmpl_id.sudo().fahm_unit_cost = new_cost
