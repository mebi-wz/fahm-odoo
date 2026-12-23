from odoo import api, fields, models


class MaintAssetDetail(models.AbstractModel):
    """What maintenance shows on the vehicle and machine records of the Asset module."""
    _name = "fahm.maint.asset.detail"
    _description = "Maintenance data of a vehicle or machine"

    maint_order_count = fields.Integer(compute="_compute_maint_order_count", string="Maintenance Orders")

    def _maint_order_field(self):
        return "vehicle_id" if self._name == "am.asset.vehicle" else "machine_id"

    def _compute_maint_order_count(self):
        field = self._maint_order_field()
        data = self.env["fahm.maint.order"].sudo()._read_group(
            [(field, "in", self.ids)], [field], ["__count"])
        counts = {record.id: count for record, count in data}
        for record in self:
            record.maint_order_count = counts.get(record.id, 0)

    def action_view_maint_orders(self):
        self.ensure_one()
        field = self._maint_order_field()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Maintenance - %s", self.display_name),
            "res_model": "fahm.maint.order",
            "view_mode": "list,form",
            "domain": [(field, "=", self.id)],
            "context": {"default_" + field: self.id,
                        "default_asset_type": "vehicle" if field == "vehicle_id" else "machine"},
        }

    def action_new_maint_order(self):
        self.ensure_one()
        field = self._maint_order_field()
        return {
            "type": "ir.actions.act_window",
            "res_model": "fahm.maint.order",
            "view_mode": "form",
            "context": {"default_" + field: self.id,
                        "default_asset_type": "vehicle" if field == "vehicle_id" else "machine"},
        }

    def action_open_asset(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "res_model": "am.asset",
                "res_id": self.asset_id.id, "view_mode": "form"}


class AmAssetVehicle(models.Model):
    _name = "am.asset.vehicle"
    _inherit = ["am.asset.vehicle", "fahm.maint.asset.detail"]
    maint_category_id = fields.Many2one(
        related="asset_id.maint_category_id", string="Maintenance Category", readonly=False,
        domain="[('asset_type', '=', 'vehicle')]")
    maint_meter_reading = fields.Float(related="asset_id.maint_meter_reading", string="Current Reading")
    maint_meter_unit = fields.Selection(related="asset_id.maint_meter_unit", string="Unit")
    maint_last_service = fields.Float(related="asset_id.maint_last_service", string="Last Service At")
    maint_next_service = fields.Float(related="asset_id.maint_next_service", string="Next Service At")
    maint_service_due = fields.Boolean(related="asset_id.maint_service_due", string="Service Due")
    maint_in_maintenance = fields.Boolean(related="asset_id.maint_in_maintenance", string="In Maintenance")
    _rec_names_search = ["plate_number", "tag_number", "asset_id"]

    @api.depends("plate_number", "asset_id.name")
    def _compute_display_name(self):
        for vehicle in self:
            name = vehicle.asset_id.sudo().name
            plate = vehicle.plate_number
            vehicle.display_name = "%s - %s" % (plate, name) if plate and name and plate != name else plate or name or ""


class AmAssetMachine(models.Model):
    _name = "am.asset.machine"
    _inherit = ["am.asset.machine", "fahm.maint.asset.detail"]
    maint_category_id = fields.Many2one(
        related="asset_id.maint_category_id", string="Maintenance Category", readonly=False,
        domain="[('asset_type', '=', 'machine')]")
    maint_meter_reading = fields.Float(related="asset_id.maint_meter_reading", string="Current Reading")
    maint_meter_unit = fields.Selection(related="asset_id.maint_meter_unit", string="Unit")
    maint_last_service = fields.Float(related="asset_id.maint_last_service", string="Last Service At")
    maint_next_service = fields.Float(related="asset_id.maint_next_service", string="Next Service At")
    maint_service_due = fields.Boolean(related="asset_id.maint_service_due", string="Service Due")
    maint_in_maintenance = fields.Boolean(related="asset_id.maint_in_maintenance", string="In Maintenance")
    _rec_names_search = ["name", "tag_number", "serial_number"]

    @api.depends("name", "tag_number")
    def _compute_display_name(self):
        for machine in self:
            name = machine.name or ""
            machine.display_name = "%s - %s" % (machine.tag_number, name) if machine.tag_number else name
