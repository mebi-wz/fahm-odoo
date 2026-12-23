from datetime import datetime, time, timedelta

import pytz

from odoo import api, fields, models


class FahmReportPeriod(models.AbstractModel):
    """Period selection, printing and Excel export shared by the plant reports."""
    _name = "fahm.report.period"
    _description = "Plant report period"

    _report_xmlid = None        # the QWeb report action of the wizard

    period = fields.Selection(
        [("day", "Daily"), ("week", "Weekly"), ("month", "Monthly"), ("custom", "Custom")],
        default="day", required=True)
    date_from = fields.Date(required=True, default=lambda self: fields.Date.context_today(self))
    date_to = fields.Date(required=True, default=lambda self: fields.Date.context_today(self))

    @api.model
    def _period_dates(self, period, today=None):
        today = today or fields.Date.context_today(self)
        if period == "day":
            return today, today
        if period == "week":
            start = today - timedelta(days=today.weekday())
            return start, start + timedelta(days=6)
        if period == "month":
            start = today.replace(day=1)
            nxt = (start + timedelta(days=32)).replace(day=1)
            return start, nxt - timedelta(days=1)
        return today, today

    @api.onchange("period")
    def _onchange_period(self):
        if self.period != "custom":
            self.date_from, self.date_to = self._period_dates(self.period)

    def _bounds(self):
        """Start (included) and end (excluded) of the period in UTC, from the user's days."""
        tz = pytz.timezone(self.env.user.tz or "UTC")

        def utc(day):
            return tz.localize(datetime.combine(day, time.min)).astimezone(pytz.utc).replace(tzinfo=None)

        return utc(self.date_from), utc(self.date_to + timedelta(days=1))

    def _reopen(self):
        return {"type": "ir.actions.act_window", "res_model": self._name, "res_id": self.id,
                "view_mode": "form", "target": "current"}

    def action_compute(self):
        raise NotImplementedError

    def _ensure_computed(self):
        if not self._lines():
            self.action_compute()

    def _lines(self):
        return self.line_ids

    def action_print(self):
        self.ensure_one()
        self._ensure_computed()
        return self.env.ref(self._report_xmlid).report_action(self)

    def action_export_xlsx(self):
        self.ensure_one()
        self._ensure_computed()
        return {"type": "ir.actions.act_url", "target": "self",
                "url": "/fahm/report/xlsx/%s/%s" % (self._name, self.id)}

    def _xlsx_table(self):
        """{'title', 'subtitle', 'headers', 'rows'}: a row is a list of cells or ('group', text)."""
        raise NotImplementedError
