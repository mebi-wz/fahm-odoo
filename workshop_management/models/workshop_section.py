from odoo import models, fields, api

class WorkshopSection(models.Model):
    _name = 'workshop.section'
    _description = 'Workshop Section'

    name = fields.Char(string="Section Name", required=True)
    branch_id = fields.Many2one(
        'account.analytic.account',
        string='Branch',
        required=True,
        domain=[('plan_id', '=', 'Branch')]
    )
    department_id = fields.Many2one('hr.department', string="Department")
    manager_id = fields.Many2one('res.users', string="Section Lead")
    company_id = fields.Many2one('res.company', string="Company", default=lambda self: self.env.company)
    technician_ids = fields.One2many('workshop.technician', 'section_id', string="Technicians")

    @api.onchange('department_id')
    def _onchange_department_id(self):
        if self.department_id:
            self.name = self.department_id.name

    def action_fetch_technicians(self):
        for rec in self:
            created = self.env['workshop.technician']._auto_sync_from_hr(
                branch_id=rec.branch_id.id,
                department_id=rec.department_id.id,
                company_id=rec.company_id.id,
                section_id=rec.id
            )
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': 'Sync Complete',
                    'message': 'Technician list has been synchronized with HR.',
                    'type': 'success',
                    'sticky': False,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                }
            }

