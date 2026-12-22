from odoo import models

class ResPartner(models.Model):
    _inherit = 'res.partner'

    def action_create_workshop_job(self):
        """Open a new workshop order form with this customer pre-filled."""
        return {
            'name': 'New Workshop Job',
            'type': 'ir.actions.act_window',
            'res_model': 'workshop.order',
            'view_mode': 'form',
            'target': 'current',
            'context': {
                'default_customer_id': self.id,
            }
        }
