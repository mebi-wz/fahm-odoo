from odoo import models, fields, api


class PerdiemRequestInherit(models.Model):
    """Extend perdiem.request to link field work per diem requests to workshop job orders."""
    _inherit = 'perdiem.request'

    workshop_order_id = fields.Many2one(
        'workshop.order',
        string='Related Field Work Job',
        ondelete='set null',
        tracking=True,
        help='Link to the Workshop Job Order if this per diem is for a field work job.',
    )

    @api.onchange('workshop_order_id')
    def _onchange_workshop_order_id(self):
        if self.workshop_order_id:
            if self.workshop_order_id.technician_id and self.workshop_order_id.technician_id.employee_id:
                self.employee_id = self.workshop_order_id.technician_id.employee_id.id
            elif self.workshop_order_id.task_ids.mapped('technician_id.employee_id'):
                employees = self.workshop_order_id.task_ids.mapped('technician_id.employee_id')
                if employees:
                    self.employee_id = employees[0].id

