from odoo import models, api


class StockMoveLine(models.Model):
    _inherit = "stock.move.line"

    def _is_workshop_mrcv_issue(self):
        """True for lines belonging to an MRCV feeding transfer.

        Previously this looked for the substring 'mrcv' in the destination
        location name. The destination is the workshop warehouse stock location,
        which never contains 'mrcv', so the rule below never actually fired.
        """
        self.ensure_one()
        return bool(self.picking_id.picking_type_id.is_mrcv)

    @api.depends('quantity', 'picking_id.picking_type_id.is_mrcv')
    def _compute_display_quantity(self):
        super()._compute_display_quantity()
        for record in self:
            # Inventory -> Workshop on an MRCV must always read as OUT/negative.
            if record._is_workshop_mrcv_issue():
                record.display_quantity = -abs(record.quantity)

    @api.depends('quantity', 'picking_id.picking_type_id.is_mrcv')
    def _compute_moves_types(self):
        super()._compute_moves_types()
        for record in self:
            if record._is_workshop_mrcv_issue():
                record.move_type = "OUT"
