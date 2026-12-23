from odoo import models, fields, api, _
from odoo.exceptions import UserError


class WorkshopTask(models.Model):
    _name = 'workshop.task'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Workshop Task'

    job_id = fields.Many2one('workshop.order', string="Job Order", ondelete='set null', tracking=True)
    job_status = fields.Selection(related='job_id.status', string="Job Status", store=False)
    description = fields.Char("Task Description", tracking=True)
    estimated_hours = fields.Float(string="Estimated Hours", tracking=True)
    notes = fields.Text(string="Notes")

    technician_id = fields.Many2one(
        'workshop.technician',
        string="Technician",
        ondelete='set null',
        required=False,
        tracking=True
    )
    workshop_section_id = fields.Many2one(
        'workshop.section',
        string="Section",
        ondelete='set null',
        tracking=True
    )
    section_manager_id = fields.Many2one('res.users', related='workshop_section_id.manager_id', store=True)
    status = fields.Selection([
        ('created', 'Created'),
        ('assigned', 'Assigned'),
        ('working', 'Work In Progress'),
        ('completed', 'Completed (Section Check)'),
        ('reviewed', 'Reviewed (Technical Check)'),
        ('closed', 'Closed')
    ], default='created', tracking=True)
    branch_id = fields.Many2one(
        'account.analytic.account',
        string='Branch',
        required=True,
    )
    company_id = fields.Many2one('res.company', string="Company", default=lambda self: self.env.company)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('job_id') and not vals.get('branch_id'):
                job = self.env['workshop.order'].browse(vals['job_id'])
                vals['branch_id'] = job.branch_id.id
            if vals.get('job_id') and not vals.get('company_id'):
                job = self.env['workshop.order'].browse(vals['job_id'])
                vals['company_id'] = job.company_id.id
        return super().create(vals_list)

    @api.constrains('job_id', 'branch_id', 'technician_id', 'workshop_section_id')
    def _check_assignment_branch_and_department(self):
        for task in self:
            if task.job_id.branch_id and task.branch_id != task.job_id.branch_id:
                raise UserError(_("The task branch must match the Job Order branch."))
            if task.technician_id and task.technician_id.branch_id != task.branch_id:
                raise UserError(_("The assigned technician must belong to the task branch."))
            if (task.technician_id and task.workshop_section_id.department_id
                    and task.technician_id.department_id != task.workshop_section_id.department_id):
                raise UserError(_(
                    "The assigned technician must belong to the section department."
                ))

    # Time tracking addition
    time_log_ids = fields.One2many('workshop.time.log', 'task_id', string="Time Logs")
    actual_hours = fields.Float(string="Actual Hours", compute="_compute_actual_hours", store=True, tracking=True)
    is_working = fields.Boolean(string="Is Timer Running", compute="_compute_is_working")
    current_log_start = fields.Datetime(string="Current Log Start", compute="_compute_is_working")
    is_my_task = fields.Boolean(string="Is My Task", compute="_compute_is_my_task")

    is_pms_generated = fields.Boolean(
        string="Generated from PMS Chart",
        default=False,
        copy=False,
        help="Set on tasks created from the Preventive Maintenance chart. Used to "
             "identify which tasks may be regenerated when the interval changes.",
    )
    mrcv_ids = fields.Many2many('mrcv.header', compute='_compute_mrcv_ids', string="My MRCVs")
    mrcv_status = fields.Char(string="MRCV Status", compute='_compute_mrcv_status')
    mrcv_ref = fields.Char(string="MRCV Ref", compute='_compute_mrcv_status')

    def unlink(self):
        # Inspectors may remove tasks while preparing the job, but never work
        # that has already been assigned or started. Managers are unrestricted.
        user = self.env.user
        if not (user.has_group('workshop_management.group_workshop_manager')
                or user.has_group('workshop_management.group_workshop_tech_manager')):
            started = self.filtered(lambda t: t.status != 'created' or t.technician_id or t.time_log_ids)
            if started:
                raise UserError(_(
                    "You can only delete tasks that have not been assigned or started yet:\n%s",
                    "\n".join(started.mapped(lambda t: t.description or t.display_name)),
                ))
        return super().unlink()

    def action_view_job_details(self):
        """Open the parent job order in the read-only details form."""
        self.ensure_one()
        if not self.job_id:
            raise UserError(_("This task is not linked to a Job Order."))
        return self.job_id.action_view_job_details()

    @api.depends_context('uid')
    @api.depends('technician_id', 'technician_id.user_id')
    def _compute_is_my_task(self):
        for rec in self:
            rec.is_my_task = bool(rec.technician_id and rec.technician_id.user_id.id == self.env.uid)

    @api.depends_context('uid')
    @api.depends('job_id')
    def _compute_mrcv_ids(self):
        mrcvs = self.env['mrcv.header'].search([
            ('workshop_order_id', 'in', self.job_id.ids),
            ('create_uid', '=', self.env.uid),
        ])
        by_job = {}
        for mrcv in mrcvs:
            by_job.setdefault(mrcv.workshop_order_id.id, self.env['mrcv.header'])
            by_job[mrcv.workshop_order_id.id] |= mrcv
        for rec in self:
            rec.mrcv_ids = by_job.get(rec.job_id.id, self.env['mrcv.header'])

    @api.depends('mrcv_ids', 'mrcv_ids.state', 'mrcv_ids.name')
    def _compute_mrcv_status(self):
        for rec in self:
            if rec.mrcv_ids:
                latest_mrcv = rec.mrcv_ids.sorted('create_date', reverse=True)[0]
                rec.mrcv_status = latest_mrcv.state
                rec.mrcv_ref = latest_mrcv.name
            else:
                rec.mrcv_status = False
                rec.mrcv_ref = False

    @api.depends('time_log_ids', 'time_log_ids.duration', 'time_log_ids.start_time', 'time_log_ids.stop_time')
    def _compute_actual_hours(self):
        for rec in self:
            rec.actual_hours = sum(log.duration for log in rec.time_log_ids if log.stop_time and log.start_time)

    @api.depends('time_log_ids', 'time_log_ids.start_time', 'time_log_ids.stop_time')
    def _compute_is_working(self):
        for rec in self:
            active_logs = rec._active_logs()
            rec.is_working = bool(active_logs)
            rec.current_log_start = active_logs[0].start_time if active_logs else False

    idle_time_today = fields.Float(string="Idle Time Today", compute="_compute_idle_timer_data")
    is_idle = fields.Boolean(string="Is Idle", compute="_compute_idle_timer_data")
    current_idle_start = fields.Datetime(string="Current Idle Start", compute="_compute_idle_timer_data")

    @api.depends_context('uid')
    @api.depends('is_working', 'status')
    def _compute_idle_timer_data(self):
        now = fields.Datetime.now()
        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        for rec in self:
            rec.is_idle = not rec.is_working and rec.status not in ('completed', 'reviewed', 'closed')
            running_idle = self.env['workshop.time.log'].search([
                ('task_id', '=', False),
                ('mechanic_id', '=', self.env.user.id),
                ('stop_time', '=', False),
            ], limit=1)
            if running_idle and rec.is_idle:
                rec.current_idle_start = running_idle.start_time
            else:
                rec.current_idle_start = False

            idle_logs = self.env['workshop.time.log'].search([
                ('task_id', '=', False),
                ('mechanic_id', '=', self.env.user.id),
                ('start_time', '>=', day_start),
            ])
            rec.idle_time_today = sum(idle_logs.mapped('duration'))

    def _active_logs(self):
        """Every running time log on this task, whoever started it."""
        self.ensure_one()
        return self.time_log_ids.filtered(lambda l: not l.stop_time)

    def _my_active_log(self):
        """The current user's running time log on this task, if any."""
        self.ensure_one()
        return self._active_logs().filtered(lambda l: l.mechanic_id == self.env.user)

    def _stop_idle_logs(self, mechanic, when=None):
        """Close any running off-time log for ``mechanic``."""
        logs = self.env['workshop.time.log'].search([
            ('task_id', '=', False),
            ('mechanic_id', '=', mechanic.id),
            ('stop_time', '=', False),
        ])
        if logs:
            logs.write({'stop_time': when or fields.Datetime.now()})
        return logs

    def _start_idle_log(self, mechanic, when=None):
        """Open an off-time log for ``mechanic`` unless one is already running."""
        existing = self.env['workshop.time.log'].search([
            ('task_id', '=', False),
            ('mechanic_id', '=', mechanic.id),
            ('stop_time', '=', False),
        ], limit=1)
        if existing:
            return existing
        return self.env['workshop.time.log'].create({
            'task_id': False,
            'mechanic_id': mechanic.id,
            'start_time': when or fields.Datetime.now(),
        })

    def _mobile_action_time(self, timestamp=None):
        """Convert a queued mobile event time to an Odoo UTC datetime."""
        if not timestamp:
            return fields.Datetime.now()
        if isinstance(timestamp, str):
            timestamp = timestamp.replace('T', ' ').replace('Z', '')
            # Flutter's ISO-8601 strings include fractional seconds, while
            # Odoo's canonical server datetime format is second precision.
            timestamp = timestamp.split('.', 1)[0]
        try:
            return fields.Datetime.to_datetime(timestamp)
        except (TypeError, ValueError):
            raise UserError(_("The mobile action timestamp is invalid."))

    def action_start_timer(self, timestamp=None):
        self.ensure_one()
        action_time = self._mobile_action_time(timestamp)
        if self.status in ('completed', 'reviewed', 'closed'):
            raise UserError(_("You cannot start a timer on a task that is already %s.")
                            % dict(self._fields['status'].selection)[self.status])
        if self.technician_id and self.technician_id.user_id != self.env.user:
            raise UserError(_("This task is assigned to %s.") % self.technician_id.display_name)

        # 1. Check if there's *any* other task timer running for this user
        active_task_log = self.env['workshop.time.log'].search([
            ('mechanic_id', '=', self.env.user.id),
            ('stop_time', '=', False),
            ('task_id', '!=', False),
            ('task_id', '!=', self.id)
        ], limit=1)

        if active_task_log:
            return {
                'name': _('Switch Task Timer'),
                'type': 'ir.actions.act_window',
                'res_model': 'workshop.timer.switch.wizard',
                'view_mode': 'form',
                'target': 'new',
                'context': {
                    'default_old_task_id': active_task_log.task_id.id,
                    'default_new_task_id': self.id,
                    'default_time_log_id': active_task_log.id,
                }
            }

        # 2. Off time stops the moment task time starts.
        self._stop_idle_logs(self.env.user, action_time)

        # 3. Standard start logic
        self.status = 'working'
        if not self._my_active_log():
            self.env['workshop.time.log'].create({
                'task_id': self.id,
                'mechanic_id': self.env.user.id,
                'start_time': action_time,
            })

        # Also update job order status if needed
        if self.job_id.status == 'assigned':
            self.job_id.status = 'inprogress'

    def action_stop_timer(self, timestamp=None):
        """Stop the running timer and immediately start accruing off time.

        No reason is asked: one tap ends task time and begins off time. The
        off-time log is opened for whoever was running the timer, so a manager
        stopping someone else's task still credits the right mechanic.
        """
        self.ensure_one()
        now = self._mobile_action_time(timestamp)

        running = self._active_logs()
        running.write({'stop_time': now})

        if self.status == 'working':
            self.status = 'assigned'

        for mechanic in running.mechanic_id:
            self._start_idle_log(mechanic, now)

    def action_done(self, timestamp=None):
        """Technician completes task and sends for Section Lead check."""
        for rec in self:
            now = rec._mobile_action_time(timestamp)
            if rec.status not in ('assigned', 'working'):
                raise UserError(_("Task '%s' cannot be completed from its current state.") % rec.description)
            running = rec._active_logs()
            running.write({'stop_time': now})
            rec.status = 'completed'
            # Finishing a task also leaves the mechanic off task.
            for mechanic in running.mechanic_id:
                rec._start_idle_log(mechanic, now)

    def action_section_approve(self):
        """Section Lead approves task and sends for Technical check."""
        for rec in self:
            if rec.status != 'completed':
                raise UserError(_("Only completed tasks can be reviewed. '%s' is not completed.") % rec.description)
            rec.status = 'reviewed'
            job = rec.job_id
            if job and job.status == 'inprogress' and not job.task_ids.filtered(lambda t: t.status not in ('closed', 'reviewed')):
                job.write({'status': 'section_approved'})

    def action_technical_approve(self):
        """Technical Manager fully closes the task."""
        for rec in self:
            if rec.status != 'reviewed':
                raise UserError(_("Only reviewed tasks can be closed. '%s' is not reviewed.") % rec.description)
            rec.status = 'closed'
            job = rec.job_id
            if job and not job.task_ids.filtered(lambda t: t.status not in ('closed',)):
                job.write({
                    'status': 'finished',
                    'return_remark': False,
                })

    def action_open_mrcv(self):
        """Open MRCV form view with pre-filled data from the task's job order"""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Create MRCV'),
            'res_model': 'mrcv.header',
            'view_mode': 'form',
            'view_id': self.env.ref('workshop_management.view_mrcv_header_form').id,
            'target': 'current',
            'context': {
                'default_workshop_order_id': self.job_id.id,
                'default_partner_id': self.job_id.customer_id.id,
                'default_requester_branch_id': self.branch_id.id or self.job_id.branch_id.id,
            }
        }

    def action_request_outsource(self):
        """Mechanic requests outsourcing for the parent job order from task view."""
        self.ensure_one()
        if not self.job_id:
            raise UserError(_("This task is not linked to any Job Order."))
        return {
            'name': _('Request Outsource Job'),
            'type': 'ir.actions.act_window',
            'res_model': 'workshop.outsource.request.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_job_id': self.job_id.id,
                'default_task_id': self.id,
            }
        }

    def action_take_task(self):
        """Mechanic self-assigns an available task in their section."""
        self.ensure_one()
        if self.technician_id:
            raise UserError(_("This task is already assigned to %s.") % self.technician_id.display_name)
            
        technician = self.env['workshop.technician'].search([('user_id', '=', self.env.user.id)], limit=1)
        if not technician:
            raise UserError(_("You are not registered as a Workshop Technician."))
            
        if self.workshop_section_id and technician.section_id and self.workshop_section_id != technician.section_id:
            raise UserError(_("This task belongs to the %s section, but you are in the %s section.") % 
                            (self.workshop_section_id.name, technician.section_id.name))
                            
        self.technician_id = technician.id
        if self.status == 'created':
            self.status = 'assigned'
            
        # Automatically move the Job Order to In Progress as requested
        if self.job_id and self.job_id.status == 'assigned':
            self.job_id.status = 'inprogress'
