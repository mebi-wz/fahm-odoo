"""Work-in-process accounting for the water plant.

    Store issues materials to the production floor:
        Dr  Work in Process                 (company setting)
        Cr  Inventory of each material       (its category's stock valuation account)

    Treated water moved into a tank (when the treatment batch has costs):
        Dr  Inventory of treated water        (its category's stock valuation account)
        Cr  Water treatment cost absorbed     (company setting)

    Finished goods / blown bottles received into the store (handover validated):
        Dr  Inventory of the finished product (its category's stock valuation account)
        Cr  Work in Process                   (production cost of the batch)

Amounts use the water plant unit costs (see production_cost.py). Entries are only posted
when the WIP account and journal are set, and only for products valued periodically
(Odoo posts its own entries for products with automated valuation).
"""

from collections import defaultdict

from odoo import fields, models
from odoo.exceptions import UserError


class ResCompany(models.Model):
    _inherit = "res.company"

    fahm_wip_account_id = fields.Many2one(
        "account.account", string="Work in Process Account",
        help="Materials issued to water production are moved here; finished goods received "
             "into the store are moved out of it.")
    fahm_wip_journal_id = fields.Many2one(
        "account.journal", string="Water Plant Journal",
        domain="[('type', '=', 'general')]",
        help="Journal for the water plant's work-in-process entries.")
    fahm_water_absorb_account_id = fields.Many2one(
        "account.account", string="Water Treatment Cost Absorbed",
        help="Credited when treated water goes into a tank at its treatment cost "
             "(the chemicals, filters and power are expensed when they are bought).")

    def _fahm_wip_enabled(self):
        self.ensure_one()
        return bool(self.fahm_wip_account_id and self.fahm_wip_journal_id)


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    fahm_wip_account_id = fields.Many2one(
        related="company_id.fahm_wip_account_id", readonly=False)
    fahm_wip_journal_id = fields.Many2one(
        related="company_id.fahm_wip_journal_id", readonly=False)
    fahm_water_absorb_account_id = fields.Many2one(
        related="company_id.fahm_water_absorb_account_id", readonly=False)


def _valuation_account(product):
    company = product.company_id or product.env.company
    account = (product.categ_id.property_stock_valuation_account_id
               or company.account_stock_valuation_id)
    if not account:
        raise UserError(product.env._(
            "Set a Stock Valuation Account on the product category \"%s\" so the water plant "
            "can post work-in-process entries.", product.categ_id.display_name))
    return account


def _posts_wip(product):
    """Water plant entries only for periodically valued products (Odoo itself posts
    entries for products with automated valuation)."""
    return getattr(product, "valuation", "periodic") != "real_time"


def _post_entry(company, ref, lines, date=None):
    """lines: [(account, debit, credit, label, product)] -> posted journal entry."""
    lines = [l for l in lines if round(l[1], 2) or round(l[2], 2)]
    if not lines:
        return company.env["account.move"]
    move = company.env["account.move"].sudo().create({
        "move_type": "entry",
        "journal_id": company.fahm_wip_journal_id.id,
        "company_id": company.id,
        "date": date or fields.Date.context_today(company),
        "ref": ref,
        "line_ids": [
            fields.Command.create({
                "account_id": account.id,
                "debit": round(debit, 2),
                "credit": round(credit, 2),
                "name": label,
                "product_id": product.id if product else False,
            })
            for account, debit, credit, label, product in lines
        ],
    })
    move.action_post()
    return move


class StockPicking(models.Model):
    _inherit = "stock.picking"

    fahm_wip_move_id = fields.Many2one(
        "account.move", string="Water Plant Journal Entry", readonly=True, copy=False)

    def _fahm_check_issue_costs(self):
        """With water plant accounting on, every issued material needs a cost: otherwise
        nothing goes into work in process, but the finished goods later take it out."""
        missing = self.env["product.product"]
        for picking in self.filtered("fahm_material_request_id"):
            if not picking.company_id._fahm_wip_enabled():
                continue
            for move in picking.move_ids.filtered(lambda m: m.state not in ("done", "cancel")):
                product = move.product_id
                if _posts_wip(product) and not product._fahm_unit_cost():
                    missing |= product
        if missing:
            raise UserError(self.env._(
                "These materials have no cost, so the issue cannot be posted to Work in "
                "Progress:\n\n%(products)s\n\nSet the Cost on the product (for treated water, "
                "enter the costs on the water treatment batch), then validate again.",
                products="\n".join(f"- {p.display_name}" for p in missing)))

    def _action_done(self):
        self._fahm_check_issue_costs()
        res = super()._action_done()
        for picking in self.filtered(lambda p: p.state == "done" and not p.fahm_wip_move_id):
            if picking.fahm_material_request_id:
                picking._fahm_post_wip_issue()
            elif picking.fahm_fg_handover_id:
                picking._fahm_post_wip_receipt()
        return res

    def _fahm_post_wip_issue(self):
        """Materials issued to production: inventory -> work in process."""
        self.ensure_one()
        company = self.company_id
        if not company._fahm_wip_enabled():
            return
        credits = defaultdict(float)
        total = 0.0
        for move in self.move_ids.filtered(lambda m: m.state == "done" and _posts_wip(m.product_id)):
            product = move.product_id
            qty = move.product_uom._compute_quantity(move.quantity, product.uom_id)
            amount = qty * product._fahm_unit_cost()
            credits[(_valuation_account(product), product)] += amount
            total += amount
        label = self.env._("Materials issued to production: %s", self.origin or self.name)
        lines = [(company.fahm_wip_account_id, total, 0.0, label, False)]
        lines += [(account, 0.0, amount, label, product) for (account, product), amount in credits.items()]
        self.fahm_wip_move_id = _post_entry(company, self.name, lines, self.date_done and self.date_done.date())

    def _fahm_post_wip_receipt(self):
        """Finished goods received into the store: work in process -> inventory."""
        self.ensure_one()
        company = self.company_id
        handover = self.fahm_fg_handover_id
        production = handover.production_id
        if not company._fahm_wip_enabled() or not production.fahm_total_cost:
            return
        product = production.product_id
        if not _posts_wip(product):
            return
        produced = production.fahm_qty_produced
        received = sum(
            m.product_uom._compute_quantity(m.quantity, product.uom_id)
            for m in self.move_ids.filtered(lambda m: m.state == "done" and m.product_id == product))
        amount = production.fahm_total_cost * (received / produced) if produced else production.fahm_total_cost
        label = self.env._("Finished goods received from %s", production.name)
        lines = [
            (_valuation_account(product), amount, 0.0, label, product),
            (company.fahm_wip_account_id, 0.0, amount, label, False),
        ]
        self.fahm_wip_move_id = _post_entry(company, self.name, lines, self.date_done and self.date_done.date())


class FahmWaterTreatment(models.Model):
    _inherit = "fahm.water.treatment"

    fahm_account_move_id = fields.Many2one(
        "account.move", string="Journal Entry", readonly=True, copy=False)

    def action_done(self):
        res = super().action_done()
        for batch in self.filtered(lambda b: b.state == "done" and not b.fahm_account_move_id):
            company = batch.company_id
            if not (company._fahm_wip_enabled() and company.fahm_water_absorb_account_id
                    and batch.cost_total and _posts_wip(batch.product_id)):
                continue
            label = self.env._("Treated water into %(tank)s (%(batch)s)",
                               tank=batch.tank_id.name or "", batch=batch.name)
            lines = [
                (_valuation_account(batch.product_id), batch.cost_total, 0.0, label, batch.product_id),
                (company.fahm_water_absorb_account_id, 0.0, batch.cost_total, label, False),
            ]
            batch.fahm_account_move_id = _post_entry(company, batch.name, lines)
        return res
