from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError


class MaintPart(models.Model):
    """One requested spare part / material line of a material request."""
    _name = "fahm.maint.part"
    _description = "Maintenance Material Line"
    _order = "request_id, id"

    request_id = fields.Many2one("fahm.maint.request", required=True, ondelete="cascade", index=True)
    order_id = fields.Many2one(related="request_id.order_id", store=True, index=True)
    warehouse_id = fields.Many2one(related="request_id.warehouse_id", store=True)
    request_state = fields.Selection(related="request_id.state", string="Request Status")
    product_id = fields.Many2one(
        "product.product", string="Product", required=True, domain=[("type", "=", "consu"), ("is_spare_part", "=", True)])
    description = fields.Char()
    quantity = fields.Float(string="Quantity", default=1.0, required=True, digits="Product Unit")
    product_uom_id = fields.Many2one(
        "uom.uom", string="Unit", compute="_compute_product_uom_id", store=True, readonly=False,
        required=True, precompute=True)
    unit_cost = fields.Float(
        string="Unit Cost", compute="_compute_unit_cost", store=True, readonly=False,
        precompute=True, digits="Product Price")
    subtotal = fields.Monetary(compute="_compute_subtotal", store=True, currency_field="currency_id")
    currency_id = fields.Many2one(related="request_id.company_id.currency_id")
    available_qty = fields.Float(compute="_compute_available_qty", string="In Stock", digits="Product Unit")
    is_short = fields.Boolean(compute="_compute_available_qty", string="Short")
    missing_qty = fields.Float(compute="_compute_available_qty", string="Missing", digits="Product Unit")
    issued = fields.Boolean(readonly=True, copy=False)
    move_id = fields.Many2one("stock.move", string="Stock Move", readonly=True, copy=False)
    date_done = fields.Datetime(string="Issued On", readonly=True, copy=False)
    # what happens to the materials after they left the store
    move_ids = fields.One2many("stock.move", "maint_part_id", string="Return / Expense Moves")
    qty_return = fields.Float(
        string="To Return", digits="Product Unit", copy=False,
        help="Quantity you are giving back to the store (a return transfer is created for it).")
    qty_writeoff = fields.Float(
        string="To Write Off", digits="Product Unit", copy=False,
        help="Quantity lost, damaged or used up: it is expensed straight away.")
    qty_returned = fields.Float(compute="_compute_hand_qty", string="Returned", digits="Product Unit")
    qty_pending_return = fields.Float(compute="_compute_hand_qty", string="Return Pending", digits="Product Unit")
    qty_expensed = fields.Float(compute="_compute_hand_qty", string="Expensed", digits="Product Unit")
    qty_in_hand = fields.Float(
        compute="_compute_hand_qty", string="With Maintenance", digits="Product Unit",
        help="Issued and not yet returned or expensed. What is still here when the order is completed is expensed.")
    net_cost = fields.Monetary(
        compute="_compute_hand_qty", store=True, string="Cost (issued - returned)", currency_field="currency_id")

    asset_id = fields.Many2one(related="request_id.asset_id", store=True)
    company_id = fields.Many2one(related="request_id.company_id", store=True)

    @api.depends("issued", "quantity", "unit_cost", "move_id.state", "move_ids.state", "move_ids.quantity")
    def _compute_hand_qty(self):
        for line in self:
            issued = line.quantity if line.issued else 0.0
            done = line.move_ids.filtered(lambda m: m.state == "done")
            line.qty_returned = sum(done.filtered(lambda m: m.maint_move_type == "return").mapped("quantity"))
            line.qty_expensed = sum(done.filtered(lambda m: m.maint_move_type == "expense").mapped("quantity"))
            line.qty_pending_return = sum(line.move_ids.filtered(
                lambda m: m.maint_move_type == "return" and m.state not in ("done", "cancel")).mapped("product_uom_qty"))
            line.qty_in_hand = max(issued - line.qty_returned - line.qty_expensed - line.qty_pending_return, 0.0)
            line.net_cost = max(issued - line.qty_returned, 0.0) * line.unit_cost

    @api.constrains("qty_return", "qty_writeoff")
    def _check_qty_return(self):
        for line in self:
            total = line.qty_return + line.qty_writeoff
            if total and (line.qty_return < 0 or line.qty_writeoff < 0 or total > line.qty_in_hand + 1e-6):
                raise ValidationError(self.env._(
                    "You can only return or write off what you still have: %(have)s of %(product)s.",
                    have=line.qty_in_hand, product=line.product_id.display_name))

    @api.depends("product_id")
    def _compute_product_uom_id(self):
        for line in self:
            line.product_uom_id = line.product_id.uom_id

    @api.depends("product_id")
    def _compute_unit_cost(self):
        for line in self:
            line.unit_cost = line.product_id.standard_price

    @api.depends("quantity", "unit_cost")
    def _compute_subtotal(self):
        for line in self:
            line.subtotal = line.quantity * line.unit_cost

    @api.depends("product_id", "quantity", "product_uom_id", "request_id.warehouse_id", "request_id.state")
    def _compute_available_qty(self):
        for line in self:
            location = line.request_id.warehouse_id.lot_stock_id
            available = 0.0
            if line.product_id and location:
                available = line.product_id.with_context(location=location.id).free_qty
            line.available_qty = available
            needed = line.product_uom_id._compute_quantity(line.quantity, line.product_id.uom_id) \
                if line.product_uom_id and line.product_id else line.quantity
            line.missing_qty = max(needed - available, 0.0) if line.product_id.is_storable else 0.0
            line.is_short = bool(line.missing_qty) and line.request_id.state in ("draft", "requested")

    @api.onchange("product_id")
    def _onchange_product_id(self):
        if self.product_id and not self.description:
            self.description = self.product_id.display_name

    @api.constrains("product_id")
    def _check_spare_part(self):
        for line in self:
            if not line.product_id.is_spare_part:
                raise ValidationError(self.env._(
                    "%s is not marked as a Maintenance Spare Part. Tick that box on the product first.",
                    line.product_id.display_name))

    def _check_editable(self):
        if self.filtered(lambda l: l.request_id.state in ("picking", "issued", "rejected", "cancel")):
            raise UserError(self.env._("The lines of a request that is already in Inventory, issued, rejected or cancelled cannot be changed."))

    def write(self, vals):
        if set(vals) & {"product_id", "quantity", "product_uom_id", "request_id"}:
            self._check_editable()
        return super().write(vals)

    def unlink(self):
        self._check_editable()
        return super().unlink()

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        if lines.filtered(lambda l: l.request_id.state in ("picking", "issued", "rejected", "cancel")):
            raise UserError(self.env._("Lines cannot be added to a request that is already in Inventory, issued, rejected or cancelled."))
        return lines

    def _check_stock(self):
        """Raise when a line asks for more than the warehouse has free."""
        for line in self:
            if line.is_short:
                raise UserError(self.env._(
                    "Only %(have)s %(uom)s of %(product)s are free in %(wh)s, but %(need)s are needed. "
                    "Request a purchase for the missing quantity first.",
                    have=line.available_qty, uom=line.product_id.uom_id.name,
                    product=line.product_id.display_name, wh=line.request_id.warehouse_id.display_name,
                    need=line.quantity))
