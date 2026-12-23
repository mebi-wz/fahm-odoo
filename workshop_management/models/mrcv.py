import logging

from dateutil.relativedelta import relativedelta
from odoo import models, fields, api, _
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare

_logger = logging.getLogger(__name__)


class MRCVHeader(models.Model):
    _name = 'mrcv.header'
    _description = 'Material Received Confirmation Voucher'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'workshop.approval.mixin']
    name = fields.Char(string="MRCV Reference", required=True, default='New', copy=False, readonly=True)

    @api.model
    def _get_view(self, view_id=None, view_type='form', **options):
        """Strip the "Confirm Issue Store" button shown on approved MRCVs.
        It is not defined in this module's views (it comes from a view added
        outside the code), so it is removed here, whatever view provides it."""
        arch, view = super()._get_view(view_id, view_type, **options)
        if view_type == 'form':
            for node in arch.xpath(
                "//button[translate(normalize-space(@string), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', "
                "'abcdefghijklmnopqrstuvwxyz')='confirm issue store']"
            ):
                node.getparent().remove(node)
        return arch, view
    workshop_order_id = fields.Many2one(
        'workshop.order',
        string="Workshop Job Order",
        help="Link this MRCV to the related workshop job order.",
        tracking=True
    )
    job_status = fields.Selection(
        related='workshop_order_id.status',
        string="Job Status"
    )
    date = fields.Date(string="Date", default=fields.Date.today,tracking=True)
    partner_id = fields.Many2one('res.partner', string="Customer Name",tracking=True)
    mechanic_notes = fields.Text(string="Mechanic Notes", tracking=True)
    # approval_status = fields.Selection(
    #     related='approval_request_id.status', string="Approval Status", store=True, readonly=True)
    state = fields.Selection([
        ('draft', 'Draft'),
        ('submitted', 'Submitted'),
        ('pending','Pending'),
        ('approved', 'Approved'),
        ('issued', 'Issued'),
        ('rejected', 'Rejected')
    ], default='draft', string='Status',tracking=True)
    line_ids = fields.One2many('mrcv.line', 'mrcv_id', string="Items",tracking=True)
    feeding_picking_id = fields.Many2one('stock.picking', string="Feeding Picking",tracking=True)
    requester_branch_id=fields.Many2one(
        'account.analytic.account',
        string='Branch',
        domain=[('plan_id', '=', 'Branch')],
        default=lambda self: self.env.user.default_branch_id,
        tracking=True
    )

    issuer_warehouse = fields.Many2one(
        'stock.warehouse',
        string="Warehouse",
        required=True,
        tracking=True,
        # Workshop warehouses receive the parts, they never issue them.
        domain="[('branch_id', '=', requester_branch_id), ('is_workshop', '=', False)]"
    )

    @api.constrains('issuer_warehouse')
    def _check_issuer_not_workshop(self):
        for rec in self:
            if rec.issuer_warehouse.is_workshop:
                raise ValidationError(_(
                    "Warehouse '%s' is a workshop warehouse and cannot be used to issue an MRCV.",
                    rec.issuer_warehouse.name,
                ))

    company_id = fields.Many2one(
        'res.company', string='Company',
        default=lambda self: self.env.company,
        tracking=True
    )
    allowed_product_ids = fields.Many2many(
        'product.product',
        compute='_compute_allowed_product_ids',
        help="Technical field to filter products by warehouse stock"
    )

    @api.depends('issuer_warehouse')
    def _compute_allowed_product_ids(self):
        for rec in self:
            if rec.issuer_warehouse:
                view_loc = rec.issuer_warehouse.view_location_id or rec.issuer_warehouse.lot_stock_id
                view_path = f"{view_loc.parent_path}%" if view_loc and view_loc.parent_path else "0/"
                self.env.cr.execute("""
                    SELECT sq.product_id
                    FROM stock_quant sq
                    JOIN stock_location sl ON sq.location_id = sl.id
                    WHERE sl.usage = 'internal'
                      AND (sl.warehouse_id = %s OR sl.parent_path LIKE %s)
                    GROUP BY sq.product_id
                    HAVING SUM(sq.quantity - sq.reserved_quantity) > 0
                """, (rec.issuer_warehouse.id, view_path))
                product_ids = [row[0] for row in self.env.cr.fetchall()]
                rec.allowed_product_ids = self.env['product.product'].browse(product_ids)
            else:
                rec.allowed_product_ids = self.env['product.product']

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        if self.env.context.get('active_model') == 'workshop.order':
            res['workshop_order_id'] = self.env.context.get('active_id')
        return res

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                seq_val = self.env['ir.sequence'].next_by_code('mrcv.header') or '0000001'

                branch_id = vals.get('requester_branch_id')
                branch = self.env['account.analytic.account'].browse(branch_id) if branch_id else self.env.user.default_branch_id
                b_code = (branch.code or (branch.name or '00')[:2] or '00').upper()

                if len(seq_val) >= 7:
                    year_prefix = seq_val[:2]
                    counter = seq_val[2:]
                    vals['name'] = f"MRCV{b_code}{year_prefix}{counter}"
                else:
                    vals['name'] = seq_val
        return super().create(vals_list)

    @api.model
    def get_mobile_mrcv_context(self, job_id):
        job = self.env['workshop.order'].browse(job_id)
        if not job.exists():
            return {}
        
        branch_id = job.branch_id.id if job.branch_id else self.env.user.default_branch_id.id
        warehouses = self.env['stock.warehouse'].search([('branch_id', '=', branch_id), ('is_workshop', '=', False)])
        
        return {
            'branch_id': branch_id,
            'warehouses': [{'id': w.id, 'name': w.name, 'lot_stock_id': w.lot_stock_id.id} for w in warehouses]
        }

    @api.model
    def action_create_from_mobile(
        self,
        job_id,
        warehouse_id,
        product_id=None,
        quantity=None,
        reason=None,
        items=None,
    ):
        """Create and submit a mobile material request in one transaction.

        ``product_id`` and ``quantity`` remain supported for older app
        versions. Newer clients send ``items`` so all products belong to one
        MRCV and one approval request.
        """
        notes = "Mobile Request"
        if reason:
            notes += f"\nReason: {reason}"

        requested_items = items or [{
            'product_id': product_id,
            'quantity': quantity,
        }]
        line_commands = []
        for item in requested_items:
            item_product_id = int(item.get('product_id') or 0)
            item_quantity = float(item.get('quantity') or 0)
            if not item_product_id or item_quantity <= 0:
                raise ValidationError(
                    _("Every requested item must have a product and a quantity greater than zero.")
                )
            line_commands.append((0, 0, {
                'product_id': item_product_id,
                'quantity': item_quantity,
            }))

        mrcv = self.create({
            'workshop_order_id': job_id,
            'issuer_warehouse': warehouse_id,
            'mechanic_notes': notes,
            'state': 'draft',
            'line_ids': line_commands,
        })
        mrcv.action_submit()
        return {
            'id': mrcv.id,
            'name': mrcv.name,
            'state': mrcv.state,
        }

    def _check_before_submit(self):
        self.ensure_one()
        if not self.line_ids:
            raise UserError(_("Add at least one item before submitting this MRCV."))

        errors = []
        for line in self.line_ids:
            line._compute_workshop_and_price_status()
            if line.is_workshop_stock_negative:
                errors.append(
                    _("• %(product)s: %(warning)s") % {
                        'product': line.product_id.display_name,
                        'warning': line.workshop_stock_warning or _("Workshop stock is currently negative."),
                    }
                )
            if line.is_price_outdated:
                date_str = line.price_last_updated.strftime('%Y-%m-%d') if line.price_last_updated else _("No price history")
                errors.append(
                    _("• %(product)s: Price is outdated (last updated: %(date)s). Please notify Costing.") % {
                        'product': line.product_id.display_name,
                        'date': date_str,
                    }
                )

        if errors:
            raise UserError(
                _("Cannot submit MRCV for approval due to the following issue(s):\n\n%s") % "\n\n".join(errors)
            )

    def _on_approval_approved(self):
        self.ensure_one()
        # Req 7: prevent duplicate stock transfers if approved more than once
        if not self.feeding_picking_id:
            self._check_mrcv_stock()
            self._create_feeding_transfer()

    # ------------------------------------------------------------------
    # Stock availability check (mirrors sales _check_warehouse_stock)
    # ------------------------------------------------------------------

    def _check_mrcv_stock(self):
        """Validate every line against live unreserved stock in the issuing warehouse.

        Uses the same _get_available_quantities_by_product_domain method as the
        sales module so that both channels share the same reservation-aware
        availability view.  Raises UserError with a product-by-product breakdown
        if any product is short.
        """
        self.ensure_one()
        warehouse = self.issuer_warehouse
        root_loc = (warehouse.view_location_id or warehouse.lot_stock_id) if warehouse else False
        if not warehouse or not root_loc:
            raise UserError(_("Please select a warehouse on the MRCV before approving."))

        # Collect all non-service products from the lines
        product_ids = self.line_ids.filtered(
            lambda l: l.product_id and l.product_id.type != 'service'
        ).mapped('product_id').ids

        if not product_ids:
            return  # nothing physical to check

        # Covers all internal shelf bins and sub-locations across the warehouse
        available_by_product = self.env['stock.quant']._get_available_quantities_by_product_domain(
            product_ids,
            [('location_id', 'child_of', root_loc.id), ('location_id.usage', '=', 'internal')],
        )

        # Aggregate demand per product (Req 2: respect UoM conversion)
        demand_by_product = {}
        product_by_id = {}
        for line in self.line_ids.filtered(
            lambda l: l.product_id and l.product_id.type != 'service'
        ):
            product = line.product_id
            qty_in_product_uom = line.uom_id._compute_quantity(
                line.quantity,
                product.uom_id,
                rounding_method='HALF-UP',
            ) if line.uom_id and line.uom_id != product.uom_id else line.quantity
            demand_by_product[product.id] = demand_by_product.get(product.id, 0.0) + qty_in_product_uom
            product_by_id[product.id] = product

        shortage_lines = []
        for product_id, qty_needed in demand_by_product.items():
            product = product_by_id[product_id]
            qty_available = available_by_product.get(product_id, 0.0)
            if float_compare(qty_needed - qty_available, 0.0,
                             precision_rounding=product.uom_id.rounding) > 0:
                shortage_lines.append({
                    'product_name': product.display_name or product.name,
                    'qty_required': qty_needed,
                    'qty_available': max(qty_available, 0.0),
                    'qty_shortage': qty_needed - max(qty_available, 0.0),
                })

        # Req 5: block the transfer when requested qty exceeds available stock
        if shortage_lines:
            header = (
                f"Insufficient stock in warehouse: {warehouse.name}\n\n"
                f"  {'Product':<35} {'Required':>10} {'Available':>10} {'Shortage':>10}\n"
                f"  {'─' * 67}\n"
            )
            rows = "".join(
                f"  {item['product_name']:<35} {item['qty_required']:>10.2f} "
                f"{item['qty_available']:>10.2f} {item['qty_shortage']:>10.2f}\n"
                for item in shortage_lines
            )
            footer = (
                f"\nPlease complete a stock transfer to {warehouse.name} "
                f"before approving this MRCV."
            )
            raise UserError(_(header + rows + footer))

    # ------------------------------------------------------------------
    # Transfer creation
    # ------------------------------------------------------------------

    def _create_feeding_transfer(self):
        """Create an internal stock picking from the issuing warehouse to the
        workshop warehouse, using the same location routing as sales deliveries.

        Flow: issuer_warehouse.lot_stock_id  →  workshop_warehouse.lot_stock_id
        Odoo's reservation engine resolves the actual sub-location (child) where
        each quant lives — we just supply the parent lot_stock_id as the source,
        exactly as the Delivery Orders picking type does for sales.
        """
        self.ensure_one()

        # Req 7: idempotency guard (should already be caught by caller, but be safe)
        if self.feeding_picking_id:
            _logger.info("MRCV %s already has a feeding picking — skipping.", self.name)
            return

        # ── 1. Resolve picking type ────────────────────────────────────────────
        # sudo: stock.picking.type is not accessible by default to regular users;
        # MRCV approval runs as the approving user (store manager) who may lack
        # stock configuration rights.
        picking_type = self.env['stock.picking.type'].sudo().search([
            ('is_mrcv', '=', True),
            ('warehouse_id', '=', self.issuer_warehouse.id),
        ], limit=1)

        source_location = self.issuer_warehouse.lot_stock_id

        if not picking_type:
            wh_code = self.issuer_warehouse.code or self.issuer_warehouse.name[:4].upper()
            # sudo: ir.sequence creation requires stock config rights not held by
            # the approving user; elevated access is needed to auto-create the
            # MRCV picking sequence on first use.
            sequence = self.env['ir.sequence'].sudo().create({
                'name': f'MRCV - {self.issuer_warehouse.name}',
                'code': f'stock.picking.{wh_code.lower()}.mrcv',
                'prefix': f'{wh_code}/MRCV/',
                'padding': 5,
                'company_id': self.company_id.id,
                'implementation': 'no_gap',
            })
            # sudo: same reason as the search above — stock.picking.type creation
            # requires stock configuration rights not held by the approving user.
            picking_type = self.env['stock.picking.type'].sudo().create({
                'name': 'MRCV',
                'code': 'internal',
                'sequence_code': 'MRCV',
                'sequence_id': sequence.id,
                'is_mrcv': True,
                'warehouse_id': self.issuer_warehouse.id,
                'company_id': self.company_id.id,
                'default_location_src_id': source_location.id,
            })
            _logger.info(
                "New MRCV picking type created for warehouse %s: %s (seq prefix: %s)",
                self.issuer_warehouse.name,
                picking_type.name,
                sequence.prefix,
            )

        # ── 2. Resolve destination (workshop warehouse for this branch) ────────
        workshop_warehouse = self.env['stock.warehouse'].search([
            ('branch_id', '=', self.requester_branch_id.id),
            ('is_workshop', '=', True),
            ('company_id', '=', self.company_id.id),
        ], limit=1)

        if not workshop_warehouse:
            raise UserError(
                _("No workshop warehouse found for branch '%s'. "
                  "Please configure a warehouse with 'Is Workshop' enabled for this branch.")
                % self.requester_branch_id.name
            )

        destination_location = workshop_warehouse.lot_stock_id or workshop_warehouse.view_location_id
        issuer_root = self.issuer_warehouse.view_location_id or self.issuer_warehouse.lot_stock_id

        # ── 3. Build move lines ────────────────────────────────────────────────
        # Req 2: respect product tracking — Odoo's action_assign handles lot/serial
        # assignment automatically when the move is confirmed.
        move_vals = []
        for line in self.line_ids:
            if not line.product_id or not line.quantity:
                continue

            # Identify the specific internal shelf bin holding stock for this product
            quant = self.env['stock.quant'].search([
                ('product_id', '=', line.product_id.id),
                ('location_id', 'child_of', issuer_root.id),
                ('location_id.usage', '=', 'internal'),
                ('quantity', '>', 0),
            ], limit=1, order='quantity desc')
            line_source = quant.location_id if quant else source_location

            move_vals.append((0, 0, {
                'product_id': line.product_id.id,
                'name': line.product_id.display_name,
                'product_uom': line.uom_id.id or line.product_id.uom_id.id,
                'product_uom_qty': line.quantity,
                'location_id': line_source.id,
                'location_dest_id': destination_location.id,
            }))

        if not move_vals:
            raise UserError(_("No valid lines on MRCV %s to create a stock transfer.") % self.name)

        # ── 4. Create, confirm, and assign the picking ─────────────────────────
        # Req 3: generate proper internal stock picking with stock moves
        # sudo: stock.picking creation on behalf of the approving user (store
        # manager) who typically lacks Inventory > Administrator rights; the
        # MRCV approval flow authorises this stock movement.
        picking = self.env['stock.picking'].sudo().create({
            'picking_type_id': picking_type.id,
            'origin': self.name,
            'internal_issue': True,
            'location_id': source_location.id,
            'location_dest_id': destination_location.id,
            'company_id': self.company_id.id,
            'scheduled_date': fields.Datetime.now(),
            'move_ids_without_package': move_vals,
        })

        # action_confirm transitions moves to 'confirmed' state
        picking.action_confirm()
        # action_assign performs the reservation — Odoo searches child locations
        # of source_location for available quants (same as sales delivery)
        picking.action_assign()

        # Req 8: link picking back to MRCV for full traceability
        self.with_context(skip_readonly_check=True).feeding_picking_id = picking

        _logger.info(
            "MRCV %s: internal transfer %s created from %s → %s.",
            self.name,
            picking.name,
            source_location.complete_name,
            destination_location.complete_name,
        )

        # ── 5. Leave transfer in assigned state for storeman to confirm ────────
        # The internal feeding transfer is created and reserved. Stock remains in
        # the issuing warehouse until the storeman physically confirms/validates
        # the transfer, at which point _workshop_sync_mrcv marks the MRCV as issued.

    def action_validate(self):
        self.ensure_one()
        if not self.feeding_picking_id:
            raise UserError(_("No picking to validate."))
        if self.feeding_picking_id.state == 'done':
            self.with_context(skip_readonly_check=True).state = 'issued'
            return True
        for move in self.feeding_picking_id.move_ids_without_package:
            if not move.picked and not move.quantity:
                move.quantity = move.product_uom_qty
                move.picked = True
        return self.feeding_picking_id.sudo().with_context(skip_readonly_check=True).button_validate()

    def action_view_feeding_picking(self):
        self.ensure_one()
        if not self.feeding_picking_id:
            raise UserError(_("No delivery picking linked to this MRCV."))
        return {
            'name': _("Delivery Order"),
            'type': 'ir.actions.act_window',
            'view_mode': 'form',
            'res_model': 'stock.picking',
            'res_id': self.feeding_picking_id.id,
            'target': 'current',
        }

    # Fields the system is allowed to update on a non-draft document.
    _EDITABLE_AFTER_DRAFT = (
        'state', 'message_main_attachment_id', 'feeding_picking_id', 'approval_request_id',
    )

    def write(self, vals):
        if not self.env.context.get('skip_readonly_check'):
            blocked = set(vals) - set(self._EDITABLE_AFTER_DRAFT)
            if blocked:
                for rec in self:
                    if rec.state != 'draft':
                        raise UserError(_("You can only edit this document in Draft state."))
        return super().write(vals)

    def action_create_mrv(self):
        self.ensure_one()
        if self.state not in ('approved', 'issued'):
            raise UserError(_("You can only create an MRV from an approved MRCV."))

        mrv = self.env['mrv.header'].create({
            'mrcv_id': self.id,
            'receiver_id': self.env.user.id,
            'requester_branch_id': self.requester_branch_id.id,
            'issuer_warehouse': self.issuer_warehouse.id,
            'company_id': self.company_id.id,
            'line_ids': [
                (0, 0, {
                    'mrcv_line_id': line.id,
                    'product_id': line.product_id.id,
                    'quantity': line.quantity,
                    'uom_id': line.uom_id.id,
                })
                for line in self.line_ids
            ],
        })

        return {
            'name': _("MRV"),
            'type': 'ir.actions.act_window',
            'view_mode': 'form',
            'res_model': 'mrv.header',
            'res_id': mrv.id,
            'target': 'current',
        }
class MRCVLine(models.Model):
    _name = 'mrcv.line'
    _description = 'MRCV Line'

    mrcv_id = fields.Many2one('mrcv.header', string="MRCV", ondelete='cascade', index=True)
    product_id = fields.Many2one('product.product', string="Product", required=True)
    quantity = fields.Float(string="Quantity", required=True, default=1.0)
    issued_qty = fields.Float(string="Issued Qty", default=0)
    uom_id = fields.Many2one(
        'uom.uom',
        string="UoM",
        required=True,
        domain="[('category_id', '=', product_id.uom_id.category_id)]"
    )

    workshop_stock_qty = fields.Float(
        string="Workshop Stock",
        compute="_compute_workshop_and_price_status",
        help="Current available stock in the Job Workshop (Garadje)",
    )
    is_workshop_stock_negative = fields.Boolean(
        string="Negative in Workshop",
        compute="_compute_workshop_and_price_status",
    )
    workshop_stock_warning = fields.Char(
        string="Workshop Warning",
        compute="_compute_workshop_and_price_status",
    )
    price_last_updated = fields.Date(
        string="Price Updated On",
        compute="_compute_workshop_and_price_status",
    )
    is_price_outdated = fields.Boolean(
        string="Price Outdated",
        compute="_compute_workshop_and_price_status",
    )
    price_status = fields.Char(
        string="Price Status",
        compute="_compute_workshop_and_price_status",
    )

    @api.depends('product_id', 'mrcv_id.requester_branch_id', 'mrcv_id.issuer_warehouse.branch_id')
    def _compute_workshop_and_price_status(self):
        six_months_ago = fields.Datetime.now() - relativedelta(days=180)
        for line in self:
            line.workshop_stock_qty = 0.0
            line.is_workshop_stock_negative = False
            line.workshop_stock_warning = False
            line.price_last_updated = False
            line.is_price_outdated = False
            line.price_status = False

            if not line.product_id:
                continue

            # Resolve branch from the MRCV
            branch_id = False
            if line.mrcv_id and line.mrcv_id.requester_branch_id:
                branch_id = line.mrcv_id.requester_branch_id.id
            elif line.mrcv_id and line.mrcv_id.issuer_warehouse and line.mrcv_id.issuer_warehouse.branch_id:
                branch_id = line.mrcv_id.issuer_warehouse.branch_id.id
            elif hasattr(self.env.user, 'default_branch_id') and self.env.user.default_branch_id:
                branch_id = self.env.user.default_branch_id.id

            # 1a. Workshop Stock — stock at the is_workshop warehouse for this branch.
            # Shows how much already exists in the job workshop before this MRCV is issued.
            if branch_id:
                workshop_wh = self.env['stock.warehouse'].search([
                    ('branch_id', '=', branch_id),
                    ('is_workshop', '=', True),
                    ('company_id', '=', line.mrcv_id.company_id.id
                     if line.mrcv_id else self.env.company.id),
                ], limit=1)
                ws_root = (workshop_wh.view_location_id or workshop_wh.lot_stock_id) if workshop_wh else False
                if ws_root:
                    ws_avail = self.env['stock.quant']._get_available_quantities_by_product_domain(
                        [line.product_id.id],
                        [('location_id', 'child_of', ws_root.id), ('location_id.usage', '=', 'internal')],
                    )
                    line.workshop_stock_qty = ws_avail.get(line.product_id.id, 0.0)
                else:
                    line.workshop_stock_qty = 0.0
            else:
                line.workshop_stock_qty = 0.0

            # 1b. Store Stock warning — check the SELECTED issuer warehouse only.
            issuer_warehouse = line.mrcv_id.issuer_warehouse if line.mrcv_id else False
            issuer_root = (issuer_warehouse.view_location_id or issuer_warehouse.lot_stock_id) if issuer_warehouse else False
            if issuer_root:
                store_avail = self.env['stock.quant']._get_available_quantities_by_product_domain(
                    [line.product_id.id],
                    [('location_id', 'child_of', issuer_root.id), ('location_id.usage', '=', 'internal')],
                )
                store_qty = store_avail.get(line.product_id.id, 0.0)
                if store_qty < 0:
                    line.is_workshop_stock_negative = True
                    line.workshop_stock_warning = _(
                        "• Store Stock: Currently negative (%(qty).2f in %(warehouse)s)."
                    ) % {'qty': store_qty, 'warehouse': issuer_warehouse.name}
                elif line.workshop_stock_qty < 0:
                    line.is_workshop_stock_negative = True
                    line.workshop_stock_warning = _(
                        "• Workshop Stock: Currently negative (%(qty).2f in Workshop)."
                    ) % {'qty': line.workshop_stock_qty}
                else:
                    line.is_workshop_stock_negative = False
                    line.workshop_stock_warning = False
            elif line.workshop_stock_qty < 0:
                line.is_workshop_stock_negative = True
                line.workshop_stock_warning = _(
                    "• Workshop Stock: Currently negative (%(qty).2f in Workshop)."
                ) % {'qty': line.workshop_stock_qty}
            else:
                line.is_workshop_stock_negative = False
                line.workshop_stock_warning = False

            # 2. Outdated Price Check (> 6 months)
            self.env.cr.execute("""
                SELECT MAX(update_date)
                FROM product_price_history
                WHERE (product_id = %s OR product_template_id = %s)
                  AND price_type = 'list_price'
            """, (line.product_id.id, line.product_id.product_tmpl_id.id))
            last_update = self.env.cr.fetchone()[0]
            if last_update:
                last_dt = fields.Datetime.from_string(last_update)
                line.price_last_updated = last_dt.date()
                if last_dt < six_months_ago:
                    line.is_price_outdated = True
                    line.price_status = f"Outdated ({last_dt.strftime('%Y-%m-%d')})"
                else:
                    line.is_price_outdated = False
                    line.price_status = f"Updated ({last_dt.strftime('%Y-%m-%d')})"
            else:
                line.price_last_updated = False
                line.is_price_outdated = True
                line.price_status = "No Price History"

    def _get_product_status_notices(self):
        """Informative non-blocking warnings for negative workshop stock and outdated price."""
        self.ensure_one()
        notices = []
        if not self.product_id:
            return notices

        self._compute_workshop_and_price_status()

        if self.is_workshop_stock_negative:
            notices.append(
                self.workshop_stock_warning or (
                    _("• Workshop Stock: Currently negative (%(qty).2f in Workshop).")
                    % {'qty': self.workshop_stock_qty}
                )
            )

        if self.is_price_outdated:
            if self.price_last_updated:
                notices.append(
                    _("• Price Outdated: Last updated on %(date)s (>6 months). Please notify Costing.")
                    % {'date': self.price_last_updated}
                )
            else:
                notices.append(_("• Price Outdated: No price history found. Please notify Costing."))

        return notices

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get('uom_id') and vals.get('product_id'):
                product = self.env['product.product'].browse(vals['product_id'])
                vals['uom_id'] = product.uom_id.id
        return super().create(vals_list)

    def write(self, vals):
        if 'product_id' in vals and 'uom_id' not in vals:
            product = self.env['product.product'].browse(vals['product_id'])
            vals['uom_id'] = product.uom_id.id
        return super().write(vals)

    def _check_availability(self, raise_on_error=False):
        """Validate the line quantity against unreserved stock in the issuing warehouse.

        Uses _get_available_quantities_by_product_domain with a child_of domain
        so the check covers all sub-locations of the warehouse stock location —
        the same approach the sales module uses in _check_warehouse_stock.
        """
        self.ensure_one()
        warehouse = self.mrcv_id.issuer_warehouse
        issuer_root = (warehouse.view_location_id or warehouse.lot_stock_id) if warehouse else False
        if not self.product_id or not warehouse or not issuer_root:
            return None

        rounding = self.product_id.uom_id.rounding or 0.01
        if float_compare(self.quantity, 0.0, precision_rounding=rounding) <= 0:
            if raise_on_error:
                raise ValidationError(_("• Quantity must be greater than 0."))
            return _("• Quantity must be greater than 0.")

        # Covers all shelf bins and sub-locations across the entire issuing warehouse
        available_by_product = self.env['stock.quant']._get_available_quantities_by_product_domain(
            [self.product_id.id],
            [('location_id', 'child_of', issuer_root.id), ('location_id.usage', '=', 'internal')],
        )
        on_hand = available_by_product.get(self.product_id.id, 0.0)

        # Convert requested qty to product UoM for a fair comparison
        qty_in_product_uom = (
            self.uom_id._compute_quantity(self.quantity, self.product_id.uom_id, rounding_method='HALF-UP')
            if self.uom_id and self.uom_id != self.product_id.uom_id
            else self.quantity
        )

        if float_compare(qty_in_product_uom, on_hand, precision_rounding=rounding) > 0:
            if on_hand <= 0:
                message = _(
                    "• Store Stock: Out of stock in %(warehouse)s (Available: 0)."
                ) % {'warehouse': warehouse.name}
            else:
                message = _(
                    "• Store Stock: Exceeds available stock in %(warehouse)s "
                    "(Requested: %(qty)s, Available: %(on_hand).2f)."
                ) % {
                    'qty': qty_in_product_uom,
                    'on_hand': on_hand,
                    'warehouse': warehouse.name,
                }
            if raise_on_error:
                raise ValidationError(message)
            return message

        return None

    @api.onchange('product_id', 'quantity')
    def _onchange_product_and_quantity(self):
        if self.product_id:
            self.uom_id = self.product_id.uom_id.id

        warnings = []
        notices = self._get_product_status_notices()
        if notices:
            warnings.extend(notices)

        message = self._check_availability()
        if message:
            warnings.append(message)

        if warnings:
            return {
                'warning': {
                    'title': _("Product Notice: %s") % (self.product_id.name or ""),
                    'message': "\n\n".join(warnings),
                }
            }

    @api.constrains('quantity', 'product_id')
    def _check_quantity_on_hand(self):
        for line in self:
            # Skip once the goods have left the warehouse, otherwise re-saving an
            # already issued MRCV fails because the stock is legitimately gone.
            if line.mrcv_id.state in ('issued', 'rejected'):
                continue
            line._check_availability(raise_on_error=True)
