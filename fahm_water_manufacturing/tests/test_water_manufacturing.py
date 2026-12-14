from odoo import Command
from odoo.exceptions import UserError, ValidationError
from odoo.tests import Form, TransactionCase, tagged

from .test_quality import fill_inspection


def _create_product(env, vals):
    """Create a test product with a unique code (some installed modules require
    a product code and part number on every product)."""
    code = "T-" + vals["name"].upper().replace(" ", "-")
    vals = {"categ_id": (env["product.category"].search([("parent_id", "=", False)], limit=1) or env["product.category"].create({"name": "All"})).id, **vals, "default_code": code}
    return env["product.product"].create(vals)


@tagged("post_install", "-at_install")
class TestWaterManufacturing(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # flow tests, not accounting: no work-in-process entries (see test_costing)
        cls.env.company.write({"fahm_wip_account_id": False, "fahm_wip_journal_id": False})
        cls.warehouse = cls.env["stock.warehouse"].search(
            [("company_id", "=", cls.env.company.id)], limit=1)
        cls.warehouse._fahm_ensure_water_setup()
        cls.stock_location = cls.warehouse.lot_stock_id
        cls.litre = cls.env.ref("uom.product_uom_litre")
        cls.preform = _create_product(cls.env, {
            "name": "Test Preform", "is_storable": True, "fahm_water_type": "preform",
        })
        cls.treated_water = _create_product(cls.env, {
            "name": "Test Treated Water", "is_storable": True, "uom_id": cls.litre.id,
            "fahm_water_type": "treated_water", "fahm_volume_per_unit": 1,
        })
        cls.water = _create_product(cls.env, {
            "name": "Test Water 0.5 L x 24",
            "is_storable": True,
            "fahm_water_type": "finished_water",
            "fahm_volume_per_unit": 12,
            "fahm_units_per_pack": 24,
            "fahm_qc_required": True,
        })
        cls.bom = cls.env["mrp.bom"].create({
            "product_tmpl_id": cls.water.product_tmpl_id.id,
            "product_qty": 1,
            "bom_line_ids": [
                Command.create({"product_id": cls.preform.id, "product_qty": 24}),
                Command.create({"product_id": cls.treated_water.id, "product_qty": 12,
                                "product_uom_id": cls.litre.id}),
            ],
        })
        cls.env["stock.quant"]._update_available_quantity(cls.preform, cls.stock_location, 10000)
        cls.env["stock.quant"]._update_available_quantity(
            cls.treated_water, cls.warehouse.fahm_tank_location_id, 5000)
        cls.line = cls.env["mrp.workcenter"].create({
            "name": "Test Bottle Line", "fahm_is_water_line": True, "fahm_line_type": "bottle",
        })
        cls.source = cls.env["fahm.water.source"].create({"name": "Test Borehole", "code": "TBH"})
        cls.tank = cls.env["fahm.water.tank"].create({
            "name": "Test Tank", "warehouse_id": cls.warehouse.id,
        })
        # cover water already planned for orders that exist in the database
        cls.existing_commitment = cls.warehouse._fahm_treated_water_status()["committed"]
        if cls.existing_commitment:
            cls.env["stock.quant"]._update_available_quantity(
                cls.treated_water, cls.tank.location_id, cls.existing_commitment)

    # ------------------------------------------------------------------ helpers
    def _create_mo(self, qty=10):
        mo_form = Form(self.env["mrp.production"])
        mo_form.product_id = self.water
        mo_form.bom_id = self.bom
        mo_form.product_qty = qty
        mo_form.fahm_line_id = self.line
        mo_form.fahm_shift_id = self.env.ref("fahm_water_manufacturing.shift_morning")
        mo = mo_form.save()
        mo.action_confirm()
        return mo

    def _complete(self, inspection, passing=True):
        """Answer an OCA inspection and confirm it (a failure is approved as failed)."""
        fill_inspection(inspection, passing=passing)
        inspection.action_confirm()
        if inspection.state == "waiting":
            inspection.action_approve()
        return inspection

    def _issue_materials(self, mo):
        action = mo.action_fahm_request_materials()
        request = self.env["fahm.material.request"].browse(action["res_id"])
        request.action_submit()
        request.action_approve()
        request.action_issue()
        for picking in request.picking_ids:
            for move in picking.move_ids:
                move.quantity = move.product_uom_qty
            picking.move_ids.picked = True
            picking.button_validate()
        return request

    def _run_stages(self, mo, packs):
        mo._fahm_load_stages()
        for line in mo.fahm_stage_line_ids:
            line.action_start()
            line.qty_good = packs if line.is_final else packs * 24
            line.action_finish()

    def _pass_qc(self, mo):
        action = mo.action_fahm_create_qc_check()
        inspection = self.env["qc.inspection"].browse(action["res_id"])
        self.assertEqual(inspection.production_id, mo)
        self.assertEqual(inspection.fahm_stage, "finished_product")
        return self._complete(inspection, passing=True)

    # ------------------------------------------------------------------ setup
    def test_water_order_uses_water_operation(self):
        self.assertFalse(self.bom.picking_type_id, "Water recipes are shared by all warehouses")
        mo = self._create_mo()
        self.assertEqual(mo.picking_type_id, self.warehouse.fahm_production_type_id)
        self.assertEqual(mo.location_src_id, self.warehouse.fahm_floor_location_id)
        self.assertEqual(mo.location_dest_id, self.warehouse.fahm_fg_location_id)

    # ------------------------------------------------------------------ treatment
    def test_treatment_batch_to_tank_after_qc(self):
        tank = self.warehouse.fahm_tank_location_id
        before = self.treated_water.with_context(location=tank.id).qty_available
        batch = self.env["fahm.water.treatment"].create({
            "source_id": self.source.id,
            "product_id": self.treated_water.id,
            "warehouse_id": self.warehouse.id,
            "tank_id": self.tank.id,
            "meter_start": 1000, "meter_end": 3000, "treated_qty": 1500,
        })
        self.assertEqual(batch.raw_water_qty, 2000)
        self.assertEqual(batch.reject_qty, 500)
        self.assertAlmostEqual(batch.recovery_rate, 75)
        batch.action_submit_qc()
        self.assertEqual(batch.state, "qc")
        with self.assertRaises(UserError):
            batch.action_done()
        inspection = batch.qc_check_ids
        self.assertEqual(len(inspection), 1)
        self.assertEqual(inspection.fahm_stage, "treated_water")
        self.assertEqual(inspection.source_id, self.source)
        self._complete(inspection, passing=True)
        self.assertEqual(batch.qc_state, "passed")
        batch.action_done()
        self.assertEqual(batch.state, "done")
        after = self.treated_water.with_context(location=tank.id).qty_available
        self.assertAlmostEqual(after - before, 1500)

    def test_treated_water_cannot_exceed_raw(self):
        with self.assertRaises(ValidationError):
            self.env["fahm.water.treatment"].create({
                "source_id": self.source.id, "product_id": self.treated_water.id,
                "meter_start": 0, "meter_end": 100, "treated_qty": 200,
            })

    # ------------------------------------------------------------------ material request
    def test_material_request_flow(self):
        mo = self._create_mo(qty=10)
        self.assertEqual(mo.fahm_step, "materials")
        with self.assertRaises(UserError):
            mo.action_start()

        action = mo.action_fahm_request_materials()
        request = self.env["fahm.material.request"].browse(action["res_id"])
        self.assertEqual(
            {(l.product_id, l.qty_requested) for l in request.line_ids},
            {(self.preform, 240), (self.treated_water, 120)},
        )
        request.action_submit()
        self.assertEqual(mo.fahm_step, "approval")
        request.action_approve()
        self.assertEqual(mo.fahm_step, "issue")
        request.action_issue()
        self.assertEqual(request.state, "issuing")
        # treated water comes from the tank, preforms from the store: two transfers
        self.assertEqual(len(request.picking_ids), 2)
        self.assertEqual(
            set(request.picking_ids.location_id.ids),
            {self.stock_location.id, self.warehouse.fahm_tank_location_id.id})
        self.assertTrue(all(p.location_dest_id == self.warehouse.fahm_floor_location_id
                            for p in request.picking_ids))
        for picking in request.picking_ids:
            picking.move_ids.picked = True
            picking.button_validate()
        self.assertEqual(request.state, "issued")
        self.assertEqual(mo.fahm_material_state, "issued")
        self.assertEqual(mo.fahm_step, "production")
        self.assertEqual(mo.reservation_state, "assigned")
        self.assertTrue(mo.fahm_stage_line_ids, "Stages are loaded once materials are issued")

    def test_request_cannot_be_issued_before_approval(self):
        mo = self._create_mo()
        request = self.env["fahm.material.request"].browse(mo.action_fahm_request_materials()["res_id"])
        request.action_submit()
        with self.assertRaises(UserError):
            request.action_issue()

    # ------------------------------------------------------------------ stages and closing
    def test_stages_are_sequential(self):
        mo = self._create_mo()
        self._issue_materials(mo)
        first, second = mo.fahm_stage_line_ids[:2]
        with self.assertRaises(UserError):
            second.action_start()
        first.action_start()
        self.assertEqual(mo.state, "progress")
        with self.assertRaises(UserError):
            first.action_finish()  # no good quantity yet
        first.qty_good = 240
        first.action_finish()
        second.action_start()
        self.assertEqual(second.state, "progress")

    def test_full_flow_to_done(self):
        mo = self._create_mo(qty=10)
        self._issue_materials(mo)
        with self.assertRaises(UserError):
            mo.button_mark_done()  # stages not finished

        self._run_stages(mo, packs=10)
        self.assertEqual(mo.qty_producing, 10)
        self.assertEqual(mo.fahm_step, "close")
        with self.assertRaises(UserError):
            mo.action_fahm_create_qc_check()  # QC inspects the produced batch

        mo.button_mark_done()
        self.assertEqual(mo.state, "done")
        self.assertEqual(mo.fahm_step, "qc")
        self.assertEqual(mo.fahm_handover_state, "qc_hold")
        with self.assertRaises(UserError):
            mo.action_fahm_handover()  # on hold until QC passes
        self._pass_qc(mo)
        self.assertEqual(mo.fahm_step, "handover")
        self.assertAlmostEqual(mo.fahm_qty_produced, 10)
        self.assertAlmostEqual(mo.fahm_liters_produced, 120)

        self.env.flush_all()
        report = self.env["fahm.water.production.report"].search([("production_id", "=", mo.id)])
        self.assertEqual(len(report), 1)
        self.assertAlmostEqual(report.liters_produced, 120)
        self.assertEqual(report.line_id, self.line)
        self.assertAlmostEqual(report.efficiency, 100)

    def test_failed_qc_keeps_batch_on_hold(self):
        staging = self.warehouse.fahm_fg_location_id
        mo = self._create_mo(qty=2)
        self._issue_materials(mo)
        self._run_stages(mo, packs=2)
        mo.button_mark_done()
        inspection = self.env["qc.inspection"].browse(mo.action_fahm_create_qc_check()["res_id"])
        self._complete(inspection, passing=False)
        self.assertEqual(mo.fahm_qc_state, "failed")
        self.assertEqual(mo.fahm_step, "qc")
        with self.assertRaises(UserError):
            mo.action_fahm_handover()
        # the failed batch stays in Finished Goods Staging (quarantine)
        self.assertEqual(self.water.with_context(location=staging.id).qty_available, 2)
        # a new inspection after corrective action can release it
        retest = self.env["qc.inspection"].browse(mo.action_fahm_create_qc_check()["res_id"])
        self.assertNotEqual(retest, inspection)
        self._complete(retest, passing=True)
        self.assertEqual(mo.fahm_step, "handover")

    # ------------------------------------------------------------------ finished goods handover
    def test_finished_goods_handover_to_store(self):
        staging = self.warehouse.fahm_fg_location_id
        stock = self.warehouse.lot_stock_id
        mo = self._create_mo(qty=5)
        self.assertEqual(mo.location_dest_id, staging)
        self._issue_materials(mo)
        self._run_stages(mo, packs=5)
        stock_before = self.water.with_context(location=stock.id).qty_available
        mo.button_mark_done()
        self.assertEqual(self.water.with_context(location=staging.id).qty_available, 5)
        self._pass_qc(mo)
        self.assertEqual(mo.fahm_handover_state, "to_hand_over")
        self.assertEqual(mo.fahm_step, "handover")

        handover = self.env["fahm.fg.handover"].browse(mo.action_fahm_handover()["res_id"])
        self.assertAlmostEqual(sum(handover.line_ids.mapped("quantity")), 5)
        handover.action_submit()
        self.assertEqual(mo.fahm_handover_state, "submitted")
        picking = handover.picking_ids
        self.assertEqual(picking.location_id, staging)
        self.assertEqual(picking.location_dest_id, stock)
        picking.button_validate()
        self.assertEqual(handover.state, "received")
        self.assertEqual(mo.fahm_handover_state, "received")
        self.assertEqual(mo.fahm_step, "done")
        self.assertEqual(self.water.with_context(location=staging.id).qty_available, 0)
        self.assertAlmostEqual(self.water.with_context(location=stock.id).qty_available - stock_before, 5)

    # ------------------------------------------------------------------ top-up when more is produced
    def test_overproduction_requests_more_materials(self):
        mo = self._create_mo(qty=1)
        first = self._issue_materials(mo)
        self.assertFalse(mo.fahm_materials_short)
        mo._fahm_load_stages()
        stages = mo.fahm_stage_line_ids
        for line in stages:
            line.action_start()
            line.qty_good = 3 if line.is_final else 72
            line.action_finish()
        # 3 packs produced while 1 was planned: components for 2 more packs are missing
        self.assertEqual(mo.qty_producing, 3)
        self.assertTrue(mo.fahm_materials_short)
        self.assertEqual(mo.fahm_material_state, "issued", "A top-up must not send the order back")
        # Produce is refused while the floor lacks the materials for what was produced
        with self.assertRaisesRegex(UserError, "Request More Materials"):
            mo.button_mark_done()

        topup = self.env["fahm.material.request"].browse(mo.action_fahm_request_materials()["res_id"])
        self.assertNotEqual(topup, first)
        self.assertEqual(
            {(l.product_id, l.qty_requested) for l in topup.line_ids},
            {(self.preform, 48), (self.treated_water, 24)},
        )
        self.assertEqual(mo.fahm_material_state, "issued")
        self.assertFalse(mo.fahm_materials_short, "No second top-up while one is open")
        topup.action_submit()
        topup.action_approve()
        topup.action_issue()
        for picking in topup.picking_ids:
            picking.move_ids.picked = True
            picking.button_validate()
        self.assertEqual(topup.state, "issued")
        mo.action_assign()
        self.assertFalse(mo.fahm_materials_short)
        # producing more than planned asks the user to confirm the extra consumption
        mo.with_context(skip_consumption=True, skip_backorder=True).button_mark_done()
        self.assertEqual(mo.state, "done")
        self._pass_qc(mo)
        self.assertEqual(mo.fahm_step, "handover")

    # ------------------------------------------------------------------ one action per step
    def test_step_by_step_progression(self):
        """The order moves through the steps in order and only offers the next action."""
        mo_form = Form(self.env["mrp.production"])
        mo_form.product_id = self.water
        mo_form.bom_id = self.bom
        mo_form.product_qty = 2
        mo_form.fahm_line_id = self.line
        mo = mo_form.save()
        self.assertEqual(mo.fahm_step, "plan")

        mo.action_confirm()
        self.assertEqual(mo.fahm_step, "materials")
        with self.assertRaises(UserError):
            mo.action_start()  # production cannot start before the materials are issued

        request = self.env["fahm.material.request"].browse(mo.action_fahm_request_materials()["res_id"])
        request.action_submit()
        self.assertEqual(mo.fahm_step, "approval")
        request.action_approve()
        self.assertEqual(mo.fahm_step, "issue")
        request.action_issue()
        for picking in request.picking_ids:
            picking.move_ids.picked = True
            picking.button_validate()
        self.assertEqual(mo.fahm_step, "production")

        # only the next stage can be started
        stages = mo.fahm_stage_line_ids
        self.assertEqual(stages.mapped("can_start"), [True] + [False] * (len(stages) - 1))
        for index, stage in enumerate(stages):
            stage.action_start()
            self.assertFalse(stage.can_start)
            stage.qty_good = 2 if stage.is_final else 48
            stage.action_finish()
            if index + 1 < len(stages):
                self.assertTrue(stages[index + 1].can_start)
        self.assertEqual(mo.fahm_step, "close")

        mo.button_mark_done()
        self.assertEqual(mo.fahm_step, "qc")
        self.assertFalse(mo.fahm_qc_has_open)
        inspection = self.env["qc.inspection"].browse(mo.action_fahm_create_qc_check()["res_id"])
        self.assertTrue(mo.fahm_qc_has_open)
        # asking again re-opens the same inspection instead of creating another one
        self.assertEqual(mo.action_fahm_create_qc_check()["res_id"], inspection.id)
        self._complete(inspection, passing=True)
        self.assertFalse(mo.fahm_qc_has_open)
        self.assertEqual(mo.fahm_step, "handover")
        handover = self.env["fahm.fg.handover"].browse(mo.action_fahm_handover()["res_id"])
        handover.action_submit()
        self.assertEqual(mo.fahm_step, "handover")
        handover.picking_ids.button_validate()
        self.assertEqual(mo.fahm_step, "done")

    def test_water_order_form_loads(self):
        """The order form (with its step-dependent buttons) renders for water and other products."""
        arch = self.env["mrp.production"].get_view(view_type="form")["arch"]
        self.assertIn("action_fahm_request_materials", arch)
        self.assertIn("fahm_step", arch)

    # ------------------------------------------------------------------ no negative stock
    def test_tank_and_floor_cannot_go_negative(self):
        """The treated water tank and the production floor never go below zero."""
        tank = self.warehouse.fahm_tank_location_id
        floor = self.warehouse.fahm_floor_location_id
        in_tank = self.treated_water.with_context(location=tank.id).qty_available
        picking = self.env["stock.picking"].create({
            "picking_type_id": self.warehouse.int_type_id.id,
            "location_id": tank.id,
            "location_dest_id": floor.id,
            "move_ids": [Command.create({
                "product_id": self.treated_water.id,
                "product_uom": self.treated_water.uom_id.id,
                "product_uom_qty": in_tank + 50,
                "location_id": tank.id,
                "location_dest_id": floor.id,
            })],
        })
        picking.action_confirm()
        picking.move_ids.quantity = in_tank + 50
        picking.move_ids.picked = True
        with self.assertRaisesRegex(UserError, "water treatment batch"):
            picking.button_validate()
        self.assertEqual(self.treated_water.with_context(location=tank.id).qty_available, in_tank)

        # the exact quantity in the tank can be moved
        picking.move_ids.quantity = in_tank
        picking.with_context(skip_backorder=True, cancel_backorder=True).button_validate()
        self.assertEqual(self.treated_water.with_context(location=tank.id).qty_available, 0)

    # ------------------------------------------------------------------ tanks and availability rules
    def _empty_tanks(self):
        Quant = self.env["stock.quant"].with_context(inventory_mode=True)
        # every treated water product counts (the database may hold real treated water too)
        quants = Quant.search([
            ("product_id.fahm_water_type", "=", "treated_water"),
            ("location_id", "child_of", self.warehouse.fahm_tank_location_id.id),
        ])
        quants.inventory_quantity = 0
        quants.action_apply_inventory()

    def test_tank_shows_its_water(self):
        tank = self.env["fahm.water.tank"].create({
            "name": "Gauge Tank", "warehouse_id": self.warehouse.id, "capacity": 1000})
        self.assertEqual(tank.location_id.location_id, self.warehouse.fahm_tank_location_id)
        self.env["stock.quant"]._update_available_quantity(self.treated_water, tank.location_id, 250)
        tank.invalidate_recordset()
        self.assertAlmostEqual(tank.qty_on_hand, 250)
        self.assertAlmostEqual(tank.fill_rate, 25)

    def test_treatment_respects_tank_capacity(self):
        small = self.env["fahm.water.tank"].create({
            "name": "Small Tank", "warehouse_id": self.warehouse.id, "capacity": 100})
        batch = self.env["fahm.water.treatment"].create({
            "source_id": self.source.id, "product_id": self.treated_water.id,
            "warehouse_id": self.warehouse.id, "tank_id": small.id,
            "meter_start": 0, "meter_end": 300, "treated_qty": 200,
        })
        batch.action_submit_qc()
        self._complete(batch.qc_check_ids, passing=True)
        with self.assertRaisesRegex(UserError, "do not fit"):
            batch.action_done()
        before = self.tank.qty_on_hand
        batch.tank_id = self.tank
        batch.action_done()
        self.assertAlmostEqual(self.tank.qty_on_hand - before, 200)

    def test_cannot_confirm_without_treated_water(self):
        self._empty_tanks()
        mo_form = Form(self.env["mrp.production"])
        mo_form.product_id = self.water
        mo_form.bom_id = self.bom
        mo_form.product_qty = 10  # needs 120 L
        mo_form.fahm_line_id = self.line
        mo = mo_form.save()
        with self.assertRaisesRegex(UserError, "Not enough treated water"):
            mo.action_confirm()
        self.env["stock.quant"]._update_available_quantity(
            self.treated_water, self.tank.location_id, self.existing_commitment + 120)
        mo.action_confirm()
        self.assertEqual(mo.state, "confirmed")
        # that water is now planned for this order: a second order cannot use it
        mo2_form = Form(self.env["mrp.production"])
        mo2_form.product_id = self.water
        mo2_form.bom_id = self.bom
        mo2_form.product_qty = 1
        mo2_form.fahm_line_id = self.line
        mo2 = mo2_form.save()
        with self.assertRaisesRegex(UserError, "Not enough treated water"):
            mo2.action_confirm()

    def test_store_short_blocks_submit_and_issue(self):
        mo = self._create_mo(qty=10)
        request = self.env["fahm.material.request"].browse(mo.action_fahm_request_materials()["res_id"])
        # the store loses its preforms before the request is submitted
        preform_quants = self.env["stock.quant"].with_context(inventory_mode=True).search([
            ("product_id", "=", self.preform.id), ("location_id", "=", self.stock_location.id)])
        preform_quants.inventory_quantity = 100
        preform_quants.action_apply_inventory()
        with self.assertRaisesRegex(UserError, "purchase request"):
            request.action_submit()
        self.assertEqual(request.state, "draft")
        # stock arrives: submit and approve; then it disappears again before the issue
        preform_quants.inventory_quantity = 10000
        preform_quants.action_apply_inventory()
        request.action_submit()
        request.action_approve()
        preform_quants.inventory_quantity = 0
        preform_quants.action_apply_inventory()
        with self.assertRaisesRegex(UserError, "cannot be issued"):
            request.action_issue()
        self.assertFalse(request.picking_ids, "No transfer is created while materials are missing")

    # ------------------------------------------------------------------ finished goods release screen
    def test_finished_goods_release_status(self):
        mo = self._create_mo(qty=3)
        self._issue_materials(mo)
        self._run_stages(mo, packs=3)
        self.assertFalse(mo.fahm_release_state)
        mo.button_mark_done()
        self.assertEqual(mo.fahm_release_state, "on_hold")
        inspection = self.env["qc.inspection"].browse(mo.action_fahm_create_qc_check()["res_id"])
        self._complete(inspection, passing=False)
        self.assertEqual(mo.fahm_release_state, "failed")
        retest = self.env["qc.inspection"].browse(mo.action_fahm_create_qc_check()["res_id"])
        self._complete(retest, passing=True)
        self.assertEqual(mo.fahm_release_state, "released")
        handover = self.env["fahm.fg.handover"].browse(mo.action_fahm_handover()["res_id"])
        handover.action_submit()
        self.assertEqual(mo.fahm_release_state, "handover")
        handover.picking_ids.button_validate()
        self.assertEqual(mo.fahm_release_state, "in_store")
        # the screen lists it
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "fahm_water_manufacturing.action_fahm_fg_release")
        self.assertIn(mo, self.env["mrp.production"].search(eval(action["domain"])))

    # ------------------------------------------------------------------ several warehouses
    def test_second_warehouse_full_flow(self):
        """A water order in a second warehouse uses that warehouse's tanks, store, floor,
        staging and stock - and its water is checked separately from the first warehouse."""
        wh2 = self.env["stock.warehouse"].create({"name": "Water Plant 2", "code": "WP2"})
        self.assertTrue(wh2.fahm_tank_location_id and wh2.fahm_floor_location_id
                        and wh2.fahm_fg_location_id and wh2.fahm_production_type_id)
        tank2 = self.env["fahm.water.tank"].create({"name": "WP2 Tank", "warehouse_id": wh2.id})

        def new_order(qty):
            mo_form = Form(self.env["mrp.production"])
            mo_form.product_id = self.water
            mo_form.bom_id = self.bom
            mo_form.picking_type_id = wh2.manu_type_id  # "WP2: Manufacturing"
            mo_form.product_qty = qty
            mo_form.fahm_line_id = self.line
            return mo_form.save()

        mo = new_order(2)  # needs 24 L of treated water
        self.assertEqual(mo.picking_type_id, wh2.fahm_production_type_id)
        self.assertEqual(mo.location_src_id, wh2.fahm_floor_location_id)
        self.assertEqual(set(mo.move_raw_ids.location_id.ids), {wh2.fahm_floor_location_id.id})

        # the first warehouse's water does not count for the second one
        with self.assertRaisesRegex(UserError, "Not enough treated water"):
            mo.action_confirm()
        self.env["stock.quant"]._update_available_quantity(self.treated_water, tank2.location_id, 100)
        self.env["stock.quant"]._update_available_quantity(self.preform, wh2.lot_stock_id, 100)
        mo.action_confirm()

        request = self.env["fahm.material.request"].browse(mo.action_fahm_request_materials()["res_id"])
        self.assertEqual(request.warehouse_id, wh2)
        request.action_submit()
        request.action_approve()
        request.action_issue()
        self.assertEqual(set(request.picking_ids.location_dest_id.ids), {wh2.fahm_floor_location_id.id})
        self.assertEqual(set(request.picking_ids.location_id.ids),
                         {wh2.lot_stock_id.id, wh2.fahm_tank_location_id.id})
        for picking in request.picking_ids:
            picking.move_ids.picked = True
            picking.button_validate()

        self._run_stages(mo, packs=2)
        mo.button_mark_done()
        self.assertEqual(self.water.with_context(location=wh2.fahm_fg_location_id.id).qty_available, 2)
        self._pass_qc(mo)
        handover = self.env["fahm.fg.handover"].browse(mo.action_fahm_handover()["res_id"])
        self.assertEqual(handover.warehouse_id, wh2)
        handover.action_submit()
        self.assertEqual(handover.picking_ids.location_dest_id, wh2.lot_stock_id)
        handover.picking_ids.button_validate()
        self.assertEqual(mo.fahm_step, "done")
        self.assertEqual(self.water.with_context(location=wh2.lot_stock_id.id).qty_available, 2)
        self.assertAlmostEqual(tank2.qty_on_hand, 100 - 24)

    def test_issue_from_and_receive_into_another_warehouse(self):
        """Produce in plant 2 with packaging issued from the main store, and hand the
        finished goods over to the main warehouse."""
        wh2 = self.env["stock.warehouse"].create({"name": "Water Plant 3", "code": "WP3"})
        tank = self.env["fahm.water.tank"].create({"name": "WP3 Tank", "warehouse_id": wh2.id})
        self.env["stock.quant"]._update_available_quantity(self.treated_water, tank.location_id, 100)
        mo_form = Form(self.env["mrp.production"])
        mo_form.product_id = self.water
        mo_form.bom_id = self.bom
        mo_form.picking_type_id = wh2.manu_type_id
        mo_form.product_qty = 2
        mo_form.fahm_line_id = self.line
        mo = mo_form.save()
        mo.action_confirm()

        request = self.env["fahm.material.request"].browse(mo.action_fahm_request_materials()["res_id"])
        self.assertEqual(request.issue_warehouse_id, wh2, "Defaults to the production warehouse")
        # plant 3's store has no preforms: issue them from the main store instead
        request.issue_warehouse_id = self.warehouse
        preform_line = request.line_ids.filtered(lambda l: l.product_id == self.preform)
        self.assertFalse(preform_line.is_short)
        request.action_submit()
        request.action_approve()
        request.action_issue()
        preform_picking = request.picking_ids.filtered(lambda p: self.preform in p.move_ids.product_id)
        water_picking = request.picking_ids - preform_picking
        self.assertEqual(preform_picking.location_id, self.warehouse.lot_stock_id)
        self.assertEqual(preform_picking.location_dest_id, wh2.fahm_floor_location_id)
        self.assertEqual(water_picking.location_id, wh2.fahm_tank_location_id,
                         "Treated water always comes from the production warehouse's tanks")
        for picking in request.picking_ids:
            picking.move_ids.picked = True
            picking.button_validate()

        self._run_stages(mo, packs=2)
        mo.button_mark_done()
        self._pass_qc(mo)
        handover = self.env["fahm.fg.handover"].browse(mo.action_fahm_handover()["res_id"])
        self.assertEqual(handover.dest_warehouse_id, wh2, "Defaults to the production warehouse")
        handover.dest_warehouse_id = self.warehouse
        stock_before = self.water.with_context(location=self.warehouse.lot_stock_id.id).qty_available
        handover.action_submit()
        self.assertEqual(handover.picking_ids.location_id, wh2.fahm_fg_location_id)
        self.assertEqual(handover.picking_ids.location_dest_id, self.warehouse.lot_stock_id)
        handover.picking_ids.button_validate()
        self.assertEqual(handover.state, "received")
        self.assertAlmostEqual(
            self.water.with_context(location=self.warehouse.lot_stock_id.id).qty_available - stock_before, 2)

    # ------------------------------------------------------------------ Water Plant roles
    def _role_user(self, login, roles):
        groups = [self.env.ref("base.group_user").id] + [
            self.env.ref(f"fahm_water_manufacturing.group_water_{role}").id for role in roles]
        return self.env["res.users"].create({
            "name": login, "login": login, "group_ids": [Command.set(groups)]})

    def test_roles_control_each_step(self):
        from odoo.exceptions import AccessError
        operator = self._role_user("wp_operator", ["operator"])
        supervisor = self._role_user("wp_supervisor", ["supervisor"])
        manager = self._role_user("wp_manager", ["manager"])
        store = self._role_user("wp_store", ["store"])
        both = self._role_user("wp_super_store", ["supervisor", "store"])  # one person, two roles

        mo = self._create_mo(qty=2)
        request = self.env["fahm.material.request"].browse(mo.action_fahm_request_materials()["res_id"])
        with self.assertRaises(AccessError):
            request.with_user(operator).action_submit()
        request.with_user(supervisor).action_submit()
        with self.assertRaises(AccessError):
            request.with_user(supervisor).action_approve()
        with self.assertRaises(AccessError):
            request.with_user(store).action_approve()
        request.with_user(manager).action_approve()
        with self.assertRaises(AccessError):
            request.with_user(manager).action_issue()
        request.with_user(store).action_issue()
        for picking in request.picking_ids:
            picking.move_ids.picked = True
            picking.button_validate()

        stage = mo.fahm_stage_line_ids[:1]
        with self.assertRaises(AccessError):
            stage.with_user(store).action_start()
        stage.with_user(operator).action_start()
        stage.qty_good = 48
        stage.with_user(operator).action_finish()
        with self.assertRaises(AccessError):
            stage.with_user(operator).action_reopen()
        stage.with_user(manager).action_reopen()

        # one person with Supervisor + Store Keeper can both request and issue
        mo2 = self._create_mo(qty=1)
        request2 = self.env["fahm.material.request"].browse(
            mo2.with_user(both).action_fahm_request_materials()["res_id"])
        request2.with_user(both).action_submit()
        request2.action_approve()  # (manager step done by the system user here)
        request2.with_user(both).action_issue()
        self.assertEqual(request2.state, "issuing")

    def test_treatment_role_required(self):
        from odoo.exceptions import AccessError
        supervisor = self._role_user("wp_sup_only", ["supervisor"])
        treater = self._role_user("wp_treater", ["treatment"])
        batch = self.env["fahm.water.treatment"].create({
            "source_id": self.source.id, "product_id": self.treated_water.id,
            "warehouse_id": self.warehouse.id, "tank_id": self.tank.id,
            "meter_start": 0, "meter_end": 100, "treated_qty": 80,
        })
        with self.assertRaises(AccessError):
            batch.with_user(supervisor).action_submit_qc()
        batch.with_user(treater).action_submit_qc()
        self.assertEqual(batch.state, "qc")

    def test_admin_has_all_water_roles(self):
        admin = self.env.ref("base.user_admin")
        for role in ("operator", "supervisor", "manager", "treatment", "store"):
            self.assertTrue(admin.has_group(f"fahm_water_manufacturing.group_water_{role}"), role)
        self.assertTrue(admin.has_group("fahm_water_manufacturing.group_water_qc_manager"))
