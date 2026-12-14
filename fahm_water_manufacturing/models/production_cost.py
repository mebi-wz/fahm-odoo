"""Production cost of water plant orders: materials + treated water.

The cost is a snapshot taken when the order is produced (Produce):
    each consumed component x its water plant unit cost
    (treated water and empty bottles: running average cost; other materials: product cost)
"""

from odoo import api, fields, models


class StockMove(models.Model):
    _inherit = "stock.move"

    fahm_unit_cost = fields.Float(
        string="Unit Cost", digits="Product Price", readonly=True, copy=False,
        help="Cost per unit of the product's unit of measure when the order was produced.")
    fahm_cost = fields.Monetary(
        string="Cost", readonly=True, copy=False, currency_field="fahm_currency_id")
    fahm_currency_id = fields.Many2one(related="company_id.currency_id")


class MrpProduction(models.Model):
    _inherit = "mrp.production"

    fahm_currency_id = fields.Many2one(related="company_id.currency_id", string="Cost Currency")
    fahm_material_cost = fields.Monetary(
        string="Materials Cost", readonly=True, copy=False, currency_field="fahm_currency_id",
        help="Bottles or preforms, caps, labels, film... consumed by this order.")
    fahm_water_cost = fields.Monetary(
        string="Treated Water Cost", readonly=True, copy=False, currency_field="fahm_currency_id")
    fahm_total_cost = fields.Monetary(
        string="Production Cost", readonly=True, copy=False, currency_field="fahm_currency_id")
    fahm_cost_per_unit = fields.Float(
        string="Cost per Unit", readonly=True, copy=False, digits="Product Price",
        help="Production cost per unit of the product (per pack, jar or empty bottle).")
    fahm_cost_per_bottle = fields.Float(
        string="Cost per Bottle", readonly=True, copy=False, digits="Product Price")
    fahm_cost_per_litre = fields.Float(
        string="Cost per Litre", readonly=True, copy=False, digits=(16, 4))
    fahm_cost_move_ids = fields.Many2many(
        "stock.move", string="Cost Breakdown", compute="_compute_fahm_cost_move_ids",
        help="Consumed components with their cost (read-only copy of the components).")
    fahm_estimated_cost = fields.Monetary(
        string="Estimated Cost", compute="_compute_fahm_estimated_cost", currency_field="fahm_currency_id",
        help="Planned components at today's costs. The actual cost is fixed when the order is produced.")

    @api.depends("move_raw_ids.state", "move_raw_ids.fahm_cost")
    def _compute_fahm_cost_move_ids(self):
        for production in self:
            production.fahm_cost_move_ids = production.move_raw_ids.filtered(lambda m: m.state == "done")

    @api.depends("move_raw_ids.product_uom_qty", "move_raw_ids.product_id")
    def _compute_fahm_estimated_cost(self):
        for production in self:
            production.fahm_estimated_cost = sum(
                move.product_uom._compute_quantity(move.product_uom_qty, move.product_id.uom_id)
                * move.product_id._fahm_unit_cost()
                for move in production.move_raw_ids if move.state != "cancel")

    def _fahm_compute_costs(self):
        """Fix the production cost of produced water plant orders."""
        for production in self.filtered(lambda p: p.state == "done" and p._fahm_is_water_order()):
            material = water = 0.0
            for move in production.move_raw_ids.filtered(lambda m: m.state == "done"):
                product = move.product_id
                qty = move.product_uom._compute_quantity(move.quantity, product.uom_id)
                unit_cost = product._fahm_unit_cost()
                cost = qty * unit_cost
                move.write({"fahm_unit_cost": unit_cost, "fahm_cost": cost})
                if product.fahm_water_type == "treated_water":
                    water += cost
                else:
                    material += cost
            total = material + water
            qty = production.fahm_qty_produced or production.product_uom_id._compute_quantity(
                production.qty_produced, production.product_id.uom_id)
            tmpl = production.product_id.product_tmpl_id
            litres = qty * tmpl.fahm_volume_per_unit
            bottles = qty * (tmpl.fahm_units_per_pack or 1)
            production.write({
                "fahm_material_cost": material,
                "fahm_water_cost": water,
                "fahm_total_cost": total,
                "fahm_cost_per_unit": total / qty if qty else 0.0,
                "fahm_cost_per_bottle": total / bottles if bottles else 0.0,
                "fahm_cost_per_litre": total / litres if litres else 0.0,
            })
            # blown bottles join the bottle running average at their production cost
            if production.product_id.fahm_water_type == "bottle" and qty:
                production.product_id._fahm_add_to_average(qty, total / qty)

    def button_mark_done(self):
        res = super().button_mark_done()
        self._fahm_compute_costs()
        return res
