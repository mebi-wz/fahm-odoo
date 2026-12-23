from odoo import fields, models
from odoo.exceptions import UserError


class DailyProduction(models.TransientModel):
    _name = "fahm.daily.production"
    _inherit = "fahm.report.period"
    _report_xmlid = "fahm_water_reports.action_report_daily_production"
    _description = "Daily Production Report"

    line_ids = fields.One2many("fahm.daily.production.line", "report_id", string="Lines")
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
        productions = self.env["mrp.production"].search([
            ("state", "=", "done"), ("company_id", "=", self.env.company.id),
            ("date_finished", ">=", start), ("date_finished", "<", end),
            ("product_id.fahm_water_type", "=", "finished_water")])
        data = {}
        for production in productions:
            row = data.setdefault(production.product_id, {"planned": 0.0, "shifts": [0.0, 0.0, 0.0], "total": 0.0})
            row["planned"] += production.product_uom_qty
            row["total"] += production.fahm_qty_produced
            if production.fahm_shift_id.id in slot:
                row["shifts"][slot[production.fahm_shift_id.id]] += production.fahm_qty_produced
        lines = []
        for product, row in sorted(data.items(), key=lambda item: item[0].display_name):
            lines.append({
                "report_id": self.id, "product_id": product.id, "planned": row["planned"],
                "shift_1": row["shifts"][0], "shift_2": row["shifts"][1], "shift_3": row["shifts"][2],
                "total": row["total"],
                "efficiency": 100.0 * row["total"] / row["planned"] if row["planned"] else 0.0,
            })
        self.line_ids.unlink()
        self.env["fahm.daily.production.line"].create([dict(vals, sequence=i) for i, vals in enumerate(lines)])
        return self._reopen()

    def _totals(self):
        planned = sum(self.line_ids.mapped("planned"))
        total = sum(self.line_ids.mapped("total"))
        return {
            "planned": planned, "total": total,
            "shifts": [sum(self.line_ids.mapped("shift_%s" % i)) for i in (1, 2, 3)],
            "efficiency": 100.0 * total / planned if planned else 0.0,
        }

    def _xlsx_table(self):
        names = self._shifts().mapped("name") + ["", "", ""]
        rows = [[line.product_id.display_name, line.uom_id.name, line.planned, line.shift_1, line.shift_2,
                 line.shift_3, line.total, line.efficiency] for line in self.line_ids]
        totals = self._totals()
        rows.append(["TOTAL", "", totals["planned"], *totals["shifts"], totals["total"], totals["efficiency"]])
        return {
            "title": "Daily Production Report",
            "subtitle": "%s to %s" % (self.date_from, self.date_to),
            "headers": ["Item", "Unit", "Planned", names[0] or "Shift 1", names[1] or "Shift 2",
                        names[2] or "Shift 3", "Total", "Efficiency (%)"],
            "rows": rows, "widths": [28, 8],
        }


class DailyProductionLine(models.TransientModel):
    _name = "fahm.daily.production.line"
    _description = "Daily Production Report Line"
    _order = "sequence, id"

    report_id = fields.Many2one("fahm.daily.production", required=True, ondelete="cascade")
    sequence = fields.Integer()
    product_id = fields.Many2one("product.product", string="Item")
    uom_id = fields.Many2one(related="product_id.uom_id", string="Unit")
    planned = fields.Float(digits="Product Unit")
    shift_1 = fields.Float(string="Shift 1", digits="Product Unit")
    shift_2 = fields.Float(string="Shift 2", digits="Product Unit")
    shift_3 = fields.Float(string="Shift 3", digits="Product Unit")
    total = fields.Float(digits="Product Unit")
    efficiency = fields.Float(string="Efficiency (%)", digits=(16, 2), aggregator="avg")
