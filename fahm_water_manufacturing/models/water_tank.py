from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError


class FahmWaterTank(models.Model):
    """A physical treated water tank. Each tank is a stock location inside the
    warehouse's "Treated Water Tanks" location, so its litres are real stock."""

    _name = "fahm.water.tank"
    _description = "Treated Water Tank"
    _order = "warehouse_id, sequence, name"
    _check_company_auto = True

    name = fields.Char(required=True)
    code = fields.Char()
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company)
    warehouse_id = fields.Many2one(
        "stock.warehouse", required=True, check_company=True,
        default=lambda self: self.env["stock.warehouse"].search(
            [("company_id", "=", self.env.company.id)], limit=1),
    )
    location_id = fields.Many2one("stock.location", string="Stock Location", readonly=True, copy=False)
    capacity = fields.Float(string="Capacity (L)", digits=(16, 0),
                            help="Maximum litres the tank can hold. Leave 0 for no limit.")
    qty_on_hand = fields.Float(string="In Tank (L)", compute="_compute_quantities", digits=(16, 2))
    fill_rate = fields.Float(string="Fill (%)", compute="_compute_quantities")
    note = fields.Text()

    _name_warehouse_uniq = models.Constraint(
        "unique(name, warehouse_id)", "A tank with this name already exists in this warehouse.")

    def _treated_water_products(self):
        return self.env["product.product"].search([("fahm_water_type", "=", "treated_water")])

    @api.model
    def _fahm_litres_in(self, locations, products):
        """Litres of the given products in the locations (and their sub-locations),
        read from stock quants so the figure is always current."""
        if not locations or not products:
            return 0.0
        litre = self.env.ref("uom.product_uom_litre")
        groups = self.env["stock.quant"].sudo()._read_group(
            [("location_id", "child_of", locations.ids), ("product_id", "in", products.ids)],
            ["product_id"], ["quantity:sum"])
        return sum(product.uom_id._compute_quantity(qty, litre) for product, qty in groups)

    @api.depends("location_id", "capacity")
    def _compute_quantities(self):
        products = self._treated_water_products()
        for tank in self:
            qty = self._fahm_litres_in(tank.location_id, products)
            tank.qty_on_hand = qty
            tank.fill_rate = (100.0 * qty / tank.capacity) if tank.capacity else 0.0

    @api.constrains("capacity")
    def _check_capacity(self):
        for tank in self:
            if tank.capacity < 0:
                raise ValidationError(self.env._("The capacity of a tank cannot be negative."))

    @api.model_create_multi
    def create(self, vals_list):
        tanks = super().create(vals_list)
        for tank in tanks:
            tank.warehouse_id._fahm_ensure_water_setup()
            tank.location_id = self.env["stock.location"].sudo().create({
                "name": tank.name,
                "usage": "internal",
                "location_id": tank.warehouse_id.fahm_tank_location_id.id,
                "company_id": tank.company_id.id,
            })
        return tanks

    def write(self, vals):
        if "warehouse_id" in vals and any(t.qty_on_hand for t in self):
            raise UserError(self.env._("A tank that holds water cannot be moved to another warehouse."))
        res = super().write(vals)
        if "name" in vals:
            for tank in self.filtered("location_id"):
                tank.location_id.sudo().name = tank.name
        if "active" in vals:
            self.location_id.sudo().write({"active": vals["active"]})
        return res

    @api.ondelete(at_uninstall=False)
    def _unlink_if_empty(self):
        for tank in self:
            if tank.qty_on_hand:
                raise UserError(self.env._(
                    "%s still holds treated water. Empty it or archive it instead.", tank.name))

    def action_view_moves(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id("stock.stock_move_line_action")
        action["domain"] = ["|", ("location_id", "=", self.location_id.id),
                            ("location_dest_id", "=", self.location_id.id)]
        action["context"] = {"create": False}
        return action
