from odoo import models, fields, api

class PMIntervalWizard(models.TransientModel):
    _name = 'workshop.pm.interval.wizard'
    _description = 'Batch Add Intervals Wizard'

    item_id = fields.Many2one('workshop.pm.item', string="Maintenance Item", required=True)
    line_ids = fields.One2many('workshop.pm.interval.wizard.line', 'wizard_id', string="Intervals")

    @api.model
    def default_get(self, fields_list):
        res = super(PMIntervalWizard, self).default_get(fields_list)
        if 'line_ids' in fields_list:
            # Pre-populate with standard intervals
            standards = [5000, 10000, 15000, 20000, 25000, 30000, 40000, 50000, 60000]
            lines = []
            for km in standards:
                lines.append((0, 0, {
                    'interval': km,
                    'selected': False,
                    'action': 'I',
                }))
            res['line_ids'] = lines
        return res

    def action_apply(self):
        self.ensure_one()
        for line in self.line_ids.filtered(lambda l: l.selected):
            # Check if exists
            existing = self.env['workshop.pm.interval.line'].search([
                ('item_id', '=', self.item_id.id),
                ('interval', '=', line.interval)
            ])
            if existing:
                existing.write({'action': line.action})
            else:
                self.env['workshop.pm.interval.line'].create({
                    'item_id': self.item_id.id,
                    'interval': line.interval,
                    'action': line.action,
                })
        return {'type': 'ir.actions.act_window_close'}

class PMIntervalWizardLine(models.TransientModel):
    _name = 'workshop.pm.interval.wizard.line'
    _description = 'Batch Add Intervals Wizard Line'

    wizard_id = fields.Many2one('workshop.pm.interval.wizard')
    interval = fields.Integer(string="KM Interval")
    selected = fields.Boolean(string="Add?", default=False)
    action = fields.Selection([
        ('A', 'Adjust'),
        ('I', 'Inspect'),
        ('R', 'Replace'),
        ('C', 'Clean'),
    ], string="Action", default='I')
