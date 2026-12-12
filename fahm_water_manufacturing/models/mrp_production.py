from odoo import api, fields, models
from odoo.exceptions import UserError
from .water_roles import MANAGER, OPERATOR, STORE, SUPERVISOR, TREATMENT, check_role
from .product_template import WATER_FLOW_TYPES


class MrpProduction(models.Model):
    _inherit = "mrp.production"

    fahm_line_id = fields.Many2one(
        "mrp.workcenter",
        string="Production Line",
        domain="[('fahm_is_water_line', '=', True), ('company_id', 'in', (company_id, False))]",
        tracking=True,
    )
    fahm_shift_id = fields.Many2one("fahm.production.shift", string="Shift", tracking=True)
    fahm_operator_ids = fields.Many2many("res.users", string="Operators")
    fahm_water_type = fields.Selection(related="product_id.fahm_water_type")
    fahm_is_water_flow = fields.Boolean(
        string="Water Plant Order", compute="_compute_fahm_is_water_flow",
        help="Filled water or blown bottles: the order follows the step-by-step water flow.")
    fahm_qc_required = fields.Boolean(
        related="product_id.fahm_qc_required", string="QC Release Required"
    )
    fahm_qc_check_ids = fields.One2many(
        "qc.inspection", "production_id", string="QC Inspections",
        groups="quality_control_oca.group_quality_control_user")
    fahm_qc_check_count = fields.Integer(compute="_compute_fahm_qc_check_count")
    fahm_qc_has_open = fields.Boolean(
        string="QC Inspection Open", compute="_compute_fahm_qc_check_count",
        help="A release inspection exists and is still waiting for results or approval.")
    fahm_qc_state = fields.Selection(
        [
            ("not_required", "Not Required"),
            ("pending", "Pending"),
            ("passed", "Passed"),
            ("failed", "Failed"),
        ],
        string="QC Status",
        compute="_compute_fahm_qc_state",
        store=True,
    )
    fahm_qty_produced = fields.Float(
        string="Produced (Product UoM)",
        compute="_compute_fahm_production_figures",
        store=True,
        digits="Product Unit",
    )
    fahm_liters_produced = fields.Float(
        string="Litres Produced",
        compute="_compute_fahm_production_figures",
        store=True,
        digits=(16, 2),
    )
    fahm_material_request_ids = fields.One2many(
        "fahm.material.request", "production_id", string="Material Requests")
    fahm_material_request_count = fields.Integer(compute="_compute_fahm_material_request_count")
    fahm_material_state = fields.Selection(
        [
            ("none", "Not Requested"),
            ("draft", "Draft"),
            ("submitted", "Waiting Approval"),
            ("approved", "Approved"),
            ("issuing", "Being Issued"),
            ("issued", "Issued"),
        ],
        string="Materials", compute="_compute_fahm_material_state", store=True,
    )
    fahm_materials_short = fields.Boolean(
        string="Materials Missing on Floor", compute="_compute_fahm_materials_short",
        help="The order needs more components than were issued (e.g. more was produced than planned).")
    fahm_handover_ids = fields.One2many(
        "fahm.fg.handover", "production_id", string="Finished Goods Handovers")
    fahm_handover_count = fields.Integer(compute="_compute_fahm_handover_count")
    fahm_handover_state = fields.Selection(
        [
            ("none_needed", "Not Needed"),
            ("qc_hold", "On Hold for QC"),
            ("to_hand_over", "To Hand Over"),
            ("submitted", "Waiting Store Receipt"),
            ("received", "Received by Store"),
        ],
        string="Handover", compute="_compute_fahm_handover_state", store=True,
    )
    fahm_stage_line_ids = fields.One2many(
        "fahm.production.stage.line", "production_id", string="Production Stages")
    fahm_step = fields.Selection(
        [
            ("plan", "1. Plan"),
            ("materials", "2. Request Materials"),
            ("approval", "3. Approval"),
            ("issue", "4. Store Issue"),
            ("production", "5. Production"),
            ("close", "6. Produce"),
            ("qc", "7. Quality Check"),
            ("handover", "8. Hand Over to Store"),
            ("done", "Done"),
            ("cancel", "Cancelled"),
        ],
        string="Step", compute="_compute_fahm_step",
    )
    fahm_best_before = fields.Datetime(
        string="Best Before", compute="_compute_fahm_best_before",
        help="Expiration date of the lot produced by this order.")
    fahm_release_state = fields.Selection(
        [
            ("on_hold", "On Hold – QC Pending"),
            ("failed", "On Hold – QC Failed"),
            ("released", "Released – To Hand Over"),
            ("handover", "Waiting Store Receipt"),
            ("in_store", "In Store"),
        ],
        string="Release Status", compute="_compute_fahm_release_state", store=True,
        help="Where the finished goods of a produced water batch stand after production.")
    fahm_reject_qty = fields.Float(
        string="Rejected Units",
        compute="_compute_fahm_reject_qty",
        digits="Product Unit",
        help="Quantity of the finished product scrapped on this order.",
    )

    def _fahm_inspections(self):
        """Finished-product inspections of this order (read as superuser: production
        users see the status without needing quality rights)."""
        self.ensure_one()
        return self.env["qc.inspection"].sudo().search([
            ("production_id", "=", self.id),
            ("fahm_stage", "=", "finished_product"),
            ("state", "!=", "canceled"),
        ], order="date desc, id desc")

    @api.depends("fahm_qc_check_ids", "fahm_qc_state")
    def _compute_fahm_qc_check_count(self):
        for production in self:
            if not production.id:
                production.fahm_qc_check_count = 0
                production.fahm_qc_has_open = False
                continue
            production.fahm_qc_check_count = self.env["qc.inspection"].sudo().search_count(
                [("production_id", "=", production.id)])
            production.fahm_qc_has_open = bool(production._fahm_inspections().filtered(
                lambda i: i.fahm_result == "pending"))

    @api.depends("fahm_qc_check_ids.fahm_result", "fahm_qc_check_ids.date",
                 "fahm_qc_check_ids.fahm_stage", "product_id.fahm_qc_required")
    def _compute_fahm_qc_state(self):
        for production in self:
            # the most recent inspection decides the release
            latest = production._fahm_inspections()[:1] if production.id else False
            if latest and latest.fahm_result in ("passed", "failed"):
                production.fahm_qc_state = latest.fahm_result
            elif production.product_id.fahm_qc_required or latest:
                production.fahm_qc_state = "pending"
            else:
                production.fahm_qc_state = "not_required"

    @api.depends("state", "qty_producing", "product_uom_id", "product_id.fahm_volume_per_unit")
    def _compute_fahm_production_figures(self):
        for production in self:
            if production.state != "done":
                production.fahm_qty_produced = 0.0
                production.fahm_liters_produced = 0.0
                continue
            qty = production.product_uom_id._compute_quantity(
                production.qty_producing, production.product_id.uom_id
            )
            production.fahm_qty_produced = qty
            production.fahm_liters_produced = qty * production.product_id.fahm_volume_per_unit

    @api.depends("scrap_ids.state", "scrap_ids.scrap_qty", "scrap_ids.product_id")
    def _compute_fahm_reject_qty(self):
        for production in self:
            scraps = production.scrap_ids.filtered(
                lambda s: s.state == "done" and s.product_id == production.product_id
            )
            production.fahm_reject_qty = sum(
                s.product_uom_id._compute_quantity(s.scrap_qty, s.product_id.uom_id) for s in scraps
            )

    def action_fahm_create_qc_check(self):
        """Create the batch release inspection (OCA quality control) for this order."""
        self.ensure_one()
        check_role(self.env, SUPERVISOR, self.env._("request quality inspections"))
        if self._fahm_is_water_order() and self.state != "done":
            raise UserError(self.env._(
                "Produce %s first: quality control inspects the produced batch.", self.name))
        if self.state in ("draft", "cancel"):
            raise UserError(self.env._("Confirm the manufacturing order before creating a QC check."))
        open_inspection = self._fahm_inspections().filtered(lambda i: i.fahm_result == "pending")[:1]
        inspection = open_inspection or self.env["qc.inspection"].sudo()._fahm_create(
            "finished_product",
            test=self.product_id.sudo().fahm_qc_test_id,
            obj=self.lot_producing_ids[:1] or self.product_id,
            production_id=self.id,
            company_id=self.company_id.id,
            qty=self.qty_produced or self.qty_producing or self.product_qty,
            sampling_point=self.env._("Finished goods, line %s", self.fahm_line_id.name or "-"),
        )
        if not open_inspection:
            inspection._fahm_notify_inspectors()
        if not self.env.user.has_group("quality_control_oca.group_quality_control_user"):
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "type": "success",
                    "message": self.env._(
                        "Inspection %s was sent to quality control.", inspection.name),
                    "next": {"type": "ir.actions.act_window_close"},
                },
            }
        return {
            "type": "ir.actions.act_window",
            "res_model": "qc.inspection",
            "res_id": inspection.id,
            "view_mode": "form",
            "target": "current",
        }

    def action_fahm_view_qc_checks(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "fahm_water_manufacturing.action_fahm_water_inspection")
        action["domain"] = [("production_id", "=", self.id)]
        action["context"] = {"create": False}
        inspections = self.env["qc.inspection"].search([("production_id", "=", self.id)])
        if len(inspections) == 1:
            action["views"] = [(False, "form")]
            action["res_id"] = inspections.id
        return action

    # ------------------------------------------------------------------
    # Warehouse: a water order uses its warehouse's Water Production operation
    # (components from that warehouse's production floor, goods to its staging)
    # ------------------------------------------------------------------
    @api.depends("company_id", "bom_id")
    def _compute_picking_type_id(self):
        super()._compute_picking_type_id()
        for production in self:
            if production.picking_type_id and \
                    production.product_id.product_tmpl_id.fahm_water_type in WATER_FLOW_TYPES:
                production.picking_type_id = production.picking_type_id._fahm_water_variant()

    @api.onchange("picking_type_id", "product_id")
    def _onchange_fahm_water_operation(self):
        if self.state == "draft" and self.picking_type_id and \
                self.product_id.product_tmpl_id.fahm_water_type in WATER_FLOW_TYPES:
            water = self.picking_type_id._fahm_water_variant()
            if water != self.picking_type_id:
                self.picking_type_id = water

    @api.model_create_multi
    def create(self, vals_list):
        PickingType = self.env["stock.picking.type"]
        Product = self.env["product.product"]
        for vals in vals_list:
            if vals.get("picking_type_id") and vals.get("product_id") and \
                    Product.browse(vals["product_id"]).fahm_water_type in WATER_FLOW_TYPES:
                picking_type = PickingType.browse(vals["picking_type_id"])
                water = picking_type._fahm_water_variant()
                if water != picking_type:
                    vals["picking_type_id"] = water.id
                    # let the locations follow the water operation
                    vals.pop("location_src_id", None)
                    vals.pop("location_dest_id", None)
        productions = super().create(vals_list)
        # draft component / finished moves follow the order's (water) locations
        for production in productions.filtered(
                lambda p: p.state == "draft" and p._fahm_is_water_order()):
            production.move_raw_ids.filtered(
                lambda m: m.location_id != production.location_src_id
            ).write({"location_id": production.location_src_id.id})
            production.move_finished_ids.filtered(
                lambda m: m.location_dest_id != production.location_dest_id
            ).write({"location_dest_id": production.location_dest_id.id})
        return productions

    # ------------------------------------------------------------------
    # Step-by-step flow: materials -> approval -> store issue -> stages -> QC -> close
    # ------------------------------------------------------------------
    @api.depends("product_id.fahm_water_type")
    def _compute_fahm_is_water_flow(self):
        for production in self:
            production.fahm_is_water_flow = production.product_id.fahm_water_type in WATER_FLOW_TYPES

    def _fahm_is_water_order(self):
        self.ensure_one()
        return self.product_id.fahm_water_type in WATER_FLOW_TYPES

    @api.depends("fahm_material_request_ids.state")
    def _compute_fahm_material_state(self):
        for production in self:
            requests = production.fahm_material_request_ids.filtered(
                lambda r: r.state not in ("cancel", "rejected"))
            if requests.filtered(lambda r: r.state == "issued"):
                # once a first issue has happened, production can run; top-up requests
                # for additional quantities do not send the order back to step 2
                production.fahm_material_state = "issued"
                continue
            latest = requests.sorted(lambda r: (r.date, r.id), reverse=True)[:1]
            production.fahm_material_state = latest.state if latest else "none"

    def _fahm_material_shortfalls(self):
        """(move, missing qty in move UoM) for components not yet available on the floor."""
        self.ensure_one()
        result = []
        floor = self.location_src_id
        MoveLine = self.env["stock.move.line"]
        for move in self.move_raw_ids.filtered(lambda m: m.state not in ("done", "cancel")):
            product = move.product_id
            # what this order needs: the planned quantity, more if more is being produced,
            # or what the operator entered as consumed (e.g. extra bottles wasted)
            needed = max(move.product_uom_qty, move.should_consume_qty,
                         move.quantity if move.picked else 0.0)
            # what is physically on the floor for this order: stock there minus what
            # other open orders have reserved
            on_hand = product.with_context(location=floor.id).qty_available
            reserved_by_others = sum(MoveLine.search([
                ("location_id", "child_of", floor.id),
                ("product_id", "=", product.id),
                ("state", "not in", ("done", "cancel")),
                ("move_id.raw_material_production_id", "not in", [False, self.id]),
            ]).mapped("quantity_product_uom"))
            available = product.uom_id._compute_quantity(
                max(on_hand - reserved_by_others, 0.0), move.product_uom)
            missing = needed - available
            if move.product_uom.compare(missing, 0) > 0:
                result.append((move, move.product_uom.round(missing)))
        return result

    @api.depends("state", "fahm_material_state", "qty_producing", "move_raw_ids.quantity", "move_raw_ids.picked",
                 "move_raw_ids.product_uom_qty", "fahm_material_request_ids.state")
    def _compute_fahm_materials_short(self):
        for production in self:
            open_topup = production.fahm_material_request_ids.filtered(
                lambda r: r.state in ("draft", "submitted", "approved", "issuing"))
            production.fahm_materials_short = bool(
                production.state in ("confirmed", "progress", "to_close")
                and production.fahm_material_state == "issued"
                and not open_topup
                and production._fahm_is_water_order()
                and production._fahm_material_shortfalls()
            )

    @api.depends("fahm_material_request_ids")
    def _compute_fahm_material_request_count(self):
        for production in self:
            production.fahm_material_request_count = len(production.fahm_material_request_ids)

    @api.depends("state", "fahm_material_state", "fahm_stage_line_ids.state",
                 "fahm_qc_state", "product_id.fahm_water_type", "fahm_handover_state")
    def _compute_fahm_step(self):
        for production in self:
            if production.state == "draft":
                step = "plan"
            elif production.state == "cancel":
                step = "cancel"
            elif production.state == "done":
                if not production._fahm_is_water_order() \
                        or production.fahm_handover_state in ("received", "none_needed"):
                    step = "done"
                elif production.fahm_handover_state == "qc_hold":
                    step = "qc"
                else:
                    step = "handover"
            elif not production._fahm_is_water_order():
                step = False
            elif production.fahm_material_state in ("none", "draft"):
                step = "materials"
            elif production.fahm_material_state == "submitted":
                step = "approval"
            elif production.fahm_material_state in ("approved", "issuing"):
                step = "issue"
            elif production.fahm_stage_line_ids.filtered(lambda l: l.state != "done") \
                    or not production.fahm_stage_line_ids:
                step = "production"
            else:
                step = "close"
            production.fahm_step = step

    def action_fahm_request_materials(self):
        """Request the components still missing on the production floor. The first request
        asks for everything; later ones (e.g. after producing more than planned) only for
        the shortfall."""
        self.ensure_one()
        check_role(self.env, SUPERVISOR, self.env._("request materials"))
        if self.state not in ("confirmed", "progress", "to_close"):
            raise UserError(self.env._("Confirm the manufacturing order before requesting materials."))
        open_request = self.fahm_material_request_ids.filtered(
            lambda r: r.state in ("draft", "submitted", "approved", "issuing"))[:1]
        if not open_request:
            shortfalls = self._fahm_material_shortfalls()
            if not shortfalls:
                raise UserError(self.env._(
                    "All components of %s are already available on the production floor.", self.name))
            open_request = self.env["fahm.material.request"].create({
                "production_id": self.id,
                "company_id": self.company_id.id,
                "note": self.env._("Additional materials: the order needs more than was issued.")
                if self.fahm_material_state == "issued" else False,
                "line_ids": [
                    fields.Command.create({
                        "product_id": move.product_id.id,
                        "uom_id": move.product_uom.id,
                        "qty_required": max(move.product_uom_qty, move.should_consume_qty,
                                         move.quantity if move.picked else 0.0),
                        "qty_requested": missing,
                        "sequence": index,
                    })
                    for index, (move, missing) in enumerate(shortfalls, start=1)
                ],
            })
        request = open_request
        return {
            "type": "ir.actions.act_window",
            "res_model": "fahm.material.request",
            "res_id": request.id,
            "view_mode": "form",
            "target": "current",
        }

    # ------------------------------------------------------------------
    # Finished goods: staging -> handover to the store
    # ------------------------------------------------------------------
    @api.depends("state", "location_dest_id", "fahm_handover_ids.state", "product_id.fahm_water_type",
                 "fahm_qc_state")
    def _compute_fahm_handover_state(self):
        for production in self:
            handovers = production.fahm_handover_ids.filtered(lambda h: h.state != "cancel")
            staging = production.picking_type_id.warehouse_id.fahm_fg_location_id
            if production.state != "done" or not production._fahm_is_water_order() \
                    or not staging or production.location_dest_id != staging:
                production.fahm_handover_state = "none_needed"
            elif handovers.filtered(lambda h: h.state in ("draft", "submitted")):
                production.fahm_handover_state = "submitted"
            elif handovers.filtered(lambda h: h.state == "received"):
                production.fahm_handover_state = "received"
            elif production.fahm_qc_required and production.fahm_qc_state != "passed":
                # the batch stays in Finished Goods Staging (quarantine) until QC releases it
                production.fahm_handover_state = "qc_hold"
            else:
                production.fahm_handover_state = "to_hand_over"

    @api.depends("lot_producing_ids.expiration_date")
    def _compute_fahm_best_before(self):
        for production in self:
            dates = production.lot_producing_ids.filtered("expiration_date").mapped("expiration_date")
            production.fahm_best_before = min(dates) if dates else False

    @api.depends("state", "fahm_handover_state", "fahm_qc_state")
    def _compute_fahm_release_state(self):
        for production in self:
            handover = production.fahm_handover_state
            if production.state != "done" or handover == "none_needed":
                production.fahm_release_state = False
            elif handover == "received":
                production.fahm_release_state = "in_store"
            elif handover == "submitted":
                production.fahm_release_state = "handover"
            elif handover == "qc_hold":
                production.fahm_release_state = (
                    "failed" if production.fahm_qc_state == "failed" else "on_hold")
            else:
                production.fahm_release_state = "released"

    @api.depends("fahm_handover_ids")
    def _compute_fahm_handover_count(self):
        for production in self:
            production.fahm_handover_count = len(production.fahm_handover_ids)

    def action_fahm_handover(self):
        """Create the finished goods handover (staging -> store) for a done order."""
        self.ensure_one()
        check_role(self.env, SUPERVISOR, self.env._("hand over finished goods"))
        if self.state != "done":
            raise UserError(self.env._("Finish the production order before handing over the goods."))
        if self.fahm_qc_required and self.fahm_qc_state != "passed":
            raise UserError(self.env._(
                "%s is on hold in Finished Goods Staging until its quality inspection has passed.",
                self.name))
        open_handover = self.fahm_handover_ids.filtered(lambda h: h.state in ("draft", "submitted"))[:1]
        handover = open_handover or self.env["fahm.fg.handover"]._create_from_production(self)
        return {
            "type": "ir.actions.act_window",
            "res_model": "fahm.fg.handover",
            "res_id": handover.id,
            "view_mode": "form",
            "target": "current",
        }

    def action_fahm_view_handovers(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "fahm_water_manufacturing.action_fahm_fg_handover")
        action["domain"] = [("production_id", "=", self.id)]
        if self.fahm_handover_count == 1:
            action["views"] = [(False, "form")]
            action["res_id"] = self.fahm_handover_ids.id
        return action

    def action_fahm_view_material_requests(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "fahm_water_manufacturing.action_fahm_material_request")
        action["domain"] = [("production_id", "=", self.id)]
        action["context"] = {"default_production_id": self.id}
        if self.fahm_material_request_count == 1:
            action["views"] = [(False, "form")]
            action["res_id"] = self.fahm_material_request_ids.id
        return action

    def _fahm_load_stages(self):
        Stage = self.env["fahm.production.stage"]
        for production in self:
            if not production._fahm_is_water_order() or production.fahm_stage_line_ids:
                continue
            if production.product_id.fahm_water_type == "bottle":
                line_type = "blowing"
            else:
                line_type = production.fahm_line_id.fahm_line_type
                if line_type not in ("bottle", "jar"):
                    line_type = "bottle"
            stages = Stage.search([("line_type", "=", line_type)])
            production.fahm_stage_line_ids = [
                fields.Command.create({"stage_id": stage.id, "sequence": stage.sequence})
                for stage in stages
            ]
        return True

    def action_fahm_load_stages(self):
        check_role(self.env, OPERATOR, self.env._("load production stages"))
        self._fahm_check_can_produce()
        return self._fahm_load_stages()

    def _fahm_check_can_produce(self):
        for production in self:
            if not production._fahm_is_water_order():
                continue
            if production.state not in ("confirmed", "progress", "to_close"):
                raise UserError(self.env._("%s is not confirmed.", production.name))
            if production.fahm_material_state != "issued":
                raise UserError(self.env._(
                    "%s cannot start yet: its materials must first be requested, "
                    "approved and issued by the store.", production.name))

    def action_start(self):
        self._fahm_check_can_produce()
        return super().action_start()

    def _fahm_treated_water_needed(self):
        """Litres of treated water this order needs (from its components)."""
        self.ensure_one()
        litre = self.env.ref("uom.product_uom_litre")
        return sum(
            move.product_uom._compute_quantity(move.product_uom_qty, litre)
            for move in self.move_raw_ids
            if move.product_id.fahm_water_type == "treated_water" and move.state != "cancel"
        )

    def action_confirm(self):
        """Water production starts from treated water: an order can only be confirmed
        when the tanks hold enough free treated water for it."""
        if any(p._fahm_is_water_order() for p in self):
            check_role(self.env, SUPERVISOR, self.env._("confirm water production orders"))
        for production in self.filtered(
                lambda p: p.state == "draft" and p._fahm_is_water_order()):
            needed = production._fahm_treated_water_needed()
            if not needed:
                continue
            warehouse = production.picking_type_id.warehouse_id
            status = warehouse._fahm_treated_water_status(exclude_productions=production)
            if needed > status["free"] + 0.001:
                raise UserError(self.env._(
                    "Not enough treated water to confirm %(mo)s.\n\n"
                    "Needed: %(needed)s L\n"
                    "In the tanks: %(on_hand)s L\n"
                    "Already planned for other confirmed orders: %(committed)s L\n"
                    "Free: %(free)s L\n\n"
                    "Record a water treatment batch and move it to a tank first.",
                    mo=production.display_name, needed=round(needed, 2),
                    on_hand=round(status["on_hand"], 2), committed=round(status["committed"], 2),
                    free=round(max(status["free"], 0.0), 2),
                ))
        return super().action_confirm()

    def pre_button_mark_done(self):
        if any(p._fahm_is_water_order() for p in self):
            check_role(self.env, SUPERVISOR, self.env._("produce water batches"))
        self._fahm_check_can_produce()
        short = self.filtered(lambda p: p._fahm_is_water_order() and p._fahm_material_shortfalls())
        for production in short:
            missing = "\n".join(
                f"- {move.product_id.display_name}: {qty:g} {move.product_uom.name}"
                for move, qty in production._fahm_material_shortfalls())
            raise UserError(self.env._(
                "%(mo)s cannot be produced yet: the production floor does not have all the "
                "materials for the quantity produced.\n\n%(missing)s\n\n"
                "Click \"Request More Materials\" so the store issues them, or ask a manager to "
                "reopen the final stage if the produced quantity is wrong.",
                mo=production.name, missing=missing))
        unfinished = self.filtered(
            lambda p: p.fahm_stage_line_ids.filtered(lambda l: l.state != "done"))
        if unfinished:
            raise UserError(self.env._(
                "Finish all production stages before closing: %s",
                ", ".join(unfinished.mapped("name"))))
        return super().pre_button_mark_done()
