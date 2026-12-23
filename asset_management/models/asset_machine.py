from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError


class AssetMachineType(models.Model):
    _name = 'am.asset.machine_type'
    _description = 'Machine Type'
    _order = 'name'

    name = fields.Char(string='Machine Type', required=True)
    code = fields.Char(string='Code')
    company_id = fields.Many2one(
        'res.company', string='Company', default=lambda self: self.env.company.id, index=True)


class AssetMachine(models.Model):
    _name = 'am.asset.machine'
    _description = 'Asset Machine Details'
    _order = 'id desc'

    asset_id = fields.Many2one(
        'am.asset', string='Asset', required=True, readonly=True, ondelete='cascade',
        help='Set automatically when machine details are created from an asset.')
    name = fields.Char(related='asset_id.name', string='Machine Name', store=True, readonly=True)
    tag_number = fields.Char(related='asset_id.tag_number', string='Tag Number', store=True, readonly=True)
    serial_number = fields.Char(related='asset_id.serial_number', string='Serial Number', readonly=False)
    machine_type_id = fields.Many2one('am.asset.machine_type', string='Machine Type', required=True)
    manufacturer = fields.Char(string='Manufacturer')
    model_name = fields.Char(string='Model')
    power_kw = fields.Float(string='Power (kW)')
    rated_capacity = fields.Char(string='Rated Capacity', help='e.g. 12,000 BPH or 5,000 L/h')
    warranty_date = fields.Date(string='Warranty Expiration Date')
    branch_id = fields.Many2one(
        'account.analytic.account', string='Branch', default=lambda self: self._default_branch_id())
    notes = fields.Text(string='Technical Notes')
    company_id = fields.Many2one(
        'res.company', string='Company', default=lambda self: self.env.company.id, index=True)

    def _default_branch_id(self):
        asset_id = self.env.context.get('default_asset_id')
        return self.env['am.asset'].browse(asset_id).branch_id.id if asset_id else False

    @api.onchange('asset_id')
    def _onchange_asset_id(self):
        if self.asset_id:
            self.branch_id = self.asset_id.branch_id
            self.company_id = self.asset_id.company_id

    def action_print_tag(self):
        """Print the physical Asset Tag for this machine's source asset."""
        records = self or self.browse(self.env.context.get('active_ids', []))
        if not records:
            raise UserError(self.env._("Please select at least one machine to print tag(s)."))
        return records.mapped('asset_id').action_print_tag()

    def action_open_source_asset(self):
        self.ensure_one()
        return {
            'name': self.env._('Source Asset'),
            'type': 'ir.actions.act_window',
            'res_model': 'am.asset',
            'res_id': self.asset_id.id,
            'view_mode': 'form',
        }


class AssetMachineFlag(models.Model):
    _inherit = 'am.asset'

    is_machine = fields.Boolean(string='Is Machine Asset', default=False, tracking=True)
    machine_id = fields.One2many('am.asset.machine', 'asset_id', string='Machine Info')

    @api.constrains('is_vehicle', 'is_machine', 'machine_id')
    def _check_machine_details_required(self):
        for rec in self:
            if rec.is_vehicle and rec.is_machine:
                raise ValidationError(self.env._("An asset cannot be both a Vehicle and a Machine."))
            if rec.is_machine and not rec.machine_id:
                raise ValidationError(self.env._(
                    "Machine details are mandatory when 'Is Machine Asset' is enabled.\n"
                    "Please add the machine information in the Machine Details tab."))
            if rec.is_machine and len(rec.machine_id) > 1:
                raise ValidationError(self.env._("Only one machine record is allowed per asset."))

    @api.onchange('is_vehicle')
    def _onchange_is_vehicle_not_machine(self):
        if self.is_vehicle and self.is_machine:
            self.is_machine = False

    @api.onchange('is_machine')
    def _onchange_is_machine_not_vehicle(self):
        if self.is_machine and self.is_vehicle:
            self.is_vehicle = False
