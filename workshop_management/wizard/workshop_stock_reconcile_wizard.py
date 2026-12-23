import logging

from odoo import models, fields, api, _
from odoo.exceptions import UserError, ValidationError

_logger = logging.getLogger(__name__)


class WorkshopStockReconcileWizard(models.TransientModel):
    """One-time wizard that finds MRCVs stuck in intermediate states and lets
    managers preview and selectively apply fixes.

    Scenario definitions
    --------------------
    A — feeding picking ready but not done yet (picking.state == 'assigned').
        Fix: set quantity/picked on each move and call button_validate().
    B — feeding picking created but not yet reserved (picking.state == 'confirmed').
        Cannot fix automatically; skip with a warning.
    C — feeding picking is done but _workshop_sync_mrcv() was never called
        (mrcv.state still in approved/pending, issued_qty == 0 on every line).
        Fix: call picking._workshop_sync_mrcv().
    D — MRCV state is 'issued' but some lines still have issued_qty < quantity.
        Cannot fix automatically (partial transfer); skip with a warning.
    """
    _name = 'workshop.stock.reconcile.wizard'
    _description = 'Workshop Stock Reconciliation Wizard'

    line_ids = fields.One2many(
        'workshop.stock.reconcile.line',
        'wizard_id',
        string='Unreconciled Lines',
    )

    has_lines = fields.Boolean(
        string='Has Lines',
        compute='_compute_has_lines',
    )

    @api.depends('line_ids')
    def _compute_has_lines(self):
        for rec in self:
            rec.has_lines = bool(rec.line_ids)

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        lines = self._compute_lines()
        if 'line_ids' in fields_list or not fields_list:
            res['line_ids'] = lines
        return res

    @api.model
    def _compute_lines(self):
        """Query all MRCVs with a feeding_picking_id that are not fully reconciled
        and return a list of (0, 0, vals) commands ready for line_ids.
        """
        # MRCVs where the feeding picking exists and the MRCV is not yet 'issued',
        # OR the picking is done but the MRCV state did not sync.
        # sudo: wizard runs in a transient context; managers may not have read
        # access to MRCVs belonging to other branches or companies.
        mrcvs = self.env['mrcv.header'].sudo().search([
            ('feeding_picking_id', '!=', False),
            ('state', 'in', ['draft', 'submitted', 'pending', 'approved', 'issued']),
        ])

        line_vals = []
        for mrcv in mrcvs:
            picking = mrcv.feeding_picking_id
            if not picking:
                continue

            # Determine totals
            qty_requested = sum(mrcv.line_ids.mapped('quantity'))
            qty_issued = sum(mrcv.line_ids.mapped('issued_qty'))

            # Classify scenario
            scenario = False
            if picking.state == 'assigned' and mrcv.state in ('approved', 'pending', 'submitted', 'draft'):
                scenario = 'A'
            elif picking.state == 'confirmed' and mrcv.state in ('approved', 'pending', 'submitted', 'draft'):
                scenario = 'B'
            elif picking.state == 'done' and mrcv.state in ('approved', 'pending', 'submitted', 'draft'):
                # picking done but MRCV not synced
                scenario = 'C'
            elif picking.state == 'done' and mrcv.state == 'issued' and any(
                line.issued_qty < line.quantity for line in mrcv.line_ids
            ):
                scenario = 'D'
            else:
                # Fully reconciled or in a state we don't handle — skip
                continue

            # Resolve workshop warehouse name from picking destination
            # sudo: stock.warehouse may not be readable by all users; the wizard
            # needs it only to display the name in the preview list.
            dest_wh = self.env['stock.warehouse'].sudo().search([
                ('lot_stock_id', '=', picking.location_dest_id.id),
            ], limit=1)
            if not dest_wh:
                # Try parent location
                # sudo: same reason as above — broad warehouse search for display.
                dest_wh = self.env['stock.warehouse'].sudo().search([
                    ('is_workshop', '=', True),
                    ('branch_id', '=', mrcv.requester_branch_id.id),
                    ('company_id', '=', mrcv.company_id.id),
                ], limit=1)

            line_vals.append((0, 0, {
                'mrcv_id': mrcv.id,
                'workshop_warehouse_id': dest_wh.id if dest_wh else False,
                'qty_requested': qty_requested,
                'qty_issued': qty_issued,
                'feeding_picking_state': picking.state,
                'scenario': scenario,
                'selected': True,
            }))

        return line_vals

    def action_apply(self):
        """Process selected lines by scenario.

        A — validate the feeding picking (button_validate + wizard handling).
        C — call picking._workshop_sync_mrcv().
        B, D — log a warning and skip; no error raised.
        """
        self.ensure_one()
        selected = self.line_ids.filtered(lambda l: l.selected)
        if not selected:
            raise UserError(_("No lines are selected. Please select at least one line to apply."))

        for line in selected:
            mrcv = line.mrcv_id
            if not mrcv:
                continue
            picking = mrcv.feeding_picking_id

            if line.scenario == 'A':
                # Set qty = reserved (or demanded) and mark picked, then validate
                for move in picking.move_ids_without_package:
                    # Odoo 18: set done qty = demand qty (reserved_availability was removed in v18)
                    move.quantity = move.product_uom_qty
                    move.picked = True
                try:
                    result = picking.with_context(
                        skip_readonly_check=True, cancel_backorder=True
                    ).button_validate()
                except (UserError, ValidationError) as exc:
                    raise UserError(
                        _("MRCV %(mrcv)s: feeding transfer %(picking)s could not be "
                          "validated:\n\n%(error)s")
                        % {'mrcv': mrcv.name, 'picking': picking.name, 'error': exc}
                    ) from exc

                # In Odoo 18, button_validate returns True on success.
                # Backorders are suppressed via cancel_backorder context key.
                # stock.immediate.transfer was removed in Odoo 18.

            elif line.scenario == 'C':
                # Picking is done but MRCV not synced; call the sync hook directly
                picking._workshop_sync_mrcv()

            elif line.scenario in ('B', 'D'):
                _logger.warning(
                    "Workshop reconciliation: skipping MRCV %s (picking %s, scenario %s) "
                    "— cannot fix automatically.",
                    mrcv.name,
                    picking.name if picking else 'N/A',
                    line.scenario,
                )
            # Any other scenarios are silently skipped

        return {'type': 'ir.actions.act_window_close'}


class WorkshopStockReconcileLine(models.TransientModel):
    _name = 'workshop.stock.reconcile.line'
    _description = 'Workshop Stock Reconciliation Line'

    wizard_id = fields.Many2one(
        'workshop.stock.reconcile.wizard',
        string='Wizard',
        required=True,
        ondelete='cascade',
    )
    mrcv_id = fields.Many2one(
        'mrcv.header',
        string='MRCV',
        required=False,
        ondelete='set null',
    )
    mrcv_name = fields.Char(
        string='MRCV Reference',
        related='mrcv_id.name',
        readonly=True,
    )
    workshop_warehouse_id = fields.Many2one('stock.warehouse', string='Workshop Warehouse')
    workshop_warehouse_name = fields.Char(
        string='Workshop Warehouse',
        related='workshop_warehouse_id.name',
        readonly=True,
    )
    qty_requested = fields.Float(
        string='Qty Requested',
        digits='Product Unit of Measure',
    )
    qty_issued = fields.Float(
        string='Qty Issued',
        digits='Product Unit of Measure',
    )
    feeding_picking_state = fields.Char(string='Picking State')
    scenario = fields.Selection([
        ('A', 'A — Picking ready, not validated'),
        ('B', 'B — Picking not reserved (manual fix needed)'),
        ('C', 'C — Picking done, MRCV not synced'),
        ('D', 'D — Partial issue (manual fix needed)'),
    ], string='Scenario')
    action_label = fields.Char(
        string='Action',
        compute='_compute_action_label',
    )
    selected = fields.Boolean(string='Select', default=True)

    @api.depends('scenario')
    def _compute_action_label(self):
        labels = {
            'A': _('Validate Picking'),
            'B': _('Skip (manual)'),
            'C': _('Sync MRCV State'),
            'D': _('Skip (partial)'),
        }
        for line in self:
            line.action_label = labels.get(line.scenario, _('Unknown'))
