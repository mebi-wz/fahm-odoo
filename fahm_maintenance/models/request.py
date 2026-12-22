from odoo import api, fields, models
from odoo.exceptions import UserError


class MaintRequest(models.Model):
    """Material request of a maintenance order: what is needed and from which warehouse it comes."""
    _name = "fahm.maint.request"
    _description = "Maintenance Material Request"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "id desc"

    name = fields.Char(string="Reference", default="New", copy=False, readonly=True, tracking=True)
    order_id = fields.Many2one(
        "fahm.maint.order", string="Maintenance Order", required=True, ondelete="cascade",
        tracking=True, index=True, domain="[('state', 'not in', ('done', 'cancel'))]")
    asset_id = fields.Many2one(related="order_id.asset_id", store=True)
    company_id = fields.Many2one(related="order_id.company_id", store=True, index=True)
    warehouse_id = fields.Many2one(
        "stock.warehouse", string="Issue From Warehouse", required=True, tracking=True,
        default=lambda self: self.env["stock.warehouse"].search(
            [("company_id", "=", self.env.company.id)], limit=1),
        domain="[('company_id', '=', company_id)]",
        help="Warehouse whose stock the materials are taken from.")
    state = fields.Selection(
        [("draft", "Draft"), ("requested", "Requested"), ("picking", "In Inventory"), ("issued", "Issued"),
         ("rejected", "Rejected"), ("cancel", "Cancelled")],
        default="draft", required=True, copy=False, tracking=True, index=True)
    requested_by_id = fields.Many2one("res.users", string="Requested By", default=lambda self: self.env.user)
    request_date = fields.Datetime(default=fields.Datetime.now, required=True)
    issued_by_id = fields.Many2one("res.users", string="Issued By", readonly=True, copy=False)
    date_issued = fields.Datetime(string="Issued On", readonly=True, copy=False)
    note = fields.Text()
    picking_id = fields.Many2one("stock.picking", string="Inventory Transfer", readonly=True, copy=False)
    has_shortage = fields.Boolean(compute="_compute_has_shortage")
    order_state = fields.Selection(related="order_id.state")
    return_picking_ids = fields.One2many("stock.picking", "maint_return_request_id", string="Returns")
    return_count = fields.Integer(compute="_compute_return_count")
    writeoff_reason = fields.Char(
        string="Write-off Reason", copy=False, help="Why the materials are lost, damaged or used up.")
    has_in_hand = fields.Boolean(compute="_compute_has_shortage", string="Materials With Maintenance")
    line_ids = fields.One2many("fahm.maint.part", "request_id", string="Materials", copy=True)
    total = fields.Monetary(compute="_compute_total", store=True, currency_field="currency_id")
    currency_id = fields.Many2one(related="company_id.currency_id")

    @api.depends("line_ids.is_short", "line_ids.qty_in_hand", "state")
    def _compute_has_shortage(self):
        for request in self:
            request.has_shortage = any(request.line_ids.mapped("is_short"))
            request.has_in_hand = request.state == "issued" and any(request.line_ids.mapped("qty_in_hand"))

    @api.depends("return_picking_ids")
    def _compute_return_count(self):
        for request in self:
            request.return_count = len(request.return_picking_ids)

    @api.depends("line_ids.subtotal")
    def _compute_total(self):
        for request in self:
            request.total = sum(request.line_ids.mapped("subtotal"))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("name", "New") == "New":
                vals["name"] = self.env["ir.sequence"].next_by_code("fahm.maint.request") or "New"
        return super().create(vals_list)

    def unlink(self):
        if self.filtered(lambda r: r.state == "issued"):
            raise UserError(self.env._("An issued material request cannot be deleted."))
        return super().unlink()

    def _check_order_open(self):
        for request in self:
            if request.order_id.state in ("done", "cancel"):
                raise UserError(self.env._(
                    "%s is closed, so %s cannot be processed.", request.order_id.name, request.name))

    # ------------------------------------------------------------------ notifications
    def _notify_issuers(self):
        """To-do for everyone who can issue materials."""
        group = self.env.ref("fahm_maintenance.group_maint_technician")
        issuers = self.env["res.users"].search([("group_ids", "in", group.id)]) - self.env.user
        for request in self:
            for user in issuers.filtered(lambda u: request.company_id in u.company_ids):
                request.activity_schedule(
                    "mail.mail_activity_data_todo", user_id=user.id,
                    summary=self.env._("Material request to issue"),
                    note=self.env._("%(name)s for %(order)s: please issue the materials from %(wh)s.",
                                    name=request.name, order=request.order_id.name,
                                    wh=request.warehouse_id.display_name))

    def _notify_requester(self, text):
        """Close the issuers' to-dos and tell the requester the outcome in their inbox."""
        self.activity_feedback(["mail.mail_activity_data_todo"])
        for request in self:
            partner = request.requested_by_id.partner_id
            request.message_post(
                body=text % request.name, subtype_xmlid="mail.mt_comment",
                partner_ids=partner.ids if request.requested_by_id != self.env.user else [])

    def action_submit(self):
        for request in self.filtered(lambda r: r.state == "draft"):
            request._check_order_open()
            if not request.line_ids:
                raise UserError(self.env._("Add at least one material to %s.", request.name))
            request.state = "requested"
            request._notify_issuers()
        return True

    def action_issue(self):
        """Create the transfer in Inventory: the store validates it there and the request becomes Issued."""
        for request in self.filtered(lambda r: r.state in ("draft", "requested")):
            request._check_order_open()
            if not request.line_ids:
                raise UserError(self.env._("There is nothing to issue on %s.", request.name))
            request.line_ids._check_stock()
            for line in request.line_ids:
                if line.quantity <= 0:
                    raise UserError(self.env._(
                        "The quantity of %s must be greater than zero.", line.product_id.display_name))
            picking = request._create_picking()
            request.write({"state": "picking", "picking_id": picking.id})
            request.activity_feedback(["mail.mail_activity_data_todo"])
            request.message_post(body=self.env._(
                "Inventory transfer %s created: the store validates it to issue the materials.", picking.name))
        return True

    def _create_picking(self):
        self.ensure_one()
        warehouse = self.warehouse_id
        picking = self.env["stock.picking"].create({
            "picking_type_id": warehouse.int_type_id.id,
            "location_id": warehouse.lot_stock_id.id,
            "location_dest_id": self._maintenance_location().id,
            "origin": "%s / %s" % (self.name, self.order_id.name),
            "company_id": self.company_id.id,
            "note": self.env._("Maintenance %(order)s of %(asset)s", order=self.order_id.name,
                               asset=self.asset_id.display_name),
        })
        for line in self.line_ids:
            product = line.product_id.with_company(self.company_id)
            line.move_id = self.env["stock.move"].create({
                "description_picking": self.env._("Maintenance %s", self.order_id.name),
                "picking_id": picking.id,
                "product_id": product.id,
                "product_uom_qty": line.quantity,
                "product_uom": line.product_uom_id.id,
                "location_id": warehouse.lot_stock_id.id,
                "location_dest_id": self._maintenance_location().id,
                "company_id": self.company_id.id,
            })
        picking.action_confirm()
        picking.action_assign()
        return picking

    def _maintenance_location(self):
        """Internal 'Maintenance' location of the warehouse: stock that left the store but is not used up yet."""
        self.ensure_one()
        warehouse = self.warehouse_id
        location = self.env["stock.location"].sudo().search([
            ("name", "=", "Maintenance"), ("location_id", "=", warehouse.view_location_id.id),
            ("usage", "=", "internal"), ("company_id", "=", self.company_id.id)], limit=1)
        return location or self.env["stock.location"].sudo().create({
            "name": "Maintenance", "location_id": warehouse.view_location_id.id,
            "usage": "internal", "company_id": self.company_id.id})

    # ------------------------------------------------------------------ returns and expense
    def action_return_materials(self):
        """Give the unused materials back: a transfer from Maintenance to the warehouse stock."""
        for request in self:
            if request.state != "issued":
                raise UserError(self.env._("Only issued materials can be returned."))
            request._check_order_open()
            lines = request.line_ids.filtered(lambda l: l.qty_return > 0)
            if not lines:
                raise UserError(self.env._("Enter the quantity to return on at least one line."))
            source = request._maintenance_location()
            picking = self.env["stock.picking"].create({
                "picking_type_id": request.warehouse_id.int_type_id.id,
                "location_id": source.id, "location_dest_id": request.warehouse_id.lot_stock_id.id,
                "origin": self.env._("Return of %s", request.name), "company_id": request.company_id.id,
                "maint_return_request_id": request.id})
            for line in lines:
                self.env["stock.move"].create({
                    "description_picking": self.env._("Return from maintenance %s", request.order_id.name),
                    "picking_id": picking.id, "product_id": line.product_id.id,
                    "product_uom_qty": line.qty_return, "product_uom": line.product_uom_id.id,
                    "location_id": source.id, "location_dest_id": request.warehouse_id.lot_stock_id.id,
                    "company_id": request.company_id.id, "maint_part_id": line.id, "maint_move_type": "return"})
            picking.action_confirm()
            picking.action_assign()
            lines.write({"qty_return": 0.0})
            request.message_post(body=self.env._(
                "Return transfer %s created: the store validates it to take the materials back.", picking.name))
        return True

    def action_view_returns(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window", "name": self.env._("Returns"), "res_model": "stock.picking",
            "view_mode": "list,form", "domain": [("id", "in", self.return_picking_ids.ids)]}

    def _expense_line(self, line, qty):
        """Move `qty` of a line out of Maintenance into the consumption location: an expense."""
        request = line.request_id
        location = request._maintenance_location()
        product = line.product_id.with_company(request.company_id)
        move = self.env["stock.move"].create({
            "description_picking": self.env._("Maintenance expense %s", request.order_id.name),
            "origin": request.name, "product_id": product.id,
            "product_uom_qty": qty, "product_uom": line.product_uom_id.id,
            "location_id": location.id, "location_dest_id": product.property_stock_inventory.id,
            "company_id": request.company_id.id, "quantity": qty, "picked": True,
            "maint_part_id": line.id, "maint_move_type": "expense"})
        move._action_confirm()
        move._action_done()
        return "%s x %s" % (qty, product.display_name)

    def _expense_unreturned(self):
        """Order completed: whatever was issued and not returned has been used, so it becomes an expense."""
        for request in self.filtered(lambda r: r.state == "issued"):
            location = request._maintenance_location()
            expensed = []
            for line in request.line_ids:
                qty = line.qty_in_hand
                # lines issued before the Maintenance location existed already left the stock as consumption
                if qty > 0 and line.move_id.location_dest_id == location:
                    expensed.append(request._expense_line(line, qty))
            if expensed:
                request.message_post(body=self.env._(
                    "Materials not returned were expensed: %s.", ", ".join(expensed)))
        return True

    def action_write_off(self):
        """Materials lost, damaged or used up while the order is still open: expense them now."""
        for request in self:
            if request.state != "issued":
                raise UserError(self.env._("Only issued materials can be written off."))
            request._check_order_open()
            lines = request.line_ids.filtered(lambda l: l.qty_writeoff > 0)
            if not lines:
                raise UserError(self.env._("Enter the quantity to write off on at least one line."))
            if not request.writeoff_reason:
                raise UserError(self.env._("Write the reason of the write-off first."))
            expensed = [request._expense_line(line, line.qty_writeoff) for line in lines]
            lines.write({"qty_writeoff": 0.0})
            request.message_post(body=self.env._(
                "Written off as expense (%(reason)s): %(items)s.",
                reason=request.writeoff_reason, items=", ".join(expensed)))
            request.writeoff_reason = False
        return True

    def _mark_issued(self):
        """Called when the Inventory transfer is validated."""
        for request in self.filtered(lambda r: r.state == "picking"):
            now = fields.Datetime.now()
            request.line_ids.write({"issued": True, "date_done": now})
            request.write({"state": "issued", "issued_by_id": self.env.user.id, "date_issued": now})
            request._notify_requester(
                self.env._("Your material request %s was approved and the materials are issued."))

    def action_view_picking(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window", "res_model": "stock.picking",
            "res_id": self.picking_id.id, "view_mode": "form"}

    def action_reject(self):
        requests = self.filtered(lambda r: r.state == "requested")
        requests.write({"state": "rejected"})
        requests._notify_requester(self.env._("Your material request %s was rejected."))
        return True

    def action_cancel(self):
        if self.filtered(lambda r: r.state == "issued"):
            raise UserError(self.env._("An issued material request cannot be cancelled."))
        self.activity_feedback(["mail.mail_activity_data_todo"])
        pickings = self.picking_id.filtered(lambda p: p.state not in ("done", "cancel"))
        pickings.sudo().action_cancel()
        self.write({"state": "cancel"})
        return True

    def action_draft(self):
        self.filtered(lambda r: r.state in ("rejected", "cancel")).write({"state": "draft"})
        return True

    def action_view_order(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window", "res_model": "fahm.maint.order",
            "res_id": self.order_id.id, "view_mode": "form"}
