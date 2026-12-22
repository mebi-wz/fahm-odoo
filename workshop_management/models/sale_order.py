import logging

from odoo import models, fields, api, _
from odoo.exceptions import UserError, ValidationError
from odoo.tools.float_utils import float_compare

_logger = logging.getLogger(__name__)

class SaleOrder(models.Model):
    _inherit = 'sale.order'

    workshop_order_id = fields.Many2one(
        'workshop.order',
        string="Source Job Order",
        copy=False
    )
    workshop_order_ids = fields.Many2many(
        'workshop.order',
        'sale_order_workshop_order_rel',
        'sale_order_id',
        'workshop_order_id',
        string="Source Job Orders",
        copy=False,
        help="All Workshop Job Orders included in this Sales Order."
    )

    @api.constrains('warehouse_id', 'workshop_order_id', 'workshop_order_ids')
    def _check_workshop_warehouse(self):
        for order in self:
            jobs = order.workshop_order_ids or order.workshop_order_id
            if jobs:
                if not order.warehouse_id:
                    raise ValidationError(_(
                        "Sales Order '%s' is linked to Workshop Job(s) and must have a Workshop Warehouse specified.",
                        order.name or _('New')
                    ))
                if not getattr(order.warehouse_id, 'is_workshop', False):
                    wh_name = (order.warehouse_id.name or '').lower()
                    wh_code = (order.warehouse_id.code or '').lower()
                    if 'workshop' in wh_name or 'garadje' in wh_name or wh_code.endswith('j'):
                        order.warehouse_id.write({'is_workshop': True})
                    else:
                        raise ValidationError(_(
                            "Warehouse '%(wh)s' on Sales Order '%(so)s' is not a designated Workshop Warehouse. "
                            "Sales Orders created from Workshop Jobs must use a Workshop Warehouse.",
                            wh=order.warehouse_id.name,
                            so=order.name or _('New'),
                        ))

    @api.onchange('workshop_order_id')
    def _onchange_workshop_order_id(self):
        if self.workshop_order_id:
            workshop_warehouse = self.workshop_order_id._get_workshop_warehouse()
            if workshop_warehouse:
                self.warehouse_id = workshop_warehouse.id
            else:
                self.warehouse_id = False
                return {
                    'warning': {
                        'title': _('No Workshop Warehouse'),
                        'message': _(
                            "No Workshop Warehouse found for the selected Job Order's branch. "
                            "Please configure a workshop warehouse before proceeding."
                        ),
                    }
                }

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            workshop_order_id = vals.get('workshop_order_id')
            workshop_order_ids = vals.get('workshop_order_ids')

            # Synchronize workshop_order_id and workshop_order_ids
            if workshop_order_ids and not workshop_order_id:
                extracted_ids = []
                for cmd in workshop_order_ids:
                    if isinstance(cmd, (list, tuple)):
                        if cmd[0] == 6 and len(cmd) > 2:
                            extracted_ids.extend(cmd[2])
                        elif cmd[0] == 4 and len(cmd) > 1:
                            extracted_ids.append(cmd[1])
                if extracted_ids:
                    vals['workshop_order_id'] = extracted_ids[0]
                    workshop_order_id = extracted_ids[0]
            elif workshop_order_id and not workshop_order_ids:
                vals['workshop_order_ids'] = [(6, 0, [workshop_order_id])]

            if workshop_order_id:
                job = self.env['workshop.order'].browse(workshop_order_id)
                wh = job._get_workshop_warehouse(raise_if_not_found=True)
                vals['warehouse_id'] = wh.id
            elif not vals.get('warehouse_id'):
                company_id = vals.get('company_id') or self.env.company.id
                wh = self.env['stock.warehouse'].search([('company_id', '=', company_id)], limit=1)
                if not wh:
                    wh = self.env['stock.warehouse'].search([], limit=1)
                if wh:
                    vals['warehouse_id'] = wh.id

        records = super().create(vals_list)
        for order in records:
            jobs = order.workshop_order_ids or order.workshop_order_id
            for job in jobs:
                if job.status == 'closed':
                    job.write({'status': 'proforma'})
        return records

    def action_confirm(self):
        """
        Prevent confirmation if any related Workshop Job is not closed.
        Route MRCV-linked pickings to the Workshop Warehouse and auto-deliver services.
        """
        for order in self:
            jobs = order.workshop_order_ids or order.workshop_order_id
            if jobs:
                if not order.warehouse_id or not getattr(order.warehouse_id, 'is_workshop', False):
                    raise ValidationError(_(
                        "Cannot confirm Sales Order '%(so)s': It is linked to Workshop Job(s) but is not assigned to a Workshop Warehouse. "
                        "Current warehouse: '%(wh)s'. Please set the warehouse to a Workshop Warehouse before confirming.",
                        so=order.name,
                        wh=order.warehouse_id.name if order.warehouse_id else _('None'),
                    ))
            for job in jobs:
                if job.status not in ('closed', 'proforma', 'invoiced') and not self.env.context.get('skip_workshop_check'):
                    raise UserError(_(
                        "You cannot confirm this quotation because the related Workshop Job (%s) is not yet closed. "
                        "Please close the job in the Workshop module first."
                    ) % job.name)
        
        res = super(SaleOrder, self).action_confirm()

        for order in self:
            jobs = order.workshop_order_ids or order.workshop_order_id
            if not jobs:
                continue
                
            # Auto-deliver services (e.g., Workshop Labor)
            for line in order.order_line:
                if line.product_uom_qty > 0 and line.qty_delivered < line.product_uom_qty:
                    if line.product_id and line.product_id.type == 'service':
                        line.qty_delivered = line.product_uom_qty

            primary_job = order.workshop_order_id or (jobs and jobs[0])
            workshop_warehouse = order.warehouse_id
            if not workshop_warehouse or not getattr(workshop_warehouse, 'is_workshop', False):
                workshop_warehouse = primary_job._get_workshop_warehouse()

            if not workshop_warehouse:
                continue
                
            source_location = workshop_warehouse.lot_stock_id

            # Source the goods from workshop stock.
            pickings = order.picking_ids.filtered(
                lambda p: p.state not in ('done', 'cancel') and p.picking_type_id.code == 'outgoing'
            )

            # Strict pre-check: never force-validate a workshop delivery that would
            # drive the workshop Stock negative. Raise a clear shortage message up
            # front; the stock.quant guard (customized_inventory) is the hard backstop.
            self._workshop_check_source_availability(pickings, source_location)

            for picking in pickings:
                picking.location_id = source_location.id
                picking.move_ids.write({'location_id': source_location.id})
                picking.move_ids.move_line_ids.write({'location_id': source_location.id})

                # Re-reserve against the new source location.
                if picking.state == 'confirmed':
                    picking.action_assign()

                # NOTE: We intentionally do NOT force-validate the outgoing
                # picking at SO confirmation time.  The MRCV feeding transfer
                # (auto-validated on MRCV approval) is what adds stock to the
                # workshop warehouse.  Force-validating here would drive the
                # workshop quant negative and produce a -1 situation.  The
                # picking stays in 'assigned' state; it moves to 'done' only
                # when the invoice is posted (see AccountMove.action_post hook).
                delivery_lines = picking.move_ids.filtered(
                    lambda m: m.state not in ('done', 'cancel')
                    and m.product_id.type != 'service'
                    and hasattr(m, 'sale_line_id')
                    and m.sale_line_id
                    and m.sale_line_id.product_id.invoice_policy == 'delivery'
                )
                if delivery_lines:
                    _logger.warning(
                        "Workshop SO %s picking %s has %d delivery-policy line(s); "
                        "these will not decrease workshop stock until the invoice is posted.",
                        order.name, picking.name, len(delivery_lines),
                    )

        return res

    def _workshop_check_source_availability(self, pickings, source_location):
        """Block force-validation when the Workshop Stock cannot cover the delivery.

        Mirrors the strict negative-stock guard (customized_inventory stock.quant
        ._update_available_quantity) but raises an explicit, actionable message
        before any move is forced. Products flagged allow_negative_stock (template
        or category) are exempt, consistent with the guard."""
        moves = pickings.move_ids.filtered(
            lambda m: m.state not in ('done', 'cancel') and m.product_id.type != 'service'
        )
        if not moves:
            return
        available = self.env['stock.quant']._get_available_quantities_by_product_domain(
            moves.product_id.ids,
            [('location_id', 'child_of', source_location.id)],
        )
        demand = {}
        for move in moves:
            demand[move.product_id.id] = demand.get(move.product_id.id, 0.0) + move.product_uom_qty

        shortages = []
        for product in moves.product_id:
            template = product.product_tmpl_id
            if template.allow_negative_stock or template.categ_id.allow_negative_stock:
                continue
            need = demand.get(product.id, 0.0)
            avail = available.get(product.id, 0.0)
            if float_compare(need - avail, 0.0, precision_rounding=product.uom_id.rounding) > 0:
                shortages.append((product, need, avail))

        if shortages:
            lines = "\n".join(
                _("  - %(product)s: need %(need).2f, available %(avail).2f (short %(short).2f)") % {
                    'product': p.display_name, 'need': need, 'avail': avail, 'short': need - avail,
                }
                for p, need, avail in shortages
            )
            raise UserError(_(
                "Cannot deliver this Workshop Sales Order: the Workshop Stock (%(loc)s) "
                "does not hold enough of the following parts. Validate the MRCV feeding "
                "transfer (or do an internal transfer into the workshop) first:\n\n%(lines)s"
            ) % {'loc': source_location.complete_name, 'lines': lines})


class AccountMove(models.Model):
    _inherit = 'account.move'

    def action_post(self):
        res = super().action_post()
        for move in self:
            if move.move_type in ('out_invoice', 'out_refund'):
                sale_orders = move.invoice_line_ids.mapped('sale_line_ids.order_id')
                for order in sale_orders:
                    jobs = order.workshop_order_ids or order.workshop_order_id
                    for job in jobs:
                        if job.status == 'proforma':
                            job.write({'status': 'invoiced'})

            # --- Workshop outgoing stock removal on invoice posting ---
            if move.move_type == 'out_invoice':
                workshop_orders = move.invoice_line_ids.mapped(
                    'sale_line_ids.order_id'
                ).filtered(
                    lambda so: so.warehouse_id and getattr(so.warehouse_id, 'is_workshop', False)
                )
                if not workshop_orders:
                    continue

                # Build invoiced qty per product from THIS invoice's non-service lines.
                invoiced_by_product = {}
                for inv_line in move.invoice_line_ids:
                    product = inv_line.product_id
                    if not product or product.type == 'service':
                        continue
                    invoiced_by_product[product.id] = (
                        invoiced_by_product.get(product.id, 0.0) + inv_line.quantity
                    )

                if not invoiced_by_product:
                    continue

                for so in workshop_orders:
                    source_location = so.warehouse_id.lot_stock_id
                    outgoing_pickings = so.picking_ids.filtered(
                        lambda p: p.state not in ('done', 'cancel')
                        and p.picking_type_id.code == 'outgoing'
                    )
                    if not outgoing_pickings:
                        continue

                    # Pre-check availability before touching any picking.
                    self._workshop_check_source_availability_for_invoice(
                        outgoing_pickings, source_location, invoiced_by_product
                    )

                    for picking in outgoing_pickings:
                        moves_to_validate = picking.move_ids.filtered(
                            lambda m: m.state not in ('done', 'cancel')
                            and m.product_id.id in invoiced_by_product
                        )
                        if not moves_to_validate:
                            continue

                        for stock_move in moves_to_validate:
                            invoiced_qty = invoiced_by_product.get(stock_move.product_id.id, 0.0)
                            stock_move.quantity = min(invoiced_qty, stock_move.product_uom_qty)
                            stock_move.picked = True

                        try:
                            result = picking.with_context(
                                skip_readonly_check=True, cancel_backorder=False
                            ).button_validate()
                        except (UserError, ValidationError) as exc:
                            raise UserError(_(
                                "Could not validate outgoing picking %(picking)s "
                                "while posting invoice %(invoice)s: %(error)s",
                                picking=picking.name,
                                invoice=move.name,
                                error=str(exc),
                            )) from exc

                        # In Odoo 18, button_validate returns True on success.
                        # Allow backorders for partial invoicing (cancel_backorder=False).
                        # stock.immediate.transfer was removed in Odoo 18.
                        # If Odoo returns a backorder-confirmation wizard action instead
                        # of True, process it inline so the backorder is created and the
                        # partial delivery is properly recorded.
                        if isinstance(result, dict) and result.get('res_model') == 'stock.backorder.confirmation':
                            backorder_wiz = self.env['stock.backorder.confirmation'].browse(
                                result.get('res_id')
                            )
                            if backorder_wiz.exists():
                                backorder_wiz.process()  # creates the backorder picking

        return res

    def _workshop_check_source_availability_for_invoice(
        self, pickings, source_location, invoiced_by_product
    ):
        """Raise a clear shortage error if workshop stock cannot cover the invoiced qty."""
        product_ids = list(invoiced_by_product.keys())
        available = self.env['stock.quant']._get_available_quantities_by_product_domain(
            product_ids,
            [('location_id', 'child_of', source_location.id)],
        )
        shortages = []
        for product in self.env['product.product'].browse(product_ids):
            template = product.product_tmpl_id
            if template.allow_negative_stock or template.categ_id.allow_negative_stock:
                continue
            need = invoiced_by_product.get(product.id, 0.0)
            avail = available.get(product.id, 0.0)
            if float_compare(need - avail, 0.0, precision_rounding=product.uom_id.rounding) > 0:
                shortages.append((product, need, avail))

        if shortages:
            lines = "\n".join(
                _("  - %(product)s: need %(need).2f, available %(avail).2f (short %(short).2f)") % {
                    'product': p.display_name,
                    'need': need,
                    'avail': avail,
                    'short': need - avail,
                }
                for p, need, avail in shortages
            )
            raise UserError(_(
                "Cannot post this invoice: the Workshop Stock (%(loc)s) does not hold "
                "enough of the following parts. Validate the MRCV feeding transfer first:"
                "\n\n%(lines)s",
                loc=source_location.complete_name,
                lines=lines,
            ))

class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    is_workshop_line = fields.Boolean(
        "From Workshop",
        default=False,
        readonly=True
    )
    workshop_order_id = fields.Many2one(
        'workshop.order',
        string="Job Order",
        copy=False,
        readonly=True,
        help="The specific Job Order this line originates from."
    )

    def unlink(self):
        """Prevent manual deletion of lines for workshop-linked orders."""

        # Allow bypass during workshop sync
        if self._context.get('force_workshop_sync'):
            return super().unlink()

        for line in self:
            # Skip virtual/unsaved records
            if not isinstance(line.id, int):
                continue

            # Ensure record still exists in DB
            line = line.exists()
            if not line:
                continue

            if line.order_id and line.order_id.workshop_order_id:
                job = line.order_id.workshop_order_id
                if job.is_quick_job and job.mrcv_count == 0:
                    continue
                raise UserError(
                    _(
                        "You cannot manually delete the product '%s' "
                        "because this Sales Order is linked to a Workshop Job (%s). "
                        "Please update the materials in the Workshop module if changes are needed."
                    ) % (
                        line.product_id.display_name if line.product_id else _('Unknown'),
                        job.name,
                    )
                )

        return super().unlink()
