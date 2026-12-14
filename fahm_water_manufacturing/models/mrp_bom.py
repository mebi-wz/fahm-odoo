from odoo import fields, models

from .product_template import WATER_FLOW_TYPES


class StockPickingType(models.Model):
    _inherit = "stock.picking.type"

    fahm_is_water_production = fields.Boolean(
        string="Water Production Operation", readonly=True, copy=False,
        help="Operation used by water production orders of this warehouse: components come "
             "from the Production Floor, finished goods go to Finished Goods Staging.")

    def _fahm_water_variant(self):
        """The Water Production operation of this operation's warehouse (or self)."""
        self.ensure_one()
        if self.fahm_is_water_production or self.code != "mrp_operation" or not self.warehouse_id:
            return self
        self.warehouse_id._fahm_ensure_water_setup()
        return self.warehouse_id.fahm_production_type_id or self


class MrpBom(models.Model):
    _inherit = "mrp.bom"

    def _fahm_set_water_operation(self):
        """Water recipes are shared by all warehouses: they are not tied to an operation.
        Each water production order picks the Water Production operation of its own
        warehouse instead (see mrp.production). Kept for older install/upgrade steps."""
        water_types = self.env["stock.picking.type"].search([("fahm_is_water_production", "=", True)])
        self.filtered(
            lambda b: b.product_tmpl_id.fahm_water_type in WATER_FLOW_TYPES
            and b.picking_type_id in water_types
        ).write({"picking_type_id": False})
        return True
