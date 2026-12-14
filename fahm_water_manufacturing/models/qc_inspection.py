"""Water plant layer on the OCA quality engine (quality_control_oca / _stock_oca)."""

from odoo import api, fields, models

WATER_STAGES = [
    ("raw_water", "Raw Water"),
    ("treated_water", "Treated Water"),
    ("finished_product", "Finished Product"),
]


class QcTest(models.Model):
    _inherit = "qc.test"

    fahm_stage = fields.Selection(
        WATER_STAGES, string="Water Stage",
        help="Water plant stage this test is used for. The first active test of a stage is "
             "used by default for new inspections of that stage.",
    )


class QcInspection(models.Model):
    _inherit = "qc.inspection"

    fahm_stage = fields.Selection(WATER_STAGES, string="Water Stage", index=True)
    source_id = fields.Many2one("fahm.water.source", string="Water Source")
    sampling_point = fields.Char(
        help="Where the sample was taken, e.g. after RO, after ozonation, filler bowl.")
    production_id = fields.Many2one(
        "mrp.production", string="Manufacturing Order", index=True, readonly=True)
    treatment_id = fields.Many2one(
        "fahm.water.treatment", string="Treatment Batch", index=True, readonly=True)
    fahm_result = fields.Selection(
        [("pending", "Pending"), ("passed", "Passed"), ("failed", "Failed")],
        string="Water QC Result", compute="_compute_fahm_result", store=True,
        help="Passed: quality success. Failed: quality failed. Everything else "
             "(draft, ready, waiting supervisor approval) is pending.",
    )

    @api.depends("state")
    def _compute_fahm_result(self):
        for inspection in self:
            inspection.fahm_result = {"success": "passed", "failed": "failed"}.get(
                inspection.state, "pending")

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("production_id") and not vals.get("company_id"):
                vals["company_id"] = self.env["mrp.production"].browse(vals["production_id"]).company_id.id
        return super().create(vals_list)

    @api.model
    def _fahm_default_test(self, stage):
        return self.env["qc.test"].search([("fahm_stage", "=", stage)], order="id", limit=1)

    @api.model
    def _fahm_create(self, stage, test=None, obj=None, **vals):
        """Create a water inspection ready to be filled in.

        :param stage: one of WATER_STAGES
        :param test: qc.test to use (default: the stage's test)
        :param obj: record the inspection is about (product or lot) for OCA's reference field
        """
        test = test or self._fahm_default_test(stage)
        inspection = self.create(dict(
            vals,
            fahm_stage=stage,
            test=test.id,
            object_id=f"{obj._name},{obj.id}" if obj else False,
            state="ready" if test else "draft",
        ))
        if test:
            inspection.inspection_lines = inspection._prepare_inspection_lines(test)
        return inspection

    def _fahm_notify_inspectors(self):
        """Give quality control users a to-do for new inspections."""
        group = self.env.ref("quality_control_oca.group_quality_control_user", raise_if_not_found=False)
        if not group:
            return
        for inspection in self:
            users = group.user_ids.filtered(
                lambda u: not u.share and (not inspection.company_id or inspection.company_id in u.company_ids))
            for user in users[:5]:
                inspection.sudo().activity_schedule(
                    "mail.mail_activity_data_todo", user_id=user.id,
                    summary=self.env._("Perform inspection %s", inspection.name))
