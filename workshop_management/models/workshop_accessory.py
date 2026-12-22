from odoo import models, fields

class WorkshopAccessory(models.Model):
    _name = "workshop.accessory"
    _description = "Workshop Accessory"

    name = fields.Char(string="Accessory Name", required=True)
    accessory_type = fields.Selection([('Interior','Interior'),('Exterior','Exterior'),('Road Test','Road Test')], string="Type")
    categories = fields.Many2one(
        'workshop.vehicle.category',
        string='Category',
        ondelete='cascade'
    )
    branch_id = fields.Many2one(
        'account.analytic.account',
         string='Branch'
    )
    company_id = fields.Many2one('res.company', string="Company", default=lambda self: self.env.company)
