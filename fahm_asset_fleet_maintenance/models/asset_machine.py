from odoo import api, fields, models, _
from odoo.exceptions import UserError


class AssetMachineType(models.Model):
    _inherit = 'am.asset.machine_type'

    equipment_category_id = fields.Many2one(
        'maintenance.equipment.category',
        string='Maintenance Category',
        help='Maintenance Equipment Category automatically linked when syncing machines of this type.',
    )


class AssetMachine(models.Model):
    _inherit = 'am.asset.machine'

    workcenter_id = fields.Many2one(
        'mrp.workcenter',
        string='Production Line',
        domain="[('fahm_is_water_line', '=', True)]",
    )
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
