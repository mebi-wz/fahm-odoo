from markupsafe import Markup

from odoo import models, fields, _
from odoo.exceptions import UserError


class WorkshopReturnWizard(models.TransientModel):
    _name = 'workshop.return.wizard'
    _description = 'Return Job to Technical Manager'

    job_id = fields.Many2one('workshop.order', string="Job Order", required=True)
    reason = fields.Text(string="Return Reason / Remarks", required=True)

    def action_confirm(self):
        self.ensure_one()
        if self.job_id.status not in ('finished', 'inspected'):
            raise UserError(_("Only a finished or inspected job can be returned to the Technical Manager."))

        self.job_id.write({
            'status': 'inprogress',
            'return_remark': self.reason,
        })
        # Markup + %s escapes the free-text reason rather than splicing it raw
        # into the chatter body.
        self.job_id.message_post(
            body=Markup("<b>%s</b><br/><b>%s</b> %s") % (
                _("Job Returned to Technical Manager"),
                _("Reason:"),
                self.reason,
            ),
            subtype_xmlid="mail.mt_note",
        )
        return {'type': 'ir.actions.act_window_close'}
