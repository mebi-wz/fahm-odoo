from collections import defaultdict

from odoo import models


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    def button_validate(self):
        # Let the standard logic run first. It may return a wizard action, in
        # which case nothing is done yet and the state check below skips.
        res = super().button_validate()

        done_pickings = self.filtered(lambda p: p.state == 'done')
        if done_pickings:
            done_pickings._workshop_sync_mrcv()
            done_pickings._workshop_sync_mrv()

        return res

    def _workshop_sync_mrcv(self):
        """Mark the source MRCVs as issued and report back the issued quantities."""
        mrcvs = self.env['mrcv.header'].sudo().search([('feeding_picking_id', 'in', self.ids)])
        mrcv_by_picking = {m.feeding_picking_id.id: m for m in mrcvs}

        for picking in self:
            mrcv = mrcv_by_picking.get(picking.id)
            if not mrcv:
                continue

            # A single MRCV can carry several lines for the same product, so the
            # moved quantity is distributed across them in order rather than
            # written onto whichever line a limit=1 search happened to return.
            moved_by_product = defaultdict(float)
            for move in picking.move_ids_without_package:
                moved_by_product[move.product_id.id] += move.quantity

            for line in mrcv.line_ids.sudo():
                remaining = moved_by_product.get(line.product_id.id, 0.0)
                if remaining <= 0:
                    continue
                allocated = min(remaining, line.quantity)
                moved_by_product[line.product_id.id] = remaining - allocated
                line.with_context(skip_readonly_check=True).write({'issued_qty': allocated})

            mrcv.with_context(skip_readonly_check=True).write({'state': 'issued'})

    def _workshop_sync_mrv(self):
        """Mark the source MRVs as issued."""
        mrvs = self.env['mrv.header'].sudo().search([('receiving_picking_id', 'in', self.ids)])
        if mrvs:
            mrvs.with_context(skip_readonly_check=True).write({'state': 'issued'})
