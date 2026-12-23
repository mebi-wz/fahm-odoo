from odoo import models, fields, api

class WorkshopModel(models.Model):
    _name = 'workshop.model'
    _description = 'Vehicle Model'
    category_id = fields.Many2one('workshop.vehicle.category', string="Category", ondelete='restrict')
    name = fields.Char(string="Model Name", required=True)
    manufacturer = fields.Char(string="Manufacturer")
    description = fields.Text(string="Description")
    company_id = fields.Many2one('res.company', string="Company", default=lambda self: self.env.company)
    branch_id = fields.Many2one(
        'account.analytic.account',
        string='Branch',
        default=lambda self: self.env.user.default_branch_id,
        ondelete='restrict',
        domain=lambda self: [('id', 'in', self.env.user.allowed_branch_ids.ids)] if hasattr(self.env.user, 'allowed_branch_ids') else []
    )

class WorkshopVehicle(models.Model):
    _name = 'workshop.vehicle'
    _description = 'Customer Vehicle'

    name = fields.Char(string="Plate Number", required=True)
    category_id = fields.Many2one(
        'workshop.vehicle.category',
        string="Vehicle Category",
        ondelete='restrict'
    )
    vehicle_type = fields.Selection([
        ('vehicle', 'Vehicle'),
        ('machine', 'Machine')
    ], string="Vehicle Type", required=True, default='vehicle')
    chassis_number = fields.Char("Chassis Number", required=True)
    model_id = fields.Many2one('workshop.model', string="Model", ondelete='restrict')
    make_id = fields.Many2one('workshop.vehicle.make', string="Vehicle Make", ondelete='restrict')
    customer_id = fields.Many2one('res.partner', string="Customer", ondelete='restrict', required=True)
    image = fields.Binary("Vehicle Photo")
    job_order_ids = fields.One2many(
        'workshop.order',
        'vehicle_id',
        string='Job History',
        readonly=True,
    )
    job_order_count = fields.Integer(
        string='Job History',
        compute='_compute_job_order_count',
    )
    company_id = fields.Many2one('res.company', string="Company", default=lambda self: self.env.company)
    branch_id = fields.Many2one(
        'account.analytic.account',
        string='Branch',
        default=lambda self: self.env.user.default_branch_id,
        required=True,
        ondelete='restrict',
        domain="[('id', 'in', user_allowed_branch_ids)]"
    )

    @api.depends('job_order_ids')
    def _compute_job_order_count(self):
        grouped = self.env['workshop.order']._read_group(
            [('vehicle_id', 'in', self.ids)],
            groupby=['vehicle_id'],
            aggregates=['__count'],
        ) if self.ids else []
        counts = {vehicle.id: count for vehicle, count in grouped}
        for vehicle in self:
            vehicle.job_order_count = counts.get(vehicle.id, 0)

    def action_view_job_history(self):
        self.ensure_one()
        return {
            'name': 'Job History - %s' % self.display_name,
            'type': 'ir.actions.act_window',
            'res_model': 'workshop.order',
            'view_mode': 'list,form',
            'domain': [('vehicle_id', '=', self.id)],
            'context': {
                'create': False,
                'default_vehicle_id': self.id,
                'default_customer_id': self.customer_id.id,
                'default_branch_id': self.branch_id.id,
            },
        }
    user_allowed_branch_ids = fields.Many2many(
        'account.analytic.account',
        compute='_compute_user_allowed_branch_ids',
        store=False
    )

    @api.depends_context('uid')
    def _compute_user_allowed_branch_ids(self):
        for rec in self:
            if hasattr(self.env.user, 'allowed_branch_ids') and self.env.user.allowed_branch_ids:
                rec.user_allowed_branch_ids = self.env.user.allowed_branch_ids
            else:
                rec.user_allowed_branch_ids = self.env['account.analytic.account'].search([('plan_id', '=', 'Branch')])

    # Engine Information
    engine_make = fields.Char(string="Engine Make")
    engine_model = fields.Char(string="Engine Model")
    engine_serial = fields.Char(string="Engine Serial Number")

    # Mounted Equipment Information
    mounted_type = fields.Char(string="Mounted Equipment Type")
    mounted_make = fields.Char(string="Mounted Make")
    mounted_model = fields.Char(string="Mounted Model")
    mounted_serial = fields.Char(string="Mounted Serial Number")

class VehicleCategory(models.Model):
    _name = "workshop.vehicle.category"
    _description = "Vehicle Category"

    name = fields.Char(string="Category Name", required=True)
    type= fields.Many2one('workshop.vehicle.category.type',string="Category Type", ondelete='restrict')
    branch_id = fields.Many2one(
        'account.analytic.account',
        string='Branch',
        default=lambda self: self.env.user.default_branch_id,
        ondelete='restrict',
        domain=lambda self: [('id', 'in', self.env.user.allowed_branch_ids.ids)] if hasattr(self.env.user, 'allowed_branch_ids') else []
    )
    company_id = fields.Many2one('res.company', string="Company", default=lambda self: self.env.company)

class VehicleCategoryType(models.Model):
    _name = "workshop.vehicle.category.type"
    _description = "Vehicle Category"

    name = fields.Char(string="Category Name", required=True)
    branch_id = fields.Many2one(
        'account.analytic.account',
        string='Branch',
        default=lambda self: self.env.user.default_branch_id,
        ondelete='restrict',
        domain=lambda self: [('id', 'in', self.env.user.allowed_branch_ids.ids)] if hasattr(self.env.user, 'allowed_branch_ids') else []
    )
    company_id = fields.Many2one('res.company', string="Company", default=lambda self: self.env.company)

class VehicleMake(models.Model):
    _name = "workshop.vehicle.make"
    _description = "Vehicle Make"

    name = fields.Char(string="Make Name", required=True)
    branch_id = fields.Many2one(
        'account.analytic.account',
        string='Branch',
        default=lambda self: self.env.user.default_branch_id,
        ondelete='restrict',
        domain=lambda self: [('id', 'in', self.env.user.allowed_branch_ids.ids)] if hasattr(self.env.user, 'allowed_branch_ids') else []
    )
    company_id = fields.Many2one('res.company', string="Company", default=lambda self: self.env.company)
