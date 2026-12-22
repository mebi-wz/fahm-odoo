from datetime import datetime, time

import pytz

from odoo import models, fields, api

# Fallback shift used when no working calendar is configured.
SHIFT_START = time(8, 0)
LUNCH_START = time(12, 0)
LUNCH_END = time(13, 0)
SHIFT_END = time(17, 0)
SATURDAY_SHIFT_END = time(12, 30)
WEEKLY_REST_DAY = 6  # Sunday


class WorkshopTechnician(models.Model):
    _name = 'workshop.technician'
    _description = 'Workshop Technician'
    _rec_name = 'employee_id'

    employee_id = fields.Many2one(
        'hr.employee',
        string="Employee",
        required=True,
        domain="[('department_id', '=?', department_id), ('branch_id', '=?', branch_id), ('company_id', '=?', company_id)]",
        ondelete='cascade'
    )
    name = fields.Char(related='employee_id.name', string="Name", store=True)
    user_id = fields.Many2one(related='employee_id.user_id', string="User", store=True)
    department_id = fields.Many2one(
        'hr.department',
        string="Department",
        required=True,
    )
    branch_id = fields.Many2one(
        'account.analytic.account',
        string='Branch',
        required=True,
    )
    company_id = fields.Many2one(
        'res.company',
        string="Company",
        required=True,
        default=lambda self: self.env.company,
    )
    section_id = fields.Many2one(
        'workshop.section',
        string="Section",
        domain="[('branch_id', '=?', branch_id), ('department_id', '=?', department_id)]"
    )
    active = fields.Boolean(default=True)

    _sql_constraints = [
        ('unique_employee_branch', 'unique(employee_id, branch_id)', 'This employee is already registered as a technician for this branch.')
    ]

    task_time_today = fields.Float(string="Task Time Today", compute="_compute_today_performance")
    idle_time_today = fields.Float(string="Off Time Today", compute="_compute_today_performance")
    is_idle = fields.Boolean(string="Is Idle", compute="_compute_today_performance")
    is_on_leave = fields.Boolean(string="On Leave", compute="_compute_today_performance")
    current_idle_start = fields.Datetime(string="Current Idle Start", compute="_compute_today_performance")
    completed_tasks_today = fields.Integer(string="Completed Tasks Today", compute="_compute_today_performance")
    activity_status = fields.Selection([
        ('working', 'Working'),
        ('idle', 'Idle'),
        ('on_leave', 'On Leave'),
        ('inactive', 'Inactive'),
    ], string="Current Status", compute="_compute_report_metrics")
    utilization_today = fields.Float(string="Utilization Today", compute="_compute_report_metrics")

    @api.depends('active', 'is_idle', 'is_on_leave', 'task_time_today', 'idle_time_today')
    def _compute_report_metrics(self):
        for rec in self:
            tracked_time = rec.task_time_today + rec.idle_time_today
            rec.utilization_today = (
                rec.task_time_today / tracked_time if tracked_time else 0.0
            )
            if not rec.active:
                rec.activity_status = 'inactive'
            elif rec.is_on_leave:
                rec.activity_status = 'on_leave'
            elif rec.is_idle:
                rec.activity_status = 'idle'
            else:
                rec.activity_status = 'working'

    def _elapsed_shift_hours(self, today, now_local, tz):
        """Working hours elapsed so far today, excluding the lunch break."""
        if today.weekday() == WEEKLY_REST_DAY:
            return 0.0

        if today.weekday() == 5:  # Saturday (Half Day)
            shift_start = tz.localize(datetime.combine(today, SHIFT_START))
            shift_end = tz.localize(datetime.combine(today, SATURDAY_SHIFT_END))
            if now_local <= shift_start:
                return 0.0
            end_time = min(now_local, shift_end)
            return max(0.0, (end_time - shift_start).total_seconds() / 3600.0)

        # tz.localize is required here: calling .astimezone(tz) on a naive
        # datetime interprets it in the *server's* timezone, not the user's,
        # which shifted every shift boundary on non-UTC servers.
        shift_start = tz.localize(datetime.combine(today, SHIFT_START))
        lunch_start = tz.localize(datetime.combine(today, LUNCH_START))
        lunch_end = tz.localize(datetime.combine(today, LUNCH_END))
        shift_end = tz.localize(datetime.combine(today, SHIFT_END))

        if now_local <= shift_start:
            return 0.0

        end_time = min(now_local, shift_end)
        if end_time <= lunch_start:
            return (end_time - shift_start).total_seconds() / 3600.0
        if end_time >= lunch_end:
            morning = (lunch_start - shift_start).total_seconds() / 3600.0
            afternoon = (end_time - lunch_end).total_seconds() / 3600.0
            return morning + afternoon
        # Currently inside the lunch break.
        return (lunch_start - shift_start).total_seconds() / 3600.0

    @api.depends('employee_id', 'user_id')
    def _compute_today_performance(self):
        tz = pytz.timezone(self.env.user.tz or 'UTC')
        today = datetime.now(tz).date()
        day_start_utc = tz.localize(datetime.combine(today, time.min)).astimezone(pytz.utc).replace(tzinfo=None)
        day_end_utc = tz.localize(datetime.combine(today, time.max)).astimezone(pytz.utc).replace(tzinfo=None)
        # start_time is stored as naive UTC, so "now" must be naive UTC too.
        # datetime.now() returned server-local time and skewed every running timer.
        now_utc = fields.Datetime.now()
        now_local = datetime.now(tz)

        elapsed_hours = self._elapsed_shift_hours(today, now_local, tz)

        for rec in self:
            rec.task_time_today = 0.0
            rec.idle_time_today = 0.0
            rec.is_idle = False
            rec.is_on_leave = False
            rec.current_idle_start = False
            rec.completed_tasks_today = 0

        technicians = self.filtered(lambda t: t.employee_id and t.user_id)
        if not technicians or today.weekday() == WEEKLY_REST_DAY:
            return

        # The three queries below are issued once for the whole recordset rather
        # than once per technician; the dashboard reads these fields for every
        # active technician at once.
        on_leave_employee_ids = set(self.env['hr.leave'].search([
            ('employee_id', 'in', technicians.employee_id.ids),
            ('state', 'in', ['confirm', 'validate1', 'validate']),
            ('date_from', '<=', day_end_utc),
            ('date_to', '>=', day_start_utc),
        ]).employee_id.ids)

        logs = self.env['workshop.time.log'].search([
            ('mechanic_id', 'in', technicians.user_id.ids),
            ('start_time', '>=', day_start_utc),
            ('start_time', '<=', day_end_utc),
            ('task_id', '!=', False),
        ])
        logs_by_user = {}
        for log in logs:
            logs_by_user.setdefault(log.mechanic_id.id, self.env['workshop.time.log'])
            logs_by_user[log.mechanic_id.id] |= log

        completed_groups = self.env['workshop.task']._read_group(
            [
                ('technician_id', 'in', technicians.ids),
                ('status', 'in', ['completed', 'reviewed', 'closed']),
                ('write_date', '>=', day_start_utc),
                ('write_date', '<=', day_end_utc),
            ],
            groupby=['technician_id'],
            aggregates=['__count'],
        )
        completed_by_tech = {tech.id: count for tech, count in completed_groups}

        for rec in technicians:
            if rec.employee_id.id in on_leave_employee_ids:
                rec.is_on_leave = True
                continue  # On leave: neither idle nor working.

            logs_today = logs_by_user.get(rec.user_id.id, self.env['workshop.time.log'])
            task_time = sum(logs_today.mapped('duration'))

            active_log = logs_today.filtered(lambda l: not l.stop_time)
            if active_log:
                elapsed_task = (now_utc - active_log[0].start_time).total_seconds() / 3600.0
                if elapsed_task > 0:
                    task_time += elapsed_task

            rec.task_time_today = task_time
            rec.idle_time_today = max(0.0, elapsed_hours - task_time)
            rec.is_idle = not bool(active_log)
            if rec.is_idle:
                # idle_time_today already covers everything up to now, so the
                # widget ticks upward from this instant.
                rec.current_idle_start = now_utc
            rec.completed_tasks_today = completed_by_tech.get(rec.id, 0)


    @api.onchange('department_id', 'branch_id', 'company_id')
    def _onchange_department_branch(self):
        """Reset employee when department/branch/company changes."""
        self.employee_id = False

    @api.model
    def _auto_sync_from_hr(self, branch_id=None, department_id=None, company_id=None, section_id=None):
        """
        Sync technicians from HR employees for a given branch/department/company.
        Can be called from a wizard or from workshop.section context.
        """
        domain = []
        if department_id:
            domain.append(('department_id', '=', department_id))
        if branch_id:
            domain.append(('branch_id', '=', branch_id))
        if company_id:
            domain.append(('company_id', '=', company_id))

        employees = self.env['hr.employee'].search(domain)
        if not employees:
            return 0

        # One lookup for the whole batch instead of a search per employee.
        existing_techs = self.with_context(active_test=False).search([
            ('employee_id', 'in', employees.ids),
        ])
        existing_by_key = {(t.employee_id.id, t.branch_id.id): t for t in existing_techs}

        to_create = []
        for emp in employees:
            emp_branch_id = branch_id or emp.branch_id.id
            existing = existing_by_key.get((emp.id, emp_branch_id))
            if existing:
                sync_vals = {}
                if department_id and existing.department_id.id != department_id:
                    sync_vals['department_id'] = department_id
                if company_id and existing.company_id.id != company_id:
                    sync_vals['company_id'] = company_id
                if section_id and existing.section_id.id != section_id:
                    sync_vals['section_id'] = section_id
                if sync_vals:
                    existing.write(sync_vals)
                continue
            to_create.append({
                'employee_id': emp.id,
                'department_id': department_id or emp.department_id.id,
                'branch_id': emp_branch_id,
                'company_id': company_id or emp.company_id.id,
                'section_id': section_id,
            })

        if to_create:
            self.create(to_create)
        return len(to_create)
