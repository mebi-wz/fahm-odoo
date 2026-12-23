from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Copy the meter and the category of the old maintenance assets to the assets of the Asset module."""
    cr.execute("SELECT to_regclass('fahm_maint_asset_map')")
    if not cr.fetchone()[0]:
        return
    cr.execute("""
        SELECT m.new_id, o.category_id, o.meter_reading, o.last_service_meter
          FROM fahm_maint_asset_map m JOIN fahm_maint_asset o ON o.id = m.old_id""")
    env = api.Environment(cr, SUPERUSER_ID, {})
    for asset_id, category_id, reading, last_service in cr.fetchall():
        env["am.asset"].browse(asset_id).with_context(tracking_disable=True).write({
            "maint_category_id": category_id, "maint_meter_reading": reading, "maint_last_service": last_service})
    cr.execute("DROP TABLE fahm_maint_asset_map")
    cr.execute("DROP TABLE fahm_maint_asset CASCADE")
