from odoo import models, fields, api
from odoo.exceptions import UserError

class TechnicianPerformanceWizard(models.TransientModel):
    _name = 'technician.performance.wizard'
    _description = 'Technician Performance Wizard'

    technician_id = fields.Many2one('workshop.technician', string="Technician", required=True)
    start_date = fields.Date(string="Start Date", required=True)
    end_date = fields.Date(string="End Date", required=True)

    def action_print_report(self):
        self.ensure_one()
        if self.start_date > self.end_date:
            raise UserError("Start Date must be before or equal to End Date.")
        return self.env.ref('workshop_management.action_report_technician_performance').report_action(self, data={'form': self.read()[0]})

    def action_view_report_html(self):
        self.ensure_one()
        if self.start_date > self.end_date:
            raise UserError("Start Date must be before or equal to End Date.")
        return self.env.ref('workshop_management.action_report_technician_performance_html').report_action(self, data={'form': self.read()[0]})
