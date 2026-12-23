from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase


def _category(env):
    return env["product.category"].search([], limit=1) or env["product.category"].create({"name": "All"})


@tagged("post_install", "-at_install")
class TestMaintenance(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.category = cls.env["fahm.maint.category"].create({"name": "Pickup", "asset_type": "vehicle"})
        cls.chart = cls.env["fahm.maint.pm.chart"].create({
            "category_id": cls.category.id,
            "item_ids": [
                Command.create({"description": "Engine oil", "interval_ids": [
                    Command.create({"interval": 5000, "action": "R"}),
                    Command.create({"interval": 10000, "action": "R"})]}),
                Command.create({"description": "Brakes", "interval_ids": [
                    Command.create({"interval": 10000, "action": "I"})]}),
            ],
        })
        cls.asset = cls.env["fahm.maint.asset"].create({
            "name": "AA-1234", "asset_type": "vehicle", "category_id": cls.category.id, "meter_reading": 4800})
        cls.warehouse = cls.env["stock.warehouse"].search([("company_id", "=", cls.env.company.id)], limit=1)
        cls.part = cls.env["product.product"].create({
            "name": "Oil filter", "type": "consu", "is_storable": True, "is_spare_part": True, "standard_price": 12.0,
            "default_code": "OIL-F1", "categ_id": _category(cls.env).id})
        cls.env["stock.quant"]._update_available_quantity(cls.part, cls.warehouse.lot_stock_id, 5)

    def _order(self, **vals):
        vals = {"asset_id": self.asset.id, "maintenance_type": "preventive", **vals}
        return self.env["fahm.maint.order"].create(vals)

    def _request(self, order, qty):
        return self.env["fahm.maint.request"].create({
            "order_id": order.id, "warehouse_id": self.warehouse.id,
            "line_ids": [Command.create({"product_id": self.part.id, "quantity": qty})]})

    def test_preventive_chart_shown_and_tasks_auto_created(self):
        order = self._order(service_interval=10000)
        self.assertEqual(order.pm_chart_id, self.chart)
        self.assertEqual(order.pm_item_ids, self.chart.item_ids)
        self.assertEqual(order.pm_line_ids.mapped("item_name"), ["Engine oil", "Brakes"])
        self.assertIn("10,000 km", order.pm_chart_html)
        self.assertIn("Engine oil", self.chart.chart_html)
        order.action_plan()                        # no tasks yet: created from the chart
        self.assertEqual(len(order.task_ids), 2)
        self.assertEqual(order.state, "planned")

    def test_changing_service_point_swaps_chart_tasks(self):
        order = self._order(service_interval=5000)
        order.action_generate_tasks()
        order.task_ids.create({"order_id": order.id, "name": "Wash the car"})
        self.assertEqual(len(order.task_ids), 2)
        order.service_interval = 10000
        order._onchange_service_interval()
        self.assertEqual(sorted(order.task_ids.mapped("name")),
                         ["Inspect: Brakes", "Replace: Engine oil", "Wash the car"])

    def test_only_spare_parts_can_be_requested(self):
        other = self.env["product.product"].create({
            "name": "Office chair", "type": "consu", "default_code": "CH-1", "categ_id": _category(self.env).id})
        order = self._order(maintenance_type="corrective")
        with self.assertRaises(ValidationError):
            self.env["fahm.maint.request"].create({
                "order_id": order.id, "warehouse_id": self.warehouse.id,
                "line_ids": [Command.create({"product_id": other.id, "quantity": 1})]})
        self.assertIn(self.part, self.env["product.product"].search([("is_spare_part", "=", True)]))

    def test_approval_notifications(self):
        group = lambda x: self.env.ref("fahm_maintenance.group_maint_" + x).id
        requester = self.env["res.users"].create({
            "name": "Req", "login": "n_req", "group_ids": [Command.set([group("user")])]})
        store = self.env["res.users"].create({
            "name": "Store", "login": "n_store", "group_ids": [Command.set([group("technician")])]})
        manager = self.env["res.users"].create({
            "name": "Mgr", "login": "n_mgr", "group_ids": [Command.set([group("manager")])]})
        order = self.env["fahm.maint.order"].with_user(requester).create({
            "asset_id": self.asset.id, "maintenance_type": "corrective", "description": "Noise"})
        # a new request is a to-do for the managers
        self.assertIn(manager, order.activity_ids.user_id)
        self.env["fahm.maint.task"].create({"order_id": order.id, "name": "Check"})
        order.with_user(manager).action_plan()
        self.assertFalse(order.activity_ids)
        self.assertIn(requester.partner_id, order.message_ids.filtered(
            lambda m: "approved and planned" in (m.body or "")).partner_ids)
        # a sent material request is a to-do for the store, and the requester hears the answer
        request = self._request(order, 1)
        request.requested_by_id = requester
        request.with_user(requester).action_submit()
        self.assertIn(store, request.activity_ids.user_id)
        request.with_user(store).action_issue()
        self.assertFalse(request.activity_ids)
        picking = request.picking_id
        picking.move_ids.picked = True
        picking.with_context(skip_backorder=True).button_validate()
        self.assertIn(requester.partner_id, request.message_ids.filtered(
            lambda m: "approved" in (m.body or "")).partner_ids)

    def test_returned_materials_are_not_expensed(self):
        order = self._order(maintenance_type="corrective")
        self.env["fahm.maint.task"].create({"order_id": order.id, "name": "Fix", "state": "done"})
        order.action_start()
        request = self._request(order, 3)
        request.action_issue()
        request.picking_id.move_ids.picked = True
        request.picking_id.with_context(skip_backorder=True).button_validate()
        stock = self.warehouse.lot_stock_id
        self.assertEqual(self.part.with_context(location=stock.id).qty_available, 2)
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            request.line_ids.qty_return = 4        # more than they hold
        request.line_ids.qty_return = 1
        request.action_return_materials()
        self.assertEqual(request.return_count, 1)
        self.assertEqual(request.line_ids.qty_pending_return, 1)
        self.assertEqual(request.line_ids.qty_in_hand, 2)
        with self.assertRaises(UserError):
            order.action_done()                    # return transfer not validated yet
        ret = request.return_picking_ids
        ret.move_ids.picked = True
        ret.with_context(skip_backorder=True).button_validate()
        self.assertEqual(self.part.with_context(location=stock.id).qty_available, 3)
        self.assertEqual(request.line_ids.qty_returned, 1)
        self.assertEqual(order.parts_cost, 24.0)   # (3 issued - 1 returned) x 12
        order.action_done()
        self.assertEqual(request.line_ids.qty_expensed, 2)
        self.assertEqual(request.line_ids.qty_in_hand, 0)

    def test_write_off_is_expensed_at_once(self):
        order = self._order(maintenance_type="corrective")
        self.env["fahm.maint.task"].create({"order_id": order.id, "name": "Fix", "state": "done"})
        order.action_start()
        request = self._request(order, 3)
        request.action_issue()
        request.picking_id.move_ids.picked = True
        request.picking_id.with_context(skip_backorder=True).button_validate()
        line = request.line_ids
        line.qty_writeoff = 1
        with self.assertRaises(UserError):
            request.action_write_off()             # a reason is needed
        request.writeoff_reason = "Broken during fitting"
        request.action_write_off()
        self.assertEqual(line.qty_expensed, 1)
        self.assertEqual(line.qty_in_hand, 2)
        self.assertEqual(line.qty_writeoff, 0)
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            line.qty_writeoff = 3                  # only 2 left
        order.action_done()                        # the 2 left are expensed too
        self.assertEqual(line.qty_expensed, 3)

    def test_service_point_follows_reading(self):
        order = self._order()
        self.assertEqual(order.meter_reading, 4800)
        self.assertEqual(order.service_interval, 5000)     # created without one: closest to the reading
        order.meter_reading = 9400
        order._onchange_meter_reading()
        self.assertEqual(order.service_interval, 10000)

    def test_request_warehouse_and_cancel(self):
        order = self._order(maintenance_type="corrective")
        request = self._request(order, 1)
        self.assertEqual(request.warehouse_id, self.warehouse)
        self.assertEqual(order.request_count, 1)
        self.assertTrue(order.requests_pending)
        order.action_cancel()
        self.assertEqual(request.state, "cancel")
        with self.assertRaises(UserError):
            request.action_issue() if False else self.env["fahm.maint.request"].create({
                "order_id": order.id, "warehouse_id": self.warehouse.id,
                "line_ids": []}).action_submit()

    def test_asset_service_due(self):
        self.assertEqual(self.asset.next_service_meter, 5000)
        self.assertFalse(self.asset.service_due)
        self.asset.meter_reading = 5100
        self.assertTrue(self.asset.service_due)
        self.assertEqual(self.asset.meter_unit, "km")

    def test_unique_asset_and_interval(self):
        with self.assertRaises(Exception), self.env.cr.savepoint():
            self.env["fahm.maint.asset"].create({"name": "AA-1234"})
        item = self.chart.item_ids[0]
        with self.assertRaises(Exception), self.env.cr.savepoint():
            self.env["fahm.maint.pm.interval"].create({"item_id": item.id, "interval": 5000})
        with self.assertRaises(ValidationError):
            self.env["fahm.maint.pm.interval"].create({"item_id": item.id, "interval": 0})

    def test_generate_tasks_from_chart(self):
        order = self._order()
        self.assertEqual(order.meter_reading, 4800)
        order.service_interval = 5000
        order.action_generate_tasks()
        self.assertEqual(order.task_ids.mapped("name"), ["Replace: Engine oil"])
        with self.assertRaises(UserError):
            order.action_generate_tasks()          # nothing new to add
        order.service_interval = 10000
        order.action_generate_tasks()          # oil is already there, only the brakes are new
        self.assertEqual(order.task_ids.mapped("name"), ["Replace: Engine oil", "Inspect: Brakes"])

    def test_full_flow_updates_asset(self):
        order = self._order(service_interval=5000)
        corrective = self._order(maintenance_type="corrective")
        with self.assertRaises(UserError):
            corrective.action_plan()               # breakdown order: tasks are added by hand
        order.action_plan()                        # preventive: tasks come from the chart
        self.assertEqual(order.state, "planned")
        task = order.task_ids
        task.action_start()
        self.assertEqual(order.state, "in_progress")
        request = self._request(order, 2)
        with self.assertRaises(UserError):
            order.action_done()                    # task running
        task.action_done()
        with self.assertRaises(UserError):
            order.action_done()                    # request still open
        request.action_submit()
        self.assertEqual(request.state, "requested")
        request.action_issue()
        self.assertEqual(request.state, "picking")
        picking = request.picking_id
        self.assertEqual(picking.picking_type_id, self.warehouse.int_type_id)
        self.assertEqual(picking.location_id, self.warehouse.lot_stock_id)
        self.assertEqual(picking.state, "assigned")
        with self.assertRaises(UserError):
            order.action_done()                    # transfer not validated yet
        self.assertEqual(self.part.with_context(location=self.warehouse.lot_stock_id.id).qty_available, 5)
        picking.move_ids.picked = True
        picking.with_context(skip_backorder=True).button_validate()   # the store validates in Inventory
        self.assertEqual(request.state, "issued")
        self.assertTrue(request.line_ids.issued)
        self.assertEqual(self.part.with_context(location=self.warehouse.lot_stock_id.id).qty_available, 3)
        maint = request._maintenance_location()
        self.assertEqual(self.part.with_context(location=maint.id).qty_available, 2)   # with maintenance, not yet used
        self.assertEqual(request.line_ids.qty_in_hand, 2)
        self.assertEqual(order.parts_cost, 24.0)
        order.meter_reading_done = 5050
        order.action_done()
        self.assertEqual(order.state, "done")
        # nothing was returned: the two filters are an expense
        self.assertEqual(self.part.with_context(location=maint.id).qty_available, 0)
        expense = request.line_ids.move_ids
        self.assertEqual(expense.maint_move_type, "expense")
        self.assertEqual(expense.location_dest_id, self.part.property_stock_inventory)
        self.assertEqual(request.line_ids.qty_expensed, 2)
        self.assertEqual(request.line_ids.qty_in_hand, 0)
        self.assertEqual(order.parts_cost, 24.0)
        self.assertEqual(self.asset.meter_reading, 5050)
        self.assertEqual(self.asset.last_service_meter, 5000)
        self.assertEqual(self.asset.next_service_meter, 10000)
        self.assertFalse(self.asset.service_due)
        with self.assertRaises(UserError):
            request.line_ids.unlink()              # issued lines are locked
        with self.assertRaises(UserError):
            order.action_cancel()

    def test_not_enough_stock(self):
        order = self._order(maintenance_type="corrective")
        request = self._request(order, 50)
        self.assertTrue(request.has_shortage)
        self.assertEqual(request.line_ids.missing_qty, 45)
        with self.assertRaises(UserError):
            request.action_issue()
        self.assertEqual(request.state, "draft")
        self.assertFalse(request.picking_id)

    def test_technician_updates_only_own_tasks(self):
        tech_user = self.env["res.users"].create({
            "name": "Tech", "login": "maint_tech",
            "group_ids": [Command.set([self.env.ref("fahm_maintenance.group_maint_technician").id])]})
        other_user = self.env["res.users"].create({
            "name": "Other", "login": "maint_other",
            "group_ids": [Command.set([self.env.ref("fahm_maintenance.group_maint_technician").id])]})
        employee = self.env["hr.employee"].create({"name": "Tech", "user_id": tech_user.id})
        other_employee = self.env["hr.employee"].create({"name": "Other", "user_id": other_user.id})
        order = self._order(maintenance_type="corrective", task_ids=[
            Command.create({"name": "Mine", "technician_id": employee.id}),
            Command.create({"name": "Theirs", "technician_id": other_employee.id})])
        mine, theirs = order.task_ids.sorted("id")
        mine.with_user(tech_user).action_start()
        self.assertEqual(mine.state, "doing")
        self.assertEqual(order.state, "in_progress")
        with self.assertRaises(AccessError):
            theirs.with_user(tech_user).action_start()

    def test_requester_can_open_order_but_not_plan_config(self):
        user = self.env["res.users"].create({
            "name": "Requester", "login": "maint_req",
            "group_ids": [Command.set([self.env.ref("fahm_maintenance.group_maint_user").id])]})
        order = self.env["fahm.maint.order"].with_user(user).create({
            "asset_id": self.asset.id, "description": "Engine noise"})
        self.assertTrue(order.name.startswith("MNT/"))
        self.assertEqual(order.state, "draft")
        with self.assertRaises(AccessError):
            self.env["fahm.maint.category"].with_user(user).create({"name": "Nope"})
