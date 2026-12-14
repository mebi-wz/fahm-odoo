from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import Form, TransactionCase, tagged

from .test_quality import fill_inspection


def _product(env, vals):
    code = "C-" + vals["name"].upper().replace(" ", "-")
    vals = {"categ_id": (env["product.category"].search([("parent_id", "=", False)], limit=1) or env["product.category"].create({"name": "All"})).id, **vals, "default_code": code, "is_storable": True}
    return env["product.product"].create(vals)


@tagged("post_install", "-at_install")
class TestWaterCosting(TransactionCase):
    """Blown and purchased bottles, treated water cost, batch cost and WIP entries."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.company = env.company
        cls.warehouse = env["stock.warehouse"].search([("company_id", "=", cls.company.id)], limit=1)
        cls.warehouse._fahm_ensure_water_setup()
        litre = env.ref("uom.product_uom_litre")

        Account = env["account.account"]
        cls.stock_account = Account.create({"name": "Water Stock", "code": "FWS100", "account_type": "asset_current"})
        cls.wip_account = Account.create({"name": "Water WIP", "code": "FWS200", "account_type": "asset_current"})
        cls.absorb_account = Account.create({"name": "Treatment Absorbed", "code": "FWS300", "account_type": "expense"})
        cls.journal = env["account.journal"].create({"name": "Water Plant", "code": "FWPJ", "type": "general"})
        cls.company.write({
            "fahm_wip_account_id": cls.wip_account.id,
            "fahm_wip_journal_id": cls.journal.id,
            "fahm_water_absorb_account_id": cls.absorb_account.id,
        })
        cls.categ = env["product.category"].create({
            "name": "Costing Test", "property_stock_valuation_account_id": cls.stock_account.id})

        cls.preform = _product(env, {"name": "Cost Preform", "fahm_water_type": "preform",
                                     "standard_price": 2.0, "categ_id": cls.categ.id})
        cls.cap = _product(env, {"name": "Cost Cap", "fahm_water_type": "cap",
                                 "standard_price": 0.5, "categ_id": cls.categ.id})
        cls.water_product = _product(env, {"name": "Cost Treated Water", "uom_id": litre.id,
                                           "fahm_water_type": "treated_water", "categ_id": cls.categ.id})
        cls.bottle = _product(env, {"name": "Cost Empty Bottle", "fahm_water_type": "bottle",
                                    "categ_id": cls.categ.id})
        cls.pack = _product(env, {"name": "Cost Water Pack", "fahm_water_type": "finished_water",
                                  "fahm_volume_per_unit": 12, "fahm_units_per_pack": 24,
                                  "fahm_qc_required": True, "categ_id": cls.categ.id})
        cls.blow_bom = env["mrp.bom"].create({
            "product_tmpl_id": cls.bottle.product_tmpl_id.id, "product_qty": 1,
            "bom_line_ids": [Command.create({"product_id": cls.preform.id, "product_qty": 1})],
        })
        cls.fill_bom = env["mrp.bom"].create({
            "product_tmpl_id": cls.pack.product_tmpl_id.id, "product_qty": 1,
            "bom_line_ids": [
                Command.create({"product_id": cls.water_product.id, "product_qty": 12,
                                "product_uom_id": litre.id}),
                Command.create({"product_id": cls.bottle.id, "product_qty": 24}),
                Command.create({"product_id": cls.cap.id, "product_qty": 24}),
            ],
        })
        stock = cls.warehouse.lot_stock_id
        env["stock.quant"]._update_available_quantity(cls.preform, stock, 1000)
        env["stock.quant"]._update_available_quantity(cls.cap, stock, 1000)
        cls.tank = env["fahm.water.tank"].create({"name": "Costing Tank", "warehouse_id": cls.warehouse.id})
        cls.bottle_line = env["mrp.workcenter"].create({
            "name": "Cost Filling Line", "fahm_is_water_line": True, "fahm_line_type": "bottle"})
        cls.blow_line = env["mrp.workcenter"].create({
            "name": "Cost Blowing Machine", "fahm_is_water_line": True, "fahm_line_type": "blow_moulding"})
        cls.source = env["fahm.water.source"].create({"name": "Cost Borehole", "code": "CBH"})
        # water already planned for orders that exist in the database must not block the test
        committed = cls.warehouse._fahm_treated_water_status()["committed"]
        if committed:
            env["stock.quant"]._update_available_quantity(cls.water_product, cls.tank.location_id, committed)

    # ------------------------------------------------------------------ helpers
    def _treat(self, litres, cost):
        batch = self.env["fahm.water.treatment"].create({
            "source_id": self.source.id, "product_id": self.water_product.id,
            "warehouse_id": self.warehouse.id, "tank_id": self.tank.id,
            "meter_start": 0, "meter_end": litres, "treated_qty": litres, "cost_chemicals": cost,
        })
        batch.action_submit_qc()
        fill_inspection(batch.qc_check_ids)
        batch.qc_check_ids.action_confirm()
        batch.action_done()
        return batch

    def _order(self, product, bom, qty, line):
        mo_form = Form(self.env["mrp.production"])
        mo_form.product_id = product
        mo_form.bom_id = bom
        mo_form.product_qty = qty
        mo_form.fahm_line_id = line
        mo = mo_form.save()
        mo.action_confirm()
        return mo

    def _issue(self, mo):
        request = self.env["fahm.material.request"].browse(mo.action_fahm_request_materials()["res_id"])
        request.action_submit()
        request.action_approve()
        request.action_issue()
        for picking in request.picking_ids:
            picking.move_ids.picked = True
            picking.button_validate()
        return request

    def _run_and_produce(self, mo, final_qty):
        for stage in mo.fahm_stage_line_ids:
            stage.action_start()
            stage.qty_good = final_qty if stage.is_final else final_qty * 24
            stage.action_finish()
        mo.button_mark_done()

    def _hand_over(self, mo):
        handover = self.env["fahm.fg.handover"].browse(mo.action_fahm_handover()["res_id"])
        handover.action_submit()
        handover.picking_ids.button_validate()
        return handover

    def _balance(self, account):
        lines = self.env["account.move.line"].search([
            ("account_id", "=", account.id), ("parent_state", "=", "posted")])
        return round(sum(lines.mapped("debit")) - sum(lines.mapped("credit")), 2)

    # ------------------------------------------------------------------ the scenario
    def test_costs_and_wip_from_treatment_to_store(self):
        # 1. treated water: 1000 L at 200 (0.20/L), then 1000 L at 400 (0.40/L) -> 0.30/L
        first = self._treat(1000, 200)
        self.assertAlmostEqual(first.cost_per_litre, 0.2)
        self.assertTrue(first.fahm_account_move_id, "Treatment cost moved into treated water stock")
        self._treat(1000, 400)
        self.assertAlmostEqual(self.water_product.product_tmpl_id.fahm_unit_cost, 0.3, places=4)
        self.assertEqual(self._balance(self.absorb_account), -600)

        # 2. bottles: blow 30 from preforms at 2.00 ...
        blow = self._order(self.bottle, self.blow_bom, 30, self.blow_line)
        self._issue(blow)
        self.assertEqual(blow.fahm_stage_line_ids.mapped("name"), ["Blow Moulding"])
        self.assertEqual(self._balance(self.wip_account), 60, "30 preforms x 2.00 into WIP")
        for stage in blow.fahm_stage_line_ids:
            stage.action_start()
            stage.qty_good = 30
            stage.action_finish()
        blow.button_mark_done()
        self.assertAlmostEqual(blow.fahm_total_cost, 60)
        self.assertAlmostEqual(blow.fahm_cost_per_unit, 2.0)
        self.assertEqual(blow.fahm_step, "handover", "Bottles need no QC")
        self._hand_over(blow)
        self.assertEqual(self._balance(self.wip_account), 0, "Blown bottles moved out of WIP")
        self.assertAlmostEqual(self.bottle.product_tmpl_id.fahm_unit_cost, 2.0)

        # ... and buy 30 at 3.00 -> average 2.50
        receipt = self.env["stock.move"].create({
            "product_id": self.bottle.id, "product_uom": self.bottle.uom_id.id, "product_uom_qty": 30,
            "location_id": self.env.ref("stock.stock_location_suppliers").id,
            "location_dest_id": self.warehouse.lot_stock_id.id, "price_unit": 3.0,
        })
        receipt._action_confirm()
        receipt.quantity = 30
        receipt.picked = True
        receipt._action_done()
        self.assertAlmostEqual(self.bottle.product_tmpl_id.fahm_unit_cost, 2.5)

        # 3. fill 1 pack: 24 bottles x 2.50 + 24 caps x 0.50 + 12 L x 0.30 = 60 + 12 + 3.60
        fill = self._order(self.pack, self.fill_bom, 1, self.bottle_line)
        self.assertAlmostEqual(fill.fahm_estimated_cost, 75.6)
        self._issue(fill)
        self.assertEqual(self._balance(self.wip_account), 75.6, "Issued materials and water in WIP")
        self._run_and_produce(fill, 1)
        self.assertAlmostEqual(fill.fahm_material_cost, 72.0)
        self.assertAlmostEqual(fill.fahm_water_cost, 3.6)
        self.assertAlmostEqual(fill.fahm_total_cost, 75.6)
        self.assertAlmostEqual(fill.fahm_cost_per_bottle, 3.15)
        self.assertAlmostEqual(fill.fahm_cost_per_litre, 6.3)
        bottle_move = fill.move_raw_ids.filtered(lambda m: m.product_id == self.bottle)
        self.assertAlmostEqual(bottle_move.fahm_unit_cost, 2.5)
        self.assertAlmostEqual(bottle_move.fahm_cost, 60)

        # QC, then the store receives the pack: WIP back to zero, pack valued at 75.60
        inspection = self.env["qc.inspection"].browse(fill.action_fahm_create_qc_check()["res_id"])
        fill_inspection(inspection)
        inspection.action_confirm()
        handover = self._hand_over(fill)
        self.assertEqual(self._balance(self.wip_account), 0)
        entry = handover.picking_ids.fahm_wip_move_id
        self.assertTrue(entry)
        self.assertAlmostEqual(sum(entry.line_ids.filtered(
            lambda l: l.account_id == self.stock_account).mapped("debit")), 75.6)

        report = self.env["fahm.water.production.report"].search([("production_id", "=", fill.id)])
        self.env.flush_all()
        report = self.env["fahm.water.production.report"].search([("production_id", "=", fill.id)])
        self.assertAlmostEqual(report.total_cost, 75.6)

    def test_no_entries_without_configuration(self):
        self.company.write({"fahm_wip_account_id": False, "fahm_wip_journal_id": False})
        blow = self._order(self.bottle, self.blow_bom, 5, self.blow_line)
        request = self._issue(blow)
        self.assertFalse(request.picking_ids.fahm_wip_move_id)

    def test_issue_blocked_when_material_has_no_cost(self):
        self._stock_for_filling()
        self.water_product.standard_price = 0.0
        fill = self._order(self.pack, self.fill_bom, 1, self.bottle_line)
        request = self.env["fahm.material.request"].browse(fill.action_fahm_request_materials()["res_id"])
        request.action_submit()
        request.action_approve()
        request.action_issue()
        water_picking = request.picking_ids.filtered(
            lambda p: p.move_ids.product_id == self.water_product)
        water_picking.move_ids.picked = True
        with self.assertRaisesRegex(UserError, "no cost"):
            water_picking.button_validate()
        self.water_product.standard_price = 0.3
        for picking in request.picking_ids.filtered(lambda p: p.state != "done"):
            picking.move_ids.picked = True
            picking.button_validate()
        self.assertTrue(all(request.picking_ids.mapped("fahm_wip_move_id")))

    # ------------------------------------------------------------------ planned vs actual
    def _stock_for_filling(self):
        self.bottle.standard_price = 2.5
        self.water_product.standard_price = 0.3
        self.env["stock.quant"]._update_available_quantity(self.bottle, self.warehouse.lot_stock_id, 500)
        self.env["stock.quant"]._update_available_quantity(self.water_product, self.tank.location_id, 500)

    def _qc_pass(self, mo):
        inspection = self.env["qc.inspection"].browse(mo.action_fahm_create_qc_check()["res_id"])
        fill_inspection(inspection)
        inspection.action_confirm()

    def test_planned_equals_actual(self):
        self._stock_for_filling()
        fill = self._order(self.pack, self.fill_bom, 2, self.bottle_line)
        self._issue(fill)
        self._run_and_produce(fill, 2)
        variance = fill.fahm_variance_ids
        self.assertEqual(set(variance.mapped("status")), {"ok"})
        bottles = variance.filtered(lambda v: v.product_id == self.bottle)
        self.assertAlmostEqual(bottles.planned_qty, 48)
        self.assertAlmostEqual(bottles.actual_qty, 48)
        self.assertAlmostEqual(fill.fahm_cost_variance, 0)
        self.assertAlmostEqual(fill.fahm_planned_cost, fill.fahm_total_cost)

    def test_consumed_more_than_issued_offers_top_up(self):
        """The operator enters more consumed than the floor has: Request More Materials
        appears, asks for the gap, and Produce works after the store issues it."""
        self._stock_for_filling()
        fill = self._order(self.pack, self.fill_bom, 1, self.bottle_line)
        request = self.env["fahm.material.request"].browse(fill.action_fahm_request_materials()["res_id"])
        request.action_submit()
        request.action_approve()
        request.action_issue()
        for picking in request.picking_ids:
            picking.move_ids.picked = True
            picking.button_validate()
        for stage in fill.fahm_stage_line_ids:
            stage.action_start()
            stage.qty_good = 1 if stage.is_final else 24
            stage.action_finish()
        bottle_move = fill.move_raw_ids.filtered(lambda m: m.product_id == self.bottle)
        bottle_move.quantity = 30
        bottle_move.picked = True
        self.assertTrue(fill.fahm_materials_short)
        with self.assertRaises(UserError):
            fill.with_context(skip_consumption=True).button_mark_done()

        top_up = self.env["fahm.material.request"].browse(fill.action_fahm_request_materials()["res_id"])
        self.assertEqual(top_up.line_ids.product_id, self.bottle)
        self.assertAlmostEqual(top_up.line_ids.qty_requested, 6)
        top_up.action_submit()
        top_up.action_approve()
        top_up.action_issue()
        for picking in top_up.picking_ids:
            picking.move_ids.picked = True
            picking.button_validate()
        self.assertFalse(fill.fahm_materials_short)
        bottle_move.quantity = 30
        bottle_move.picked = True
        fill.with_context(skip_consumption=True).button_mark_done()
        self.assertEqual(fill.state, "done")

    def test_over_use_shows_difference(self):
        self._stock_for_filling()
        fill = self._order(self.pack, self.fill_bom, 1, self.bottle_line)
        # the line breaks 2 bottles: the store issues 26 instead of 24
        request = self.env["fahm.material.request"].browse(fill.action_fahm_request_materials()["res_id"])
        request.line_ids.filtered(lambda l: l.product_id == self.bottle).qty_requested = 26
        request.action_submit()
        request.action_approve()
        request.action_issue()
        for picking in request.picking_ids:
            picking.move_ids.picked = True
            picking.button_validate()
        for stage in fill.fahm_stage_line_ids:
            stage.action_start()
            stage.qty_good = 1 if stage.is_final else 24
            stage.action_finish()
        bottle_move = fill.move_raw_ids.filtered(lambda m: m.product_id == self.bottle)
        bottle_move.quantity = 26
        bottle_move.picked = True
        fill.with_context(skip_consumption=True).button_mark_done()
        self.assertEqual(fill.state, "done")

        bottles = fill.fahm_variance_ids.filtered(lambda v: v.product_id == self.bottle)
        self.assertAlmostEqual(bottles.planned_qty, 24)
        self.assertAlmostEqual(bottles.actual_qty, 26)
        self.assertAlmostEqual(bottles.diff_qty, 2)
        self.assertEqual(bottles.finished_product_id, self.pack)
        self.assertAlmostEqual(bottles.produced_qty, 1)
        self.assertAlmostEqual(bottles.diff_pct, 100 * 2 / 24, places=2)
        self.assertAlmostEqual(bottles.diff_cost, 5.0)
        self.assertEqual(bottles.status, "over")
        caps = fill.fahm_variance_ids.filtered(lambda v: v.product_id == self.cap)
        self.assertEqual(caps.status, "ok")
        self.assertAlmostEqual(fill.fahm_cost_variance, 5.0)
        self.assertAlmostEqual(fill.fahm_total_cost - fill.fahm_planned_cost, 5.0)

        # visible across orders and printable
        self.assertIn(bottles, self.env["fahm.production.variance"].search([("status", "=", "over")]))
        html = self.env["ir.actions.report"]._render_qweb_html(
            "fahm_water_manufacturing.report_fahm_production_variance", fill.ids)[0]
        self.assertIn(b"Planned vs Actual Production", html)
        self.env.flush_all()
        row = self.env["fahm.water.production.report"].search([("production_id", "=", fill.id)])
        self.assertAlmostEqual(row.qty_planned, row.qty_produced)
        self.assertAlmostEqual(row.qty_diff, 0)
