from odoo import models, fields, api

class JobOrderAccessoryLine(models.Model):
    _name = "workshop.job.accessory.line"
    _description = "Job Order Accessory Line"

    job_order_id = fields.Many2one(
        'workshop.order',
        string="Job Order",
        ondelete='cascade'
    )
    accessory_id = fields.Many2one(
        'workshop.accessory',
        string="Accessory",
        required=True
    )
    remark = fields.Char(string="Remark")
    photo = fields.Binary("Photo", tracking=True)
    status = fields.Selection([
        ('ok', 'OK'),
        ('not_ok', 'Not OK'),
        ('not_available', 'Not Available'),
    ], string="Status", default='ok')

