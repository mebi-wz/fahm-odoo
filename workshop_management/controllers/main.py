from odoo import http
from odoo.exceptions import AccessError, UserError
from odoo.http import request


class WorkshopController(http.Controller):

    @http.route('/workshop/pms/select', type='json', auth='user', methods=['POST'])
    def pms_select(self, job_id, km, **kwargs):
        """Select a PMS interval on a job order.

        State-changing, so it is a JSON POST (CSRF protected) rather than a GET.
        The write goes through the regular ORM so that access rights and record
        rules apply -- the previous implementation used sudo() on a caller
        supplied id, which let any logged-in user edit any job order.
        """
        try:
            job_id = int(job_id)
            km = int(km)
        except (TypeError, ValueError):
            return {'error': 'invalid_parameters'}

        job = request.env['workshop.order'].browse(job_id).exists()
        if not job:
            return {'error': 'not_found'}

        try:
            job.check_access('write')
        except AccessError:
            return {'error': 'forbidden'}

        try:
            job.action_select_pms_interval(km)
        except UserError as exc:
            return {'error': str(exc)}

        return {'job_id': job.id, 'selected_pms_interval': job.selected_pms_interval}
