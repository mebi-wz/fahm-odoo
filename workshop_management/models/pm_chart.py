from odoo import models, fields, api, _
from odoo.exceptions import ValidationError


class PreventiveMaintenanceChart(models.Model):
    _name = 'workshop.pm.chart'
    _description = 'Preventive Maintenance Chart'

    name = fields.Char(default="Preventive Maintenance Chart", required=True)
    vehicle_model_id = fields.Many2one('workshop.model', string="Vehicle Model", required=True, ondelete='cascade')

    # The job order looks a chart up by model with limit=1, so more than one
    # chart per model would silently make the choice non-deterministic.
    _sql_constraints = [
        ('unique_vehicle_model', 'unique(vehicle_model_id)',
         'A Preventive Maintenance Chart already exists for this vehicle model.'),
    ]

    item_ids = fields.One2many(
        'workshop.pm.item',
        'chart_id',
        string="Maintenance Items"
    )

    all_interval_line_ids = fields.One2many(
        'workshop.pm.interval.line',
        'chart_id',
        string="All Intervals"
    )


class PreventiveMaintenanceItem(models.Model):
    _name = 'workshop.pm.item'
    _description = 'Maintenance Item'
    _rec_name = 'description'

    chart_id = fields.Many2one('workshop.pm.chart', ondelete='cascade', index=True)

    description = fields.Char(required=True)
    instruction = fields.Char(string="Instruction")

    interval_line_ids = fields.One2many(
        'workshop.pm.interval.line',
        'item_id',
        string="Intervals"
    )

    copy_from_item_id = fields.Many2one(
        'workshop.pm.item',
        string="Copy From",
        help="Select another item to copy all its intervals to this one."
    )

    def action_copy_intervals(self):
        self.ensure_one()
        if self.copy_from_item_id:
            # Clear existing
            self.interval_line_ids.unlink()
            # Copy new ones
            for line in self.copy_from_item_id.interval_line_ids:
                self.env['workshop.pm.interval.line'].create({
                    'item_id': self.id,
                    'interval': line.interval,
                    'action': line.action,
                })
        return True



class PreventiveMaintenanceIntervalLine(models.Model):
    _name = 'workshop.pm.interval.line'
    _description = 'Maintenance Interval Action'

    item_id = fields.Many2one('workshop.pm.item', ondelete='cascade', index=True, required=True)
    chart_id = fields.Many2one(
        'workshop.pm.chart',
        related='item_id.chart_id',
        store=True,
        string="PM Chart"
    )

    interval = fields.Integer(
        string="Service Interval",
        required=True,
        help="e.g., 5000, 10000, 15000..."
    )

    action = fields.Selection([
        ('A', 'Adjust'),
        ('I', 'Inspect'),
        ('R', 'Replace'),
        ('C', 'Clean'),
        ('-', 'None'),
    ], string="Action", default='-', required=True)

    # A maintenance item carrying the same interval twice used to make the job
    # order's chart rendering raise a singleton error and become unopenable.
    _sql_constraints = [
        ('unique_item_interval', 'unique(item_id, interval)',
         'This maintenance item already has an action defined for that interval.'),
    ]

    @api.constrains('interval')
    def _check_interval_positive(self):
        for line in self:
            if line.interval <= 0:
                raise ValidationError(_("The service interval must be greater than zero."))
