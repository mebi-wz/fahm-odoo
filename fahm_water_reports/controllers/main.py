import io

import xlsxwriter

from odoo import http
from odoo.http import request

REPORT_MODELS = ("fahm.stock.summary", "fahm.reject.report", "fahm.daily.production")


class PlantReportController(http.Controller):

    @http.route("/fahm/report/xlsx/<string:model>/<int:record_id>", type="http", auth="user")
    def report_xlsx(self, model, record_id):
        if model not in REPORT_MODELS:
            return request.not_found()
        record = request.env[model].browse(record_id).exists()
        if not record:
            return request.not_found()
        table = record._xlsx_table()
        output = io.BytesIO()
        book = xlsxwriter.Workbook(output, {"in_memory": True})
        sheet = book.add_worksheet("Report")
        title = book.add_format({"bold": True, "font_size": 14})
        head = book.add_format({"bold": True, "bg_color": "#1F3F7A", "font_color": "#FFFFFF", "border": 1,
                                "align": "center", "valign": "vcenter", "text_wrap": True})
        group = book.add_format({"bold": True, "bg_color": "#DCE6F5", "border": 1})
        cell = book.add_format({"border": 1})
        num = book.add_format({"border": 1, "num_format": "#,##0.##"})
        red = book.add_format({"border": 1, "num_format": "#,##0.##", "font_color": "#C00000", "bold": True})
        headers = table["headers"]
        sheet.write(0, 0, table["title"], title)
        sheet.write(1, 0, table["subtitle"])
        for col, text in enumerate(headers):
            sheet.write(3, col, text, head)
        sheet.set_row(3, 32)
        widths = table.get("widths", [])
        for col in range(len(headers)):
            sheet.set_column(col, col, widths[col] if col < len(widths) else 14)
        row = 4
        for item in table["rows"]:
            if isinstance(item, tuple) and item[0] == "group":
                sheet.merge_range(row, 0, row, len(headers) - 1, item[1], group)
            else:
                for col, value in enumerate(item):
                    if isinstance(value, tuple):          # (number, "red") highlighted value
                        sheet.write_number(row, col, value[0], red)
                    elif isinstance(value, (int, float)):
                        sheet.write_number(row, col, value, num)
                    else:
                        sheet.write(row, col, value or "", cell)
            row += 1
        book.close()
        filename = "%s_%s.xlsx" % (model.replace(".", "_"), record_id)
        return request.make_response(output.getvalue(), headers=[
            ("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
            ("Content-Disposition", 'attachment; filename="%s"' % filename)])
