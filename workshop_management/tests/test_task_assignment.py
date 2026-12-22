from odoo import Command
from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestWorkshopTaskAssignment(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.branch_plan = cls.env['account.analytic.plan'].create({
            'name': 'Workshop Test Branches',
        })
        cls.branch = cls.env['account.analytic.account'].create({
            'name': 'Workshop Test Branch',
            'plan_id': cls.branch_plan.id,
            'company_id': cls.company.id,
        })
        cls.department = cls.env['hr.department'].create({
            'name': 'Workshop Test Department',
            'company_id': cls.company.id,
        })
        mechanic_group = cls.env.ref(
            'workshop_management.group_workshop_mechanic')
        cls.mechanic_user = cls.env['res.users'].with_context(
            no_reset_password=True).create({
                'name': 'Workshop Test Mechanic',
                'login': 'workshop_test_mechanic',
                'company_id': cls.company.id,
                'company_ids': [Command.set(cls.company.ids)],
                'groups_id': [Command.link(mechanic_group.id)],
            })
        cls.employee = cls.env['hr.employee'].create({
            'name': 'Workshop Test Mechanic',
            'user_id': cls.mechanic_user.id,
            'department_id': cls.department.id,
            'company_id': cls.company.id,
            'branch_id': cls.branch.id,
        })
        cls.section = cls.env['workshop.section'].create({
            'name': 'Workshop Test Section',
            'branch_id': cls.branch.id,
            'department_id': cls.department.id,
            'company_id': cls.company.id,
        })
        cls.section.action_fetch_technicians()
        cls.technician = cls.env['workshop.technician'].search([
            ('employee_id', '=', cls.employee.id),
            ('branch_id', '=', cls.branch.id),
            ('department_id', '=', cls.department.id),
            ('section_id', '=', cls.section.id),
        ], limit=1)

    def test_assigned_task_reaches_mechanic_my_tasks(self):
        """A job-order assignment must be visible in the mechanic's My Tasks."""
        self.assertIn(
            self.branch,
            self.mechanic_user.allowed_branch_ids,
            'Technician synchronization must grant access to the workshop branch.',
        )
        self.assertTrue(
            self.technician,
            'Fetch Technicians must select the employee by branch and department.',
        )
        self.assertEqual(self.technician.branch_id, self.branch)
        self.assertEqual(self.technician.department_id, self.department)
        self.assertEqual(self.technician.section_id, self.section)
        order = self.env['workshop.order'].create({
            'name': 'Workshop Assignment Test',
            'status': 'pms_checked',
            'branch_id': self.branch.id,
            'company_id': self.company.id,
            'technician_id': self.technician.id,
        })
        task = self.env['workshop.task'].create({
            'job_id': order.id,
            'description': 'Assignment visibility test',
            'estimated_hours': 1.0,
            'branch_id': self.branch.id,
            'company_id': self.company.id,
        })

        order.action_assign_tech()

        self.assertEqual(task.technician_id, self.technician)
        self.assertEqual(
            task.technician_id.user_id,
            self.mechanic_user,
            'The assigned technician must resolve to the mechanic login.',
        )
        self.assertEqual(task.status, 'assigned')
        my_tasks = self.env['workshop.task'].with_user(
            self.mechanic_user).search([
                ('technician_id.user_id', '=', self.mechanic_user.id),
                ('status', 'not in', ('completed', 'reviewed', 'closed')),
            ])
        self.assertIn(
            task,
            my_tasks,
            'The assigned task must appear in the technician My Tasks action.',
        )

    def test_inspector_can_replace_untouched_pms_tasks(self):
        """Proceed & Replace Tasks must work without task-delete access."""
        inspector_group = self.env.ref(
            'workshop_management.group_workshop_inspector')
        self.mechanic_user.write({
            'groups_id': [Command.link(inspector_group.id)],
        })
        partner = self.env['res.partner'].create({
            'name': 'Workshop PMS Test Customer',
        })
        vehicle_model = self.env['workshop.model'].create({
            'name': 'Workshop PMS Test Model',
            'branch_id': self.branch.id,
            'company_id': self.company.id,
        })
        chart = self.env['workshop.pm.chart'].create({
            'name': 'Workshop PMS Replacement Test',
            'vehicle_model_id': vehicle_model.id,
        })
        item = self.env['workshop.pm.item'].create({
            'chart_id': chart.id,
            'description': 'Engine oil',
            'instruction': 'Replace engine oil',
        })
        self.env['workshop.pm.interval.line'].create([
            {'item_id': item.id, 'interval': 5000, 'action': 'I'},
            {'item_id': item.id, 'interval': 10000, 'action': 'R'},
        ])
        vehicle = self.env['workshop.vehicle'].create({
            'name': 'PMS-TEST-001',
            'vehicle_type': 'vehicle',
            'chassis_number': 'PMS-TEST-CHASSIS-001',
            'model_id': vehicle_model.id,
            'customer_id': partner.id,
            'branch_id': self.branch.id,
            'company_id': self.company.id,
        })
        order = self.env['workshop.order'].create({
            'name': 'Workshop PMS Inspector Test',
            'customer_id': partner.id,
            'vehicle_id': vehicle.id,
            'reading_km': 5000,
            'status': 'inspector',
            'branch_id': self.branch.id,
            'company_id': self.company.id,
        })
        old_task = order.task_ids.filtered('is_pms_generated')
        self.assertTrue(old_task)

        inspector_order = order.with_user(self.mechanic_user)
        inspector_order.selected_pms_interval = 10000
        inspector_order.action_proceed_pms_replacement()

        self.assertFalse(old_task.exists())
        replacement = order.task_ids.filtered(
            lambda task: task.is_pms_generated
            and '10000 KM' in task.description)
        self.assertTrue(
            replacement,
            'The inspector must receive replacement tasks for the selected PMS interval.',
        )

    def test_vehicle_job_history_action(self):
        partner = self.env['res.partner'].create({
            'name': 'Workshop History Test Customer',
        })
        vehicle = self.env['workshop.vehicle'].create({
            'name': 'HISTORY-TEST-001',
            'vehicle_type': 'machine',
            'chassis_number': 'HISTORY-CHASSIS-001',
            'customer_id': partner.id,
            'branch_id': self.branch.id,
            'company_id': self.company.id,
        })
        order = self.env['workshop.order'].create({
            'name': 'Workshop History Test Job',
            'customer_id': partner.id,
            'vehicle_id': vehicle.id,
            'machine_hours': 250.0,
            'branch_id': self.branch.id,
            'company_id': self.company.id,
        })

        self.assertEqual(vehicle.job_order_count, 1)
        self.assertEqual(vehicle.job_order_ids, order)
        action = vehicle.action_view_job_history()
        self.assertEqual(action['domain'], [('vehicle_id', '=', vehicle.id)])
        self.assertFalse(action['context']['create'])
