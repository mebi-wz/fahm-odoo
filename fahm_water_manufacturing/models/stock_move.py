from collections import defaultdict

from odoo import fields, models
from odoo.exceptions import UserError


class StockMove(models.Model):
    _inherit = "stock.move"

    def _action_done(self, cancel_backorder=False):
        self._fahm_check_water_location_stock()
        receipts = self.filtered(
            lambda m: m.state not in ("done", "cancel")
            and m.location_id.usage == "supplier"
            and m.product_id.fahm_water_type == "bottle")
        res = super()._action_done(cancel_backorder=cancel_backorder)
        receipts.filtered(lambda m: m.state == "done")._fahm_average_purchased_bottles()
        return res

    def _fahm_average_purchased_bottles(self):
        """Purchased empty bottles join the running average at their purchase price."""
        for move in self:
            product = move.product_id
            qty = move.product_uom._compute_quantity(move.quantity, product.uom_id)
            line = getattr(move, "purchase_line_id", False)
            if line:
                price = line.price_unit * (1 - (line.discount or 0.0) / 100.0)
                price = line.product_uom_id._compute_price(price, product.uom_id) \
                    if line.product_uom_id else price
                price = line.currency_id._convert(
                    price, move.company_id.currency_id, move.company_id, move.date or fields.Date.today())
            else:
                price = move.price_unit
            if qty and price:
                product._fahm_add_to_average(qty, price)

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
