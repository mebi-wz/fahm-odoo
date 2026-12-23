from odoo import api, fields, models, _
from odoo.exceptions import ValidationError, UserError


class MaintenanceEquipmentAssetBridge(models.Model):
    _inherit = 'maintenance.equipment'

    asset_id = fields.Many2one(
        'am.asset',
        string='Source Asset',
        domain="[('is_machine', '=', True)]",
        tracking=True,
        copy=False,
        index='btree_not_null',
        help='Single-source Asset Registration record linked to this machine.',
    )
    asset_tag_number = fields.Char(
        related='asset_id.tag_number',
        string='Asset Tag #',
        store=True,
        readonly=True,
    )
    workcenter_id = fields.Many2one(
        'mrp.workcenter',
        string='Production Line',
        domain="[('fahm_is_water_line', '=', True)]",
        tracking=True,
    )
    power_kw = fields.Float(string='Power (kW)')
    rated_capacity = fields.Char(string='Rated Capacity')

    @api.constrains('asset_id')
    def _check_unique_asset_id(self):
        for rec in self:
            if rec.asset_id:
                dup = self.search_count([('asset_id', '=', rec.asset_id.id), ('id', '!=', rec.id)])
                if dup:
                    raise ValidationError(
                        _("Source Asset '%s' is already linked to another Machine.") % rec.asset_id.display_name
                    )

    @api.onchange('asset_id')
    def _onchange_asset_id_fetch(self):
        if not self.asset_id:
            return
        vals = self.asset_id._prepare_maintenance_equipment_vals(existing_equip=self if self._origin else False)
        for field_name in (
            'name', 'serial_no', 'model', 'cost', 'effective_date', 'warranty_date',
            'category_id', 'workcenter_id', 'maintenance_team_id', 'technician_user_id',
            'equipment_assign_to', 'employee_id', 'power_kw', 'rated_capacity', 'company_id',
        ):
            if field_name in vals:
                setattr(self, field_name, vals[field_name])

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('asset_id') and not self.env.context.get('skip_asset_sync'):
                asset = self.env['am.asset'].browse(vals['asset_id'])
                fetched = asset._prepare_maintenance_equipment_vals()
                for key, value in fetched.items():
                    vals.setdefault(key, value)
        records = super().create(vals_list)
        if not self.env.context.get('skip_asset_sync'):
            for rec in records:
                if rec.asset_id and rec.asset_id.maintenance_equipment_id != rec:
                    rec.asset_id.with_context(skip_asset_sync=True).sudo().write({
                        'maintenance_equipment_id': rec.id,
                    })
        return records

    def write(self, vals):
        res = super().write(vals)
        if 'asset_id' in vals and not self.env.context.get('skip_asset_sync'):
            for rec in self:
                if rec.asset_id and rec.asset_id.maintenance_equipment_id != rec:
                    rec.asset_id.with_context(skip_asset_sync=True).sudo().write({
                        'maintenance_equipment_id': rec.id,
                    })
        return res

    def action_fetch_from_asset(self):
        for rec in self:
            if not rec.asset_id:
                raise UserError(_("Select a Source Asset first before fetching details."))
            vals = rec.asset_id._prepare_maintenance_equipment_vals(existing_equip=rec)
            vals.pop('asset_id', None)
            rec.with_context(skip_asset_sync=True).write(vals)
        return True

    def action_open_source_asset(self):
        self.ensure_one()
        if not self.asset_id:
            raise UserError(_("This machine is not linked to a Source Asset yet."))
        return {
            'name': _('Source Asset'),
            'type': 'ir.actions.act_window',
            'res_model': 'am.asset',
            'res_id': self.asset_id.id,
            'view_mode': 'form',
        }
