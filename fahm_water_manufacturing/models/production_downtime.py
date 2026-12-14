from odoo import api, fields, models
from odoo.exceptions import ValidationError


class FahmDowntimeReason(models.Model):
    _name = "fahm.downtime.reason"
    _description = "Downtime Reason"
    _order = "sequence, name"

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    category = fields.Selection(
        [
            ("breakdown", "Machine Breakdown"),
            ("material", "Material Shortage"),
            ("utility", "Power / Utilities"),
            ("quality", "Quality Hold"),
            ("changeover", "Changeover / Cleaning"),
            ("manpower", "Manpower"),
            ("planned", "Planned Stop"),
            ("other", "Other"),
        ],
        required=True, default="other",
    )
    is_planned = fields.Boolean(
        string="Planned", help="Planned stops (maintenance, cleaning, breaks) can be excluded from loss reports.")

    _name_uniq = models.Constraint("unique(name)", "This downtime reason already exists.")


class FahmProductionDowntime(models.Model):
    _name = "fahm.production.downtime"
    _description = "Production Downtime"
    _inherit = ["mail.thread"]
    _order = "date_start desc, id desc"

    line_id = fields.Many2one(
        "mrp.workcenter", string="Production Line", required=True, tracking=True,
        domain="[('fahm_is_water_line', '=', True)]")
    production_id = fields.Many2one(
        "mrp.production", string="Manufacturing Order",
        domain="[('fahm_line_id', '=', line_id)]")
    shift_id = fields.Many2one("fahm.production.shift", string="Shift")
    reason_id = fields.Many2one("fahm.downtime.reason", string="Reason", required=True, tracking=True)
    category = fields.Selection(related="reason_id.category", store=True)
    is_planned = fields.Boolean(related="reason_id.is_planned", store=True)
    date_start = fields.Datetime(string="Stopped At", required=True, default=fields.Datetime.now, tracking=True)
    date_end = fields.Datetime(string="Resumed At", tracking=True)
    duration = fields.Float(
        string="Duration (h)", compute="_compute_duration", store=True,
        help="Hours stopped. Ongoing stops are counted when they are ended.")
    state = fields.Selection(
        [("ongoing", "Ongoing"), ("done", "Ended")],
        compute="_compute_state", store=True, tracking=True)
    note = fields.Text()
    user_id = fields.Many2one("res.users", string="Recorded By", default=lambda self: self.env.user)
    company_id = fields.Many2one(
        "res.company", related="line_id.company_id", store=True, readonly=True)

    @api.depends("date_start", "date_end")
    def _compute_duration(self):
        for rec in self:
            if rec.date_start and rec.date_end:
                rec.duration = (rec.date_end - rec.date_start).total_seconds() / 3600.0
            else:
                rec.duration = 0.0

    @api.depends("date_end")
    def _compute_state(self):
        for rec in self:
            rec.state = "done" if rec.date_end else "ongoing"

    @api.onchange("production_id")
    def _onchange_production_id(self):
        if self.production_id:
            self.line_id = self.production_id.fahm_line_id or self.line_id
            self.shift_id = self.production_id.fahm_shift_id or self.shift_id

    @api.constrains("date_start", "date_end", "line_id")
    def _check_dates(self):
        for rec in self:
            if rec.date_end and rec.date_end <= rec.date_start:
                raise ValidationError(self.env._("The line must resume after it stopped."))
            domain = [
                ("id", "!=", rec.id), ("line_id", "=", rec.line_id.id),
                ("date_start", "<", rec.date_end or "9999-12-31 00:00:00"),
                "|", ("date_end", "=", False), ("date_end", ">", rec.date_start),
            ]
            if self.search_count(domain):
                raise ValidationError(self.env._(
                    "%s already has a downtime record that overlaps this period.", rec.line_id.name))

    def action_end(self):
        now = fields.Datetime.now()
        for rec in self.filtered(lambda r: not r.date_end):
            rec.date_end = now
        return True


class MrpProduction(models.Model):
    _inherit = "mrp.production"

    fahm_downtime_ids = fields.One2many("fahm.production.downtime", "production_id", string="Downtime")
    fahm_downtime_hours = fields.Float(string="Downtime (h)", compute="_compute_fahm_downtime_hours")

    @api.depends("fahm_downtime_ids.duration")
    def _compute_fahm_downtime_hours(self):
        for rec in self:
            rec.fahm_downtime_hours = sum(rec.fahm_downtime_ids.mapped("duration"))

    def action_fahm_view_downtime(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Downtime"),
            "res_model": "fahm.production.downtime",
            "view_mode": "list,form",
            "domain": [("production_id", "=", self.id)],
            "context": {
                "default_production_id": self.id,
                "default_line_id": self.fahm_line_id.id,
                "default_shift_id": self.fahm_shift_id.id,
            },
        }
