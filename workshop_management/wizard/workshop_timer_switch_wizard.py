from odoo import models, fields, api, _

class WorkshopTimerSwitchWizard(models.TransientModel):
    _name = 'workshop.timer.switch.wizard'
    _description = 'Workshop Timer Switch Wizard'

    old_task_id = fields.Many2one('workshop.task', string="Running Task", readonly=True)
    new_task_id = fields.Many2one('workshop.task', string="Target Task", readonly=True)
    time_log_id = fields.Many2one('workshop.time.log', string="Active Log", readonly=True)

    def action_confirm_switch(self):
        self.ensure_one()
        # 1. Stop the old timer
        if self.time_log_id:
            self.time_log_id.stop_time = fields.Datetime.now()
            if self.old_task_id.status == 'working':
                self.old_task_id.status = 'assigned'
            self.old_task_id.message_post(body=_("Timer stopped automatically due to switching to Task: %s") % self.new_task_id.description)

        # 2. Start the new timer
        self.new_task_id.action_start_timer()
        return {'type': 'ir.actions.act_window_close'}
