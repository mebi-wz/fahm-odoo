from odoo import api, fields, models, _
from odoo.exceptions import ValidationError, UserError

ASSET_TO_FLEET_FUEL = {
    'diesel': 'diesel',
    'gasoline': 'gasoline',
    'hybrid': 'full_hybrid',
    'electric': 'electric',
}


class AssetRegistrationBridge(models.Model):
    _inherit = 'am.asset'

    is_machine = fields.Boolean(
        string='Is Machine Asset',
        default=False,
        tracking=True,
    )
    machine_id = fields.One2many(
        'am.asset.machine',
        'asset_id',
        string='Machine Info',
    )
    fleet_vehicle_id = fields.Many2one(
        'fleet.vehicle',
        string='Fleet Vehicle',
        readonly=True,
        copy=False,
        tracking=True,
    )
    maintenance_equipment_id = fields.Many2one(
        'maintenance.equipment',
        string='Maintenance Machine',
        readonly=True,
        copy=False,
        tracking=True,
    )

    @api.constrains('is_vehicle', 'is_machine', 'machine_id')
    def _check_machine_details_required(self):
        for rec in self:
            if rec.is_vehicle and rec.is_machine:
                raise ValidationError(
                    _("An asset cannot be both a Vehicle and a Machine at the same time.")
                )
            if rec.is_machine and not rec.machine_id:
                raise ValidationError(
                    _("Machine details are mandatory when 'Is Machine Asset' is enabled.\n"
                      "Please add machine details in the Machine Details tab.")
                )
            if rec.is_machine and len(rec.machine_id) > 1:
                raise ValidationError(_("Only one machine record is allowed per asset."))

    @api.onchange('is_vehicle')
    def _onchange_is_vehicle_exclusive(self):
        if self.is_vehicle and self.is_machine:
            self.is_machine = False

    @api.onchange('is_machine')
    def _onchange_is_machine_exclusive(self):
        if self.is_machine and self.is_vehicle:
            self.is_vehicle = False

    # ---------------------------------------------------------
    # Helpers: Resolve Fleet & Maintenance Master Records
    # ---------------------------------------------------------
    def _resolve_fleet_model(self, veh):
        """Find or create fleet.vehicle.model (+ brand/category) from am.asset.vehicle."""
        Brand = self.env['fleet.vehicle.model.brand'].sudo()
        Model = self.env['fleet.vehicle.model'].sudo()
        Category = self.env['fleet.vehicle.model.category'].sudo()

        brand_name = (
            (veh.brand or '').strip()
            or (veh.model_id.brand_name or '').strip()
            or _('Generic Fleet')
        )
        brand = Brand.search([('name', '=ilike', brand_name)], limit=1)
        if not brand:
            brand = Brand.create({'name': brand_name})

        category = False
        if veh.vehicle_type_id:
            category = Category.search([('name', '=ilike', veh.vehicle_type_id.name)], limit=1)
            if not category:
                category = Category.create({'name': veh.vehicle_type_id.name})

        model_name = (veh.model_id.name if veh.model_id else '') or self.name or _('Standard Vehicle')
        fleet_model = Model.search([
            ('name', '=ilike', model_name),
            ('brand_id', '=', brand.id),
        ], limit=1)
        if not fleet_model:
            model_vals = {
                'name': model_name,
                'brand_id': brand.id,
                'vehicle_type': 'car',
            }
            if category:
                model_vals['category_id'] = category.id
            mapped_fuel = ASSET_TO_FLEET_FUEL.get(veh.fuel_type)
            if mapped_fuel:
                model_vals['default_fuel_type'] = mapped_fuel
            fleet_model = Model.create(model_vals)
        elif category and not fleet_model.category_id:
            fleet_model.category_id = category.id
        return fleet_model, category

    def _prepare_fleet_vehicle_vals(self):
        self.ensure_one()
        veh = self.vehicle_id[:1]
        fleet_model, category = self._resolve_fleet_model(veh)
        vals = {
            'asset_id': self.id,
            'model_id': fleet_model.id,
            'license_plate': veh.plate_number or self.tag_number or False,
            'vin_sn': veh.chassis_number or self.serial_number or False,
            'acquisition_date': self.acquisition_date or fields.Date.today(),
            'car_value': self.original_cost or 0.0,
            'net_car_value': self.original_cost or 0.0,
            'location': self.branch_id.name if self.branch_id else False,
            'company_id': self.company_id.id,
        }
        if category:
            vals['category_id'] = category.id
        if veh.color:
            vals['color'] = veh.color
        if veh.seats_number:
            vals['seats'] = veh.seats_number
        mapped_fuel = ASSET_TO_FLEET_FUEL.get(veh.fuel_type)
        if mapped_fuel:
            vals['fuel_type'] = mapped_fuel
        if self.employee_id:
            partner = self.employee_id.work_contact_id or (
                self.employee_id.user_id.partner_id if self.employee_id.user_id else False
            )
            if partner:
                vals['driver_id'] = partner.id
        return vals

    def _sync_to_fleet_vehicle(self):
        FleetVehicle = self.env['fleet.vehicle'].sudo().with_context(skip_asset_sync=True)
        registered_state = self.env.ref('fleet.fleet_vehicle_state_registered', raise_if_not_found=False)
        for rec in self:
            if not rec.is_vehicle or not rec.vehicle_id:
                continue
            vals = rec._prepare_fleet_vehicle_vals()
            if rec.fleet_vehicle_id and rec.fleet_vehicle_id.exists():
                rec.fleet_vehicle_id.with_context(skip_asset_sync=True).sudo().write(vals)
            else:
                existing = FleetVehicle.search([('asset_id', '=', rec.id)], limit=1)
                if existing:
                    existing.write(vals)
                    rec.with_context(skip_asset_sync=True).sudo().write({'fleet_vehicle_id': existing.id})
                else:
                    if registered_state:
                        vals['state_id'] = registered_state.id
                    fleet_veh = FleetVehicle.create(vals)
                    rec.with_context(skip_asset_sync=True).sudo().write({'fleet_vehicle_id': fleet_veh.id})

    def _resolve_equipment_category(self, mach):
        Category = self.env['maintenance.equipment.category'].sudo()
        if mach.machine_type_id:
            if mach.machine_type_id.equipment_category_id:
                return mach.machine_type_id.equipment_category_id
            cat = Category.search([('name', '=ilike', mach.machine_type_id.name)], limit=1)
            if not cat:
                cat_vals = {'name': mach.machine_type_id.name, 'company_id': self.company_id.id}
                if mach.technician_user_id:
                    cat_vals['technician_user_id'] = mach.technician_user_id.id
                cat = Category.create(cat_vals)
            mach.machine_type_id.sudo().equipment_category_id = cat.id
            return cat
        return False

    def _get_unique_equipment_serial(self, existing_equip=False):
        self.ensure_one()
        candidate = (self.serial_number or self.tag_number or '').strip()
        if not candidate:
            return False
        Equip = self.env['maintenance.equipment'].sudo()
        domain = [('serial_no', '=', candidate)]
        if existing_equip:
            domain.append(('id', '!=', existing_equip.id))
        if Equip.search_count(domain):
            return False
        return candidate

    def _prepare_maintenance_equipment_vals(self, existing_equip=False):
        self.ensure_one()
        mach = self.machine_id[:1]
        category = self._resolve_equipment_category(mach)
        model_str = ' / '.join(p for p in [mach.manufacturer, mach.model_name] if p) or False
        vals = {
            'asset_id': self.id,
            'name': self.name,
            'model': model_str,
            'cost': self.original_cost or 0.0,
            'effective_date': self.acquisition_date or fields.Date.today(),
            'warranty_date': mach.warranty_date or False,
            'workcenter_id': mach.workcenter_id.id if mach.workcenter_id else False,
            'power_kw': mach.power_kw or 0.0,
            'rated_capacity': mach.rated_capacity or False,
            'company_id': self.company_id.id,
        }
        serial_no = self._get_unique_equipment_serial(existing_equip=existing_equip)
        if serial_no:
            vals['serial_no'] = serial_no
        if category:
            vals['category_id'] = category.id
        if mach.maintenance_team_id:
            vals['maintenance_team_id'] = mach.maintenance_team_id.id
        if mach.technician_user_id:
            vals['technician_user_id'] = mach.technician_user_id.id
        if self.employee_id:
            vals['equipment_assign_to'] = 'employee'
            vals['employee_id'] = self.employee_id.id
        else:
            vals['equipment_assign_to'] = 'other'
            vals['employee_id'] = False
        return vals

    def _sync_to_maintenance_equipment(self):
        Equip = self.env['maintenance.equipment'].sudo().with_context(skip_asset_sync=True)
        for rec in self:
            if not rec.is_machine or not rec.machine_id:
                continue
            existing = rec.maintenance_equipment_id if (
                rec.maintenance_equipment_id and rec.maintenance_equipment_id.exists()
            ) else Equip.search([('asset_id', '=', rec.id)], limit=1)
            vals = rec._prepare_maintenance_equipment_vals(existing_equip=existing)
            if existing:
                existing.with_context(skip_asset_sync=True).sudo().write(vals)
                if rec.maintenance_equipment_id != existing:
                    rec.with_context(skip_asset_sync=True).sudo().write({'maintenance_equipment_id': existing.id})
            else:
                equip = Equip.create(vals)
                rec.with_context(skip_asset_sync=True).sudo().write({'maintenance_equipment_id': equip.id})

    # ---------------------------------------------------------
    # Lifecycle Hooks
    # ---------------------------------------------------------
    def action_validate(self):
        res = super().action_validate()
        for rec in self:
            if rec.is_vehicle:
                rec._sync_to_fleet_vehicle()
            elif rec.is_machine:
                rec._sync_to_maintenance_equipment()
        return res

    def action_close(self):
        res = super().action_close()
        today = fields.Date.today()
        for rec in self:
            if rec.fleet_vehicle_id and not rec.fleet_vehicle_id.write_off_date:
                rec.fleet_vehicle_id.with_context(skip_asset_sync=True).sudo().write({'write_off_date': today})
            if rec.maintenance_equipment_id and not rec.maintenance_equipment_id.scrap_date:
                rec.maintenance_equipment_id.with_context(skip_asset_sync=True).sudo().write({'scrap_date': today})
        return res

    def write(self, vals):
        res = super().write(vals)
        if not self.env.context.get('skip_asset_sync'):
            sync_triggers = {
                'name', 'serial_number', 'tag_number', 'acquisition_date',
                'original_cost', 'branch_id', 'company_id', 'employee_id',
                'is_vehicle', 'is_machine', 'vehicle_id', 'machine_id',
            }
            if sync_triggers.intersection(vals.keys()):
                for rec in self.filtered(lambda a: a.state == 'open'):
                    if rec.is_vehicle:
                        rec._sync_to_fleet_vehicle()
                    elif rec.is_machine:
                        rec._sync_to_maintenance_equipment()
        return res

    # ---------------------------------------------------------
    # Actions & Smart Buttons
    # ---------------------------------------------------------
    def action_sync_asset_links(self):
        for rec in self:
            if rec.state != 'open':
                raise UserError(_("Please confirm the asset before syncing to Fleet / Maintenance."))
            if rec.is_vehicle:
                rec._sync_to_fleet_vehicle()
            elif rec.is_machine:
                rec._sync_to_maintenance_equipment()
        return True

    def action_view_fleet_vehicle(self):
        self.ensure_one()
        if not self.fleet_vehicle_id:
            if self.state == 'open' and self.is_vehicle:
                self._sync_to_fleet_vehicle()
            else:
                raise UserError(_("Confirm this Vehicle Asset first to open its Fleet Vehicle record."))
        return {
            'name': _('Fleet Vehicle'),
            'type': 'ir.actions.act_window',
            'res_model': 'fleet.vehicle',
            'res_id': self.fleet_vehicle_id.id,
            'view_mode': 'form',
        }

    def action_view_maintenance_equipment(self):
        self.ensure_one()
        if not self.maintenance_equipment_id:
            if self.state == 'open' and self.is_machine:
                self._sync_to_maintenance_equipment()
            else:
                raise UserError(_("Confirm this Machine Asset first to open its Maintenance record."))
        return {
            'name': _('Maintenance Machine'),
            'type': 'ir.actions.act_window',
            'res_model': 'maintenance.equipment',
            'res_id': self.maintenance_equipment_id.id,
            'view_mode': 'form',
        }


class AssetVehicleSync(models.Model):
    _inherit = 'am.asset.vehicle'

    def write(self, vals):
        res = super().write(vals)
        if not self.env.context.get('skip_asset_sync'):
            confirmed_assets = self.mapped('asset_id').filtered(lambda a: a.state == 'open')
            if confirmed_assets:
                confirmed_assets._sync_to_fleet_vehicle()
        return res
