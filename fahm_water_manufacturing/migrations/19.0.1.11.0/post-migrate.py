from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Planned vs actual: compare recipe and consumption for orders already produced."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    productions = env["mrp.production"].search([
        ("state", "=", "done"),
        ("product_id.fahm_water_type", "in", ("finished_water", "bottle")),
    ])
    productions._fahm_compute_variance()
