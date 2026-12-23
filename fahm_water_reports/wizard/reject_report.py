from odoo import fields, models
from odoo.exceptions import UserError

# materials of the Daily Reject Report, in the order of the paper sheet
MATERIAL_TYPES = [
    ("preform", "Preform"), ("bottle", "Empty Bottle"), ("jar", "Jar"), ("cap", "Cap"),
    ("label", "Label"), ("shrink_film", "Polysheet"), ("handle", "Handle"), ("carton", "Carton"),
]
MATERIAL_LABELS = dict(MATERIAL_TYPES)


class RejectReport(models.TransientModel):
    _name = "fahm.reject.report"
    _inherit = "fahm.report.period"
    _report_xmlid = "fahm_water_reports.action_report_reject"
    _description = "Daily Reject Report"

    line_ids = fields.One2many("fahm.reject.report.line", "report_id", string="Lines")
    shift_note = fields.Char(compute="_compute_shift_note")

    def _shifts(self):
        return self.env["fahm.production.shift"].search([], order="sequence, id", limit=3)

    def _compute_shift_note(self):
        names = self._shifts().mapped("name")
        note = ", ".join("Shift %s = %s" % (i, name) for i, name in enumerate(names, start=1))
        for report in self:
            report.shift_note = note

    def action_compute(self):
        self.ensure_one()
        if self.date_from > self.date_to:
            raise UserError(self.env._("The start date is after the end date."))
        start, end = self._bounds()
        shifts = self._shifts()
        slot = {shift.id: index for index, shift in enumerate(shifts)}
        self.env.flush_all()
        self.env.cr.execute("""
            WITH moves AS (
                SELECT sm.raw_material_production_id AS mo_id, sm.product_id,
                       (sm.scrap_id IS NOT NULL) AS is_reject,
                       SUM(sml.quantity_product_uom) AS qty
                  FROM stock_move sm
                  JOIN stock_move_line sml ON sml.move_id = sm.id
                 WHERE sm.state = 'done' AND sm.raw_material_production_id IS NOT NULL
              GROUP BY 1, 2, 3
            )
            SELECT mo.product_id AS sku_id, moves.product_id AS material_id, mo.fahm_shift_id,
                   SUM(CASE WHEN moves.is_reject THEN moves.qty ELSE 0 END) AS rejected,
                   SUM(CASE WHEN NOT moves.is_reject THEN moves.qty ELSE 0 END) AS consumed
              FROM moves
              JOIN mrp_production mo ON mo.id = moves.mo_id
              JOIN product_product pp ON pp.id = moves.product_id
              JOIN product_template pt ON pt.id = pp.product_tmpl_id
             WHERE mo.state = 'done' AND mo.company_id = %s
               AND mo.date_finished >= %s AND mo.date_finished < %s
               AND pt.fahm_water_type IN %s
          GROUP BY 1, 2, 3
        """, (self.env.company.id, start, end, tuple(key for key, _l in MATERIAL_TYPES)))
        data = {}
        for sku_id, material_id, shift_id, rejected, consumed in self.env.cr.fetchall():
            row = data.setdefault((sku_id, material_id), {"shifts": [0.0, 0.0, 0.0], "other": 0.0,
                                                          "reject": 0.0, "consumed": 0.0})
            if shift_id in slot:
                row["shifts"][slot[shift_id]] += rejected
            row["reject"] += rejected
            row["consumed"] += consumed
        products = self.env["product.product"].browse({pid for key in data for pid in key})
        products.mapped("display_name")
        order = {key: index for index, (key, _l) in enumerate(MATERIAL_TYPES)}
        lines = []
        for (sku_id, material_id), row in data.items():
            sku, material = products.browse(sku_id), products.browse(material_id)
            used = row["consumed"] + row["reject"]
            lines.append({
                "report_id": self.id, "material_type": material.fahm_water_type, "sku_id": sku_id,
                "material_id": material_id, "standard": material.fahm_reject_standard,
                "reject_1": row["shifts"][0], "reject_2": row["shifts"][1], "reject_3": row["shifts"][2],
                "reject_total": row["reject"], "consumption": row["consumed"],
                "defect": 100.0 * row["reject"] / used if used else 0.0,
                "_sort": (order.get(material.fahm_water_type, 99), sku.display_name, material.display_name),
            })
        lines.sort(key=lambda vals: vals.pop("_sort"))
        self.line_ids.unlink()
        self.env["fahm.reject.report.line"].create([dict(vals, sequence=i) for i, vals in enumerate(lines)])
        return self._reopen()

    def _xlsx_table(self):
        shifts = self._shifts().mapped("name") + ["", "", ""]
        rows, material_type = [], None
        for line in self.line_ids:
            if line.material_type != material_type:
                material_type = line.material_type
                rows.append(("group", MATERIAL_LABELS.get(material_type, material_type or "")))
            defect = (line.defect, "red") if line.over_standard else line.defect
            rows.append([line.sku_id.display_name, line.material_id.display_name, line.uom_id.name,
                         line.standard, line.reject_1, line.reject_2, line.reject_3, line.reject_total,
                         line.consumption, defect])
        return {
            "title": "Daily Reject Report",
            "subtitle": "%s to %s" % (self.date_from, self.date_to),
            "headers": ["SKU", "Material", "Unit", "Standard %", "Reject " + (shifts[0] or "Shift 1"),
                        "Reject " + (shifts[1] or "Shift 2"), "Reject " + (shifts[2] or "Shift 3"),
                        "Total Reject", "Consumption", "Defect %"],
            "rows": rows, "widths": [24, 28, 8],
        }


class RejectReportLine(models.TransientModel):
    _name = "fahm.reject.report.line"
    _description = "Daily Reject Report Line"
    _order = "sequence, id"

    report_id = fields.Many2one("fahm.reject.report", required=True, ondelete="cascade")
    sequence = fields.Integer()
    material_type = fields.Selection(MATERIAL_TYPES, string="Material Type")
    sku_id = fields.Many2one("product.product", string="SKU")
    material_id = fields.Many2one("product.product", string="Material")
    uom_id = fields.Many2one(related="material_id.uom_id", string="Unit")
    standard = fields.Float(string="Standard (%)", digits=(16, 2))
    reject_1 = fields.Float(string="Shift 1", digits="Product Unit")
    reject_2 = fields.Float(string="Shift 2", digits="Product Unit")
    reject_3 = fields.Float(string="Shift 3", digits="Product Unit")
    reject_total = fields.Float(string="Total Reject", digits="Product Unit")
    consumption = fields.Float(digits="Product Unit")
    defect = fields.Float(string="Defect (%)", digits=(16, 2))
    over_standard = fields.Boolean(compute="_compute_over_standard")

    def _compute_over_standard(self):
        for line in self:
            line.over_standard = bool(line.standard) and line.defect > line.standard
