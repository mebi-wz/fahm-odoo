from collections import defaultdict

from odoo import models
from odoo.exceptions import UserError


class StockMove(models.Model):
    _inherit = "stock.move"

    def _action_done(self, cancel_backorder=False):
        self._fahm_check_water_location_stock()
        return super()._action_done(cancel_backorder=cancel_backorder)

    def _fahm_check_water_location_stock(self):
        """Never let the treated water tank or the production floor go negative.

        Odoo normally lets a transfer be validated without stock (the location then
        shows a negative quantity). For the water flow that would hide real problems:
        water that was never treated, or materials that were never issued.
        """
        warehouses = self.env["stock.warehouse"].sudo().search([])
        tanks = warehouses.fahm_tank_location_id
        floors = warehouses.fahm_floor_location_id
        protected = tanks | floors
        if not protected:
            return
        needed = defaultdict(float)
        for move in self.filtered(lambda m: m.state not in ("done", "cancel")):
            for line in move.move_line_ids:
                location = line.location_id
                # each tank is a location inside the warehouse's "Treated Water Tanks"
                if line.quantity and (location in protected or location.location_id in tanks):
                    needed[(line.product_id, location)] += line.quantity_product_uom
        Quant = self.env["stock.quant"].sudo()
        for (product, location), qty in needed.items():
            # stock of exactly this location (not its sub-locations), read from quants
            on_hand = sum(Quant.search([
                ("product_id", "=", product.id), ("location_id", "=", location.id),
            ]).mapped("quantity"))
            if product.uom_id.compare(qty, on_hand) <= 0:
                continue
            if location in tanks or location.location_id in tanks:
                raise UserError(self.env._(
                    "Only %(available)s %(uom)s of %(product)s are in the %(location)s, but "
                    "%(needed)s %(uom)s are being moved out.\n\nRecord a water treatment batch "
                    "and move it to the tank first.",
                    available=round(on_hand, 2), needed=round(qty, 2), uom=product.uom_id.name,
                    product=product.display_name, location=location.name,
                ))
            raise UserError(self.env._(
                "Only %(available)s %(uom)s of %(product)s are on the %(location)s, but "
                "%(needed)s %(uom)s are needed.\n\nUse \"Request More Materials\" on the "
                "production order so the store issues the missing quantity.",
                available=round(on_hand, 2), needed=round(qty, 2), uom=product.uom_id.name,
                product=product.display_name, location=location.name,
            ))
