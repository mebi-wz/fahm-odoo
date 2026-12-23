from odoo import models, api, _
from odoo.tools import format_datetime
from datetime import timedelta, date, datetime
import pytz

class ReportTechnicianPerformance(models.AbstractModel):
    _name = 'report.workshop_management.report_technician_performance'
    _description = 'Technician Performance Report'

    @api.model
    def _get_report_values(self, docids, data=None):
        wizard = self.env['technician.performance.wizard'].browse(data['form']['id'])
        technician = wizard.technician_id
        start_date = wizard.start_date
        end_date = wizard.end_date

        tz = pytz.timezone(self.env.user.tz or 'UTC')

        # Generate list of days
        days = []
        current_date = start_date
        while current_date <= end_date:
            days.append(current_date)
            current_date += timedelta(days=1)

        lines = []
        totals = {
            'actual_hours': 0.0,
            'std_hours': 0.0,
            'diff': 0.0,
            'attendance': 0.0,
            'off_hours': 0.0,
        }

        user_id = technician.employee_id.user_id.id if technician.employee_id.user_id else technician.user_id.id

        for day in days:
            # We want logs that fall on this date
            day_start = tz.localize(datetime.combine(day, datetime.min.time())).astimezone(pytz.utc).replace(tzinfo=None)
            day_end = tz.localize(datetime.combine(day, datetime.max.time())).astimezone(pytz.utc).replace(tzinfo=None)
            
            logs = self.env['workshop.time.log'].search([
                ('mechanic_id', '=', user_id),
                ('start_time', '>=', day_start),
                ('start_time', '<=', day_end)
            ], order='start_time asc')

            is_sunday = (day.weekday() == 6)

            if is_sunday:
                # Add a marker line for Sunday
                lines.append({
                    'type': 'sunday',
                    'date': day,
                    'job_no': '',
                    'operation': 'Sunday',
                    'on_date': '',
                    'on_time': '',
                    'off_date': '',
                    'off_time': '',
                    'actual': 0.0,
                    'std': 0.0,
                    'diff': 0.0,
                    'efficiency': 0.0,
                    'attendance': 0.0,
                    'off_hours': 0.0,
                })

            if logs:
                valid_starts = [l.start_time for l in logs if l.start_time]
                valid_stops = [l.stop_time for l in logs if l.stop_time]
                
                first_start = min(valid_starts) if valid_starts else None
                last_stop = max(valid_stops) if valid_stops else None

                start_dt = pytz.utc.localize(first_start).astimezone(tz) if first_start else None
                stop_dt = pytz.utc.localize(last_stop).astimezone(tz) if last_stop else None

                attendance = 8.0 if not is_sunday else 0.0
                
                actual_total = sum((l.duration or 0.0) for l in logs)
                std_total = 0.0
                for l in logs:
                    if l.task_id and l.task_id.actual_hours > 0:
                        std_total += (l.task_id.estimated_hours or 0.0) * ((l.duration or 0.0) / l.task_id.actual_hours)
                    else:
                        std_total += (l.std_time or 0.0)
                        
                diff_total = std_total - actual_total
                
                efficiency_total = (std_total / actual_total * 100) if actual_total > 0 else 0.0
                off_hours = attendance - actual_total

                job_nos = list(dict.fromkeys([l.order_id.name for l in logs if l.order_id and l.order_id.name]))
                ops = list(dict.fromkeys([l.work_done or l.task_id.description or '' for l in logs]))

                lines.append({
                    'type': 'log',
                    'date': day,
                    'job_no': ', '.join(job_nos),
                    'operation': ', '.join(filter(None, ops)),
                    'on_date': start_dt.strftime('%d/%m/%Y') if start_dt else '',
                    'on_time': start_dt.strftime('%I:%M %p') if start_dt else '',
                    'off_date': stop_dt.strftime('%d/%m/%Y') if stop_dt else '',
                    'off_time': stop_dt.strftime('%I:%M %p') if stop_dt else '',
                    'actual': actual_total,
                    'std': std_total,
                    'diff': diff_total,
                    'efficiency': efficiency_total,
                    'attendance': attendance,
                    'off_hours': off_hours,
                    'status': '',
                    'remark': ', '.join(list(dict.fromkeys([l.remark for l in logs if l.remark]))),
                })

                totals['actual_hours'] += actual_total
                totals['std_hours'] += std_total
                totals['diff'] += diff_total
                totals['attendance'] += attendance
                totals['off_hours'] += off_hours
                
            if not is_sunday and not logs:
                # Check if the technician is on leave today
                # Leaves typically affect their employee_id directly
                employee_id = technician.employee_id.id if technician.employee_id else False
                on_leave = False
                leave_remark = "No Duties Assigned"
                if employee_id:
                    leaves = self.env['hr.leave'].search([
                        ('employee_id', '=', employee_id),
                        ('state', 'in', ['confirm', 'validate1', 'validate']),
                        ('date_from', '<=', day_end),
                        ('date_to', '>=', day_start)
                    ], limit=1)
                    if leaves:
                        on_leave = True
                        leave_remark = f"On Leave ({leaves.holiday_status_id.name})"

                lines.append({
                    'type': 'empty_day',
                    'date': day,
                    'job_no': '',
                    'operation': day.strftime('%A'),
                    'on_date': '',
                    'on_time': '',
                    'off_date': '',
                    'off_time': '',
                    'actual': 0.0,
                    'std': 0.0,
                    'diff': 0.0,
                    'efficiency': 0.0,
                    'attendance': 8.0 if not on_leave else 0.0,
                    'off_hours': 8.0 if not on_leave else 0.0,
                    'status': '',
                    'remark': leave_remark,
                })
                if not on_leave:
                    totals['attendance'] += 8.0
                    totals['off_hours'] += 8.0

        if totals['actual_hours'] > 0:
            overall_efficiency = (totals['std_hours'] / totals['actual_hours']) * 100
        else:
            overall_efficiency = 0.0

        return {
            'docs': technician,
            'start_date': start_date,
            'end_date': end_date,
            'lines': lines,
            'totals': totals,
            'overall_efficiency': overall_efficiency,
        }
