from odoo import models, fields, api, _
from odoo.exceptions import ValidationError

class ResPartner(models.Model):
    _inherit = 'res.partner'

    vendor_type = fields.Selection([
        ('local', 'Local'),
        ('foreign', 'Foreign')
    ], string='Vendor Type', tracking=True)

    @api.onchange('vendor_type')
    def _onchange_vendor_type_customer_type(self):
        if self.vendor_type and hasattr(self, 'customer_type'):
            self.customer_type = False
        elif not self.vendor_type and hasattr(self, 'customer_type') and not self.customer_type:
            self.customer_type = 'retailer'

    @api.model_create_multi
    def create(self, vals_list):
        # A partner registered as a vendor (vendor menus, "Create Vendor" on purchase
        # forms) must say whether it is local or foreign. Customers are not affected.
        ctx = self.env.context
        registering_vendor = ctx.get('res_partner_search_mode') == 'supplier' or ctx.get('default_supplier_rank')
        if registering_vendor and not ctx.get('install_mode'):
            for vals in vals_list:
                if not vals.get('vendor_type') and not vals.get('parent_id'):
                    raise ValidationError(_("Vendor Type is required when registering a vendor."))
        return super().create(vals_list)
