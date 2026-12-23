from odoo import fields, models
from odoo.exceptions import UserError

COLUMNS = [
    ("beginning", "Beginning Balance"),
    ("received", "Received"),
    ("produced", "Received from Production"),
    ("issued_production", "Issued to Production"),
    ("sold", "Sold / Issued to Others"),
    ("reject", "Reject"),
    ("promotion", "Promotion"),
    ("adjustment", "Count Adjustment"),
    ("other", "Other"),
    ("ending", "Ending Balance"),
]


_KEYS = [key for key, _label in COLUMNS if key != "ending"]


class StockSummaryWizard(models.TransientModel):
    _name = "fahm.stock.summary"
    _inherit = "fahm.report.period"
    _report_xmlid = "fahm_water_reports.action_report_stock_summary"
    _description = "Stock Movement Summary"

    period = fields.Selection(default="week")
    date_from = fields.Date(default=lambda self: self._period_dates("week")[0])
    date_to = fields.Date(default=lambda self: self._period_dates("week")[1])
    warehouse_id = fields.Many2one(
        "stock.warehouse", string="Warehouse", required=True,
        default=lambda self: self.env["stock.warehouse"].search(
            [("company_id", "=", self.env.company.id)], limit=1))
    category_ids = fields.Many2many("product.category", string="Product Categories",
                                    help="Leave empty for every category.")
    show_all = fields.Boolean(string="Show Products Without Movement")
    line_ids = fields.One2many("fahm.stock.summary.line", "summary_id", string="Lines")

    def _compute_buckets(self):
        """{product_id: {column: qty}} of the warehouse between the two dates."""
        self.ensure_one()
        start, end = self._bounds()
        view = self.warehouse_id.view_location_id
        self.env.flush_all()
        cr = self.env.cr
        cr.execute("""
            SELECT sml.product_id,
                   (sml.date < %(start)s) AS before_period,
                   (dst.parent_path LIKE %(like)s) AS dest_inside,
                   src.usage AS src_usage,
                   dst.usage AS dst_usage,
                   COALESCE(dst.fahm_is_promotion, FALSE) AS dst_promotion,
                   (sm.scrap_id IS NOT NULL) AS is_scrap,
                   SUM(sml.quantity_product_uom) AS qty
              FROM stock_move_line sml
              JOIN stock_move sm ON sm.id = sml.move_id
              JOIN stock_location src ON src.id = sml.location_id
              JOIN stock_location dst ON dst.id = sml.location_dest_id
             WHERE sml.state = 'done'
               AND sml.date < %(end)s
               AND (src.parent_path LIKE %(like)s) <> (dst.parent_path LIKE %(like)s)
          GROUP BY 1, 2, 3, 4, 5, 6, 7
        """, {"start": start, "end": end, "like": view.parent_path + "%"})
        data = {}
        for product_id, before, inside, src_usage, dst_usage, promo, scrap, qty in cr.fetchall():
            row = data.setdefault(product_id, dict.fromkeys(_KEYS, 0.0))
            sign = 1 if inside else -1
            if before:
                row["beginning"] += sign * qty
                continue
            if inside:                                  # goods come in
                if src_usage == "production":
                    key = "produced"
                elif src_usage == "inventory":
                    key = "adjustment"
                elif src_usage in ("supplier", "customer"):
                    key = "received"
                else:
                    key = "other"
            else:                                       # goods go out
                if dst_usage == "production":
                    key = "issued_production"
                elif scrap:
                    key = "reject"
                elif promo:
                    key = "promotion"
                elif dst_usage == "inventory":
                    key = "adjustment"
                elif dst_usage == "customer":
                    key = "sold"
                else:
                    key = "other"
            row[key] += sign * qty
        return data

    def action_compute(self):
        self.ensure_one()
        if self.date_from > self.date_to:
            raise UserError(self.env._("The start date is after the end date."))
        data = self._compute_buckets()
        domain = [("is_storable", "=", True)]
        if self.category_ids:
            domain.append(("categ_id", "child_of", self.category_ids.ids))
        products = self.env["product.product"].search(domain)
        lines = []
        for product in products:
            row = data.get(product.id, {})
            vals = {key: row.get(key, 0.0) for key in _KEYS}
            # outgoing movements are counted negative: show them as positive quantities
            for key in ("issued_production", "sold", "reject", "promotion"):
                vals[key] = -vals[key]
            if not self.show_all and not any(vals.values()):
                continue
            vals["ending"] = (vals["beginning"] + vals["received"] + vals["produced"] - vals["issued_production"]
                              - vals["sold"] - vals["reject"] - vals["promotion"] + vals["adjustment"]
                              + vals["other"])
            lines.append((product, vals))
        lines.sort(key=lambda item: (item[0].categ_id.complete_name or "", item[0].display_name))
        self.line_ids.unlink()
        self.env["fahm.stock.summary.line"].create([
            dict(vals, summary_id=self.id, product_id=product.id, sequence=index)
            for index, (product, vals) in enumerate(lines)])
        return self._reopen()

    def _xlsx_table(self):
        rows, category = [], None
        for line in self.line_ids:
            if line.category_id != category:
                category = line.category_id
                rows.append(("group", category.complete_name or ""))
            rows.append([line.product_id.display_name, line.uom_id.name] + [line[key] for key, _l in COLUMNS])
        return {
            "title": "Stock Movement Summary - %s" % self.warehouse_id.name,
            "subtitle": "%s to %s" % (self.date_from, self.date_to),
            "headers": ["Item", "Unit"] + [label for _key, label in COLUMNS],
            "rows": rows, "widths": [34, 8],
        }


class StockSummaryLine(models.TransientModel):
    _name = "fahm.stock.summary.line"
    _description = "Stock Movement Summary Line"
    _order = "sequence, id"

    summary_id = fields.Many2one("fahm.stock.summary", required=True, ondelete="cascade")
    sequence = fields.Integer()
    product_id = fields.Many2one("product.product", string="Item", readonly=True)
    category_id = fields.Many2one(related="product_id.categ_id", string="Category")
    uom_id = fields.Many2one(related="product_id.uom_id", string="Unit")
    beginning = fields.Float(string="Beginning Balance", digits="Product Unit")
    received = fields.Float(string="Received", digits="Product Unit")
    produced = fields.Float(string="From Production", digits="Product Unit")
    issued_production = fields.Float(string="Issued to Production", digits="Product Unit")
    sold = fields.Float(string="Sold / Issued to Others", digits="Product Unit")
    reject = fields.Float(string="Reject", digits="Product Unit")
    promotion = fields.Float(string="Promotion", digits="Product Unit")
    adjustment = fields.Float(string="Count Adjustment", digits="Product Unit")
    other = fields.Float(string="Other", digits="Product Unit")
    ending = fields.Float(string="Ending Balance", digits="Product Unit")
