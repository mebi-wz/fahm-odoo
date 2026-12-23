from odoo import Command, api, fields, models
from odoo.exceptions import UserError, ValidationError

from .pm_chart import _render_matrix


class MaintOrder(models.Model):
    _name = "fahm.maint.order"
    _description = "Maintenance Order"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "priority desc, request_date desc, id desc"

    name = fields.Char(string="Reference", default="New", copy=False, readonly=True, tracking=True)
    asset_type = fields.Selection(
        [("vehicle", "Vehicle"), ("machine", "Machine")], string="Asset Type", required=True, tracking=True,
        default=lambda self: self.env.context.get("default_asset_type", "vehicle"))
    vehicle_id = fields.Many2one(
        "am.asset.vehicle", string="Vehicle", tracking=True, index=True, ondelete="restrict",
        domain="[('asset_id.company_id', 'in', (company_id, False))]")
    machine_id = fields.Many2one(
        "am.asset.machine", string="Machine", tracking=True, index=True, ondelete="restrict",
        domain="[('asset_id.company_id', 'in', (company_id, False))]")
    asset_id = fields.Many2one(
        "am.asset", string="Asset", compute="_compute_asset_id", store=True, precompute=True, index=True,
        help="The asset record of the selected vehicle or machine.")
    category_id = fields.Many2one(related="asset_id.maint_category_id", store=True, string="Category")
    meter_unit = fields.Selection(related="asset_id.maint_meter_unit")
    maintenance_type = fields.Selection(
        [("corrective", "Breakdown / Repair"), ("preventive", "Preventive Service")],
        string="Type", required=True, default="corrective", tracking=True)
    priority = fields.Selection(
        [("0", "Normal"), ("1", "High"), ("2", "Urgent")], default="0", tracking=True)
    state = fields.Selection(
        [("draft", "Requested"), ("planned", "Planned"), ("in_progress", "In Progress"),
         ("done", "Done"), ("cancel", "Cancelled")],
        default="draft", required=True, copy=False, tracking=True, index=True)

    description = fields.Text(string="Problem / Work Requested", tracking=True)
    requested_by_id = fields.Many2one(
        "res.users", string="Requested By", default=lambda self: self.env.user, tracking=True)
    request_date = fields.Datetime(string="Requested On", default=fields.Datetime.now, required=True)
    date_start = fields.Datetime(string="Started On", readonly=True, copy=False)
    date_done = fields.Datetime(string="Completed On", readonly=True, copy=False)
    downtime_hours = fields.Float(
        string="Downtime (h)", compute="_compute_downtime_hours", store=True,
        help="Hours between the request and the completion: the time the asset was waiting or being repaired.")
    company_id = fields.Many2one("res.company", default=lambda self: self.env.company, required=True)

    meter_reading = fields.Float(
        string="Reading", tracking=True, help="Odometer (km) or working hours when the order is opened.")
    meter_reading_done = fields.Float(string="Reading at Completion")
    service_interval = fields.Integer(
        string="Service Point", help="Preventive chart service point (km / hours) this order carries out.")
    resolution = fields.Text(string="Work Done / Findings")

    task_ids = fields.One2many("fahm.maint.task", "order_id", string="Tasks", copy=True)
    request_ids = fields.One2many("fahm.maint.request", "order_id", string="Material Requests", copy=False)
    part_ids = fields.One2many("fahm.maint.part", "order_id", string="Materials", copy=False)
    request_count = fields.Integer(compute="_compute_totals")
    # preventive maintenance chart of the asset's category
    pm_chart_id = fields.Many2one(
        "fahm.maint.pm.chart", string="Preventive Chart", compute="_compute_pm_chart_id", store=True,
        readonly=False, precompute=True, domain="[('asset_type', '=', asset_type)]",
        help="Taken from the asset's category; choose another chart if the category has none.")
    pm_item_ids = fields.Many2many("fahm.maint.pm.item", compute="_compute_pm_chart", string="Chart Items")
    pm_chart_html = fields.Html(compute="_compute_pm_chart_html", sanitize=False)
    pm_line_ids = fields.Many2many(
        "fahm.maint.pm.interval", compute="_compute_pm_chart", string="To Do at this Service Point")
    task_count = fields.Integer(compute="_compute_totals")
    planned_hours = fields.Float(compute="_compute_hours", store=True, string="Planned Hours")
    hours_spent = fields.Float(compute="_compute_hours", store=True, string="Hours Spent")
    parts_cost = fields.Monetary(
        compute="_compute_parts_cost", store=True, string="Parts Cost", currency_field="currency_id",
        help="Cost of the materials issued and not returned: it is an expense once the order is completed.")
    currency_id = fields.Many2one(related="company_id.currency_id")
    all_tasks_done = fields.Boolean(compute="_compute_totals")
    requests_pending = fields.Boolean(compute="_compute_totals")

    @api.depends("asset_type", "vehicle_id.asset_id", "machine_id.asset_id")
    def _compute_asset_id(self):
        for order in self:
            order.asset_id = (order.vehicle_id if order.asset_type == "vehicle" else order.machine_id).asset_id

    @api.constrains("asset_type", "vehicle_id", "machine_id")
    def _check_vehicle_or_machine(self):
        for order in self:
            if order.asset_type == "vehicle" and not order.vehicle_id:
                raise ValidationError(self.env._("Select the vehicle to maintain."))
            if order.asset_type == "machine" and not order.machine_id:
                raise ValidationError(self.env._("Select the machine to maintain."))

    @api.depends("asset_id.maint_category_id")
    def _compute_pm_chart_id(self):
        for order in self:
            order.pm_chart_id = order.asset_id.maint_category_id.pm_chart_ids[:1]

    @api.depends("pm_chart_id.item_ids", "service_interval", "maintenance_type")
    def _compute_pm_chart(self):
        for order in self:
            chart = order.pm_chart_id
            order.pm_item_ids = chart.item_ids
            order.pm_line_ids = chart.item_ids.interval_ids.filtered(
                lambda l: l.interval == order.service_interval) if order.service_interval else False

    @api.depends("pm_chart_id", "service_interval", "meter_reading", "meter_unit",
                 "pm_chart_id.item_ids.interval_ids.interval", "pm_chart_id.item_ids.interval_ids.action")
    def _compute_pm_chart_html(self):
        for order in self:
            chart = order.pm_chart_id
            if not order.asset_id or not chart:
                order.pm_chart_html = False
            else:
                order.pm_chart_html = _render_matrix(
                    chart, order.meter_unit or "", order.service_interval,
                    chart.nearest_interval(order.meter_reading or order.asset_id.maint_meter_reading))

    @api.depends("part_ids.net_cost")
    def _compute_parts_cost(self):
        for order in self:
            order.parts_cost = sum(order.part_ids.mapped("net_cost"))

    @api.depends("task_ids.planned_hours", "task_ids.hours_spent")
    def _compute_hours(self):
        for order in self:
            order.planned_hours = sum(order.task_ids.mapped("planned_hours"))
            order.hours_spent = sum(order.task_ids.mapped("hours_spent"))

    @api.depends("task_ids.state", "request_ids.state")
    def _compute_totals(self):
        for order in self:
            order.task_count = len(order.task_ids)
            order.all_tasks_done = all(t.state == "done" for t in order.task_ids)
            order.request_count = len(order.request_ids)
            order.requests_pending = any(r.state in ("draft", "requested", "picking") for r in order.request_ids)

    @api.depends("request_date", "date_done")
    def _compute_downtime_hours(self):
        for order in self:
            if order.request_date and order.date_done:
                order.downtime_hours = (order.date_done - order.request_date).total_seconds() / 3600.0
            else:
                order.downtime_hours = 0.0

    @api.onchange("asset_type")
    def _onchange_asset_type(self):
        if self.asset_type == "vehicle":
            self.machine_id = False
        else:
            self.vehicle_id = False

    @api.onchange("vehicle_id", "machine_id")
    def _onchange_vehicle_machine(self):
        asset = (self.vehicle_id if self.asset_type == "vehicle" else self.machine_id).asset_id
        if asset:
            self.meter_reading = asset.maint_meter_reading
            if asset.maint_service_due and self.maintenance_type == "corrective" and not self.description:
                self.maintenance_type = "preventive"
            self.service_interval = self._default_service_interval()

    @api.onchange("meter_reading")
    def _onchange_meter_reading(self):
        """The service point follows the reading: the chart point closest to it."""
        if self.maintenance_type == "preventive" and self.pm_chart_id and self.state in ("draft", "planned"):
            self.service_interval = self.pm_chart_id.nearest_interval(self.meter_reading)

    @api.onchange("service_interval")
    def _onchange_service_interval(self):
        """Another service point: swap the untouched chart tasks for the ones of that point."""
        if self.maintenance_type != "preventive" or not self.service_interval or self.state not in ("draft", "planned"):
            return
        chart = self.pm_chart_id
        if not chart:
            return
        labels = dict(self.env["fahm.maint.pm.interval"]._fields["action"].selection)
        keep = self.task_ids.filtered(lambda t: not t.pm_item_id or t.state != "todo")
        kept_items = keep.pm_item_id
        commands = [Command.set(keep.ids)]
        for item in chart.item_ids:
            line = item.interval_ids.filtered(lambda l: l.interval == self.service_interval)[:1]
            if line and item not in kept_items:
                commands.append(Command.create({
                    "pm_item_id": item.id, "sequence": item.sequence, "instruction": item.instruction,
                    "name": "%s: %s" % (labels[line.action], item.description)}))
        self.task_ids = commands

    @api.onchange("maintenance_type")
    def _onchange_maintenance_type(self):
        self.service_interval = self._default_service_interval() if self.maintenance_type == "preventive" else 0

    def _default_service_interval(self):
        """The chart point closest to the reading, so the two always agree."""
        chart = self.pm_chart_id or self.asset_id.maint_category_id.pm_chart_ids[:1]
        if not chart:
            return 0
        return chart.nearest_interval(self.meter_reading or self.asset_id.maint_meter_reading)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("name", "New") == "New":
                vals["name"] = self.env["ir.sequence"].next_by_code("fahm.maint.order") or "New"
            if vals.get("machine_id") and not vals.get("vehicle_id") and "asset_type" not in vals:
                vals["asset_type"] = "machine"
            if "meter_reading" not in vals:
                asset_type = vals.get("asset_type", self.env.context.get("default_asset_type", "vehicle"))
                record = self.env["am.asset.machine" if asset_type == "machine" else "am.asset.vehicle"].browse(
                    vals.get("machine_id" if asset_type == "machine" else "vehicle_id"))
                vals["meter_reading"] = record.asset_id.maint_meter_reading
        orders = super().create(vals_list)
        for order in orders.filtered(lambda o: o.maintenance_type == "preventive" and not o.service_interval):
            order.service_interval = order.pm_chart_id.nearest_interval(order.meter_reading) if order.pm_chart_id else 0
        orders._notify_managers()
        return orders

    # ------------------------------------------------------------------ notifications
    def _notify_managers(self):
        """A new request waits for approval: give every manager a to-do."""
        group = self.env.ref("fahm_maintenance.group_maint_manager")
        managers = self.env["res.users"].search([("group_ids", "in", group.id)]) - self.env.user
        for order in self.filtered(lambda o: o.state == "draft"):
            for user in managers.filtered(lambda u: order.company_id in u.company_ids):
                order.activity_schedule(
                    "mail.mail_activity_data_todo", user_id=user.id,
                    summary=self.env._("Maintenance request to approve"),
                    note=self.env._("%(name)s for %(asset)s was requested by %(user)s.",
                                    name=order.name, asset=order.asset_id.display_name,
                                    user=order.requested_by_id.name or self.env.user.name))

    def _notify_requester(self, text, close_todos=False):
        if close_todos:
            self.activity_feedback(["mail.mail_activity_data_todo"])
        for order in self:
            requester = order.requested_by_id
            order.message_post(
                body=text % order.name, subtype_xmlid="mail.mt_comment",
                partner_ids=requester.partner_id.ids if requester and requester != self.env.user else [])

    # ------------------------------------------------------------------ workflow
    def action_plan(self):
        for order in self:
            if order.state != "draft":
                continue
            order._auto_generate_tasks()
            if not order.task_ids:
                raise UserError(self.env._("Add at least one task to %s before planning it.", order.name))
            order.state = "planned"
            order._notify_requester(self.env._("Your maintenance request %s was approved and planned."), close_todos=True)
        return True

    def action_start(self):
        for order in self.filtered(lambda o: o.state in ("draft", "planned")):
            order._auto_generate_tasks()
            if not order.task_ids:
                raise UserError(self.env._("Add at least one task to %s before starting it.", order.name))
            order.write({"state": "in_progress", "date_start": fields.Datetime.now()})
        return True

    def action_done(self):
        for order in self:
            if order.state not in ("planned", "in_progress"):
                continue
            if not order.all_tasks_done:
                raise UserError(self.env._("Finish all the tasks of %s first.", order.name))
            if order.requests_pending:
                raise UserError(self.env._(
                    "Some material requests of %s are not issued yet. Issue, reject or cancel them first.",
                    order.name))
            if any(order.part_ids.mapped("qty_pending_return")):
                raise UserError(self.env._(
                    "A return transfer of %s is not validated yet. The store must receive it first.", order.name))
            order.request_ids._expense_unreturned()
            order.write({"state": "done", "date_done": fields.Datetime.now()})
            order._update_asset_after_service()
            order._notify_requester(self.env._("Maintenance order %s is completed."))
        return True

    def action_cancel(self):
        for order in self:
            if order.state == "done":
                raise UserError(self.env._("A completed order cannot be cancelled."))
            if any(r.state == "issued" for r in order.request_ids):
                raise UserError(self.env._(
                    "Materials were already issued for %s, so it cannot be cancelled.", order.name))
        self.request_ids.filtered(lambda r: r.state in ("draft", "requested", "picking")).action_cancel()
        self.write({"state": "cancel"})
        self._notify_requester(self.env._("Maintenance order %s was cancelled."), close_todos=True)
        return True

    def action_draft(self):
        self.filtered(lambda o: o.state == "cancel").write({"state": "draft"})
        return True

    def _update_asset_after_service(self):
        for order in self:
            asset = order.asset_id.sudo()
            reading = order.meter_reading_done or order.meter_reading
            vals = {}
            if reading and reading > asset.maint_meter_reading:
                vals["maint_meter_reading"] = reading
            if order.maintenance_type == "preventive":
                vals["maint_last_service"] = order.service_interval or reading or asset.maint_meter_reading
            if vals:
                asset.write(vals)

    # ------------------------------------------------------------------ preventive tasks
    def _auto_generate_tasks(self):
        """A preventive order without tasks gets the chart's tasks for its service point."""
        for order in self.filtered(lambda o: o.maintenance_type == "preventive" and not o.task_ids):
            if order.pm_chart_id:
                order.action_generate_tasks()

    def action_generate_tasks(self):
        """Create one task per chart item that has an action at the selected service point."""
        for order in self:
            chart = order.pm_chart_id
            if not chart:
                raise UserError(self.env._(
                    "Choose a preventive maintenance chart for %s first.", order.name))
            interval = order.service_interval or chart.nearest_interval(order.meter_reading)
            if not interval:
                raise UserError(self.env._("The preventive chart has no service points yet."))
            order.service_interval = interval
            existing = order.task_ids.pm_item_id
            action_labels = dict(self.env["fahm.maint.pm.interval"]._fields["action"].selection)
            vals_list = []
            for item in chart.item_ids:
                line = item.interval_ids.filtered(lambda l: l.interval == interval)[:1]
                if not line or item in existing:
                    continue
                vals_list.append({
                    "order_id": order.id,
                    "pm_item_id": item.id,
                    "name": "%s: %s" % (action_labels[line.action], item.description),
                    "instruction": item.instruction,
                    "sequence": item.sequence,
                })
            if not vals_list:
                raise UserError(self.env._(
                    "Nothing to add: the chart has no (new) actions at %s.", interval))
            self.env["fahm.maint.task"].create(vals_list)
        return True

    # ------------------------------------------------------------------ material requests
    def action_new_request(self):
        self.ensure_one()
        if self.state in ("done", "cancel"):
            raise UserError(self.env._("%s is closed: no more materials can be requested.", self.name))
        return {
            "type": "ir.actions.act_window", "name": self.env._("Material Request"),
            "res_model": "fahm.maint.request", "view_mode": "form",
            "context": {"default_order_id": self.id}}

    def action_view_requests(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window", "name": self.env._("Material Requests"),
            "res_model": "fahm.maint.request", "view_mode": "list,form",
            "domain": [("order_id", "=", self.id)], "context": {"default_order_id": self.id}}

    def action_open_chart(self):
        self.ensure_one()
        if not self.pm_chart_id:
            raise UserError(self.env._("There is no preventive maintenance chart for this asset category."))
        return {
            "type": "ir.actions.act_window", "res_model": "fahm.maint.pm.chart",
            "res_id": self.pm_chart_id.id, "view_mode": "form"}

    def action_view_asset(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": "am.asset",
            "res_id": self.asset_id.id,
            "view_mode": "form",
        }
