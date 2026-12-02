from odoo import api, fields, models


class StockWarehouse(models.Model):
    _inherit = "stock.warehouse"

    fahm_tank_location_id = fields.Many2one(
        "stock.location", string="Treated Water Tanks Location", readonly=True, copy=False,
        help="Groups the treated water tanks of this warehouse. Each tank is a location inside it.",
    )
    fahm_tank_ids = fields.One2many("fahm.water.tank", "warehouse_id", string="Treated Water Tanks")
    fahm_floor_location_id = fields.Many2one(
        "stock.location", string="Production Floor", readonly=True, copy=False,
        help="Materials issued by the store for water production are moved here. "
             "Water production orders consume their components from this location.",
    )
    fahm_fg_location_id = fields.Many2one(
        "stock.location", string="Finished Goods Staging", readonly=True, copy=False,
        help="Water production puts finished goods here. Production then hands them over "
             "to the store, which receives them into the main stock.",
    )
    fahm_production_type_id = fields.Many2one(
        "stock.picking.type", string="Water Production Operation", readonly=True, copy=False,
    )

    @api.model_create_multi
    def create(self, vals_list):
        warehouses = super().create(vals_list)
        warehouses._fahm_ensure_water_setup()
        return warehouses

    def _fahm_ensure_water_setup(self):
        """Create the tank, production floor and water production operation type if missing."""
        Location = self.env["stock.location"].sudo()
        PickingType = self.env["stock.picking.type"].sudo()
        for warehouse in self:
            vals = {}
            if not warehouse.fahm_tank_location_id:
                vals["fahm_tank_location_id"] = Location.create({
                    "name": "Treated Water Tanks",
                    "usage": "internal",
                    "location_id": warehouse.view_location_id.id,
                    "company_id": warehouse.company_id.id,
                }).id
            if not warehouse.fahm_floor_location_id:
                vals["fahm_floor_location_id"] = Location.create({
                    "name": "Production Floor",
                    "usage": "internal",
                    "location_id": warehouse.view_location_id.id,
                    "company_id": warehouse.company_id.id,
                }).id
            if not warehouse.fahm_fg_location_id:
                vals["fahm_fg_location_id"] = Location.create({
                    "name": "Finished Goods Staging",
                    "usage": "internal",
                    "location_id": warehouse.view_location_id.id,
                    "company_id": warehouse.company_id.id,
                }).id
            floor_id = vals.get("fahm_floor_location_id") or warehouse.fahm_floor_location_id.id
            fg_id = vals.get("fahm_fg_location_id") or warehouse.fahm_fg_location_id.id
            if not warehouse.fahm_production_type_id:
                vals["fahm_production_type_id"] = PickingType.create({
                    "name": "Water Production",
                    "code": "mrp_operation",
                    "sequence_code": "WMO",
                    "warehouse_id": warehouse.id,
                    "company_id": warehouse.company_id.id,
                    "default_location_src_id": floor_id,
                    "default_location_dest_id": fg_id,
                    "use_create_components_lots": True,
                    "fahm_is_water_production": True,
                }).id
            if warehouse.fahm_production_type_id and not warehouse.fahm_production_type_id.fahm_is_water_production:
                warehouse.fahm_production_type_id.sudo().fahm_is_water_production = True
            if warehouse.fahm_production_type_id.default_location_dest_id == warehouse.lot_stock_id:
                # databases set up before the staging location existed
                warehouse.fahm_production_type_id.sudo().default_location_dest_id = fg_id
            if vals:
                warehouse.sudo().write(vals)
        return True

    def _fahm_issue_source_location(self, product):
        """Location the store issues a product from: treated water comes from the tank."""
        self.ensure_one()
        if product.fahm_water_type == "treated_water":
            return self.fahm_tank_location_id
        return self.lot_stock_id

    def _fahm_treated_water_status(self, exclude_productions=None):
        """Treated water of this warehouse, in litres:
        on hand in the tanks, committed to confirmed water orders whose materials have not
        been issued yet, and free (on hand - committed)."""
        self.ensure_one()
        litre = self.env.ref("uom.product_uom_litre")
        tanks = self.fahm_tank_location_id
        products = self.env["product.product"].search([("fahm_water_type", "=", "treated_water")])
        on_hand = self.env["fahm.water.tank"]._fahm_litres_in(tanks, products) if tanks else 0.0
        productions = self.env["mrp.production"].search([
            ("picking_type_id.warehouse_id", "=", self.id),
            ("state", "in", ("confirmed", "progress", "to_close")),
            ("fahm_material_state", "!=", "issued"),
            ("id", "not in", (exclude_productions or self.env["mrp.production"]).ids),
        ])
        committed = sum(
            move.product_uom._compute_quantity(move.product_uom_qty, litre)
            for move in productions.move_raw_ids
            if move.product_id in products and move.state not in ("done", "cancel")
        )
        return {"on_hand": on_hand, "committed": committed, "free": on_hand - committed}
