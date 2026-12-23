from odoo import api, fields, models, _
from odoo.exceptions import UserError


class AssetMachineType(models.Model):
    _name = 'am.asset.machine_type'
    _description = 'Machine Type'
    _order = 'name'

    name = fields.Char(string='Machine Type', required=True)
    code = fields.Char(string='Code')
    equipment_category_id = fields.Many2one(
        'maintenance.equipment.category',
        string='Maintenance Category',
        help='Maintenance Equipment Category automatically linked when syncing machines of this type.',
    )
    company_id = fields.Many2one(
        'res.company',
        string='Company',
        default=lambda self: self.env.company.id,
        index=True,
    )


class AssetMachine(models.Model):
    _name = 'am.asset.machine'
    _description = 'Asset Machine Details'
    _order = 'id desc'

    asset_id = fields.Many2one(
        'am.asset',
        string='Asset',
        required=True,
        readonly=True,
        ondelete='cascade',
        help='Source Asset record for this machine.',
    )
    name = fields.Char(related='asset_id.name', string='Machine Name', store=True, readonly=True)
    tag_number = fields.Char(related='asset_id.tag_number', string='Tag Number', store=True, readonly=True)
    serial_number = fields.Char(related='asset_id.serial_number', string='Serial Number', readonly=False)
    machine_type_id = fields.Many2one('am.asset.machine_type', string='Machine Type', required=True)
    manufacturer = fields.Char(string='Manufacturer')
    model_name = fields.Char(string='Model')
    power_kw = fields.Float(string='Power (kW)')
    rated_capacity = fields.Char(string='Rated Capacity', help='e.g. 12,000 BPH or 5,000 L/h')
    workcenter_id = fields.Many2one(
        'mrp.workcenter',
        string='Production Line',
        domain="[('fahm_is_water_line', '=', True)]",
    )
    branch_id = fields.Many2one(
        'account.analytic.account',
        string='Branch',
        default=lambda self: self._default_branch_id(),
    )
    warranty_date = fields.Date(string='Warranty Expiration Date')
    maintenance_team_id = fields.Many2one('maintenance.team', string='Maintenance Team')
    technician_user_id = fields.Many2one(
        'res.users',
        string='Responsible Technician',
        domain="[('share', '=', False)]",
    )
    maintenance_equipment_id = fields.Many2one(
        'maintenance.equipment',
        related='asset_id.maintenance_equipment_id',
        string='Maintenance Machine',
        readonly=True,
    )
    notes = fields.Text(string='Technical Notes')
    company_id = fields.Many2one(
        'res.company',
        string='Company',
        default=lambda self: self.env.company.id,
        index=True,
    )

    def _default_branch_id(self):
        asset_id = self._context.get('default_asset_id')
        if asset_id:
            asset = self.env['am.asset'].browse(asset_id)
            return asset.branch_id.id
        return False

    @api.onchange('asset_id')
    def _onchange_asset_id(self):
        if self.asset_id:
            self.branch_id = self.asset_id.branch_id
            self.company_id = self.asset_id.company_id

    @api.onchange('machine_type_id')
    def _onchange_machine_type_id(self):
        if self.machine_type_id and self.machine_type_id.equipment_category_id:
            cat = self.machine_type_id.equipment_category_id
            if cat.technician_user_id and not self.technician_user_id:
                self.technician_user_id = cat.technician_user_id

    def write(self, vals):
        res = super().write(vals)
        if not self.env.context.get('skip_asset_sync'):
            confirmed_assets = self.mapped('asset_id').filtered(lambda a: a.state == 'open')
            if confirmed_assets:
                confirmed_assets._sync_to_maintenance_equipment()
        return res

    def action_print_tag(self):
        """Print the physical Asset Tag for this machine's source asset."""
        records = self
        if not records:
            active_ids = self.env.context.get('active_ids')
            if active_ids:
                records = self.browse(active_ids)
            else:
                raise UserError(_("Please select at least one machine to print tag(s)."))
        assets = records.mapped('asset_id')
        if not assets:
            raise UserError(_("No linked source asset found for the selected machine(s)."))
        return assets.action_print_tag()

    def action_open_source_asset(self):
        self.ensure_one()
        return {
            'name': _('Source Asset'),
            'type': 'ir.actions.act_window',
            'res_model': 'am.asset',
            'res_id': self.asset_id.id,
            'view_mode': 'form',
        }

    def action_open_maintenance_equipment(self):
        self.ensure_one()
        if not self.maintenance_equipment_id:
            if self.asset_id.state == 'open':
                self.asset_id._sync_to_maintenance_equipment()
            else:
                raise UserError(_("Confirm the source Asset first to create its Maintenance Machine record."))
        return {
            'name': _('Maintenance Machine'),
            'type': 'ir.actions.act_window',
            'res_model': 'maintenance.equipment',
            'res_id': self.maintenance_equipment_id.id,
            'view_mode': 'form',
        }
