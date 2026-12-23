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
        data = self.env["am.asset"]._read_group(
            [("maint_category_id", "in", self.ids)], ["maint_category_id"], ["__count"])
        counts = {category.id: count for category, count in data}
        for category in self:
            category.asset_count = counts.get(category.id, 0)


class MaintAsset(models.Model):
    """Vehicles and machines are the assets of the Asset module (am.asset); this adds what maintenance needs."""
    _inherit = "am.asset"

    maint_asset_type = fields.Selection(
        [("vehicle", "Vehicle"), ("machine", "Machine")], string="Maintenance Type",
        compute="_compute_maint_asset_type", store=True,
        help="Only vehicles and machines are maintained.")
    maint_category_id = fields.Many2one(
        "fahm.maint.category", string="Maintenance Category", tracking=True,
        compute="_compute_maint_category_id", store=True, readonly=False,
        domain="[('asset_type', '=', maint_asset_type)]",
        help="Decides the preventive maintenance chart of the asset. Taken from the vehicle / machine type "
             "when the type has a category; you can choose another one.")
    maint_meter_unit = fields.Selection(
        [("km", "km"), ("h", "h")], compute="_compute_maint_asset_type", string="Unit")
    maint_meter_reading = fields.Float(
        string="Current Reading", tracking=True,
        help="Odometer (km) for a vehicle, working hours for a machine.")
    maint_last_service = fields.Float(
        string="Last Service At", tracking=True, help="Reading at the last preventive service.")
    maint_next_service = fields.Float(
        string="Next Service At", compute="_compute_next_service", store=True,
        help="Next service point of the preventive chart after the last service.")
    maint_meter_to_service = fields.Float(
        string="Left to Next Service", compute="_compute_next_service", store=True)
    maint_service_due = fields.Boolean(string="Service Due", compute="_compute_next_service", store=True)

    maint_order_ids = fields.One2many("fahm.maint.order", "asset_id", string="Maintenance Orders")
    maint_order_count = fields.Integer(compute="_compute_maint_order_count", string="Orders", compute_sudo=True)
    maint_in_maintenance = fields.Boolean(
        compute="_compute_maint_order_count", string="In Maintenance", store=True, compute_sudo=True)

    @api.depends("is_vehicle", "is_machine")
    def _compute_maint_asset_type(self):
        for asset in self:
            asset.maint_asset_type = "vehicle" if asset.is_vehicle else "machine" if asset.is_machine else False
            asset.maint_meter_unit = "km" if asset.is_vehicle else "h" if asset.is_machine else False

    @api.depends("maint_meter_reading", "maint_last_service",
                 "maint_category_id.pm_chart_ids.item_ids.interval_ids.interval")
    def _compute_next_service(self):
        for asset in self:
            points = sorted(set(asset.maint_category_id.pm_chart_ids.item_ids.interval_ids.mapped("interval")))
            upcoming = [p for p in points if p > asset.maint_last_service]
            nxt = upcoming[0] if upcoming else 0.0
            asset.maint_next_service = nxt
            asset.maint_meter_to_service = nxt - asset.maint_meter_reading if nxt else 0.0
            asset.maint_service_due = bool(nxt) and asset.maint_meter_reading >= nxt

    @api.depends("vehicle_id.vehicle_type_id.maint_category_id", "machine_id.machine_type_id.maint_category_id",
                 "maint_asset_type")
    def _compute_maint_category_id(self):
        for asset in self:
            category = (asset.vehicle_id[:1].vehicle_type_id.maint_category_id if asset.is_vehicle
                        else asset.machine_id[:1].machine_type_id.maint_category_id if asset.is_machine
                        else self.env["fahm.maint.category"])
            current = asset.maint_category_id
            if category:
                asset.maint_category_id = category
            elif current and current.asset_type != asset.maint_asset_type:
                asset.maint_category_id = False
            else:
                asset.maint_category_id = current

    @api.depends("maint_order_ids.state")
    def _compute_maint_order_count(self):
        data = self.env["fahm.maint.order"].sudo()._read_group(
            [("asset_id", "in", self.ids)], ["asset_id", "state"], ["__count"])
        total, open_ = {}, {}
        for asset, state, count in data:
            total[asset.id] = total.get(asset.id, 0) + count
            if state in ("planned", "in_progress"):
                open_[asset.id] = open_.get(asset.id, 0) + count
        for asset in self:
            asset.maint_order_count = total.get(asset.id, 0)
            asset.maint_in_maintenance = bool(open_.get(asset.id))

    @api.onchange("is_vehicle", "is_machine")
    def _onchange_maint_asset_type(self):
        if self.maint_category_id and self.maint_category_id.asset_type != (
                "vehicle" if self.is_vehicle else "machine"):
            self.maint_category_id = False

    def action_view_maint_orders(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Maintenance - %s", self.display_name),
            "res_model": "fahm.maint.order",
            "view_mode": "list,form",
            "domain": [("asset_id", "=", self.id)],
        }

    def action_new_maint_order(self):
        self.ensure_one()
        field, asset_type = ("vehicle_id", "vehicle") if self.is_vehicle else ("machine_id", "machine")
        detail = self.vehicle_id[:1] if self.is_vehicle else self.machine_id[:1]
        return {
            "type": "ir.actions.act_window",
            "res_model": "fahm.maint.order",
            "view_mode": "form",
            "context": {"default_asset_type": asset_type, "default_" + field: detail.id},
        }


class AssetVehicleType(models.Model):
    _inherit = "am.asset.vehicle_type"

    maint_category_id = fields.Many2one(
        "fahm.maint.category", string="Maintenance Category", domain=[("asset_type", "=", "vehicle")],
        help="Vehicles of this type get this category, so their preventive maintenance chart is found automatically.")

    def write(self, vals):
        res = super().write(vals)
        if "maint_category_id" in vals:
            self.env["am.asset.vehicle"].search([("vehicle_type_id", "in", self.ids)]).asset_id._compute_maint_category_id()
        return res


class AssetMachineType(models.Model):
    _inherit = "am.asset.machine_type"

    maint_category_id = fields.Many2one(
        "fahm.maint.category", string="Maintenance Category", domain=[("asset_type", "=", "machine")],
        help="Machines of this type get this category, so their preventive maintenance chart is found automatically.")

    def write(self, vals):
        res = super().write(vals)
        if "maint_category_id" in vals:
            self.env["am.asset.machine"].search([("machine_type_id", "in", self.ids)]).asset_id._compute_maint_category_id()
        return res
