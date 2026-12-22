from odoo import models, fields, api

class WorkshopIdleReason(models.Model):
    _name = 'workshop.idle.reason'
    _description = 'Workshop Idle Reason'

    name = fields.Char(string="Reason", required=True)
    description = fields.Text(string="Description")

class WorkshopTimeLog(models.Model):
    _name = 'workshop.time.log'
    _description = 'Workshop Mechanic Time Log Entry'

    task_id = fields.Many2one('workshop.task', string="Task", required=False, ondelete='cascade')
    idle_reason_id = fields.Many2one('workshop.idle.reason', string="Idle Reason")
    order_id = fields.Many2one('workshop.order', string="Job Order", related="task_id.job_id", store=True)
    mechanic_id = fields.Many2one('res.users', string="Mechanic", default=lambda self: self.env.user, required=True)
    start_time = fields.Datetime("Start Time", required=True, default=fields.Datetime.now)
    stop_time = fields.Datetime("Stop Time")
    duration = fields.Float("Actual Duration", compute="_compute_duration", store=True)
    work_done = fields.Text("Work Done")
    std_time = fields.Float("STD / Estimated Time")
    diff = fields.Float("Diff (STD - Actual)", compute="_compute_performance", store=True)
    efficiency = fields.Float("Efficiency (%)", compute="_compute_performance", store=True)
    remark = fields.Text("Remark")
    date = fields.Date("Date", compute="_compute_date", store=True)

    @api.onchange('task_id')
    def _onchange_task_id(self):
        if self.task_id and not self.std_time:
            self.std_time = self.task_id.estimated_hours

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('task_id') and not vals.get('std_time'):
                task = self.env['workshop.task'].browse(vals['task_id'])
                if task.estimated_hours:
                    existing = self.search_count([('task_id', '=', task.id)])
                    if existing == 0:
                        vals['std_time'] = task.estimated_hours
                    else:
                        vals['std_time'] = 0.0
        return super().create(vals_list)

    @api.depends('start_time')
    def _compute_date(self):
        for log in self:
            log.date = log.start_time.date() if log.start_time else False

    @api.depends('start_time', 'stop_time')
    def _compute_duration(self):
        now = fields.Datetime.now()
        for log in self:
            if log.start_time and log.stop_time:
                diff = log.stop_time - log.start_time
                log.duration = diff.total_seconds() / 3600.0
            elif log.start_time:
                diff = now - log.start_time
                log.duration = max(0.0, diff.total_seconds() / 3600.0)
            else:
                log.duration = 0.0

    @api.depends('std_time', 'duration')
    def _compute_performance(self):
        for log in self:
            log.diff = log.std_time - log.duration
            if log.duration > 0:
                log.efficiency = (log.std_time / log.duration) * 100
            else:
                log.efficiency = 0.0
