from odoo import api, fields, models


class LocalPurchaseRequisition(models.Model):
    _inherit = "local.purchase.requisition"

    fahm_material_request_id = fields.Many2one(
        "fahm.material.request", string="Production Material Request", readonly=True, copy=False,
        index=True, groups="mrp.group_mrp_user,stock.group_stock_user")
    fahm_production_id = fields.Many2one(
        related="fahm_material_request_id.production_id", string="Manufacturing Order",
        groups="mrp.group_mrp_user")
    fahm_warehouse_id = fields.Many2one(
        "stock.warehouse", string="Receive Into Warehouse",
        compute="_compute_fahm_warehouse_id", compute_sudo=True, store=True,
        help="Warehouse whose store needs these materials for production: purchase orders "
             "created from this request are received there.")

    @api.depends("fahm_material_request_id.issue_warehouse_id", "fahm_material_request_id.warehouse_id")
    def _compute_fahm_warehouse_id(self):
        for requisition in self:
            request = requisition.fahm_material_request_id
            requisition.fahm_warehouse_id = request.issue_warehouse_id or request.warehouse_id

    def action_create_po(self):
        action = super().action_create_po()
        if self.fahm_warehouse_id and isinstance(action, dict):
            context = dict(action.get("context") or {})
            context["default_picking_type_id"] = self.fahm_warehouse_id.in_type_id.id
            action["context"] = context
        return action

    # the order number as plain text, for procurement staff without manufacturing access
    fahm_source_reference = fields.Char(
        string="Manufacturing Order No.", compute="_compute_fahm_source_reference", compute_sudo=True)

    @api.depends("fahm_material_request_id")
    def _compute_fahm_source_reference(self):
        for requisition in self:
            requisition.fahm_source_reference = (
                requisition.fahm_material_request_id.production_id.name or False)
