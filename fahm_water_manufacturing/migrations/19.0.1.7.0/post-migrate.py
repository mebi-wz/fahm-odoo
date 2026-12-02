from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Multi-warehouse: flag each warehouse's Water Production operation and stop tying
    water recipes to the first warehouse's operation."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    env["stock.warehouse"].search([])._fahm_ensure_water_setup()
    env["mrp.bom"].with_context(active_test=False).search([])._fahm_set_water_operation()
