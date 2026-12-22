from odoo import fields, models


class LocalPurchaseRequisition(models.Model):
    _inherit = "local.purchase.requisition"

    fahm_maint_request_id = fields.Many2one(
        "fahm.maint.request", string="Maintenance Material Request", readonly=True, copy=False,
        index=True, ondelete="set null", groups="fahm_maintenance.group_maint_user")
