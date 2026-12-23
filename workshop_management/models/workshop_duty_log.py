from odoo import models, fields, api, _
from odoo.exceptions import ValidationError

class WorkshopDutyLog(models.Model):
    _name = 'workshop.duty.log'
    _description = 'Technician Duty Log'
    _order = 'check_in desc'

    technician_id = fields.Many2one(
        'workshop.technician',
        string="Technician",
        required=True,
        ondelete='cascade'
    )
    date = fields.Date(
        string="Date",
        default=fields.Date.context_today,
        required=True
    )
    check_in = fields.Datetime(
        string="On Duty",
        required=True,
        default=fields.Datetime.now
    )
    check_out = fields.Datetime(string="Off Duty")
    duration = fields.Float(
        string="Duty Growth (Hrs)",
        compute="_compute_duration",
        store=True
    )
    remark = fields.Text(string="Remark")
    
    check_in_latitude = fields.Float(string="Check-In Latitude", digits=(10, 7))
    check_in_longitude = fields.Float(string="Check-In Longitude", digits=(10, 7))
    
    company_id = fields.Many2one(
        'res.company',
        string="Company",
        related='technician_id.company_id',
        store=True
    )
    branch_id = fields.Many2one(
        'account.analytic.account',
        string="Branch",
        related='technician_id.branch_id',
        store=True
    )

    @api.depends('check_in', 'check_out')
    def _compute_duration(self):
        for log in self:
            if log.check_in and log.check_out:
                diff = log.check_out - log.check_in
                log.duration = diff.total_seconds() / 3600.0
            else:
                log.duration = 0.0

    @api.constrains('check_in', 'check_out')
    def _check_dates(self):
        for log in self:
            if log.check_out and log.check_out < log.check_in:
                raise ValidationError(_("Off Duty time cannot be before On Duty time."))

    @api.model
    def action_mobile_check_in(self, lat, lng, timestamp):
        """
        Called via JSON-RPC from the Flutter app.
        Checks if the mechanic is already checked in. If not, creates a duty log with GPS coordinates.
        """
        caller_uid = self.env.uid
        tech = self.env['workshop.technician'].sudo().search(
            [('user_id', '=', caller_uid)],
            limit=1,
        )
        if not tech:
            raise ValidationError(_("No Technician record found for your user account."))

        duty_logs = self.sudo()

        # Check if already checked in today without checking out
        open_log = duty_logs.search([
            ('technician_id', '=', tech.id),
            ('check_out', '=', False)
        ], limit=1)
        
        if open_log:
            # Already checked in
            return {'status': 'success', 'message': 'Already checked in', 'log_id': open_log.id}

        clean_ts = timestamp.replace('T', ' ').split('.')[0].replace('Z', '') if timestamp and isinstance(timestamp, str) else fields.Datetime.now()

        new_log = duty_logs.create({
            'technician_id': tech.id,
            'check_in': clean_ts,
            'check_in_latitude': lat,
            'check_in_longitude': lng,
        })
        
        return {'status': 'success', 'message': 'Checked in successfully', 'log_id': new_log.id}

    @api.model
    def action_mobile_check_out(self, lat=False, lng=False, timestamp=False):
        """
        Called via JSON-RPC from the Flutter app to check out off duty.
        """
        caller_uid = self.env.uid
        tech = self.env['workshop.technician'].sudo().search(
            [('user_id', '=', caller_uid)],
            limit=1,
        )
        if not tech:
            raise ValidationError(_("No Technician record found for your user account."))

        open_log = self.sudo().search([
            ('technician_id', '=', tech.id),
            ('check_out', '=', False)
        ], limit=1)
        
        if not open_log:
            return {'status': 'warning', 'message': 'No open duty log found to check out.'}
            
        clean_ts = timestamp.replace('T', ' ').split('.')[0].replace('Z', '') if timestamp and isinstance(timestamp, str) else fields.Datetime.now()
        open_log.write({
            'check_out': clean_ts,
        })
        return {'status': 'success', 'message': 'Checked out successfully', 'log_id': open_log.id}

    @api.model
    def get_duty_status(self):
        """
        Get current duty status for logged in mechanic.
        """
        caller_uid = self.env.uid
        tech = self.env['workshop.technician'].sudo().search(
            [('user_id', '=', caller_uid)],
            limit=1,
        )
        if not tech:
            return {'is_checked_in': False}
        open_log = self.sudo().search([
            ('technician_id', '=', tech.id),
            ('check_out', '=', False)
        ], limit=1)
        return {
            'is_checked_in': bool(open_log),
            'check_in_time': open_log.check_in.strftime('%Y-%m-%d %H:%M:%S') if open_log and open_log.check_in else False,
        }
