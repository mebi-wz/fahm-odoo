from collections import defaultdict
from datetime import datetime, time
from dateutil.relativedelta import relativedelta

import pytz
from markupsafe import Markup, escape

from odoo import models, fields, api, _
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare

MANDATORY_PHOTO_ZONES = [
    'Front View',
    'Rear View',
    'Left Side View',
    'Right Side View',
    'Dashboard / Odometer',
]

OPEN_JOB_STATES = ['created', 'inspector', 'image_taken', 'pms_checked', 'assigned', 'inprogress', 'section_approved', 'finished']
CLOSED_JOB_STATES = ['inspected', 'closed', 'proforma', 'invoiced']

class WorkshopOrder(models.Model):
    _name = 'workshop.order'
    _description = 'Workshop Job Order'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    name = fields.Char(default="New", required=True,tracking=True)
    customer_id = fields.Many2one('res.partner', string="Customer",tracking=True)
    vehicle_id = fields.Many2one('workshop.vehicle', string="Vehicle",tracking=True)
    vehicle_type = fields.Selection(related='vehicle_id.vehicle_type', string="Vehicle Type", readonly=True)
    vehicle_meter_type = fields.Selection([
        ('odometer', 'Odometer'),
        ('hours', 'Working Hours')
    ], string="Meter Type", compute="_compute_vehicle_meter_type", store=True)

    @api.depends('vehicle_id.vehicle_type')
    def _compute_vehicle_meter_type(self):
        for rec in self:
            if rec.vehicle_id and rec.vehicle_id.vehicle_type == 'machine':
                rec.vehicle_meter_type = 'hours'
            else:
                rec.vehicle_meter_type = 'odometer'
    job_open_date = fields.Date(string="Job Open Date")
    job_close_date = fields.Date(string="Job Close Date")
    vehicle_driver_name = fields.Char("Driver Name",tracking=True)
    vehicle_driver_phone = fields.Char("Driver Phone",tracking=True)
    description = fields.Text("Work Description",tracking=True)
    reading_km = fields.Integer("Odometer",tracking=True)
    machine_hours = fields.Float("Machine Working Hours", tracking=True)
    hours = fields.Float("Labour Hours", compute="_compute_total_task_hours", store=True, tracking=True)
    # Snapshotted from the company at creation time rather than a stored related
    # field, so that changing the company rate never rewrites historical bills.
    hourly_rate = fields.Float(
        "Hourly Rate",
        default=lambda self: self.env.company.workshop_hourly_rate,
        tracking=True,
    )
    service_charges = fields.Float("Service Charges", default=0.0, tracking=True)
    material_total = fields.Float(string="Material Total", compute="_compute_bill_totals", store=True)
    total_bill = fields.Float(string="Total Bill", compute="_compute_bill_totals", tracking=True, store=True)
    estimation_ids = fields.One2many('workshop.estimation', 'workshop_order_id', string='Estimations')
    estimation_count = fields.Integer(string='Estimation Count', compute='_compute_estimation_count')

    @api.depends('estimation_ids')
    def _compute_estimation_count(self):
        for rec in self:
            rec.estimation_count = len(rec.estimation_ids)

    fuel_in_tank = fields.Float(string="Fuel in Tank", help="Fuel percentage",tracking=True)
    engine_make = fields.Char(string="Engine Make", tracking=True)
    engine_model = fields.Char(string="Engine Model", tracking=True)
    engine_serial = fields.Char(string="Engine Serial Number", tracking=True)
    mounted_type = fields.Char(string="Mounted Equipment Type", tracking=True)
    mounted_make = fields.Char(string="Mounted Make", tracking=True)
    mounted_model = fields.Char(string="Mounted Model", tracking=True)
    mounted_serial = fields.Char(string="Mounted Serial Number", tracking=True)
    missing_parts = fields.Text(string="Missed or Damaged Parts", tracking=True)
    remark = fields.Text(string="Remark",tracking=True)
    return_remark = fields.Text(string="Return Remark", tracking=True)
    inspection_section = fields.Char(string="Inspection Section", tracking=True)
    final_inspection_section = fields.Char(string="Final Inspection Section", tracking=True)
    inspection_image = fields.Binary("Inspection Photo", tracking=True)
    is_quick_job = fields.Boolean("Is Quick Job", default=False)
    warehouse_id = fields.Many2one('stock.warehouse', string="Warehouse")
    quick_labor_hours = fields.Float("Quick Labor Hours", default=0.0)
    quick_material_line_ids = fields.One2many('workshop.quick.material.line', 'workshop_order_id', string="Materials")
    all_mrcvs_issued = fields.Boolean("All MRCVs Issued", compute='_compute_all_mrcvs_issued', store=False)
    mrcv_count = fields.Integer("MRCV Count", compute='_compute_mrcv_count')

    @api.model
    def _prepare_vehicle_vals(self, vehicle):
        """Values auto-loaded from a vehicle: engine/equipment details and the
        default accessory checklist. Shared by the form onchange and by code
        paths that create orders directly (e.g. from a Job Request), since
        ORM create() does not trigger onchanges."""
        if not vehicle:
            return {}
        domain = [('categories.name', 'ilike', 'common')]
        if vehicle.category_id:
            domain = ['|', ('categories', '=', vehicle.category_id.id), ('categories.name', 'ilike', 'common')]
        accessories = self.env['workshop.accessory'].search(domain)
        return {
            'engine_make': vehicle.engine_make,
            'engine_model': vehicle.engine_model,
            'engine_serial': vehicle.engine_serial,
            'mounted_type': vehicle.mounted_type,
            'mounted_make': vehicle.mounted_make,
            'mounted_model': vehicle.mounted_model,
            'mounted_serial': vehicle.mounted_serial,
            'accessory_line_ids': [(5, 0, 0)] + [
                (0, 0, {'accessory_id': acc.id, 'status': 'ok'}) for acc in accessories
            ],
        }

    @api.model
    def _prepare_customer_vals(self, partner):
        """Default driver info taken from the customer."""
        if not partner:
            return {}
        return {
            'vehicle_driver_name': partner.name,
            'vehicle_driver_phone': partner.phone or partner.mobile,
        }

    @api.onchange('vehicle_id')
    def _onchange_vehicle_id(self):
        """Auto-fill engine and equipment details from the selected vehicle."""
        if self.vehicle_id:
            self.update(self._prepare_vehicle_vals(self.vehicle_id))

    @api.onchange('customer_id')
    def _onchange_customer_id(self):
        """Clear vehicle if customer changes and doesn't match. Auto-fill customer info."""
        if self.customer_id and self.vehicle_id and self.vehicle_id.customer_id != self.customer_id:
            self.vehicle_id = False
        if self.customer_id:
            for field, value in self._prepare_customer_vals(self.customer_id).items():
                if not self[field]:
                    self[field] = value

    type_work = fields.Selection([
        ('internal_work', 'Internal Work'),
        ('external_work', 'External Work')
    ], string="Type of Work",tracking=True)
    is_outsourced = fields.Boolean(string="Outsource Job", compute="_compute_is_outsourced", store=True, readonly=False, tracking=True)

    @api.depends('outsource_status')
    def _compute_is_outsourced(self):
        for rec in self:
            rec.is_outsourced = (rec.outsource_status == 'approved')
    is_outsource_requested = fields.Boolean(string="Outsource Requested", tracking=True)
    outsource_request_reason = fields.Text(string="Outsource Request Reason", tracking=True)
    outsource_requested_by = fields.Many2one('res.users', string="Outsource Requested By", tracking=True)
    outsource_request_date = fields.Datetime(string="Outsource Request Date", tracking=True)
    outsource_status = fields.Selection([
        ('draft', 'No Outsource'),
        ('requested', 'Requested by Mechanic'),
        ('approved', 'Approved & Outsourced'),
        ('rejected', 'Request Rejected')
    ], string="Outsource Request Status", default='draft', tracking=True)
    outsourced_cost = fields.Float(string="Outsource Cost", tracking=True)
    outsource_margin = fields.Float(string="Outsource Margin (%)", default=lambda self: self.env.company.workshop_outsource_margin or 15.0, tracking=True)
    outsourced_price = fields.Float(string="Outsource Sale Price", compute="_compute_outsourced_price", store=True, tracking=True)
    outsource_attachment = fields.Binary(string="Outsource Attachment", attachment=True)
    outsource_attachment_filename = fields.Char(string="Outsource Attachment Filename")
    outsource_request_ids = fields.One2many('workshop.outsource.request', 'workshop_order_id', string="Outsource Requests")

    @api.depends('outsourced_cost', 'outsource_margin')
    def _compute_outsourced_price(self):
        for rec in self:
            rec.outsourced_price = rec.outsourced_cost * (1.0 + (rec.outsource_margin / 100.0))
    # ── Field Work ────────────────────────────────────────────────────────────
    is_field_work = fields.Boolean(
        string="Field Work",
        default=False,
        tracking=True,
        help="Enable for jobs performed at the customer's location (outside the workshop). "
             "A proforma invoice is generated immediately and Per Diem must be approved before tasks can be assigned."
    )
    field_work_location = fields.Char(
        string="Work Location",
        tracking=True,
        help="Address or description of where the field work will be performed."
    )
    perdiem_request_ids = fields.One2many(
        'perdiem.request',
        'workshop_order_id',
        string="Per Diem Requests"
    )
    perdiem_approved = fields.Boolean(
        string="Per Diem Approved",
        compute='_compute_perdiem_approved',
        store=True,
        help="True when at least one linked per diem request is in 'approved' or 'paid' state."
    )
    perdiem_count = fields.Integer(
        string="Per Diem Count",
        compute='_compute_perdiem_approved',
        store=True
    )

    technician_id = fields.Many2one(
        'workshop.technician',
        string="Assigned Mechanic / Technician",
        domain="[('branch_id', '=?', branch_id)]",
        tracking=True,
        help="Primary mechanic assigned to perform or lead this field work job."
    )

    @api.onchange('technician_id')
    def _onchange_technician_id(self):
        if self.technician_id:
            for task in self.task_ids:
                if not task.technician_id:
                    task.technician_id = self.technician_id
                if not task.workshop_section_id and self.technician_id.section_id:
                    task.workshop_section_id = self.technician_id.section_id

    @api.depends('perdiem_request_ids.state')
    def _compute_perdiem_approved(self):
        for rec in self:
            rec.perdiem_count = len(rec.perdiem_request_ids)
            rec.perdiem_approved = any(
                pd.state in ('approved', 'paid') for pd in rec.perdiem_request_ids
            )

    is_my_section_done = fields.Boolean(
        string="Is My Section Done",
        compute="_compute_is_my_section_done"
    )

    @api.depends('task_ids.status', 'task_ids.workshop_section_id')
    def _compute_is_my_section_done(self):
        for rec in self:
            current_user_section = self.env['workshop.section'].search([
                '|', ('manager_id', '=', self.env.user.id), ('manager_id.user_id', '=', self.env.user.id)
            ])
            if current_user_section:
                my_tasks = rec.task_ids.filtered(lambda t: t.workshop_section_id in current_user_section)
            else:
                my_tasks = rec.task_ids

            if not my_tasks:
                rec.is_my_section_done = True
            else:
                pending_tasks = my_tasks.filtered(lambda t: t.status not in ('reviewed', 'closed'))
                rec.is_my_section_done = not bool(pending_tasks)

    status = fields.Selection([
        ('created', 'Customer Service'),
        ('inspector', 'Under Inspection'),
        ('image_taken', 'Image Taken'),
        ('pms_checked', 'PMS Checked (Technical Management)'),
        ('assigned', 'Section Assigned'),
        ('inprogress', 'In Progress'),
        ('section_approved', 'Section Approved'),
        ('finished', 'Technical Manager Approved'),
        ('inspected', 'Job Inspected'),
        ('closed', 'Closed'),
        ('proforma', 'Proforma Generated'),
        ('invoiced', 'Invoiced')
    ], default='created', tracking=True)
    task_ids = fields.One2many(
        'workshop.task', 'job_id', string="Tasks"
    )
    company_id = fields.Many2one('res.company', string="Company", default=lambda self: self.env.company)
    branch_id = fields.Many2one(
        'account.analytic.account',
        string='Branch',
        domain="[('id', 'in', user_allowed_branch_ids)]",
        default=lambda self: self.env.user.default_branch_id.id if hasattr(self.env.user, 'default_branch_id') and self.env.user.default_branch_id else False
    )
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
    accessory_line_ids = fields.One2many(
        'workshop.job.accessory.line',
        'job_order_id',
        string="Accessories"
    )
    image_ids = fields.One2many(
        'workshop.order.image', 'job_order_id', string="Pictures"
    )
    mrcv_ids = fields.One2many(
        'mrcv.header',
        'workshop_order_id',
        string="MRCVs"

    )
    final_image_ids = fields.One2many(
        'workshop.order.final.image', 'job_order_id', string="Final Pictures"
    )
    opened_count = fields.Integer(
        string="Opened Jobs",
        compute="_compute_opened_closed_counts",
        store=True
    )

    is_mechanic_user = fields.Boolean(
        string="Is Mechanic User",
        compute="_compute_is_mechanic_user"
    )

    @api.depends_context('uid')
    def _compute_is_mechanic_user(self):
        is_mechanic = self.env.user.has_group('workshop_management.group_workshop_mechanic')
        is_manager = any(self.env.user.has_group(g) for g in [
            'workshop_management.group_workshop_manager',
            'workshop_management.group_workshop_tech_manager',
            'workshop_management.group_workshop_general_manager',
            'workshop_management.group_workshop_customer_service'
        ])
        for rec in self:
            rec.is_mechanic_user = is_mechanic and not is_manager

    closed_count = fields.Integer(
        string="Closed Jobs",
        compute="_compute_opened_closed_counts",
        store=True
    )
   
    sale_order_id = fields.Many2one(
        'sale.order',
        string="Related Sale Order",
        compute="_compute_sale_order_id",
        help="The most recent Sale Order linked to this job."
    )
    quick_proforma_id = fields.Many2one(
        'custom.sale.proforma',
        string="Quick Job Proforma",
        copy=False,
        ondelete='set null',
    )
    time_log_ids = fields.One2many('workshop.time.log', 'order_id', string="Time Logs")
    mechanic_ids = fields.Many2many('hr.employee', string="Mechanics")
    final_reading_km = fields.Integer(string="Final Odometer", tracking=True)
    final_machine_hours = fields.Float(string="Final Machine Working Hours", tracking=True)
    total_actual_hours = fields.Float(string="Total Actual Hours", compute="_compute_total_actual_hours", store=True)
    pms_chart_html = fields.Html(string="PMS Chart", compute="_compute_pms_chart_html", sanitize=False)

    selected_pms_interval = fields.Integer(string="Selected PMS Interval")
    nearest_pms_interval = fields.Integer(string="Nearest PMS Interval", compute="_compute_nearest_pms_interval", store=True)
    pms_warning_accepted = fields.Boolean(string="PMS Warning Accepted")
    show_pms_warning = fields.Boolean(string="Show PMS Warning", compute="_compute_show_pms_warning")

    def _get_charts_by_model(self):
        """Return {vehicle_model_id: chart} for every model used by ``self``.

        Batched on purpose: the per-record search this replaces made the job
        list view issue one query per row.
        """
        model_ids = self.mapped('vehicle_id.model_id').ids
        if not model_ids:
            return {}
        charts = self.env['workshop.pm.chart'].search([('vehicle_model_id', 'in', model_ids)])
        charts_by_model = {}
        for chart in charts:
            charts_by_model.setdefault(chart.vehicle_model_id.id, chart)
        return charts_by_model

    @api.depends('reading_km', 'machine_hours', 'vehicle_id.model_id')
    def _compute_nearest_pms_interval(self):
        charts_by_model = self._get_charts_by_model()
        for rec in self:
            rec.nearest_pms_interval = 0
            if not rec.vehicle_id or not rec.vehicle_id.model_id or (not rec.reading_km and not rec.machine_hours):
                continue
            chart = charts_by_model.get(rec.vehicle_id.model_id.id)
            if chart:
                all_intervals = {line.interval for item in chart.item_ids for line in item.interval_line_ids}
                if all_intervals:
                    current_meter = rec.reading_km or int(rec.machine_hours)
                    rec.nearest_pms_interval = min(all_intervals, key=lambda x: abs(x - current_meter))

    @api.depends('selected_pms_interval', 'nearest_pms_interval', 'pms_warning_accepted')
    def _compute_show_pms_warning(self):
        for rec in self:
            if rec.selected_pms_interval and rec.selected_pms_interval != rec.nearest_pms_interval and not rec.pms_warning_accepted:
                rec.show_pms_warning = True
            else:
                rec.show_pms_warning = False

    @api.model
    def _get_user_day_bounds_utc(self):
        """Return (today, day_start_utc, day_end_utc) in the current user's timezone."""
        tz = pytz.timezone(self.env.user.tz or 'UTC')
        today = datetime.now(tz).date()
        day_start_utc = tz.localize(datetime.combine(today, time.min)).astimezone(pytz.utc).replace(tzinfo=None)
        day_end_utc = tz.localize(datetime.combine(today, time.max)).astimezone(pytz.utc).replace(tzinfo=None)
        return today, day_start_utc, day_end_utc

    @api.model
    def get_dashboard_data(self):
        """Fetch statistics for the Workshop Management OWL Dashboard."""
        if not self.env.user.has_group('workshop_management.group_workshop_report_viewer') \
                and not self.env.user.has_group('workshop_management.group_workshop_manager') \
                and not self.env.user.has_group('workshop_management.group_workshop_general_manager'):
            raise UserError(_("You are not allowed to access the Workshop dashboard."))

        today, day_start_utc, day_end_utc = self._get_user_day_bounds_utc()

        # 1. Job Statistics
        total_jobs = self.search_count([])
        open_jobs = self.search_count([('status', 'in', OPEN_JOB_STATES)])
        closed_jobs = self.search_count([('status', 'in', CLOSED_JOB_STATES)])

        # 2. Today's Created / Finished Jobs
        jobs_created_today = self.search_count([('create_date', '>=', day_start_utc), ('create_date', '<=', day_end_utc)])
        jobs_finished_today = self.search_count([('job_close_date', '=', today)])
        
        # 3. Task Statistics Today
        tasks_completed_today = self.env['workshop.task'].search_count([
            ('status', 'in', ['completed', 'reviewed', 'closed']),
            ('write_date', '>=', day_start_utc),
            ('write_date', '<=', day_end_utc)
        ])
        
        # 4. MRCV / MRV awaiting action (safe check if models exist)
        pending_mrcvs = self.env['mrcv.header'].search_count([('state', 'in', ['draft', 'pending'])]) if 'mrcv.header' in self.env else 0
        pending_mrvs = self.env['mrv.header'].search_count([('state', 'in', ['draft', 'pending'])]) if 'mrv.header' in self.env else 0

        # 5. Used-part reception and issuance workflow
        def used_part_workflow(model_name):
            vouchers = self.env[model_name]
            return {
                'draft': vouchers.search_count([('state', '=', 'draft')]),
                'pending': vouchers.search_count([('state', '=', 'pending')]),
                'approved': vouchers.search_count([('state', '=', 'approved')]),
                'confirmed_today': vouchers.search_count([
                    ('state', '=', 'confirmed'),
                    ('date', '=', today),
                ]),
            }

        used_part_receptions = used_part_workflow('workshop.used.part.receive')
        used_part_issues = used_part_workflow('workshop.used.part.issue')

        # 6. Technicians by Section
        sections_data = {}
        technicians = self.env['workshop.technician'].search([('active', '=', True)])

        total_idle_time = 0.0
        total_task_time = 0.0
        idle_count = 0
        working_count = 0
        
        for tech in technicians:
            tech_idle = tech.idle_time_today
            tech_task = tech.task_time_today
            total_idle_time += tech_idle
            total_task_time += tech_task
            
            if tech.is_idle:
                idle_count += 1
            else:
                working_count += 1

            section_name = tech.section_id.name if tech.section_id else 'Unassigned'
            if section_name not in sections_data:
                sections_data[section_name] = {
                    'name': section_name,
                    'technicians': [],
                    'idle_count': 0,
                    'working_count': 0,
                    'section_idle_time': 0.0,
                    'section_task_time': 0.0,
                    'section_utilisation': 0.0,
                }
                
            sections_data[section_name]['section_idle_time'] += tech_idle
            sections_data[section_name]['section_task_time'] += tech_task

            sections_data[section_name]['technicians'].append({
                'id': tech.id,
                'name': tech.name,
                'is_idle': tech.is_idle,
                'is_on_leave': tech.is_on_leave,
                'idle_time': tech_idle,
                'task_time': tech_task,
                'completed_tasks': tech.completed_tasks_today,
            })
            
            if tech.is_on_leave:
                pass
            elif tech.is_idle:
                sections_data[section_name]['idle_count'] += 1
            else:
                sections_data[section_name]['working_count'] += 1
            
        # Sections with no active technician add nothing but an empty heading.
        sections_list = [s for s in sections_data.values() if s['technicians']]
        for section in sections_list:
            s_tracked = section['section_task_time'] + section['section_idle_time']
            section['section_utilisation'] = round((section['section_task_time'] / s_tracked * 100), 1) if s_tracked else 0.0
            section['technicians'].sort(key=lambda t: (t['is_idle'], t['name'] or ''))
        sections_list.sort(key=lambda s: s['name'] or '')

        tracked_time = total_task_time + total_idle_time
        utilisation = (total_task_time / tracked_time * 100) if tracked_time else 0.0

        return {
            'total_jobs': total_jobs,
            'open_jobs': open_jobs,
            'closed_jobs': closed_jobs,
            'jobs_created_today': jobs_created_today,
            'jobs_finished_today': jobs_finished_today,
            'tasks_completed_today': tasks_completed_today,
            'pending_mrcvs': pending_mrcvs,
            'pending_mrvs': pending_mrvs,
            'used_part_receptions': used_part_receptions,
            'used_part_issues': used_part_issues,
            # Raw hours: the client formats them so it can also draw ratio bars.
            'total_idle_time': total_idle_time,
            'total_task_time': total_task_time,
            'utilisation': utilisation,
            'idle_count': idle_count,
            'working_count': working_count,
            'technician_count': len(technicians),
            'sections': sections_list,
        }

    def action_proceed_pms_replacement(self):
        self.ensure_one()
        if self.selected_pms_interval:
            self._replace_pms_tasks(self.selected_pms_interval)
            self.pms_warning_accepted = True
    
    def action_select_pms_interval(self, km):
        self.ensure_one()
        if self.selected_pms_interval != km:
            self.selected_pms_interval = km
            self.pms_warning_accepted = False
            # If they select the nearest interval, auto-replace tasks instantly
            if self.selected_pms_interval == self.nearest_pms_interval:
                self._replace_pms_tasks(km)
                self.pms_warning_accepted = True
        return True

    @api.depends('vehicle_id.model_id', 'vehicle_meter_type', 'nearest_pms_interval', 'selected_pms_interval')
    def _compute_pms_chart_html(self):
        charts_by_model = self._get_charts_by_model()
        for rec in self:
            if not rec.vehicle_id or not rec.vehicle_id.model_id:
                rec.pms_chart_html = Markup(
                    '<div class="alert alert-info" role="alert">'
                    '%s'
                    '</div>'
                ) % _("Please select a vehicle with a model to view its Preventive Maintenance Chart.")
                continue

            chart = charts_by_model.get(rec.vehicle_id.model_id.id)
            if not chart:
                rec.pms_chart_html = Markup(
                    '<div class="alert alert-warning" role="alert">'
                    '%s <strong>%s</strong>.</div>'
                ) % (
                    _("No Preventive Maintenance Chart configured for model:"),
                    rec.vehicle_id.model_id.name or '',
                )
                continue

            # Gather all unique intervals
            all_intervals = set()
            for item in chart.item_ids:
                for line in item.interval_line_ids:
                    all_intervals.add(line.interval)

            sorted_intervals = sorted(list(all_intervals))

            if not sorted_intervals:
                rec.pms_chart_html = Markup(
                    '<div class="alert alert-warning" role="alert">'
                    '%s'
                    '</div>'
                ) % _("The Preventive Maintenance Chart for this model has no intervals defined.")
                continue

            # Action badge configurations
            ACTION_STYLES = {
                'R': ('Replace', '#dc3545', '#fff2f2'),
                'I': ('Inspect', '#0d6efd', '#f0f5ff'),
                'A': ('Adjust',  '#fd7e14', '#fff8f0'),
                'C': ('Clean',   '#198754', '#f0fff4'),
                '-': ('—',       '#adb5bd', '#f8f9fa'),
            }

            def badge(code):
                label, fg, bg = ACTION_STYLES.get(code, ('?', '#6c757d', '#f8f9fa'))
                return (
                    f'<span style="display:inline-block;min-width:28px;padding:3px 9px;'
                    f'border-radius:20px;font-size:12px;font-weight:700;letter-spacing:.5px;'
                    f'color:{fg};background:{bg};border:1px solid {fg}44;">{code}</span>'
                )

            # CSS block
            css = """
<style>
.pms-wrap { font-family: "Segoe UI", Inter, sans-serif; padding: 4px 0; }
.pms-hero {
    background: linear-gradient(135deg, #1a3354 0%, #1e6fbf 100%);
    border-radius: 12px 12px 0 0;
    padding: 20px 28px 16px;
    color: #fff;
    text-align: center;
}
.pms-hero h3 { margin: 0 0 4px; font-size: 20px; font-weight: 700; }
.pms-hero p  { margin: 0; font-size: 12px; opacity: .75; }
.pms-legend {
    display: flex; flex-wrap: wrap; gap: 10px; align-items: center;
    background: #f0f4fb; padding: 11px 20px;
    border: 1px solid #d0daea; border-top: none;
    font-size: 12px; color: #444;
}
.pms-leg { display: flex; align-items: center; gap: 5px; }
.pms-leg-dot {
    display: inline-flex; align-items: center; justify-content: center;
    width: 26px; height: 26px; border-radius: 50%;
    font-weight: 800; font-size: 13px;
}
.pms-scroll {
    overflow-x: auto;
    border: 1px solid #d0daea; border-top: none;
    border-radius: 0 0 12px 12px;
    box-shadow: 0 6px 20px rgba(0,0,0,.07);
}
.pms-tbl { width: 100%; border-collapse: collapse; font-size: 12.5px; min-width: 700px; }
.pms-tbl thead tr {
    background: #1a3354; color: #fff;
}
.pms-tbl thead th {
    padding: 10px 8px; font-weight: 600; white-space: nowrap;
    text-align: center; border-right: 1px solid #2a4a74;
}
.pms-tbl thead th.td-desc {
    text-align: left; min-width: 180px;
    position: sticky; left: 0; z-index: 2;
    background: #1a3354; padding-left: 16px;
}
.pms-tbl thead th.td-inst {
    text-align: left; min-width: 155px; border-right: 2px solid #3a5a84;
}
.pms-tbl tbody tr:nth-child(odd)  { background: #ffffff; }
.pms-tbl tbody tr:nth-child(even) { background: #f5f8ff; }
.pms-tbl tbody tr:hover { background: #e3ecff !important; transition: background .15s; }
.pms-tbl tbody td {
    padding: 9px 8px; border-bottom: 1px solid #e4eaf5;
    border-right: 1px solid #e4eaf5; text-align: center; vertical-align: middle;
}
.pms-tbl tbody td.td-desc {
    text-align: left; font-weight: 600; color: #1a3354;
    position: sticky; left: 0; background: inherit; z-index: 1;
    padding-left: 16px; border-right: 2px solid #c8d5ee;
}
.pms-tbl tbody td.td-inst {
    text-align: left; color: #6c757d; font-size: 11.5px; font-style: italic;
    border-right: 2px solid #c8d5ee;
}
.pms-tbl tbody td:last-child { border-right: none; }
</style>
"""

            # Hero header. Every value coming from the database is escaped
            # because pms_chart_html is declared with sanitize=False.
            html = f"""
<div class="pms-wrap">
  {css}
  <div class="pms-hero">
    <h3>&#9881;&#65039; Preventive Maintenance Chart</h3>
    <p>{escape(chart.name or '')}</p>
  </div>
  <div class="pms-legend">
"""
            for code, (label, fg, bg) in ACTION_STYLES.items():
                if code == '-':
                    continue
                html += (
                    f'<div class="pms-leg">'
                    f'<span class="pms-leg-dot" style="color:{fg};background:{bg};border:1px solid {fg}55;">'
                    f'{code}</span><span>{label}</span></div>'
                )
            html += '</div>'  # end legend

            # Table
            html += '<div class="pms-scroll"><table class="pms-tbl"><thead><tr>'
            html += '<th class="td-desc">Description</th>'
            html += '<th class="td-inst">Service Interval</th>'
            unit_label = "hrs" if rec.vehicle_meter_type == 'hours' else "km"
            for iv in sorted_intervals:
                th_class = ""
                if iv == rec.nearest_pms_interval:
                    th_class += " bg-success text-white"
                if iv == rec.selected_pms_interval:
                    th_class += " bg-primary text-white"
                html += f'<th class="{th_class.strip()}" style="cursor: pointer;" data-km="{iv}">{iv:,} {unit_label}</th>'
            html += '</tr></thead><tbody>'

            for item in chart.item_ids:
                html += '<tr>'
                html += f'<td class="td-desc">{escape(item.description or "")}</td>'
                html += f'<td class="td-inst">{escape(item.instruction or "")}</td>'
                for iv in sorted_intervals:
                    # [:1] guards against a maintenance item carrying the same
                    # interval twice, which would otherwise raise a singleton error.
                    line = item.interval_line_ids.filtered(lambda l, _iv=iv: l.interval == _iv)[:1]
                    code = line.action if line else '-'
                    td_style = 'cursor: pointer;'
                    if iv == rec.selected_pms_interval:
                        td_style += ' background-color: #dbeafe !important;'
                    html += f'<td style="{td_style}" data-km="{iv}">{badge(code)}</td>'
                html += '</tr>'

            html += '</tbody></table></div></div>'
            rec.pms_chart_html = Markup(html)


    @api.depends('time_log_ids.duration', 'task_ids.actual_hours')
    def _compute_total_actual_hours(self):
        for rec in self:
            rec.total_actual_hours = sum(rec.time_log_ids.mapped('duration')) + sum(rec.task_ids.mapped('actual_hours'))

    @api.depends('task_ids.actual_hours', 'quick_labor_hours', 'is_quick_job')
    def _compute_total_task_hours(self):
        for rec in self:
            if rec.is_quick_job:
                rec.hours = rec.quick_labor_hours
            else:
                rec.hours = sum(rec.task_ids.mapped('actual_hours'))


    @api.depends('mrcv_ids.state', 'mrcv_ids.line_ids.issued_qty', 'mrcv_ids.line_ids.product_id',
                 'hours', 'hourly_rate', 'service_charges', 'is_outsourced', 'outsourced_price')
    def _compute_bill_totals(self):
        for rec in self:
            mat_sum = 0.0
            for mrcv in rec.mrcv_ids.filtered(lambda m: m.state == 'issued'):
                for line in mrcv.line_ids:
                    mat_sum += line.issued_qty * line.product_id.list_price

            rec.material_total = mat_sum
            outsource_sum = rec.outsourced_price if rec.is_outsourced else 0.0
            rec.total_bill = mat_sum + (rec.hours * rec.hourly_rate) + rec.service_charges + outsource_sum

    def _compute_sale_order_id(self):
        self.sale_order_id = False
        if not self.ids:
            return
        sale_orders = self.env['sale.order'].sudo().search([
            '|',
            ('workshop_order_id', 'in', self.ids),
            ('workshop_order_ids', 'in', self.ids),
        ], order='id desc')
        latest_by_job = {}
        for so in sale_orders:
            linked_job_ids = set()
            if so.workshop_order_id:
                linked_job_ids.add(so.workshop_order_id.id)
            if so.workshop_order_ids:
                linked_job_ids.update(so.workshop_order_ids.ids)
            for jid in linked_job_ids:
                if jid in self.ids and jid not in latest_by_job:
                    latest_by_job[jid] = so.id
        for rec in self:
            rec.sale_order_id = latest_by_job.get(rec.id, False)


    def _replace_pms_tasks(self, interval=None):
        """Regenerate the PMS tasks of the job for the given (or nearest) interval.

        Only tasks flagged ``is_pms_generated`` that nobody has started working on
        are discarded; anything a section lead has already assigned or logged time
        against is preserved.
        """
        charts_by_model = self._get_charts_by_model()
        action_labels = dict(self.env['workshop.pm.interval.line']._fields['action'].selection)
        for rec in self:
            if not rec.vehicle_id or not rec.vehicle_id.model_id or (not rec.reading_km and not rec.machine_hours):
                continue

            chart = charts_by_model.get(rec.vehicle_id.model_id.id)
            if not chart:
                continue

            target_interval = interval or rec.nearest_pms_interval
            if not target_interval:
                continue

            unit_label = "hrs" if rec.vehicle_meter_type == 'hours' else "KM"

            generated = rec.task_ids.filtered(lambda t: t.is_pms_generated)
            disposable = generated.filtered(
                lambda t: t.status == 'created' and not t.technician_id and not t.time_log_ids
            )
            kept = generated - disposable
            # Controlled system operation limited to the untouched,
            # PMS-generated tasks selected above (sudo so it also works for
            # roles without delete access on workshop tasks).
            disposable.sudo().unlink()

            kept_descriptions = set(kept.mapped('description'))

            added_tasks = []
            for item in chart.item_ids:
                # [:1] guards against duplicate intervals on the same item.
                matching_line = item.interval_line_ids.filtered(
                    lambda l: l.interval == target_interval and l.action != '-'
                )[:1]
                if not matching_line:
                    continue
                action_label = action_labels.get(matching_line.action, matching_line.action)
                description = f"PMS ({target_interval} {unit_label}): {item.description} - {action_label}"
                if description in kept_descriptions:
                    continue

                added_tasks.append({
                    'job_id': rec.id,
                    'description': description,
                    'notes': item.instruction,
                    'status': 'created',
                    'is_pms_generated': True,
                    'branch_id': rec.branch_id.id,
                    'company_id': rec.company_id.id,
                })

            if added_tasks:
                self.env['workshop.task'].create(added_tasks)
                rec.sudo().message_post(body=_(
                    "Regenerated PMS tasks for the %(interval)s %(unit)s service.",
                    interval=target_interval, unit=unit_label,
                ))
            if kept:
                rec.sudo().message_post(body=_(
                    "%(count)s PMS task(s) were kept because work had already started on them.",
                    count=len(kept),
                ))

    def action_fetch_pms_tasks(self):
        self.ensure_one()
        self.selected_pms_interval = self.nearest_pms_interval
        self._replace_pms_tasks(self.selected_pms_interval)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                seq_val = self.env['ir.sequence'].next_by_code('workshop.order') or '0000001'

                branch_id = vals.get('branch_id')
                branch = self.env['account.analytic.account'].browse(branch_id) if branch_id else self.env.user.default_branch_id
                b_code = (branch.code or (branch.name or '00')[:2] or '00').upper()

                if len(seq_val) >= 7:
                    year_prefix = seq_val[:2]
                    counter = seq_val[2:]
                    vals['name'] = f"JOB{b_code}{year_prefix}{counter}"
                else:
                    vals['name'] = seq_val

        records = super().create(vals_list)
        for rec in records:
            if rec.reading_km or rec.machine_hours:
                rec.selected_pms_interval = rec.nearest_pms_interval
                rec.pms_warning_accepted = False
                rec._replace_pms_tasks(rec.nearest_pms_interval)
        return records

    @api.constrains('vehicle_meter_type', 'reading_km', 'machine_hours', 'vehicle_id')
    def _check_meter_readings(self):
        for rec in self:
            # Skip meter reading validation for quick jobs
            if rec.vehicle_id and not rec.is_quick_job:
                if rec.vehicle_meter_type == 'odometer' and not rec.reading_km:
                    raise ValidationError(_("Odometer reading (KM) is required for vehicles."))
                elif rec.vehicle_meter_type == 'hours' and not rec.machine_hours:
                    raise ValidationError(_("Machine Working Hours are required for machines."))

    # Status in which the job is back on Customer Service's desk.
    CS_NOTIFY_STATUS = 'inspected'

    def _get_customer_service_users(self):
        """Active internal Customer Service users allowed on this job's branch.
        Workshop managers inherit the CS group, so they are left out to avoid noise."""
        self.ensure_one()
        cs_group = self.env.ref('workshop_management.group_workshop_customer_service')
        users = cs_group.users.filtered(
            lambda u: u.active and not u.share
            and not u.has_group('workshop_management.group_workshop_manager')
        )
        if self.branch_id and 'allowed_branch_ids' in self.env['res.users']._fields:
            users = users.filtered(
                lambda u: not u.allowed_branch_ids or self.branch_id in u.allowed_branch_ids
            )
        if self.company_id:
            users = users.filtered(lambda u: self.company_id in u.company_ids)
        return users

    def _notify_customer_service(self):
        """Give Customer Service a to-do (activity) and a chatter mention when a
        job comes back to them."""
        activity_type = self.env.ref('workshop_management.mail_activity_type_job_ready_cs', raise_if_not_found=False)
        for rec in self:
            users = rec._get_customer_service_users()
            if not users:
                continue
            existing = rec.activity_ids.filtered(lambda a: a.activity_type_id == activity_type).mapped('user_id')
            for user in users - existing:
                rec.activity_schedule(
                    'workshop_management.mail_activity_type_job_ready_cs',
                    user_id=user.id,
                    summary=_("Job %s inspected - ready for Customer Service", rec.name),
                    note=_("Final inspection is done. Please contact the customer and validate/close the job or prepare the quotation."),
                )
            rec.message_post(
                body=Markup(_("✅ Job inspected and back with <b>Customer Service</b>: %s")) % ", ".join(users.mapped('name')),
                partner_ids=users.partner_id.ids,
                message_type='comment',
                subtype_xmlid='mail.mt_note',
            )

    def _close_customer_service_activities(self):
        activity_type = self.env.ref('workshop_management.mail_activity_type_job_ready_cs', raise_if_not_found=False)
        if activity_type:
            # sudo: the user moving the job on (e.g. a manager) may not own these activities.
            self.activity_ids.filtered(lambda a: a.activity_type_id == activity_type).sudo().action_feedback(
                feedback=_("Job moved on to the next stage.")
            )

    def write(self, vals):
        new_status = vals.get('status')
        if new_status:
            entering_cs = self.filtered(lambda r: r.status != self.CS_NOTIFY_STATUS) if new_status == self.CS_NOTIFY_STATUS else self.browse()
            leaving_cs = self.filtered(lambda r: r.status == self.CS_NOTIFY_STATUS) if new_status != self.CS_NOTIFY_STATUS else self.browse()
        res = super().write(vals)
        if new_status:
            entering_cs._notify_customer_service()
            leaving_cs._close_customer_service_activities()
        # The meter reading changing means the suggested interval changes too.
        # If no tasks exist yet and meter readings or vehicle are updated during reception/inspection,
        # automatically fetch the PMS tasks for the matching interval.
        if {'reading_km', 'machine_hours', 'vehicle_id'} & set(vals):
            for rec in self:
                if rec.status in ('created', 'inspector', 'image_taken'):
                    if not rec.selected_pms_interval:
                        rec.selected_pms_interval = rec.nearest_pms_interval
                    if not rec.task_ids.filtered(lambda t: not t.is_pms_generated):
                        rec.action_fetch_pms_tasks()
        return res

    def action_view_job_details(self):
        """Open this job order in the read-only details form."""
        self.ensure_one()
        return {
            'name': _('Job Order Details'),
            'type': 'ir.actions.act_window',
            'res_model': 'workshop.order',
            'view_mode': 'form',
            'views': [(self.env.ref('workshop_management.view_workshop_order_detail_readonly_form').id, 'form')],
            'res_id': self.id,
            'target': 'current',
            'context': {'create': False, 'edit': False, 'delete': False},
        }

    def action_view_estimations(self):
        self.ensure_one()
        return {
            'name': _('Estimations'),
            'type': 'ir.actions.act_window',
            'res_model': 'workshop.estimation',
            'view_mode': 'list,form',
            'domain': [('workshop_order_id', '=', self.id)],
            'context': {'default_workshop_order_id': self.id},
        }

    def action_validate_and_close_job(self):
        for rec in self:
            if rec.status == 'closed':
                continue
            open_mrcvs = rec.mrcv_ids.filtered(lambda m: m.state not in ('approved', 'issued', 'rejected'))
            if open_mrcvs:
                raise UserError(_("Cannot close job. Uncompleted MRCVs found: %s")
                                % ', '.join(open_mrcvs.mapped('name')))

            mrvs = self.env['mrv.header'].search([('job_id', '=', rec.id)])
            open_mrvs = mrvs.filtered(lambda m: m.state not in ('approved', 'issued', 'rejected'))
            if open_mrvs:
                raise UserError(_("Cannot close job. Uncompleted MRVs found: %s")
                                % ', '.join(open_mrvs.mapped('name')))

            rec.status = 'closed'
            rec.job_close_date = fields.Date.today()

    def _get_or_create_service_product(self, name, default_code=None):
        """Return the service product used for labour / outsourcing lines."""
        domain = [
            ('type', '=', 'service'),
            '|', ('company_id', '=', False), ('company_id', '=', self.company_id.id),
        ]
        if default_code:
            product = self.env['product.product'].search(domain + [('default_code', '=', default_code)], limit=1)
            if product:
                return product

        product = self.env['product.product'].search(domain + [('name', '=', name)], limit=1)
        if not product:
            vals = {
                'name': name,
                'type': 'service',
                'company_id': self.company_id.id,
            }
            if default_code:
                vals['default_code'] = default_code
            product = self.env['product.product'].create(vals)
        return product

    def _prepare_sale_order_lines(self):
        """Prepare sale.order.line tuples for this workshop order."""
        self.ensure_one()
        line_vals = []
        if self.is_field_work:
            if self.service_charges > 0:
                service_product = self._get_or_create_service_product(
                    'Service income - Field Work', default_code='SI020'
                )
                loc = self.field_work_location or self.description or ''
                line_vals.append((0, 0, {
                    'product_id': service_product.id,
                    'name': _('Service income - Field Work (%s)') % loc if loc else _('Service income - Field Work'),
                    'product_uom_qty': 1.0,
                    'price_unit': self.service_charges,
                    'is_workshop_line': True,
                    'workshop_order_id': self.id,
                }))

            if self.hours > 0 and self.hourly_rate > 0:
                labor_product = self._get_or_create_service_product(
                    'Service income - Labor', default_code='SI001'
                )
                line_vals.append((0, 0, {
                    'product_id': labor_product.id,
                    'name': _('Service income - Labor (%.2f hours)') % self.hours,
                    'product_uom_qty': self.hours,
                    'price_unit': self.hourly_rate,
                    'is_workshop_line': True,
                    'workshop_order_id': self.id,
                }))

            if not line_vals:
                service_product = self._get_or_create_service_product(
                    'Service income - Field Work', default_code='SI020'
                )
                loc = self.field_work_location or self.description or 'Customer Location'
                line_vals.append((0, 0, {
                    'product_id': service_product.id,
                    'name': _('Service income - Field Work (%s)') % loc,
                    'product_uom_qty': 1.0,
                    'price_unit': self.service_charges or 0.0,
                    'is_workshop_line': True,
                    'workshop_order_id': self.id,
                }))
        else:
            mrcvs = self.mrcv_ids.filtered(lambda m: m.state in ('approved', 'issued'))
            mrcv_line_ids = mrcvs.line_ids.filtered(lambda l: l.quantity > 0)

            delivered_by_line = {}
            if mrcv_line_ids:
                groups = self.env['mrv.line']._read_group(
                    [('mrcv_line_id', 'in', mrcv_line_ids.ids)],
                    groupby=['mrcv_line_id'],
                    aggregates=['quantity:sum'],
                )
                delivered_by_line = {line.id: qty for line, qty in groups}

            product_qtys = defaultdict(float)
            for mrcv_line in mrcv_line_ids:
                remaining_qty = mrcv_line.quantity - delivered_by_line.get(mrcv_line.id, 0.0)
                if float_compare(remaining_qty, 0.0, precision_digits=4) > 0:
                    product_qtys[mrcv_line.product_id] += remaining_qty

            if product_qtys:
                for product, qty in product_qtys.items():
                    line_vals.append((0, 0, {
                        'product_id': product.id,
                        'product_uom_qty': qty,
                        'is_workshop_line': True,
                        'workshop_order_id': self.id,
                    }))

            # Add Service income - Labor [SI001]
            if self.hours > 0 and self.hourly_rate > 0:
                labor_product = self._get_or_create_service_product('Service income - Labor', default_code='SI001')
                line_vals.append((0, 0, {
                    'product_id': labor_product.id,
                    'name': _('Service income - Labor (%.2f hours)') % self.hours,
                    'product_uom_qty': self.hours,
                    'price_unit': self.hourly_rate,
                    'is_workshop_line': True,
                    'workshop_order_id': self.id,
                }))

            # Add Outsourced Job
            if self.is_outsourced and self.outsourced_price > 0:
                outsource_product = self._get_or_create_service_product('Service income - External Work / Outsource', default_code='SI012')
                line_vals.append((0, 0, {
                    'product_id': outsource_product.id,
                    'name': _('Service income - External Work / Outsource'),
                    'product_uom_qty': 1.0,
                    'price_unit': self.outsourced_price,
                    'is_workshop_line': True,
                    'workshop_order_id': self.id,
                }))

            # Add Service Charges (if any)
            if self.service_charges > 0:
                service_product = self._get_or_create_service_product('Service income - Workshop Service', default_code='SI010')
                line_vals.append((0, 0, {
                    'product_id': service_product.id,
                    'name': _('Service income - Workshop Service'),
                    'product_uom_qty': 1.0,
                    'price_unit': self.service_charges,
                    'is_workshop_line': True,
                    'workshop_order_id': self.id,
                }))

            # Fallback if no parts or labor were recorded yet, ensure at least one service line exists
            if not line_vals:
                service_product = self._get_or_create_service_product('Service income - Workshop Service', default_code='SI010')
                line_vals.append((0, 0, {
                    'product_id': service_product.id,
                    'name': _('Service income - Workshop Service (%s)') % self.name,
                    'product_uom_qty': 1.0,
                    'price_unit': self.total_bill or 0.0,
                    'is_workshop_line': True,
                    'workshop_order_id': self.id,
                }))

        return line_vals

    def action_open_merge_quotation_wizard(self):
        """Open the Merge Quotation Wizard for self."""
        if not self.env.user.has_group('workshop_management.group_workshop_customer_service'):
            raise UserError(_("Only Customer Service users can merge Job Orders into a Sales Order."))
        records = self.exists()
        default_customer_id = False
        if records:
            customers = records.mapped('customer_id')
            if len(set(customers.ids)) == 1:
                default_customer_id = customers[0].id
            elif len(set(customers.ids)) > 1:
                raise UserError(_("All selected Job Orders must belong to the same customer."))
        return {
            'name': _('Merge Job Orders into Sales Order'),
            'type': 'ir.actions.act_window',
            'res_model': 'workshop.merge.quotation.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_customer_id': default_customer_id,
                'default_order_ids': [(6, 0, records.ids)],
            }
        }

    def action_create_quotation_from_mrcv(self):
        """Button entry point: build the quotation and open it.
        If multiple jobs are selected, or other candidate jobs/draft SO exist for the customer,
        open the merge wizard.
        """
        if len(self) > 1:
            return self.action_open_merge_quotation_wizard()

        self.ensure_one()

        # Check if customer has other eligible job orders or existing draft sales order
        other_jobs = self.env['workshop.order'].search([
            ('customer_id', '=', self.customer_id.id),
            ('id', '!=', self.id),
            ('status', 'not in', ('created', 'inspector', 'image_taken', 'invoiced')),
            ('company_id', '=', self.company_id.id),
        ], limit=1)
        existing_draft_so = self.env['sale.order'].search([
            ('partner_id', '=', self.customer_id.id),
            ('state', 'in', ('draft', 'sent')),
            '|', ('workshop_order_id', '!=', False), ('workshop_order_ids', '!=', False),
        ], limit=1)

        if other_jobs or existing_draft_so:
            return self.action_open_merge_quotation_wizard()

        sale_order = self._create_quotation_from_mrcv()
        if not sale_order:
            return False
        self.invalidate_recordset(['sale_order_id'])
        return {
            'name': _('Sale Order'),
            'type': 'ir.actions.act_window',
            'res_model': 'sale.order',
            'view_mode': 'form',
            'res_id': sale_order.id,
            'target': 'current',
        }

    def _create_quotation_from_mrcv(self):
        self.ensure_one()
        if self.sale_order_id:
            raise UserError(_("A Sales Order has already been created for this Job Order."))
        if not self.customer_id:
            raise UserError(_("Please select a Customer before creating a Sales Order."))

        workshop_warehouse = self._get_workshop_warehouse(raise_if_not_found=True)

        so_vals = {
            'partner_id': self.customer_id.id,
            'company_id': self.company_id.id,
            'origin': self.name,
            'workshop_order_id': self.id,
            'workshop_order_ids': [(6, 0, [self.id])],
            'warehouse_id': workshop_warehouse.id,
        }
        
        so_fields = self.env['sale.order']._fields
        if 'branch_id' in so_fields:
            so_vals['branch_id'] = self.branch_id.id
        if 'job_number' in so_fields:
            so_vals['job_number'] = self.name
        if 'plate_number' in so_fields and self.vehicle_id:
            so_vals['plate_number'] = self.vehicle_id.name

        line_vals = self._prepare_sale_order_lines()
        if line_vals:
            so_vals['order_line'] = line_vals

        return self.env['sale.order'].create(so_vals)

    def action_view_sale_order(self):
        self.ensure_one()
        if not self.sale_order_id:
            raise UserError(_("No Sales Order linked to this Job."))
        return {
            'name': 'Sale Order',
            'type': 'ir.actions.act_window',
            'res_model': 'sale.order',
            'view_mode': 'form',
            'res_id': self.sale_order_id.id,
            'target': 'current',
        }

    def action_print_estimation(self):
        sale_orders = self.mapped('sale_order_id')
        if not sale_orders:
            raise UserError(_("No Sales Order linked to the selected Job(s)."))
        return self.env.ref('sale.action_report_saleorder').report_action(sale_orders)

    @api.depends('job_open_date', 'job_close_date')
    def _compute_opened_closed_counts(self):
        for rec in self:
            rec.opened_count = 1 if rec.job_open_date else 0
            rec.closed_count = 1 if rec.job_close_date else 0


    def action_open_mrcv(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': 'Create MRCV',
            'res_model': 'mrcv.header',
            'view_mode': 'form',
            'view_id': self.env.ref('workshop_management.view_mrcv_header_form').id,
            'target': 'current',
            'context': {
                'default_workshop_order_id': self.id,
                'default_partner_id': self.customer_id.id,
                'requester_branch_id':self.branch_id.id,
            }
        }

    def action_send_to_inspection(self):
        for rec in self.filtered(lambda r: r.status == 'created'):
            if not rec.accessory_line_ids:
                raise UserError(_(
                    "Job %s: Please fill the Accessories list before sending for initial inspection."
                ) % rec.name)
            rec.status = 'inspector'
            if not rec.job_open_date:
                rec.job_open_date = fields.Date.today()

    def action_mark_image_taken(self):
        """Inspector marks that the mandatory reception photos have been taken."""
        for rec in self.filtered(lambda r: r.status == 'inspector'):
            captured_zones = rec.image_ids.filtered(lambda i: i.image).mapped('name')
            required_zones = ['Front View'] if rec.vehicle_type == 'machine' else MANDATORY_PHOTO_ZONES
            missing = [z for z in required_zones if z not in captured_zones]
            if missing:
                raise UserError(_(
                    "Job %(name)s: Please capture photos for the following mandatory sections "
                    "before marking as Image Taken:\n- %(zones)s",
                    name=rec.name, zones="\n- ".join(missing),
                ))
            rec.status = 'image_taken'

    def action_mark_pms_checked(self):
        """Inspector marks that PMS is checked and tasks are added."""
        for rec in self.filtered(lambda r: r.status == 'image_taken'):
            if not rec.task_ids:
                rec.action_fetch_pms_tasks()
            if not rec.task_ids:
                raise UserError(_(
                    "Job %s: No PMS tasks found for this vehicle model/interval. Please add tasks manually before marking as PMS Checked."
                ) % rec.name)
            rec.status = 'pms_checked'

    def action_section_done(self):
        """Section Lead confirms all tasks in their section are completed."""
        for rec in self.filtered(lambda r: r.status == 'inprogress'):
            # Find the section managed by the current user
            current_user_section = self.env['workshop.section'].search([
                ('manager_id.user_id', '=', self.env.user.id)
            ])
            if not current_user_section:
                # Fallback: allow any section manager to mark their tasks done
                my_tasks = rec.task_ids
            else:
                my_tasks = rec.task_ids.filtered(
                    lambda t: t.workshop_section_id in current_user_section
                )

            if not my_tasks:
                raise UserError(_("No tasks found for your section on this Job Order."))

            open_tasks = my_tasks.filtered(lambda t: t.status not in ('closed', 'reviewed', 'completed'))
            if open_tasks:
                task_names = ', '.join(open_tasks.mapped('description') or ['(unnamed)'])
                raise UserError(_(
                    "Job %(name)s: The following tasks in your section are not yet completed:\n%(tasks)s\n\n"
                    "Please ensure all your section's tasks are completed before confirming.",
                    name=rec.name, tasks=task_names,
                ))
            # Mark section tasks as reviewed
            for task in my_tasks.filtered(lambda t: t.status == 'completed'):
                task.sudo().status = 'reviewed'

            # If all tasks across all sections on this Job Order are reviewed or closed, move status to section_approved
            all_done = not rec.task_ids.filtered(lambda t: t.status not in ('closed', 'reviewed'))
            if all_done:
                rec.status = 'section_approved'

    def action_finish_work(self):
        """Technical Manager approves the job order — requires all tasks to be reviewed/closed.
        Also clears any previous return remarks."""
        for rec in self.filtered(lambda r: r.status in ('inprogress', 'section_approved')):
            open_tasks = rec.task_ids.filtered(
                lambda t: t.status not in ('closed', 'reviewed')
            )
            if open_tasks:
                task_names = ', '.join(open_tasks.mapped('description') or ['(unnamed)'])
                raise UserError(_(
                    "Job %(name)s: The following tasks are not yet completed:\n%(tasks)s\n\n"
                    "Please ensure all tasks across all sections are Reviewed or Closed before proceeding.",
                    name=rec.name, tasks=task_names,
                ))
            rec.task_ids.filtered(lambda t: t.status == 'reviewed').write({'status': 'closed'})
            rec.write({
                'status': 'finished',
                'return_remark': False, # Clear remark once work is finished again
            })

    def action_return_to_technical(self):
        """Inspector returns job to Technical Manager with a remark via wizard."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': 'Return to Technical Manager',
            'res_model': 'workshop.return.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_job_id': self.id}
        }

    def action_mark_final_inspected(self):
        """Final inspection done by Inspector."""
        for rec in self.filtered(lambda r: r.status == 'finished'):
            captured_zones = rec.final_image_ids.filtered(lambda i: i.image).mapped('name')
            required_zones = ['Front View'] if rec.vehicle_type == 'machine' else MANDATORY_PHOTO_ZONES
            missing = [z for z in required_zones if z not in captured_zones]
            if missing:
                raise UserError(_(
                    "Job %(name)s: Please capture FINAL photos for the following mandatory sections "
                    "before marking as Job Inspected:\n- %(zones)s",
                    name=rec.name, zones="\n- ".join(missing),
                ))
            if not rec.final_reading_km and not rec.final_machine_hours:
                raise UserError(_(
                    "Job %s: Please fill either the Final Odometer or Final Machine Working Hours."
                ) % rec.name)
            rec.status = 'inspected'

    def action_assign_tech(self):
        """Technical Manager / CS estimates tasks and assigns them to sections and mechanics."""
        for rec in self:
            valid_statuses = ('created', 'proforma', 'invoiced', 'pms_checked') if rec.is_field_work else ('pms_checked',)
            if rec.status not in valid_statuses:
                continue
            # Field work gate: per diem must be approved before assigning tasks
            if rec.is_field_work and not rec.perdiem_approved:
                raise UserError(_(
                    "Job %s is a Field Work job. Tasks cannot be assigned to sections until "
                    "at least one Per Diem request is approved or paid. "
                    "Please request and approve the Per Diem first."
                ) % rec.name)
            if not rec.task_ids:
                raise UserError(_("Job %s: Please add at least one task before assigning.") % rec.name)
            
            # If a primary mechanic is set on the job, propagate to tasks lacking a technician
            if rec.technician_id:
                for task in rec.task_ids:
                    if not task.technician_id:
                        task.technician_id = rec.technician_id
                    if not task.workshop_section_id and rec.technician_id.section_id:
                        task.workshop_section_id = rec.technician_id.section_id

            if any(not t.workshop_section_id for t in rec.task_ids):
                raise UserError(_(
                    "Job %s: Please ensure all tasks are assigned to a section or mechanic first."
                ) % rec.name)
            if any(t.estimated_hours <= 0 for t in rec.task_ids):
                raise UserError(_(
                    "Job %s: Please fill estimated hours greater than zero for every task "
                    "before assigning the tasks to sections."
                ) % rec.name)

            rec.status = 'assigned'
            for task in rec.task_ids:
                if task.status == 'created':
                    task.status = 'assigned'

    def action_open_outsource_request_wizard(self):
        """Mechanic opens wizard to request outsourcing for this job."""
        self.ensure_one()
        return {
            'name': _('Request Outsource Job'),
            'type': 'ir.actions.act_window',
            'res_model': 'workshop.outsource.request.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_job_id': self.id,
            }
        }

    def _get_workshop_warehouse(self, raise_if_not_found=False):
        """Find the designated workshop warehouse for this job order.
        Only returns warehouses flagged with is_workshop=True or matching workshop name/code patterns.
        Does NOT fall back to regular main/commercial stores, and does NOT fall back to other branches
        when a specific branch is assigned to the job order.
        If raise_if_not_found is True and no workshop warehouse is found, raises ValidationError.
        """
        self.ensure_one()
        wh = None
        company_id = self.company_id.id if self.company_id else self.env.company.id

        if getattr(self, 'warehouse_id', False):
            if getattr(self.warehouse_id, 'is_workshop', False):
                return self.warehouse_id

        # 1. If job has a branch, strictly search within that branch & company
        if self.branch_id:
            wh = self.env['stock.warehouse'].search([
                ('branch_id', '=', self.branch_id.id),
                ('is_workshop', '=', True),
                ('company_id', '=', company_id),
            ], limit=1)

            if not wh:
                wh = self.env['stock.warehouse'].search([
                    ('branch_id', '=', self.branch_id.id),
                    ('company_id', '=', company_id),
                    '|', '|',
                    ('name', 'ilike', 'workshop'),
                    ('name', 'ilike', 'garadje'),
                    ('code', 'ilike', 'J'),
                ], limit=1)
                if wh and hasattr(wh, 'is_workshop') and not wh.is_workshop:
                    wh.write({'is_workshop': True})
        else:
            # 2. If no branch on job, search for any workshop warehouse in company
            wh = self.env['stock.warehouse'].search([
                ('is_workshop', '=', True),
                ('company_id', '=', company_id),
            ], limit=1)

            if not wh:
                wh = self.env['stock.warehouse'].search([
                    ('company_id', '=', company_id),
                    '|', '|',
                    ('name', 'ilike', 'workshop'),
                    ('name', 'ilike', 'garadje'),
                    ('code', 'ilike', 'J'),
                ], limit=1)
                if wh and hasattr(wh, 'is_workshop') and not wh.is_workshop:
                    wh.write({'is_workshop': True})

            if not wh:
                wh = self.env['stock.warehouse'].search([
                    ('is_workshop', '=', True),
                ], limit=1)

        if not wh and raise_if_not_found:
            branch_name = self.branch_id.name if self.branch_id else _('Unassigned')
            company_name = self.company_id.name if self.company_id else self.env.company.name
            raise ValidationError(_(
                "No Workshop Warehouse configured for branch '%(branch)s' (Company: %(company)s).\n\n"
                "Sales Orders created from Workshop Jobs must use a designated Workshop Warehouse. "
                "Please configure a workshop warehouse under Inventory > Configuration > Warehouses with 'Is Workshop Warehouse' checked.",
                branch=branch_name, company=company_name,
            ))

        return wh

    def action_create_field_work_quotation(self):
        """Create or update a service-only proforma Sales Order for a field work job.
        No MRCV/MRV involved — the SO contains service lines (service charges, labour).
        Always ensures at least one product line is present to avoid sale order validation errors.
        """
        self.ensure_one()
        if not self.customer_id:
            raise UserError(_("Please select a Customer before generating the proforma invoice."))
        if not self.is_field_work:
            raise UserError(_("This action is only available for Field Work jobs."))

        if self.sale_order_id and self.sale_order_id.state not in ('draft', 'sent'):
            raise UserError(_("A confirmed Sales Order (%s) already exists for this Job Order and cannot be edited.") % self.sale_order_id.name)

        workshop_warehouse = self._get_workshop_warehouse(raise_if_not_found=True)

        so_vals = {
            'partner_id': self.customer_id.id,
            'company_id': self.company_id.id,
            'origin': self.name,
            'workshop_order_id': self.id,
            'workshop_order_ids': [(6, 0, [self.id])],
            'warehouse_id': workshop_warehouse.id,
        }

        so_fields = self.env['sale.order']._fields
        if 'branch_id' in so_fields:
            so_vals['branch_id'] = self.branch_id.id
        if 'job_number' in so_fields:
            so_vals['job_number'] = self.name
        if 'plate_number' in so_fields and self.vehicle_id:
            so_vals['plate_number'] = self.vehicle_id.name

        line_vals = []

        # Add service charges line (main field work fee)
        if self.service_charges > 0:
            service_product = self._get_or_create_service_product(
                'Service income - Field Work', default_code='SI020'
            )
            line_vals.append((0, 0, {
                'product_id': service_product.id,
                'name': _('Service income - Field Work (%s)') % (self.field_work_location or self.description or ''),
                'product_uom_qty': 1.0,
                'price_unit': self.service_charges,
                'is_workshop_line': True,
            }))

        # Add labour line if hours and rate are set
        if self.hours > 0 and self.hourly_rate > 0:
            labor_product = self._get_or_create_service_product(
                'Service income - Labor', default_code='SI001'
            )
            line_vals.append((0, 0, {
                'product_id': labor_product.id,
                'name': _('Service income - Labor (%.2f hours)') % self.hours,
                'product_uom_qty': self.hours,
                'price_unit': self.hourly_rate,
                'is_workshop_line': True,
            }))

        # Fallback: if no lines added yet, add default Field Work Service product line so SO is never empty
        if not line_vals:
            service_product = self._get_or_create_service_product(
                'Service income - Field Work', default_code='SI020'
            )
            line_vals.append((0, 0, {
                'product_id': service_product.id,
                'name': _('Service income - Field Work (%s)') % (self.field_work_location or self.description or 'Customer Location'),
                'product_uom_qty': 1.0,
                'price_unit': self.service_charges or 0.0,
                'is_workshop_line': True,
            }))

        if self.sale_order_id:
            # Update existing draft sales order
            self.sale_order_id.order_line.unlink()
            so_vals['order_line'] = line_vals
            self.sale_order_id.write(so_vals)
            sale_order = self.sale_order_id
            self.message_post(body=_("Updated Proforma Invoice (%s) with latest charges and labor hours.") % sale_order.name)
        else:
            so_vals['order_line'] = line_vals
            sale_order = self.env['sale.order'].create(so_vals)
            self.write({
                'status': 'proforma',
                'sale_order_id': sale_order.id,
            })
            self.invalidate_recordset(['sale_order_id'])
            self.message_post(body=_("Generated Proforma Invoice (%s).") % sale_order.name)

        return {
            'name': _('Proforma Invoice'),
            'type': 'ir.actions.act_window',
            'res_model': 'sale.order',
            'view_mode': 'form',
            'res_id': sale_order.id,
            'target': 'current',
        }

    def action_view_perdiem_requests(self):
        """Open the per diem requests linked to this field work job."""
        self.ensure_one()
        context = {
            'default_workshop_order_id': self.id,
        }
        if self.technician_id and self.technician_id.employee_id:
            context['default_employee_id'] = self.technician_id.employee_id.id
        elif self.task_ids.mapped('technician_id.employee_id'):
            context['default_employee_id'] = self.task_ids.mapped('technician_id.employee_id')[0].id

        return {
            'name': _('Per Diem Requests'),
            'type': 'ir.actions.act_window',
            'res_model': 'perdiem.request',
            'view_mode': 'list,form',
            'domain': [('workshop_order_id', '=', self.id)],
            'context': context,
        }


    def action_approve_outsource(self):
        """Technical Manager approves the mechanic's outsource request."""
        for rec in self:
            if not rec.is_outsource_requested:
                raise UserError(_("No outsource request pending for job %s.") % rec.name)
            margin = rec.outsource_margin or self.env.company.workshop_outsource_margin or 15.0
            rec.write({
                'is_outsourced': True,
                'outsource_margin': margin,
                'outsource_status': 'approved',
            })
            rec.message_post(body=_("✅ <strong>Outsource Request Approved</strong> by %s (Configured Margin: %s%%).") % (self.env.user.name, margin))
            try:
                self.env['bus.bus']._sendone('workshop_updates', 'outsource_updated', {
                    'job_id': rec.id,
                    'status': 'approved',
                    'message': _("Outsource request for %s approved.") % rec.name,
                })
            except Exception:
                pass

    def action_reject_outsource(self):
        """Technical Manager rejects the mechanic's outsource request."""
        for rec in self:
            rec.write({
                'is_outsource_requested': False,
                'outsource_status': 'rejected',
            })
            rec.message_post(body=_("❌ <strong>Outsource Request Rejected</strong> by %s.") % self.env.user.name)
            try:
                self.env['bus.bus']._sendone('workshop_updates', 'outsource_updated', {
                    'job_id': rec.id,
                    'status': 'rejected',
                    'message': _("Outsource request for %s rejected.") % rec.name,
                })
            except Exception:
                pass

    def action_send_outsource_to_final_inspection(self):
        """Sends the outsourced job directly to final inspection (finished state)."""
        for rec in self:
            if not rec.is_outsourced:
                raise UserError(_("This job is not marked as outsourced."))
            if rec.outsourced_cost <= 0:
                raise UserError(_("Please specify a valid Outsource Cost before sending to final inspection."))
            if not rec.outsource_attachment:
                raise UserError(_("Please upload the Outsource Attachment before sending to final inspection."))
            rec.status = 'finished'

    def action_assign_to_tech(self):
        """Section Lead assigns to Technicians."""
        for rec in self.filtered(lambda r: r.status == 'assigned'):
            if not rec.task_ids:
                raise UserError(_("Job %s: There are no tasks to assign.") % rec.name)
            if any(not t.technician_id for t in rec.task_ids):
                raise UserError(_(
                    "Job %s: Please ensure all tasks have an assigned technician before proceeding."
                ) % rec.name)
            if any(t.estimated_hours <= 0 for t in rec.task_ids):
                raise UserError(_(
                    "Job %s: One or more tasks have no estimated hours. "
                    "Please return the job to the Technical Manager."
                ) % rec.name)
            rec.status = 'inprogress'
            for task in rec.task_ids:
                if task.status == 'created':
                    task.status = 'assigned'

    def action_add_picture(self):
        self.ensure_one()
        new_image = self.env['workshop.order.image'].create({
            'job_order_id': self.id,
            'name': 'New Photo'
        })
        return {
            'type': 'ir.actions.act_window',
            'name': 'Capture Photo',
            'res_model': 'workshop.order.image',
            'view_mode': 'form',
            'res_id': new_image.id,
            'target': 'new',
        }

    def action_view_full_details(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': 'Job Details',
            'res_model': 'workshop.order',
            'view_mode': 'form',
            'res_id': self.id,
            'views': [(self.env.ref('workshop_management.view_workshop_order_form').id, 'form')],
            'target': 'current',
        }


    @api.depends('mrcv_ids')
    def _compute_mrcv_count(self):
        for rec in self:
            rec.mrcv_count = len(rec.mrcv_ids)

    @api.depends('is_quick_job', 'mrcv_ids', 'mrcv_ids.state')
    def _compute_all_mrcvs_issued(self):
        for rec in self:
            if not rec.is_quick_job or not rec.mrcv_ids:
                rec.all_mrcvs_issued = False
            else:
                rec.all_mrcvs_issued = all(m.state == 'issued' for m in rec.mrcv_ids)

    def _sync_materials_from_sale_order(self):
        """Synchronize storable material lines and labor from linked Sales Order to Quick Job Order."""
        self.ensure_one()
        if not self.sale_order_id:
            return

        storable_lines = self.sale_order_id.order_line.filtered(
            lambda l: l.product_id.type in ('consu', 'product') and l.product_uom_qty > 0
        )
        service_lines = self.sale_order_id.order_line.filtered(
            lambda l: l.product_id.type == 'service' and l.product_uom_qty > 0
        )

        if service_lines:
            total_labor = sum(service_lines.mapped('product_uom_qty'))
            self.quick_labor_hours = total_labor
            if service_lines[0].price_unit:
                self.hourly_rate = service_lines[0].price_unit

        default_wh = self._get_workshop_warehouse()
        existing_lines = {l.product_id.id: l for l in self.quick_material_line_ids}
        so_product_ids = set()

        for so_line in storable_lines:
            prod = so_line.product_id
            so_product_ids.add(prod.id)
            if prod.id in existing_lines:
                existing_lines[prod.id].quantity = so_line.product_uom_qty
            else:
                self.env['workshop.quick.material.line'].create({
                    'workshop_order_id': self.id,
                    'product_id': prod.id,
                    'quantity': so_line.product_uom_qty,
                    'uom_id': so_line.product_uom.id or prod.uom_id.id,
                    'warehouse_id': default_wh.id if default_wh else False,
                })

        for prod_id, line in existing_lines.items():
            if prod_id not in so_product_ids:
                line.unlink()

    def action_sync_from_sale_order(self):
        """Action for users to manually pull latest lines from Sales Order to Quick Job Order."""
        self.ensure_one()
        if not self.sale_order_id:
            raise UserError(_("No Sales Order / Proforma found to sync from."))
        self._sync_materials_from_sale_order()
        return True

    def action_quick_process(self):
        """Step 1: Create MRCVs and draft pickings per warehouse."""
        self.ensure_one()

        # Acquire a row-level lock on this job order record to prevent concurrent
        # double-clicks from both passing the mrcv_ids guard and creating duplicate
        # pickings. The lock is released automatically when the transaction ends.
        self.env.cr.execute(
            "SELECT id FROM workshop_order WHERE id = %s FOR UPDATE NOWAIT",
            (self.id,)
        )

        if not self.customer_id:
            raise UserError(_("Please select a Customer."))

        # If linked to a Sales Order, synchronize storable materials first
        if self.sale_order_id:
            self._sync_materials_from_sale_order()

        if not self.quick_material_line_ids:
            raise UserError(_("Please add at least one material line (either in the Sales Quotation or in Materials / Parts)."))

        errors = []
        for line in self.quick_material_line_ids:
            if not line.warehouse_id:
                raise UserError(_("Please select a Warehouse for product %s.") % line.product_id.name)
            line._check_availability(raise_on_error=True)

            line._compute_workshop_and_price_status()
            if line.is_workshop_stock_negative:
                errors.append(
                    _("• %(product)s: %(warning)s") % {
                        'product': line.product_id.display_name,
                        'warning': line.workshop_stock_warning or _("Workshop stock is currently negative."),
                    }
                )
            if line.is_price_outdated:
                date_str = line.price_last_updated.strftime('%Y-%m-%d') if line.price_last_updated else _("No price history")
                errors.append(
                    _("• %(product)s: Price is outdated (last updated: %(date)s). Please notify Costing.") % {
                        'product': line.product_id.display_name,
                        'date': date_str,
                    }
                )

        if errors:
            raise UserError(
                _("Cannot create MRCVs & Deliveries due to the following issue(s):\n\n%s") % "\n\n".join(errors)
            )

        if self.mrcv_ids:
            raise UserError(_("MRCVs have already been created for this Quick Job."))

        # Group material lines by warehouse
        lines_by_warehouse = {}
        for line in self.quick_material_line_ids:
            wh = line.warehouse_id
            if wh not in lines_by_warehouse:
                lines_by_warehouse[wh] = []
            lines_by_warehouse[wh].append(line)

        # Create an approved MRCV + draft picking per warehouse
        for wh, lines in lines_by_warehouse.items():
            mrcv_lines = []
            for line in lines:
                mrcv_lines.append((0, 0, {
                    'product_id': line.product_id.id,
                    'quantity': line.quantity,
                    'uom_id': line.uom_id.id or line.product_id.uom_id.id,
                }))

            mrcv = self.env['mrcv.header'].create({
                'workshop_order_id': self.id,
                'partner_id': self.customer_id.id,
                'requester_branch_id': self.branch_id.id,
                'issuer_warehouse': wh.id,
                'company_id': self.company_id.id,
                'line_ids': mrcv_lines,
            })

            # Quick jobs create the approved MRCV and feeding transfer in assigned
            # state, leaving the transfer for the storeman to physically issue and validate.
            mrcv.with_context(skip_readonly_check=True).write({'state': 'approved'})
            mrcv._create_feeding_transfer()

    def action_view_quick_mrcvs(self):
        """Open the list of MRCVs linked to this Quick Job Order."""
        self.ensure_one()
        action = {
            'name': 'MRCVs',
            'type': 'ir.actions.act_window',
            'res_model': 'mrcv.header',
            'view_mode': 'list,form',
            'domain': [('workshop_order_id', '=', self.id)],
            'context': {
                'default_workshop_order_id': self.id,
                'default_partner_id': self.customer_id.id,
            },
        }
        if self.mrcv_count == 1:
            action['view_mode'] = 'form'
            action['res_id'] = self.mrcv_ids[0].id
        return action

    def action_quick_create_proforma(self):
        """Generate a standalone proforma PDF without creating a sales order."""
        self.ensure_one()
        if not self.customer_id:
            raise UserError(_("Please select a Customer before generating the Proforma Invoice."))

        line_vals = []
        pricelist = self.customer_id.with_company(
            self.company_id
        ).property_product_pricelist
        currency = pricelist.currency_id if pricelist else self.company_id.currency_id
        fiscal_position = self.customer_id.with_company(
            self.company_id
        ).property_account_position_id
        for mat_line in self.quick_material_line_ids:
            if mat_line.quantity <= 0:
                continue
            product = mat_line.product_id
            uom = mat_line.uom_id or product.uom_id
            price_unit = (
                pricelist._get_product_price(
                    product,
                    mat_line.quantity,
                    uom=uom,
                    date=fields.Date.context_today(self),
                )
                if pricelist
                else product.list_price
            )
            taxes = product.taxes_id._filter_taxes_by_company(self.company_id)
            if fiscal_position:
                taxes = fiscal_position.map_tax(taxes)
            line_vals.append({
                'product_id': product.id,
                'name': product.get_product_multiline_description_sale() or product.display_name,
                'quantity': mat_line.quantity,
                'uom_id': uom.id,
                'price_unit': price_unit,
                'tax_ids': [(6, 0, taxes.ids)],
            })

        if self.quick_labor_hours > 0 and self.hourly_rate > 0:
            labor_product = self.env['product.product'].search([
                ('type', '=', 'service'),
                ('default_code', '=', 'SI001'),
                '|',
                ('company_id', '=', False),
                ('company_id', '=', self.company_id.id),
            ], limit=1)
            labor_taxes = (
                labor_product.taxes_id._filter_taxes_by_company(self.company_id)
                if labor_product
                else self.env['account.tax']
            )
            if fiscal_position:
                labor_taxes = fiscal_position.map_tax(labor_taxes)
            labor_price = self.company_id.currency_id._convert(
                self.hourly_rate,
                currency,
                self.company_id,
                fields.Date.context_today(self),
            )
            line_vals.append({
                'product_id': labor_product.id if labor_product else False,
                'name': _('Service income - Labor (%.2f hours)') % self.quick_labor_hours,
                'quantity': self.quick_labor_hours,
                'uom_id': labor_product.uom_id.id if labor_product else False,
                'price_unit': labor_price,
                'tax_ids': [(6, 0, labor_taxes.ids)],
            })

        if not line_vals:
            raise UserError(_("Add at least one material or labor line before generating the proforma invoice."))

        proforma_vals = {
            'name': self.name,
            'date': fields.Date.context_today(self),
            'partner_id': self.customer_id.id,
            'company_id': self.company_id.id,
            'currency_id': currency.id,
            'source_reference': self.name,
            'vehicle_reference': self.vehicle_id.display_name if self.vehicle_id else False,
        }
        if self.quick_proforma_id:
            self.quick_proforma_id.write(proforma_vals)
            proforma = self.quick_proforma_id
            existing_lines = proforma.line_ids.sorted(
                key=lambda line: (line.sequence, line.id)
            )
            for index, values in enumerate(line_vals):
                if index < len(existing_lines):
                    existing_lines[index].write(values)
                else:
                    self.env['custom.sale.proforma.line'].create({
                        **values,
                        'proforma_id': proforma.id,
                    })
            existing_lines[len(line_vals):].sudo().unlink()
        else:
            proforma_vals['line_ids'] = [
                (0, 0, values) for values in line_vals
            ]
            proforma = self.env['custom.sale.proforma'].create(proforma_vals)
            self.write({'quick_proforma_id': proforma.id})

        return self.env.ref(
            'custom_sale_proforma.action_report_standalone_proforma'
        ).report_action(proforma)

    def action_print_quick_proforma(self):
        """Print the Pro-Forma Invoice report for the linked Sales Order."""
        self.ensure_one()
        if not self.sale_order_id:
            raise UserError(_("No Sales Order / Proforma found. Please generate the proforma first."))
        report = self.env.ref('sale.action_report_pro_forma_invoice', raise_if_not_found=False)
        if report:
            return report.report_action(self.sale_order_id)
        return self.env.ref('sale.action_report_saleorder').with_context(proforma=True).report_action(self.sale_order_id)

    def action_quick_create_sale(self):
        """Step 3: Finalize Sales Order after all MRCVs are issued, then close the job."""
        self.ensure_one()
        non_issued = self.mrcv_ids.filtered(lambda m: m.state != 'issued')
        if non_issued:
            raise UserError(_(
                "The following MRCVs are not yet issued:\n%s\n\n"
                "Please have the storekeeper validate the deliveries first."
            ) % "\n".join(non_issued.mapped('name')))

        if not self.sale_order_id:
            sale_order = self._create_quotation_from_mrcv()
        else:
            sale_order = self.sale_order_id
            # Synchronize quantities from actual issued MRCVs if SO is still in draft/sent
            if sale_order.state in ('draft', 'sent'):
                mrcvs = self.mrcv_ids.filtered(lambda m: m.state in ('approved', 'issued'))
                mrcv_line_ids = mrcvs.line_ids.filtered(lambda l: l.quantity > 0)
                delivered_by_line = {}
                if mrcv_line_ids:
                    groups = self.env['mrv.line']._read_group(
                        [('mrcv_line_id', 'in', mrcv_line_ids.ids)],
                        groupby=['mrcv_line_id'],
                        aggregates=['quantity:sum'],
                    )
                    delivered_by_line = {line.id: qty for line, qty in groups}

                product_qtys = defaultdict(float)
                for mrcv_line in mrcv_line_ids:
                    remaining_qty = mrcv_line.quantity - delivered_by_line.get(mrcv_line.id, 0.0)
                    if float_compare(remaining_qty, 0.0, precision_digits=4) > 0:
                        product_qtys[mrcv_line.product_id] += remaining_qty

                # Preserve custom pricing/discounts/taxes by updating matching lines instead of deleting them
                existing_storable_lines = {l.product_id.id: l for l in sale_order.order_line if l.product_id.type in ('consu', 'product')}
                for product, qty in product_qtys.items():
                    if product.id in existing_storable_lines:
                        existing_storable_lines[product.id].product_uom_qty = qty
                    else:
                        sale_order.order_line = [(0, 0, {
                            'product_id': product.id,
                            'product_uom_qty': qty,
                            'is_workshop_line': True,
                        })]

                # Ensure labor service line is included if specified on quick order and not yet on SO
                if self.quick_labor_hours > 0 and self.hourly_rate > 0:
                    labor_lines = sale_order.order_line.filtered(lambda l: l.product_id.type == 'service')
                    if not labor_lines:
                        labor_product = self._get_or_create_service_product('Service income - Labor', default_code='SI001')
                        sale_order.order_line = [(0, 0, {
                            'product_id': labor_product.id,
                            'name': _('Service income - Labor (%.2f hours)') % self.quick_labor_hours,
                            'product_uom_qty': self.quick_labor_hours,
                            'price_unit': self.hourly_rate,
                            'is_workshop_line': True,
                        })]

        self.status = 'closed'
        self.job_close_date = fields.Date.today()
        self.invalidate_recordset(['sale_order_id'])
        self.message_post(body=_("Quick Job closed. Sales Order (%s) is ready for confirmation and invoicing.") % sale_order.name)

        if sale_order:
            return {
                'name': _('Sale Order'),
                'type': 'ir.actions.act_window',
                'res_model': 'sale.order',
                'view_mode': 'form',
                'res_id': sale_order.id,
                'target': 'current',
            }




class WorkshopOrderImage(models.Model):
    _name = "workshop.order.image"
    _description = "Job Order Image"

    job_order_id = fields.Many2one(
        'workshop.order', string="Job Order", ondelete='cascade'
    )
    name = fields.Char(string="Description")
    image = fields.Binary(string="Image", attachment=True)

    def action_open_image_tab(self):
        if not self:
            return
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'workshop.order.image',
            'view_mode': 'form',
            'res_id': self.id,
            'target': 'new',
        }
class WorkshopOrderFinalImage(models.Model):
    _name = "workshop.order.final.image"
    _description = "Job Order Final Image"

    job_order_id = fields.Many2one(
        'workshop.order', string="Job Order", ondelete='cascade'
    )
    name = fields.Char(string="Description")
    image = fields.Binary(string="Image", attachment=True)

class WorkshopQuickMaterialLine(models.Model):
    _name = 'workshop.quick.material.line'
    _description = 'Workshop Quick Material Line'

    workshop_order_id = fields.Many2one('workshop.order', string="Workshop Order", ondelete='cascade')
    product_id = fields.Many2one('product.product', string="Product", required=True)
    quantity = fields.Float(string="Quantity", required=True, default=1.0)
    uom_id = fields.Many2one('uom.uom', string="UoM")
    warehouse_id = fields.Many2one('stock.warehouse', string="Warehouse", required=True)
    allowed_product_ids = fields.Many2many(
        'product.product',
        compute='_compute_allowed_product_ids',
        help="Technical field to filter products by warehouse stock"
    )

    workshop_stock_qty = fields.Float(
        string="Workshop Stock",
        compute="_compute_workshop_and_price_status",
        help="Current available stock in the Job Workshop (Garadje)",
    )
    is_workshop_stock_negative = fields.Boolean(
        string="Negative in Workshop",
        compute="_compute_workshop_and_price_status",
    )
    workshop_stock_warning = fields.Char(
        string="Workshop Warning",
        compute="_compute_workshop_and_price_status",
    )
    price_last_updated = fields.Date(
        string="Price Updated On",
        compute="_compute_workshop_and_price_status",
    )
    is_price_outdated = fields.Boolean(
        string="Price Outdated",
        compute="_compute_workshop_and_price_status",
    )
    price_status = fields.Char(
        string="Price Status",
        compute="_compute_workshop_and_price_status",
    )

    @api.depends('product_id', 'warehouse_id', 'workshop_order_id.branch_id')
    def _compute_workshop_and_price_status(self):
        six_months_ago = fields.Datetime.now() - relativedelta(days=180)
        for line in self:
            line.workshop_stock_qty = 0.0
            line.is_workshop_stock_negative = False
            line.workshop_stock_warning = False
            line.price_last_updated = False
            line.is_price_outdated = False
            line.price_status = False

            if not line.product_id:
                continue

            # Resolve branch from the line's warehouse or the job order
            branch_id = False
            if line.warehouse_id and line.warehouse_id.branch_id:
                branch_id = line.warehouse_id.branch_id.id
            elif line.workshop_order_id and line.workshop_order_id.branch_id:
                branch_id = line.workshop_order_id.branch_id.id
            elif hasattr(self.env.user, 'default_branch_id') and self.env.user.default_branch_id:
                branch_id = self.env.user.default_branch_id.id

            # 1a. Workshop Stock — stock at the is_workshop warehouse for this branch.
            # This is what the "Workshop Stock" column should show: how much of this
            # product is currently sitting in the job workshop warehouse.
            if branch_id:
                workshop_wh = self.env['stock.warehouse'].search([
                    ('branch_id', '=', branch_id),
                    ('is_workshop', '=', True),
                    ('company_id', '=', line.workshop_order_id.company_id.id
                     if line.workshop_order_id else self.env.company.id),
                ], limit=1)
                ws_root = (workshop_wh.view_location_id or workshop_wh.lot_stock_id) if workshop_wh else False
                if ws_root:
                    ws_avail = self.env['stock.quant']._get_available_quantities_by_product_domain(
                        [line.product_id.id],
                        [('location_id', 'child_of', ws_root.id), ('location_id.usage', '=', 'internal')],
                    )
                    line.workshop_stock_qty = ws_avail.get(line.product_id.id, 0.0)
                else:
                    line.workshop_stock_qty = 0.0
            else:
                line.workshop_stock_qty = 0.0

            # 1b. Store Stock warning — check the SELECTED warehouse only across all internal bins.
            # Only warn if that specific warehouse is short; other warehouses
            # in the branch are irrelevant to this line's sourcing.
            issuer_wh = line.warehouse_id
            issuer_root = (issuer_wh.view_location_id or issuer_wh.lot_stock_id) if issuer_wh else False
            if issuer_root:
                store_avail = self.env['stock.quant']._get_available_quantities_by_product_domain(
                    [line.product_id.id],
                    [('location_id', 'child_of', issuer_root.id), ('location_id.usage', '=', 'internal')],
                )
                store_qty = store_avail.get(line.product_id.id, 0.0)
                if store_qty < 0:
                    line.is_workshop_stock_negative = True
                    line.workshop_stock_warning = _(
                        "• Store Stock: Currently negative (%(qty).2f in %(warehouse)s)."
                    ) % {'qty': store_qty, 'warehouse': issuer_wh.name}
                elif line.workshop_stock_qty < 0:
                    line.is_workshop_stock_negative = True
                    line.workshop_stock_warning = _(
                        "• Workshop Stock: Currently negative (%(qty).2f in Workshop)."
                    ) % {'qty': line.workshop_stock_qty}
                else:
                    line.is_workshop_stock_negative = False
                    line.workshop_stock_warning = False
            elif line.workshop_stock_qty < 0:
                line.is_workshop_stock_negative = True
                line.workshop_stock_warning = _(
                    "• Workshop Stock: Currently negative (%(qty).2f in Workshop)."
                ) % {'qty': line.workshop_stock_qty}
            else:
                line.is_workshop_stock_negative = False
                line.workshop_stock_warning = False

            # 2. Outdated Price Check (> 6 months)
            self.env.cr.execute("""
                SELECT MAX(update_date)
                FROM product_price_history
                WHERE (product_id = %s OR product_template_id = %s)
                  AND price_type = 'list_price'
            """, (line.product_id.id, line.product_id.product_tmpl_id.id))
            last_update = self.env.cr.fetchone()[0]
            if last_update:
                last_dt = fields.Datetime.from_string(last_update)
                line.price_last_updated = last_dt.date()
                if last_dt < six_months_ago:
                    line.is_price_outdated = True
                    line.price_status = f"Outdated ({last_dt.strftime('%Y-%m-%d')})"
                else:
                    line.is_price_outdated = False
                    line.price_status = f"Updated ({last_dt.strftime('%Y-%m-%d')})"
            else:
                line.price_last_updated = False
                line.is_price_outdated = True
                line.price_status = "No Price History"

    def _get_product_status_notices(self):
        """Informative non-blocking warnings for negative workshop stock and outdated price."""
        self.ensure_one()
        notices = []
        if not self.product_id:
            return notices

        self._compute_workshop_and_price_status()

        if self.is_workshop_stock_negative:
            notices.append(
                self.workshop_stock_warning or (
                    _("• Workshop Stock: Currently negative (%(qty).2f in Workshop).")
                    % {'qty': self.workshop_stock_qty}
                )
            )

        if self.is_price_outdated:
            if self.price_last_updated:
                notices.append(
                    _("• Price Outdated: Last updated on %(date)s (>6 months). Please notify Costing.")
                    % {'date': self.price_last_updated}
                )
            else:
                notices.append(_("• Price Outdated: No price history found. Please notify Costing."))

        return notices

    @api.depends('warehouse_id')
    def _compute_allowed_product_ids(self):
        for rec in self:
            if rec.warehouse_id:
                view_loc = rec.warehouse_id.view_location_id or rec.warehouse_id.lot_stock_id
                view_path = f"{view_loc.parent_path}%" if view_loc and view_loc.parent_path else "0/"
                self.env.cr.execute("""
                    SELECT sq.product_id
                    FROM stock_quant sq
                    JOIN stock_location sl ON sq.location_id = sl.id
                    WHERE sl.usage = 'internal'
                      AND (sl.warehouse_id = %s OR sl.parent_path LIKE %s)
                    GROUP BY sq.product_id
                    HAVING SUM(sq.quantity - sq.reserved_quantity) > 0
                """, (rec.warehouse_id.id, view_path))
                product_ids = [row[0] for row in self.env.cr.fetchall()]
                rec.allowed_product_ids = self.env['product.product'].browse(product_ids)
            else:
                rec.allowed_product_ids = self.env['product.product']

    def _get_available_qty(self):
        """Unreserved quantity of the line's product across all internal locations of the line's warehouse."""
        self.ensure_one()
        if not self.product_id or not self.warehouse_id:
            return 0.0
        view_loc = self.warehouse_id.view_location_id or self.warehouse_id.lot_stock_id
        view_path = f"{view_loc.parent_path}%" if view_loc and view_loc.parent_path else "0/"
        self.env.cr.execute("""
            SELECT COALESCE(SUM(sq.quantity - sq.reserved_quantity), 0.0)
            FROM stock_quant sq
            JOIN stock_location sl ON sq.location_id = sl.id
            WHERE sq.product_id = %s
              AND sl.usage = 'internal'
              AND (sl.warehouse_id = %s OR sl.parent_path LIKE %s)
        """, (self.product_id.id, self.warehouse_id.id, view_path))
        return float(self.env.cr.fetchone()[0] or 0.0)

    def _check_availability(self, raise_on_error=False):
        """Validate the line quantity against free stock.

        Returns an error message, or raises it as a ``ValidationError`` when
        ``raise_on_error`` is set. Shared by the onchange warning, the SQL-level
        constraint and the quick-job processing button so the three cannot drift.
        """
        self.ensure_one()
        if not self.product_id or not self.warehouse_id:
            return None

        rounding = self.product_id.uom_id.rounding or 0.01
        if float_compare(self.quantity, 0.0, precision_rounding=rounding) <= 0:
            if raise_on_error:
                message = _("• Quantity must be greater than 0.")
            else:
                return None
        else:
            on_hand = self._get_available_qty()
            if float_compare(self.quantity, on_hand, precision_rounding=rounding) > 0:
                if on_hand <= 0:
                    message = _("• Store Stock: Out of stock in %(warehouse)s (Available: 0).") % {
                        'warehouse': self.warehouse_id.name
                    }
                else:
                    message = _("• Store Stock: Exceeds available stock in %(warehouse)s (Requested: %(qty)s, Available: %(on_hand)s).") % {
                        'qty': self.quantity,
                        'on_hand': on_hand,
                        'warehouse': self.warehouse_id.name,
                    }
            else:
                return None

        if raise_on_error:
            raise ValidationError(message)
        return message

    @api.onchange('product_id', 'quantity', 'warehouse_id')
    def _onchange_product_and_quantity(self):
        if self.product_id:
            self.uom_id = self.product_id.uom_id.id

        warnings = []
        notices = self._get_product_status_notices()
        if notices:
            warnings.extend(notices)

        message = self._check_availability()
        if message:
            warnings.append(message)

        if warnings:
            return {
                'warning': {
                    'title': _("Product Notice: %s") % (self.product_id.name or ""),
                    'message': "\n\n".join(warnings),
                }
            }

    @api.constrains('quantity', 'product_id', 'warehouse_id')
    def _check_quantity_on_hand(self):
        for line in self:
            line._check_availability(raise_on_error=True)
