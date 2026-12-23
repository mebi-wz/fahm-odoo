from odoo import models, fields, api, _
from odoo.exceptions import UserError, ValidationError

class WorkshopMergeQuotationWizard(models.TransientModel):
    _name = 'workshop.merge.quotation.wizard'
    _description = 'Merge Workshop Orders into Sales Order Wizard'

    customer_id = fields.Many2one(
        'res.partner',
        string="Customer",
        required=True,
        help="Customer for whom the Sales Order will be created or updated."
    )
    order_ids = fields.Many2many(
        'workshop.order',
        'workshop_merge_quotation_order_rel',
        'wizard_id',
        'order_id',
        string="Job Orders to Merge",
        required=True,
        help="Select the Job Orders you wish to merge into a single Sales Order."
    )
    action_type = fields.Selection([
        ('new', 'Create New Sales Order'),
        ('existing', 'Merge into Existing Draft Sales Order')
    ], string="Action", default='new', required=True)

    existing_sale_order_id = fields.Many2one(
        'sale.order',
        string="Existing Sales Order",
        domain="[('partner_id', '=', customer_id), ('state', 'in', ('draft', 'sent'))]",
        help="Select an existing draft quotation for this customer to append lines into."
    )
    notes = fields.Text(string="Quotation Notes", help="Additional notes to be added to the Sales Order.")

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        active_ids = self.env.context.get('active_ids') or ([self.env.context.get('active_id')] if self.env.context.get('active_id') else [])
        if active_ids:
            jobs = self.env['workshop.order'].browse(active_ids).exists()
            customers = jobs.mapped('customer_id')
            if len(set(customers.ids)) > 1:
                raise UserError(_(
                    "All selected Job Orders must belong to the same customer.\n"
                    "Selected jobs belong to: %s"
                ) % ", ".join(customers.mapped('name')))
            if customers:
                res['customer_id'] = customers[0].id

            # In list view, preselect all chosen jobs.
            # In form view (single job), preselect this job and populate candidate jobs for this customer
            res['order_ids'] = [(6, 0, jobs.ids)]
        return res

    @api.onchange('customer_id')
    def _onchange_customer_id(self):
        if self.customer_id:
            # If current orders don't match the new customer, filter them
            invalid_orders = self.order_ids.filtered(lambda j: j.customer_id != self.customer_id)
            if invalid_orders:
                self.order_ids = self.order_ids - invalid_orders
            # Reset existing SO if not belonging to new customer
            if self.existing_sale_order_id and self.existing_sale_order_id.partner_id != self.customer_id:
                self.existing_sale_order_id = False

    def action_merge_and_create(self):
        self.ensure_one()
        if not self.env.user.has_group('workshop_management.group_workshop_customer_service'):
            raise UserError(_("Only Customer Service users can merge Job Orders into a Sales Order."))
        if not self.order_ids:
            raise UserError(_("Please select at least one Job Order to proceed."))
        if not self.customer_id:
            raise UserError(_("Please select a Customer."))

        # Validate that all selected jobs belong to the chosen customer
        mismatched_jobs = self.order_ids.filtered(lambda j: j.customer_id != self.customer_id)
        if mismatched_jobs:
            raise UserError(_(
                "All Job Orders must belong to %s.\n"
                "The following jobs belong to another customer: %s"
            ) % (self.customer_id.name, ", ".join(mismatched_jobs.mapped('name'))))

        # Check for confirmed sales orders
        confirmed_jobs = self.order_ids.filtered(
            lambda j: j.sale_order_id and j.sale_order_id.state in ('sale', 'done')
        )
        if confirmed_jobs:
            raise UserError(_(
                "The following Job Order(s) already have confirmed Sales Orders and cannot be modified: %s"
            ) % ", ".join(confirmed_jobs.mapped('name')))

        primary_job = self.order_ids[0]
        workshop_warehouse = primary_job._get_workshop_warehouse(raise_if_not_found=True)

        is_multi = len(self.order_ids) > 1

        if self.action_type == 'new':
            line_vals = []
            for job in self.order_ids:
                job_lines = job._prepare_sale_order_lines()
                if not job_lines:
                    continue
                if is_multi:
                    header_name = _("Job Order: %s") % job.name
                    if job.vehicle_id:
                        header_name += _(" - Vehicle: %s") % job.vehicle_id.display_name
                    if job.is_field_work and job.field_work_location:
                        header_name += _(" (Location: %s)") % job.field_work_location
                    line_vals.append((0, 0, {
                        'display_type': 'line_section',
                        'name': header_name,
                        'workshop_order_id': job.id,
                    }))
                line_vals.extend(job_lines)

            if not line_vals:
                raise UserError(_(
                    "None of the selected Job Orders have issued parts, labor hours, or service charges to bill."
                ))

            so_vals = {
                'partner_id': self.customer_id.id,
                'company_id': primary_job.company_id.id,
                'origin': ", ".join(self.order_ids.mapped('name')),
                'workshop_order_id': primary_job.id,
                'workshop_order_ids': [(6, 0, self.order_ids.ids)],
                'warehouse_id': workshop_warehouse.id,
                'order_line': line_vals,
            }
            if self.notes:
                so_vals['note'] = self.notes

            so_fields = self.env['sale.order']._fields
            if 'branch_id' in so_fields and primary_job.branch_id:
                so_vals['branch_id'] = primary_job.branch_id.id
            if 'job_number' in so_fields:
                so_vals['job_number'] = ", ".join(self.order_ids.mapped('name'))
            if 'plate_number' in so_fields:
                plates = filter(None, self.order_ids.mapped('vehicle_id.name'))
                so_vals['plate_number'] = ", ".join(plates)

            sale_order = self.env['sale.order'].create(so_vals)
        else:
            if not self.existing_sale_order_id:
                raise UserError(_("Please select an existing draft Sales Order to merge into."))
            sale_order = self.existing_sale_order_id

            existing_job_ids = set()
            if sale_order.workshop_order_id:
                existing_job_ids.add(sale_order.workshop_order_id.id)
            if sale_order.workshop_order_ids:
                existing_job_ids.update(sale_order.workshop_order_ids.ids)

            new_jobs = self.order_ids.filtered(lambda j: j.id not in existing_job_ids)
            new_line_vals = []
            for job in new_jobs:
                job_lines = job._prepare_sale_order_lines()
                if not job_lines:
                    continue
                header_name = _("Job Order: %s") % job.name
                if job.vehicle_id:
                    header_name += _(" - Vehicle: %s") % job.vehicle_id.display_name
                if job.is_field_work and job.field_work_location:
                    header_name += _(" (Location: %s)") % job.field_work_location
                new_line_vals.append((0, 0, {
                    'display_type': 'line_section',
                    'name': header_name,
                    'workshop_order_id': job.id,
                }))
                new_line_vals.extend(job_lines)

            update_vals = {
                'workshop_order_ids': [(4, j.id) for j in self.order_ids],
            }
            if not sale_order.warehouse_id or not getattr(sale_order.warehouse_id, 'is_workshop', False):
                wh = primary_job._get_workshop_warehouse()
                if wh:
                    update_vals['warehouse_id'] = wh.id
            if new_line_vals:
                update_vals['order_line'] = new_line_vals

            all_jobs = sale_order.workshop_order_ids | self.order_ids
            update_vals['origin'] = ", ".join(sorted(all_jobs.mapped('name')))

            so_fields = self.env['sale.order']._fields
            if 'job_number' in so_fields:
                update_vals['job_number'] = update_vals['origin']
            if 'plate_number' in so_fields:
                plates = filter(None, all_jobs.mapped('vehicle_id.name'))
                update_vals['plate_number'] = ", ".join(sorted(plates))

            sale_order.write(update_vals)

        # Update status and post chatter for all merged jobs
        for job in self.order_ids:
            if job.status == 'closed':
                job.write({'status': 'proforma'})
            other_jobs = self.order_ids - job
            merged_info = _("Merged with: %s") % (", ".join(other_jobs.mapped('name'))) if other_jobs else _("Single Job Order")
            job.message_post(body=_(
                "Sales Order <a href='#' data-oe-model='sale.order' data-oe-id='%s'>%s</a> linked to this Job Order. %s"
            ) % (sale_order.id, sale_order.name, merged_info))

        self.order_ids.invalidate_recordset(['sale_order_id'])

        return {
            'name': _('Sale Order'),
            'type': 'ir.actions.act_window',
            'res_model': 'sale.order',
            'view_mode': 'form',
            'res_id': sale_order.id,
            'target': 'current',
        }
