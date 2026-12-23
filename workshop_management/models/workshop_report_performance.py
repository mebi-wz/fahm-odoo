from odoo import models, fields, tools
from odoo.tools import SQL

class WorkshopReportPerformance(models.Model):
    _name = 'workshop.report.performance'
    _description = 'Technician Performance Report'
    _auto = False
    _order = 'date desc'

    technician_id = fields.Many2one('workshop.technician', string="Technician", readonly=True)
    date = fields.Date(string="Date", readonly=True)
    actual_hours = fields.Float(string="Actual Work (Hrs)", readonly=True)
    std_hours = fields.Float(string="Standard Time (Hrs)", readonly=True)
    duty_hours = fields.Float(string="On Duty (Hrs)", readonly=True)
    off_hours = fields.Float(string="Off Duty (Hrs)", readonly=True)
    efficiency = fields.Float(string="Efficiency (%)", readonly=True)
    diff_hours = fields.Float(string="Diff (STD-Act)", readonly=True)
    branch_id = fields.Many2one('account.analytic.account', string="Branch", readonly=True)
    company_id = fields.Many2one('res.company', string="Company", readonly=True)

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute(SQL("""
            CREATE or REPLACE VIEW %(table)s AS (
                WITH log_summary AS (
                    SELECT
                        tech.id as technician_id,
                        l.date,
                        SUM(CASE WHEN l.task_id IS NOT NULL AND l.stop_time IS NOT NULL THEN COALESCE(l.duration, 0) ELSE 0 END) as actual_hours,
                        SUM(CASE 
                            WHEN l.task_id IS NOT NULL AND t.actual_hours > 0 
                            THEN COALESCE(t.estimated_hours, 0) * (COALESCE(l.duration, 0) / t.actual_hours)
                            WHEN l.task_id IS NOT NULL 
                            THEN COALESCE(NULLIF(l.std_time, 0), t.estimated_hours, 0) 
                            ELSE 0 
                        END) as std_hours,
                        SUM(CASE WHEN l.task_id IS NULL AND l.stop_time IS NOT NULL THEN COALESCE(l.duration, 0) ELSE 0 END) as explicit_off_hours
                    FROM workshop_time_log l
                    JOIN workshop_technician tech ON tech.user_id = l.mechanic_id
                    LEFT JOIN workshop_task t ON l.task_id = t.id
                    GROUP BY tech.id, l.date
                ),
                duty_summary AS (
                    SELECT
                        technician_id,
                        date,
                        SUM(duration) as duty_hours
                    FROM workshop_duty_log
                    GROUP BY technician_id, date
                ),
                all_keys AS (
                    SELECT technician_id, date FROM log_summary
                    UNION
                    SELECT technician_id, date FROM duty_summary
                )
                SELECT
                    row_number() OVER () as id,
                    ak.technician_id,
                    ak.date,
                    COALESCE(ls.actual_hours, 0) as actual_hours,
                    COALESCE(ls.std_hours, 0) as std_hours,
                    COALESCE(ds.duty_hours, 0) as duty_hours,
                    GREATEST(
                        COALESCE(ls.explicit_off_hours, 0),
                        GREATEST(COALESCE(ds.duty_hours, 0) - COALESCE(ls.actual_hours, 0), 0)
                    ) as off_hours,
                    CASE
                        WHEN COALESCE(ls.actual_hours, 0) > 0
                        THEN (COALESCE(ls.std_hours, 0) / ls.actual_hours) * 100
                        ELSE 0
                    END as efficiency,
                    COALESCE(ls.std_hours, 0) - COALESCE(ls.actual_hours, 0) as diff_hours,
                    tech.branch_id,
                    tech.company_id
                FROM all_keys ak
                LEFT JOIN log_summary ls ON ak.technician_id = ls.technician_id AND ak.date = ls.date
                LEFT JOIN duty_summary ds ON ak.technician_id = ds.technician_id AND ak.date = ds.date
                JOIN workshop_technician tech ON ak.technician_id = tech.id
            )
        """, table=SQL.identifier(self._table)))
