from odoo import api, fields, models


class MaintAssetCategory(models.Model):
    _name = "fahm.maint.category"
    _description = "Asset Category"
    _order = "asset_type, name"

    name = fields.Char(required=True, translate=True)
    asset_type = fields.Selection(
        [("vehicle", "Vehicle"), ("machine", "Machine")], string="Type", required=True, default="vehicle")
    active = fields.Boolean(default=True)
    pm_chart_ids = fields.One2many("fahm.maint.pm.chart", "category_id", string="Preventive Charts")
    asset_count = fields.Integer(compute="_compute_asset_count")

    _name_type_uniq = models.Constraint(
        "unique(name, asset_type)", "This category already exists for that type of asset.")

    def _compute_asset_count(self):
        data = self.env["fahm.maint.asset"]._read_group(
            [("category_id", "in", self.ids)], ["category_id"], ["__count"])
        counts = {category.id: count for category, count in data}
        for category in self:
            category.asset_count = counts.get(category.id, 0)


class MaintAsset(models.Model):
    _name = "fahm.maint.asset"
    _description = "Maintenance Asset (Vehicle or Machine)"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "name"

    name = fields.Char(string="Plate No. / Tag", required=True, tracking=True)
    active = fields.Boolean(default=True)
    asset_type = fields.Selection(
        [("vehicle", "Vehicle"), ("machine", "Machine")], string="Type", required=True,
        default=lambda self: self.env.context.get("default_asset_type", "vehicle"), tracking=True)
    category_id = fields.Many2one(
        "fahm.maint.category", string="Category", tracking=True,
        domain="[('asset_type', '=', asset_type)]")
    make = fields.Char()
    model_name = fields.Char(string="Model")
    year = fields.Integer(string="Year")
    serial_number = fields.Char(string="Chassis / Serial No.")
    engine_info = fields.Char(string="Engine", help="Engine make, model and serial number.")
    image_1920 = fields.Image()
    department_id = fields.Many2one("hr.department", string="Department")
    responsible_id = fields.Many2one(
        "res.users", string="Driver / Operator",
        domain=lambda self: [("share", "=", False)])
    location = fields.Char(help="Where the asset normally is (site, yard, production hall...).")
    company_id = fields.Many2one("res.company", default=lambda self: self.env.company, required=True)
    note = fields.Text()

    meter_unit = fields.Selection(
        [("km", "km"), ("h", "h")], compute="_compute_meter_unit", string="Unit")
    meter_reading = fields.Float(
        string="Current Reading", tracking=True,
        help="Odometer (km) for a vehicle, working hours for a machine.")
    last_service_meter = fields.Float(
        string="Last Service At", tracking=True,
        help="Reading at the last preventive service.")
    next_service_meter = fields.Float(
        string="Next Service At", compute="_compute_next_service", store=True,
        help="Next service point of the preventive chart after the last service.")
    meter_to_service = fields.Float(string="Left to Next Service", compute="_compute_next_service", store=True)
    service_due = fields.Boolean(string="Service Due", compute="_compute_next_service", store=True)

    order_ids = fields.One2many("fahm.maint.order", "asset_id", string="Maintenance Orders")
    order_count = fields.Integer(compute="_compute_order_count", string="Orders")
    open_order_count = fields.Integer(compute="_compute_order_count")
    in_maintenance = fields.Boolean(compute="_compute_order_count", string="In Maintenance", store=True)

    _name_company_uniq = models.Constraint(
        "unique(name, company_id)", "An asset with this plate number / tag already exists.")

    @api.depends("asset_type")
    def _compute_meter_unit(self):
        for asset in self:
            asset.meter_unit = "km" if asset.asset_type == "vehicle" else "h"

    @api.depends("meter_reading", "last_service_meter", "category_id.pm_chart_ids.item_ids.interval_ids.interval")
    def _compute_next_service(self):
        for asset in self:
            points = sorted(set(asset.category_id.pm_chart_ids.item_ids.interval_ids.mapped("interval")))
            upcoming = [p for p in points if p > asset.last_service_meter]
            nxt = upcoming[0] if upcoming else 0.0
            asset.next_service_meter = nxt
            asset.meter_to_service = nxt - asset.meter_reading if nxt else 0.0
            asset.service_due = bool(nxt) and asset.meter_reading >= nxt

    @api.depends("order_ids.state")
    def _compute_order_count(self):
        data = self.env["fahm.maint.order"]._read_group(
            [("asset_id", "in", self.ids)], ["asset_id", "state"], ["__count"])
        total, open_ = {}, {}
        for asset, state, count in data:
            total[asset.id] = total.get(asset.id, 0) + count
            if state in ("planned", "in_progress"):
                open_[asset.id] = open_.get(asset.id, 0) + count
        for asset in self:
            asset.order_count = total.get(asset.id, 0)
            asset.open_order_count = open_.get(asset.id, 0)
            asset.in_maintenance = bool(open_.get(asset.id))

    @api.onchange("asset_type")
    def _onchange_asset_type(self):
        if self.category_id and self.category_id.asset_type != self.asset_type:
            self.category_id = False

    def action_view_orders(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Maintenance - %s", self.display_name),
            "res_model": "fahm.maint.order",
            "view_mode": "list,form",
            "domain": [("asset_id", "=", self.id)],
            "context": {"default_asset_id": self.id},
        }

    def action_new_order(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": "fahm.maint.order",
            "view_mode": "form",
            "context": {"default_asset_id": self.id},
        }
