from odoo.tests import TransactionCase, tagged


def fill_inspection(inspection, passing=True):
    """Answer every question of an OCA inspection, inside or outside the limits."""
    for line in inspection.inspection_lines:
        if line.question_type == "qualitative":
            values = line.possible_ql_values.filtered(lambda v: v.ok == passing)
            line.qualitative_value = values[:1]
        else:
            value = (line.min_value + line.max_value) / 2 if passing else line.max_value + 100
            line.quantitative_value = value


@tagged("post_install", "-at_install")
class TestWaterQuality(TransactionCase):

    def test_tests_per_stage(self):
        Inspection = self.env["qc.inspection"]
        for stage in ("raw_water", "treated_water", "finished_product"):
            test = Inspection._fahm_default_test(stage)
            self.assertTrue(test, stage)
            self.assertTrue(test.test_lines, stage)

    def test_inspection_pass_and_fail(self):
        inspection = self.env["qc.inspection"]._fahm_create("treated_water")
        self.assertEqual(inspection.state, "ready")
        fill_inspection(inspection, passing=True)
        inspection.action_confirm()
        self.assertEqual(inspection.fahm_result, "passed")
        failing = self.env["qc.inspection"]._fahm_create("finished_product")
        fill_inspection(failing, passing=False)
        failing.action_confirm()
        self.assertEqual(failing.fahm_result, "pending")
        failing.action_approve()
        self.assertEqual(failing.fahm_result, "failed")

    def test_raw_water_from_source(self):
        source = self.env["fahm.water.source"].create({"name": "QA Borehole", "code": "QA-BH"})
        inspection = self.env["qc.inspection"].browse(source.action_new_raw_water_inspection()["res_id"])
        self.assertEqual(inspection.fahm_stage, "raw_water")
        self.assertEqual(inspection.source_id, source)

    def test_certificate_renders(self):
        inspection = self.env["qc.inspection"]._fahm_create("finished_product")
        fill_inspection(inspection)
        inspection.action_confirm()
        html = self.env["ir.actions.report"]._render_qweb_html(
            "fahm_water_manufacturing.report_fahm_qc_certificate", inspection.ids)[0]
        self.assertIn(b"Certificate of Analysis", html)
