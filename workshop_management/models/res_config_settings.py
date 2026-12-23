from odoo import models, fields

class ResCompany(models.Model):
    _inherit = 'res.company'

    workshop_hourly_rate = fields.Float(string="Workshop Hourly Rate", default=0.0)
    workshop_outsource_margin = fields.Float(string="Default Outsource Margin (%)", default=15.0)
    workshop_default_notes = fields.Text(string="Default Workshop Notes")
    workshop_terms_and_conditions = fields.Text(string="Workshop Terms and Conditions")

    def _auto_init(self):
        self.env.cr.execute("""
            ALTER TABLE res_company 
            ADD COLUMN IF NOT EXISTS workshop_outsource_margin double precision DEFAULT 15.0;
        """)
        return super()._auto_init()

class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    workshop_hourly_rate = fields.Float(
        string="Workshop Hourly Rate",
        related='company_id.workshop_hourly_rate',
        readonly=False,
        help="Default hourly rate applied to workshop job orders."
    )
    workshop_outsource_margin = fields.Float(
        string="Default Outsource Margin (%)",
        related='company_id.workshop_outsource_margin',
        readonly=False,
        help="Default margin percentage added to outsourced cost for customer sale pricing."
    )
    workshop_default_notes = fields.Text(
        string="Default Workshop Notes",
        related='company_id.workshop_default_notes',
        readonly=False
    )
    workshop_terms_and_conditions = fields.Text(
        string="Workshop Terms and Conditions",
        related='company_id.workshop_terms_and_conditions',
        readonly=False
    )
