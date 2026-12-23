from odoo import api, fields, models
from odoo.exceptions import UserError


class MaintTask(models.Model):
    _name = "fahm.maint.task"
    _description = "Maintenance Task"
    _inherit = ["mail.thread"]
    _order = "order_id, sequence, id"

    order_id = fields.Many2one("fahm.maint.order", required=True, ondelete="cascade", index=True)
    sequence = fields.Integer(default=10)
    name = fields.Char(string="Task", required=True)
    instruction = fields.Char()
    technician_id = fields.Many2one(
        "hr.employee", string="Technician", tracking=True,
        domain="[('company_id', 'in', (company_id, False))]")
    planned_hours = fields.Float(string="Planned Hours")
    date_start = fields.Datetime(string="Started", copy=False)
    date_done = fields.Datetime(string="Finished", copy=False)
    hours_spent = fields.Float(
        string="Hours Spent", compute="_compute_hours_spent", store=True, readonly=False,
        help="Calculated from the start and finish times; you can correct it by hand.")
    state = fields.Selection(
        [("todo", "To Do"), ("doing", "In Progress"), ("done", "Done")],
        default="todo", required=True, copy=False, tracking=True, index=True)
    pm_item_id = fields.Many2one("fahm.maint.pm.item", string="Chart Item", copy=False)
    note = fields.Char(string="Remark")

    asset_id = fields.Many2one(related="order_id.asset_id", store=True)
    company_id = fields.Many2one(related="order_id.company_id", store=True)
    order_state = fields.Selection(related="order_id.state", store=True, string="Order Status")
    maintenance_type = fields.Selection(related="order_id.maintenance_type", store=True)

    @api.depends("date_start", "date_done")
    def _compute_hours_spent(self):
        for task in self:
            if task.date_start and task.date_done:
                task.hours_spent = (task.date_done - task.date_start).total_seconds() / 3600.0

    def _check_order_open(self):
        labels = dict(self.env["fahm.maint.order"]._fields["state"].selection)
        for task in self:
            if task.order_state in ("done", "cancel"):
                raise UserError(self.env._(
                    "%(order)s is %(state)s.", order=task.order_id.name, state=labels[task.order_state]))

    def action_start(self):
        self._check_order_open()
        now = fields.Datetime.now()
        for task in self.filtered(lambda t: t.state == "todo"):
            task.write({"state": "doing", "date_start": now})
            order = task.order_id
            if order.state in ("draft", "planned"):
                order.sudo().write({"state": "in_progress", "date_start": now})
        return True

    def action_done(self):
        self._check_order_open()
        now = fields.Datetime.now()
        for task in self.filtered(lambda t: t.state != "done"):
            vals = {"state": "done", "date_done": now}
            if not task.date_start:
                vals["date_start"] = now
            task.write(vals)
        return True

    def action_reset(self):
        self._check_order_open()
        self.write({"state": "todo", "date_start": False, "date_done": False})
        return True
