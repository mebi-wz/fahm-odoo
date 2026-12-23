from odoo import api, models


class StockWarehouse(models.Model):
    _inherit = "stock.warehouse"

    @api.model_create_multi
    def create(self, vals_list):
        warehouses = super().create(vals_list)
        warehouses._fahm_ensure_promotion_type()
        return warehouses

    def _fahm_ensure_promotion_type(self):
        """An outgoing "Promotion" operation per warehouse: stock → Promotion location."""
        location = self.env.ref("fahm_water_reports.stock_location_promotion", raise_if_not_found=False)
        if not location:
            return
        PickingType = self.env["stock.picking.type"].sudo()
        for warehouse in self:
            if PickingType.search_count([
                    ("warehouse_id", "=", warehouse.id), ("default_location_dest_id", "=", location.id)], limit=1):
                continue
            PickingType.create({
                "name": "Promotion",
                "code": "outgoing",
                "sequence_code": "PROMO",
                "warehouse_id": warehouse.id,
                "company_id": warehouse.company_id.id,
                "default_location_src_id": warehouse.lot_stock_id.id,
                "default_location_dest_id": location.id,
            })
