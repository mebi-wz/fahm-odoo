from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Assets pick up the maintenance category of their vehicle / machine type."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    env["am.asset"].search([("maint_asset_type", "!=", False)])._compute_maint_category_id()
