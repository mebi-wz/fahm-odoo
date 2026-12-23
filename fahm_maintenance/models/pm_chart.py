from markupsafe import Markup, escape

from odoo import api, fields, models
from odoo.exceptions import ValidationError

ACTION_STYLES = {
    "R": ("Replace", "#dc3545", "#fff2f2"),
    "I": ("Inspect", "#0d6efd", "#f0f5ff"),
    "A": ("Adjust", "#fd7e14", "#fff8f0"),
    "C": ("Clean", "#198754", "#f0fff4"),
}
MATRIX_CSS = """<style>
.pmx-scroll{overflow-x:auto;border:1px solid #d0daea;border-radius:10px;box-shadow:0 4px 14px rgba(0,0,0,.06)}
.pmx{width:100%;border-collapse:collapse;font-size:12.5px;min-width:600px}
.pmx thead th{background:#1a3354;color:#fff;padding:9px 8px;text-align:center;white-space:nowrap;border-right:1px solid #2a4a74}
.pmx thead th.pmx-l{text-align:left;padding-left:14px}
.pmx thead th.pmx-near{background:#198754}
.pmx thead th.pmx-sel{background:#0d6efd}
.pmx tbody tr:nth-child(even){background:#f5f8ff}
.pmx tbody tr:hover{background:#e3ecff}
.pmx tbody td{padding:8px;text-align:center;border-bottom:1px solid #e4eaf5;border-right:1px solid #e4eaf5}
.pmx tbody td.pmx-d{text-align:left;font-weight:600;color:#1a3354;padding-left:14px}
.pmx tbody td.pmx-i{text-align:left;color:#6c757d;font-size:11.5px;font-style:italic}
.pmx tbody td.pmx-sel{background:#dbeafe}
.pmx-b{display:inline-block;min-width:28px;padding:2px 9px;border-radius:20px;font-weight:700;border:1px solid}
.pmx-leg{display:flex;flex-wrap:wrap;gap:14px;align-items:center;font-size:12px;padding:0 0 10px}
.pmx-dot{display:inline-block;width:12px;height:12px;border-radius:3px;margin-right:4px;vertical-align:middle}
</style>"""


class MaintPmChart(models.Model):
    _name = "fahm.maint.pm.chart"
    _description = "Preventive Maintenance Chart"
    _order = "name"

    name = fields.Char(required=True, default=lambda self: self.env._("Preventive Maintenance Chart"))
    category_id = fields.Many2one(
        "fahm.maint.category", string="Asset Category", required=True, ondelete="cascade", index=True)
    asset_type = fields.Selection(related="category_id.asset_type")
    item_ids = fields.One2many("fahm.maint.pm.item", "chart_id", string="Maintenance Items")
    note = fields.Text()
    chart_html = fields.Html(compute="_compute_chart_html", sanitize=False)

    @api.depends("item_ids.description", "item_ids.instruction", "item_ids.interval_ids.interval",
                 "item_ids.interval_ids.action", "category_id.asset_type")
    def _compute_chart_html(self):
        for chart in self:
            unit = "km" if chart.category_id.asset_type == "vehicle" else "h"
            chart.chart_html = _render_matrix(chart, unit)

    _category_uniq = models.Constraint(
        "unique(category_id)", "A preventive maintenance chart already exists for this category.")

    def get_intervals(self):
        """Service points (km or hours) used anywhere in the chart, ascending."""
        self.ensure_one()
        return sorted(set(self.item_ids.interval_ids.mapped("interval")))

    def nearest_interval(self, reading):
        """The service point closest to a meter reading (0 when the chart is empty)."""
        points = self.get_intervals()
        if not points:
            return 0
        return min(points, key=lambda p: (abs(p - reading), p))


class MaintPmItem(models.Model):
    _name = "fahm.maint.pm.item"
    _description = "Preventive Maintenance Item"
    _order = "sequence, id"

    chart_id = fields.Many2one("fahm.maint.pm.chart", required=True, ondelete="cascade", index=True)
    sequence = fields.Integer(default=10)
    description = fields.Char(string="Item", required=True, help="E.g. Engine oil and filter.")
    instruction = fields.Char(help="How to do it, specification, torque, grade...")
    interval_ids = fields.One2many("fahm.maint.pm.interval", "item_id", string="Service Points")
    intervals_summary = fields.Char(compute="_compute_intervals_summary", string="Summary")

    @api.depends("interval_ids.interval", "interval_ids.action")
    def _compute_intervals_summary(self):
        for item in self:
            item.intervals_summary = ", ".join(
                "%s %s" % (line.interval, line.action)
                for line in item.interval_ids.sorted("interval"))


class MaintPmInterval(models.Model):
    _name = "fahm.maint.pm.interval"
    _description = "Preventive Maintenance Service Point"
    _order = "interval"

    item_id = fields.Many2one("fahm.maint.pm.item", required=True, ondelete="cascade", index=True)
    chart_id = fields.Many2one(related="item_id.chart_id", store=True)
    item_name = fields.Char(related="item_id.description", string="Item")
    instruction = fields.Char(related="item_id.instruction")
    interval = fields.Integer(
        string="At (km / hours)", required=True, help="Service point, e.g. 5000, 10000, 15000...")
    action = fields.Selection(
        [("I", "Inspect"), ("A", "Adjust"), ("C", "Clean"), ("R", "Replace")],
        required=True, default="I")

    _item_interval_uniq = models.Constraint(
        "unique(item_id, interval)", "This item already has an action at that service point.")

    @api.constrains("interval")
    def _check_interval(self):
        for line in self:
            if line.interval <= 0:
                raise ValidationError(self.env._("The service point must be greater than zero."))


def _render_matrix(chart, unit="", selected=0, nearest=0):
    """HTML grid of a chart: one row per item, one column per service point, coloured action letters."""
    points = chart.get_intervals()
    if not points:
        return Markup('<div class="alert alert-warning">%s</div>') % chart.env._(
            "This preventive chart has no service points yet.")
    legend = "".join(
        '<span><span class="pmx-b" style="color:%s;background:%s;border-color:%s">%s</span> %s</span>'
        % (fg, bg, fg, code, label) for code, (label, fg, bg) in ACTION_STYLES.items())
    legend += ('<span><span class="pmx-dot" style="background:#198754"></span>%s</span>'
               '<span><span class="pmx-dot" style="background:#0d6efd"></span>%s</span>') % (
        chart.env._("Closest to the current reading"), chart.env._("Selected service point"))
    head = '<th class="pmx-l">%s</th><th class="pmx-l">%s</th>' % (
        escape(chart.env._("Item")), escape(chart.env._("Instruction")))
    for point in points:
        css = " pmx-sel" if point == selected else (" pmx-near" if point == nearest else "")
        head += '<th class="%s">%s</th>' % (css.strip(), escape("{:,} {}".format(point, unit).strip()))
    rows = ""
    for item in chart.item_ids:
        by_point = {line.interval: line.action for line in item.interval_ids}
        cells = ""
        for point in points:
            code = by_point.get(point)
            cell_css = ' class="pmx-sel"' if point == selected else ""
            if code:
                _label, fg, bg = ACTION_STYLES[code]
                cells += '<td%s><span class="pmx-b" style="color:%s;background:%s;border-color:%s">%s</span></td>' % (
                    cell_css, fg, bg, fg, code)
            else:
                cells += '<td%s><span style="color:#adb5bd">&mdash;</span></td>' % cell_css
        rows += '<tr><td class="pmx-d">%s</td><td class="pmx-i">%s</td>%s</tr>' % (
            escape(item.description or ""), escape(item.instruction or ""), cells)
    return Markup(MATRIX_CSS) + Markup(
        '<div class="pmx-leg">%s</div><div class="pmx-scroll"><table class="pmx">'
        '<thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>') % (Markup(legend), Markup(head), Markup(rows))
