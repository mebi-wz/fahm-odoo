from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged("post_install", "-at_install")
class TestMaintenancePurchaseRequest(TransactionCase):

    def _machine(self):
        major = self.env["am.asset.category"].create({"name": "PR Test"})
        branch = self.env["account.analytic.account"].search([], limit=1) or self.env["account.analytic.account"].create({
            "name": "Main", "plan_id": self.env["account.analytic.plan"].create({"name": "Branches"}).id})
        machine_type = self.env["am.asset.machine_type"].create({"name": "Press"})
        return self.env["am.asset"].create({
            "name": "PR-TEST-1", "major_category_id": major.id, "branch_id": branch.id, "is_machine": True,
            "machine_id": [(0, 0, {"machine_type_id": machine_type.id})]})

    def test_purchase_request_for_missing_materials(self):
        warehouse = self.env["stock.warehouse"].search([("company_id", "=", self.env.company.id)], limit=1)
        asset = self._machine()
        order = self.env["fahm.maint.order"].create({"machine_id": asset.machine_id.id, "maintenance_type": "corrective"})
        part = self.env["product.product"].create({
            "name": "Hydraulic hose", "type": "consu", "is_storable": True, "is_spare_part": True,
            "standard_price": 30.0, "default_code": "HOSE-1",
            "categ_id": (self.env["product.category"].search([], limit=1)
                         or self.env["product.category"].create({"name": "All"})).id})
        self.env["stock.quant"]._update_available_quantity(part, warehouse.lot_stock_id, 2)
        request = self.env["fahm.maint.request"].create({
            "order_id": order.id, "warehouse_id": warehouse.id,
            "line_ids": [Command.create({"product_id": part.id, "quantity": 5})]})
        self.assertTrue(request.has_shortage)
        action = request.action_create_purchase_request()
        purchase = self.env["local.purchase.requisition"].browse(action["res_id"])
        self.assertEqual(purchase.fahm_maint_request_id, request)
        self.assertEqual(purchase.line_ids.quantity, 3)             # 5 needed - 2 in stock
        self.assertEqual(request.purchase_request_count, 1)
        request.action_create_purchase_request()                    # refreshes the draft, no duplicate
        self.assertEqual(request.purchase_request_count, 1)
        # once the goods arrive the transfer can be created
        self.env["stock.quant"]._update_available_quantity(part, warehouse.lot_stock_id, 3)
        request.invalidate_recordset()
        request.action_issue()
        self.assertEqual(request.state, "picking")
        with self.assertRaises(UserError):
            request.action_create_purchase_request()
