from odoo import api, fields, models, _
from odoo.exceptions import UserError


class MrpWorkcenterMachineBridge(models.Model):
    _inherit = 'mrp.workcenter'

    fahm_machine_ids = fields.One2many(
        'maintenance.equipment',
        'workcenter_id',
        string='Machines',
    )
    fahm_machine_count = fields.Integer(
        string='Machine Count',
        compute='_compute_fahm_machine_count',
    )

    @api.depends('fahm_machine_ids')
    def _compute_fahm_machine_count(self):
        for rec in self:
            rec.fahm_machine_count = len(rec.fahm_machine_ids)

    def action_view_fahm_machines(self):
        self.ensure_one()
        return {
            'name': _('Production Line Machines'),
            'type': 'ir.actions.act_window',
            'res_model': 'maintenance.equipment',
            'view_mode': 'kanban,list,form',
            'domain': [('workcenter_id', '=', self.id)],
            'context': {'default_workcenter_id': self.id},
        }


class FahmProductionDowntimeMachineBridge(models.Model):
    _inherit = 'fahm.production.downtime'

    equipment_id = fields.Many2one(
        'maintenance.equipment',
        string='Machine / Equipment',
        domain="['|', ('workcenter_id', '=', line_id), ('workcenter_id', '=', False)]",
        tracking=True,
    )
    maintenance_request_id = fields.Many2one(
        'maintenance.request',
        string='Maintenance Request',
        readonly=True,
        copy=False,
    )

    def action_create_maintenance_request(self):
        self.ensure_one()
        if not self.equipment_id:
            raise UserError(_("Please select a Machine / Equipment first."))
        if self.maintenance_request_id:
            return {
                'name': _('Maintenance Request'),
                'type': 'ir.actions.act_window',
                'res_model': 'maintenance.request',
                'res_id': self.maintenance_request_id.id,
                'view_mode': 'form',
            }
        req_vals = {
            'name': f"[{self.line_id.name}] {self.reason_id.name} - {self.equipment_id.name}",
            'equipment_id': self.equipment_id.id,
            'maintenance_type': 'corrective',
            'request_date': fields.Date.to_date(self.date_start),
            'description': self.note or '',
            'company_id': self.company_id.id,
        }
        if self.equipment_id.maintenance_team_id:
            req_vals['maintenance_team_id'] = self.equipment_id.maintenance_team_id.id
        if self.equipment_id.technician_user_id:
            req_vals['user_id'] = self.equipment_id.technician_user_id.id
        req = self.env['maintenance.request'].create(req_vals)
        self.maintenance_request_id = req.id
        return {
            'name': _('Maintenance Request'),
            'type': 'ir.actions.act_window',
            'res_model': 'maintenance.request',
            'res_id': req.id,
            'view_mode': 'form',
        }
