"""Planned vs actual material usage of produced water plant orders.

Planned = the bill of materials for the quantity actually produced (standard usage).
Actual  = what the order really consumed.
Both are valued at the same unit cost (the cost used for the order's production cost),
so the cost difference is a usage variance: over-use (waste) or savings.
"""

from collections import defaultdict

from odoo import api, fields, models


class FahmProductionVariance(models.Model):
    _name = "fahm.production.variance"
    _description = "Production Planned vs Actual"
    _order = "production_id desc, sequence, id"

    production_id = fields.Many2one(
        "mrp.production", string="Manufacturing Order", required=True, index=True, ondelete="cascade")
    sequence = fields.Integer(default=10)
    date = fields.Datetime(related="production_id.date_finished", store=True, string="Produced On")
    finished_product_id = fields.Many2one(
        related="production_id.product_id", store=True, string="Finished Product")
    produced_qty = fields.Float(
        related="production_id.fahm_qty_produced", store=True, string="Qty Produced", aggregator=None)
    line_id = fields.Many2one(related="production_id.fahm_line_id", store=True, string="Production Line")
    company_id = fields.Many2one(related="production_id.company_id", store=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    product_id = fields.Many2one("product.product", string="Component", required=True)
    uom_id = fields.Many2one("uom.uom", string="Unit")
    kind = fields.Selection(
        [("material", "Material"), ("water", "Treated Water")], required=True, default="material")
    planned_qty = fields.Float(string="Planned Qty", digits="Product Unit",
                               help="Bill of materials quantity for the quantity actually produced.")
    actual_qty = fields.Float(string="Actual Qty", digits="Product Unit")
    diff_qty = fields.Float(string="Difference", digits="Product Unit",
                            help="Actual minus planned: positive = more used than planned.")
    diff_pct = fields.Float(string="Difference (%)", aggregator="avg")
    unit_cost = fields.Float(string="Unit Cost", digits="Product Price")
    planned_cost = fields.Monetary(string="Planned Cost")
    actual_cost = fields.Monetary(string="Actual Cost")
    diff_cost = fields.Monetary(string="Cost Difference",
                                help="Actual minus planned cost: positive = over-use.")
    status = fields.Selection(
        [("over", "Over-use"), ("under", "Under-use"), ("ok", "As Planned"), ("extra", "Not in Recipe")],
        compute="_compute_status", store=True)

    @api.depends("planned_qty", "actual_qty", "uom_id")
    def _compute_status(self):
        for line in self:
            uom = line.uom_id or line.product_id.uom_id
            if not line.planned_qty and line.actual_qty:
                line.status = "extra"
            elif uom.compare(line.actual_qty, line.planned_qty) > 0:
                line.status = "over"
            elif uom.compare(line.actual_qty, line.planned_qty) < 0:
                line.status = "under"
            else:
                line.status = "ok"


class MrpProduction(models.Model):
    _inherit = "mrp.production"

    fahm_variance_ids = fields.One2many(
        "fahm.production.variance", "production_id", string="Planned vs Actual")
    fahm_planned_cost = fields.Monetary(
        string="Planned Cost", readonly=True, copy=False, currency_field="fahm_currency_id",
        help="Bill of materials cost for the quantity produced.")
    fahm_cost_variance = fields.Monetary(
        string="Cost Variance", readonly=True, copy=False, currency_field="fahm_currency_id",
        help="Production cost minus planned cost: positive = more used than the recipe.")
    fahm_cost_variance_pct = fields.Float(string="Cost Variance (%)", readonly=True, copy=False)

    def _fahm_planned_usage(self):
        """{product: qty in product unit} the recipe needs for the quantity produced."""
        self.ensure_one()
        planned = defaultdict(float)
        bom = self.bom_id
        if not bom:
            return planned
        produced = self.product_uom_id._compute_quantity(self.qty_produced, bom.product_uom_id)
        if not produced:
            return planned
        _boms, lines = bom.explode(self.product_id, produced / bom.product_qty,
                                   picking_type=bom.picking_type_id)
        for bom_line, values in lines:
            product = bom_line.product_id
            planned[product] += bom_line.product_uom_id._compute_quantity(values["qty"], product.uom_id)
        return planned

    def _fahm_compute_variance(self):
        Variance = self.env["fahm.production.variance"].sudo()
        for production in self.filtered(lambda p: p.state == "done" and p._fahm_is_water_order()):
            production.fahm_variance_ids.sudo().unlink()
            planned = production._fahm_planned_usage()
            actual = defaultdict(float)
            unit_costs = {}
            for move in production.move_raw_ids.filtered(lambda m: m.state == "done"):
                product = move.product_id
                actual[product] += move.product_uom._compute_quantity(move.quantity, product.uom_id)
                unit_costs[product] = move.fahm_unit_cost or product._fahm_unit_cost()
            vals_list = []
            for sequence, product in enumerate(list(planned) + [p for p in actual if p not in planned], 1):
                unit_cost = unit_costs.get(product, product._fahm_unit_cost())
                p_qty, a_qty = planned.get(product, 0.0), actual.get(product, 0.0)
                p_cost, a_cost = p_qty * unit_cost, a_qty * unit_cost
                vals_list.append({
                    "production_id": production.id,
                    "sequence": sequence,
                    "product_id": product.id,
                    "uom_id": product.uom_id.id,
                    "kind": "water" if product.fahm_water_type == "treated_water" else "material",
                    "planned_qty": p_qty,
                    "actual_qty": a_qty,
                    "diff_qty": a_qty - p_qty,
                    "diff_pct": (100.0 * (a_qty - p_qty) / p_qty) if p_qty else 0.0,
                    "unit_cost": unit_cost,
                    "planned_cost": p_cost,
                    "actual_cost": a_cost,
                    "diff_cost": a_cost - p_cost,
                })
            Variance.create(vals_list)
            planned_cost = sum(v["planned_cost"] for v in vals_list)
            actual_cost = sum(v["actual_cost"] for v in vals_list)
            production.write({
                "fahm_planned_cost": planned_cost,
                "fahm_cost_variance": actual_cost - planned_cost,
                "fahm_cost_variance_pct": (100.0 * (actual_cost - planned_cost) / planned_cost)
                if planned_cost else 0.0,
            })

    def _fahm_compute_costs(self):
        res = super()._fahm_compute_costs()
        self._fahm_compute_variance()
        return res
