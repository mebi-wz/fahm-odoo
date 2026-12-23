from datetime import timedelta

from odoo import fields
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestStockSummary(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.warehouse = cls.env["stock.warehouse"].search([("company_id", "=", cls.env.company.id)], limit=1)
        categ = cls.env["product.category"].search([], limit=1) or cls.env["product.category"].create({"name": "All"})
        cls.product = cls.env["product.product"].create({
            "name": "Water 1L", "type": "consu", "is_storable": True, "default_code": "W1L", "categ_id": categ.id})
        cls.stock = cls.warehouse.lot_stock_id
        cls.today = fields.Date.context_today(cls.env["fahm.stock.summary"])

    def _move(self, src, dest, qty, scrap=False):
        move = self.env["stock.move"].create({
            "product_id": self.product.id, "product_uom_qty": qty, "product_uom": self.product.uom_id.id,
            "location_id": src.id, "location_dest_id": dest.id})
        move._action_confirm()
        move.quantity = qty
        move.picked = True
        move._action_done()
        return move

    def _summary(self):
        wizard = self.env["fahm.stock.summary"].create({
            "period": "custom", "date_from": self.today, "date_to": self.today,
            "warehouse_id": self.warehouse.id})
        wizard.action_compute()
        return wizard, wizard.line_ids.filtered(lambda l: l.product_id == self.product)

    def test_columns(self):
        supplier = self.env.ref("stock.stock_location_suppliers")
        customer = self.env.ref("stock.stock_location_customers")
        production = self.product.property_stock_production
        promo = self.env.ref("fahm_water_reports.stock_location_promotion")
        inventory = self.product.property_stock_inventory
        self._move(supplier, self.stock, 100)
        self._move(production, self.stock, 50)
        self._move(self.stock, customer, 30)
        self._move(self.stock, promo, 10)
        self._move(self.stock, production, 20)
        scrap = self.env["stock.scrap"].create({
            "product_id": self.product.id, "scrap_qty": 5, "product_uom_id": self.product.uom_id.id,
            "location_id": self.stock.id})
        scrap.action_validate()
        self._move(inventory, self.stock, 3)      # count adjustment (+3)
        wizard, line = self._summary()
        self.assertEqual(len(line), 1)
        self.assertEqual(
            (line.beginning, line.received, line.produced, line.issued_production, line.sold,
             line.reject, line.promotion, line.adjustment, line.other),
            (0, 100, 50, 20, 30, 5, 10, 3, 0))
        self.assertEqual(line.ending, 88)
        self.assertEqual(line.ending, self.product.with_context(location=self.stock.id).qty_available)

    def test_beginning_balance_and_period(self):
        supplier = self.env.ref("stock.stock_location_suppliers")
        move = self._move(supplier, self.stock, 40)
        move.move_line_ids.date = fields.Datetime.now() - timedelta(days=3)   # before the period
        self._move(supplier, self.stock, 10)
        _wizard, line = self._summary()
        self.assertEqual((line.beginning, line.received, line.ending), (40, 10, 50))

    def test_promotion_operation_exists(self):
        promo = self.env.ref("fahm_water_reports.stock_location_promotion")
        picking_type = self.env["stock.picking.type"].search([
            ("warehouse_id", "=", self.warehouse.id), ("default_location_dest_id", "=", promo.id)])
        self.assertEqual(len(picking_type), 1)
        self.assertEqual(picking_type.code, "outgoing")

    def test_print_and_export(self):
        wizard, _line = self._summary()
        html = self.env["ir.actions.report"]._render_qweb_html(
            "fahm_water_reports.report_stock_summary", wizard.ids)[0]
        self.assertIn(b"Stock Movement Summary", html)
        self.assertEqual(wizard.action_export_xlsx()["type"], "ir.actions.act_url")


@tagged("post_install", "-at_install")
class TestPlantReports(TransactionCase):

    def test_reject_and_daily_production_reports(self):
        env = self.env
        warehouse = env["stock.warehouse"].search([("company_id", "=", env.company.id)], limit=1)
        categ = env["product.category"].search([], limit=1) or env["product.category"].create({"name": "All"})

        def product(name, code):
            return env["product.product"].create({
                "name": name, "type": "consu", "is_storable": True, "default_code": code, "categ_id": categ.id})

        sku, cap = product("Water 0.6L", "W06"), product("Cap 28mm", "CAP28")
        cap.fahm_reject_standard = 2.5
        bom = env["mrp.bom"].create({
            "product_tmpl_id": sku.product_tmpl_id.id, "product_qty": 1,
            "bom_line_ids": [(0, 0, {"product_id": cap.id, "product_qty": 1})]})
        env["stock.quant"]._update_available_quantity(cap, warehouse.lot_stock_id, 500)
        shifts = env["fahm.production.shift"].search([], order="sequence, id")
        if len(shifts) < 2:
            shifts |= env["fahm.production.shift"].create([{"name": "Morning"}, {"name": "Afternoon"}])
        production = env["mrp.production"].create({
            "product_id": sku.id, "product_qty": 100, "bom_id": bom.id, "fahm_shift_id": shifts[1].id})
        production.action_confirm()
        production.qty_producing = 95
        production.move_raw_ids.quantity = 95
        production.move_raw_ids.picked = True
        production.with_context(skip_backorder=True, mo_ids_to_backorder=[]).button_mark_done()
        self.assertEqual(production.state, "done")
        scrap = env["stock.scrap"].create({
            "product_id": cap.id, "scrap_qty": 5, "product_uom_id": cap.uom_id.id,
            "production_id": production.id, "location_id": warehouse.lot_stock_id.id})
        scrap.action_validate()
        sku.fahm_water_type = "finished_water"
        cap.fahm_water_type = "cap"

        reject = env["fahm.reject.report"].create({})
        reject.action_compute()
        line = reject.line_ids
        self.assertEqual(len(line), 1)
        self.assertEqual((line.sku_id, line.material_id, line.reject_total, line.reject_2, line.reject_1),
                         (sku, cap, 5, 5, 0))
        self.assertAlmostEqual(line.defect, 100.0 * 5 / (line.consumption + 5), 4)
        self.assertEqual(line.standard, 2.5)
        self.assertTrue(line.over_standard)
        self.assertEqual(reject._xlsx_table()["rows"][1][-1][1], "red")
        html = env["ir.actions.report"]._render_qweb_html("fahm_water_reports.report_reject", reject.ids)[0]
        self.assertIn(b"Daily Reject Report", html)

        daily = env["fahm.daily.production"].create({})
        daily.action_compute()
        line = daily.line_ids
        self.assertEqual((line.product_id, line.planned, line.shift_2, line.total), (sku, 100, 95, 95))
        self.assertAlmostEqual(line.efficiency, 95.0)
        html = env["ir.actions.report"]._render_qweb_html("fahm_water_reports.report_daily_production", daily.ids)[0]
        self.assertIn(b"TOTAL", html)
        self.assertEqual(daily.action_export_xlsx()["type"], "ir.actions.act_url")
