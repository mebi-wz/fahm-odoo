from odoo import models, fields, api, _
from odoo.exceptions import UserError

class WorkshopOutsourceRequestWizard(models.TransientModel):
    _name = 'workshop.outsource.request.wizard'
    _description = 'Workshop Outsource Request Wizard'

    job_id = fields.Many2one('workshop.order', string="Job Order", required=True)
    task_id = fields.Many2one('workshop.task', string="Related Task")
    reason = fields.Text(string="Reason for Outsourcing", required=True, help="Describe why this job or task needs external outsourcing (e.g. specialized machining, lathe work, missing equipment).")
    estimated_cost = fields.Float(string="Estimated Outsource Cost (ETB)")
    attachment = fields.Binary(string="Quote / Photo Attachment", attachment=True)
    attachment_filename = fields.Char(string="Attachment Filename")

    def action_submit_request(self):
        self.ensure_one()
        if not self.env.is_superuser() and not self.env.user.has_group('workshop_management.group_workshop_mechanic'):
            raise UserError(_("Only mechanics are authorized to create Outsource Requests."))
        if not self.job_id:
            raise UserError(_("No Job Order selected for outsourcing request."))

        outsource_req = self.env['workshop.outsource.request'].create({
            'workshop_order_id': self.job_id.id,
            'task_id': self.task_id.id if self.task_id else False,
            'reason': self.reason,
            'estimated_cost': self.estimated_cost,
            'attachment': self.attachment,
            'attachment_filename': self.attachment_filename,
            'requester_id': self.env.user.id,
            'date': fields.Datetime.now(),
        })

        self.job_id.write({
            'is_outsource_requested': True,
            'outsource_request_reason': self.reason,
            'outsource_requested_by': self.env.user.id,
            'outsource_request_date': fields.Datetime.now(),
            'outsource_status': 'requested',
            'outsourced_cost': self.estimated_cost if self.estimated_cost > 0 else self.job_id.outsourced_cost,
            'outsource_attachment': self.attachment or self.job_id.outsource_attachment,
            'outsource_attachment_filename': self.attachment_filename or self.job_id.outsource_attachment_filename,
        })

        outsource_req.action_submit()

        return {
            'type': 'ir.actions.act_window',
            'name': _("Outsource Request"),
            'res_model': 'workshop.outsource.request',
            'res_id': outsource_req.id,
            'view_mode': 'form',
            'target': 'current',
        }
