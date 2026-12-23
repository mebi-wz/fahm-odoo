from odoo import SUPERUSER_ID, api

# tables whose asset_id column pointed to fahm_maint_asset
_TABLES = ["fahm_maint_order", "fahm_maint_task", "fahm_maint_request", "fahm_maint_part"]


def migrate(cr, version):
    """Vehicles and machines move to the Asset module.

    Each old maintenance asset becomes an asset (am.asset) and the orders, tasks,
    requests and parts are pointed to it. The meter and category are copied in post-migrate.
    """
    cr.execute("SELECT to_regclass('fahm_maint_asset')")
    if not cr.fetchone()[0]:
        return
    cr.execute("""
        SELECT c.conrelid::regclass::text, c.conname FROM pg_constraint c
         WHERE c.contype = 'f' AND c.confrelid = 'fahm_maint_asset'::regclass""")
    for table, constraint in cr.fetchall():
        cr.execute('ALTER TABLE %s DROP CONSTRAINT "%s"' % (table, constraint))

    env = api.Environment(cr, SUPERUSER_ID, {})
    cr.execute("""SELECT id, name, asset_type, make, model_name, serial_number, engine_info,
                         company_id, active, note
                    FROM fahm_maint_asset ORDER BY id""")
    rows = cr.dictfetchall()
    cr.execute("DROP TABLE IF EXISTS fahm_maint_asset_map")
    cr.execute("CREATE TABLE fahm_maint_asset_map (old_id integer PRIMARY KEY, new_id integer NOT NULL)")
    if not rows:
        return
    major = env["am.asset.category"].search([("name", "=", "Maintenance")], limit=1) \
        or env["am.asset.category"].create({"name": "Maintenance"})
    branch = env["account.analytic.account"].search([], limit=1) or env["account.analytic.account"].create({
        "name": "Main", "plan_id": env["account.analytic.plan"].create({"name": "Branches"}).id})
    machine_type = env["am.asset.machine_type"].search([("name", "=", "Machine")], limit=1) \
        or env["am.asset.machine_type"].create({"name": "Machine"})
    for row in rows:
        vals = {
            "name": row["name"], "major_category_id": major.id, "branch_id": branch.id,
            "company_id": row["company_id"], "active": row["active"], "description": row["note"],
            "serial_number": row["serial_number"],
        }
        if row["asset_type"] == "vehicle":
            vals.update(is_vehicle=True, vehicle_id=[(0, 0, {
                "plate_number": row["name"], "brand": row["make"], "chassis_number": row["serial_number"],
                "engine_number": row["engine_info"]})])
        else:
            vals.update(is_machine=True, machine_id=[(0, 0, {
                "machine_type_id": machine_type.id, "manufacturer": row["make"],
                "model_name": row["model_name"]})])
        asset = env["am.asset"].with_context(active_test=False, tracking_disable=True).create(vals)
        cr.execute("INSERT INTO fahm_maint_asset_map VALUES (%s, %s)", (row["id"], asset.id))
        for table in _TABLES:
            cr.execute("UPDATE %s SET asset_id = %%s WHERE asset_id = %%s" % table, (asset.id, row["id"]))
