from odoo import fields, models
from odoo.exceptions import UserError
from odoo.tools.float_utils import float_compare

# Groups allowed to work with local purchase requisitions (see procurement_local_purchase access rules).
PURCHASE_GROUPS = ",".join([
    "procurement_store_requisition.group_store_requisition_user",
    "procurement_store_requisition.group_store_requisition_verifier",
    "procurement_store_requisition.group_store_requisition_budget_manager",
    "procurement_local_purchase.group_local_purchase_dept_manager",
    "procurement_local_purchase.group_local_purchase_pr_manager",
    "procurement_local_purchase.group_local_purchase_ceo",
])


class MaintRequest(models.Model):
    _inherit = "fahm.maint.request"

    purchase_request_ids = fields.One2many(
        "local.purchase.requisition", "fahm_maint_request_id", string="Purchase Requests", groups=PURCHASE_GROUPS)
    # counted as superuser so maintenance staff without purchase access still see the number
    purchase_request_count = fields.Integer(compute="_compute_purchase_request_count")
    can_purchase = fields.Boolean(compute="_compute_can_purchase")

    def _compute_purchase_request_count(self):
        counts = dict(self.env["local.purchase.requisition"].sudo()._read_group(
            [("fahm_maint_request_id", "in", self.ids)], ["fahm_maint_request_id"], ["__count"]))
        for request in self:
            request.purchase_request_count = counts.get(request, 0)

    def _compute_can_purchase(self):
        allowed = self.env.su or any(self.env.user.has_group(g) for g in PURCHASE_GROUPS.split(","))
        for request in self:
            request.can_purchase = allowed

    def action_create_purchase_request(self):
        self.ensure_one()
        if not self.can_purchase:
            raise UserError(self.env._(
                "You need the 'Store Requisition: Requester' role to create purchase requests."))
        if self.state not in ("draft", "requested"):
            raise UserError(self.env._("A purchase request can only be created for an open material request."))
        line_vals = []
        for line in self.line_ids.filtered("is_short"):
            product = line.product_id
            # purchase requisitions work in the product's own unit
            if float_compare(line.missing_qty, 0.0, precision_digits=4) <= 0:
                continue
            line_vals.append({
                "product_id": product.id,
                "description": product.display_name,
                "quantity": line.missing_qty,
                "product_uom_id": product.uom_id.id,
                "unit_price": product.standard_price,
            })
        if not line_vals:
            raise UserError(self.env._("All requested materials are available in stock."))
        open_pr = self.purchase_request_ids.filtered(lambda p: p.state == "draft")[:1]
        if open_pr:
            open_pr.line_ids.unlink()   # refresh the draft instead of creating a duplicate
            open_pr.write({"line_ids": [fields.Command.create(v) for v in line_vals]})
            purchase_request = open_pr
        else:
            employee = self.requested_by_id.employee_id
            purchase_request = self.env["local.purchase.requisition"].create({
                "requested_by": self.requested_by_id.id,
                "department_id": employee.department_id.id if employee else False,
                "company_id": self.company_id.id,
                "fahm_maint_request_id": self.id,
                "purpose": self.env._(
                    "Spare parts not in stock for maintenance %(order)s of %(asset)s (material request %(req)s).",
                    order=self.order_id.name, asset=self.asset_id.display_name, req=self.name),
                "line_ids": [fields.Command.create(v) for v in line_vals],
            })
        self.message_post(body=self.env._(
            "Purchase request %s created for the materials missing in stock.", purchase_request.name))
        return {
            "type": "ir.actions.act_window", "res_model": "local.purchase.requisition",
            "res_id": purchase_request.id, "view_mode": "form", "target": "current"}

    def action_view_purchase_requests(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window", "name": self.env._("Purchase Requests"),
            "res_model": "local.purchase.requisition", "view_mode": "list,form",
            "domain": [("id", "in", self.purchase_request_ids.ids)], "context": {"create": False}}
