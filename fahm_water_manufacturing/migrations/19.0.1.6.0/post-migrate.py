from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Treated water tanks: the warehouse location becomes the group "Treated Water Tanks",
    and each warehouse gets a first tank ("Tank 1") so production can continue."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    for warehouse in env["stock.warehouse"].search([]):
        warehouse._fahm_ensure_water_setup()
        if warehouse.fahm_tank_location_id.name == "Treated Water Tank":
            warehouse.fahm_tank_location_id.name = "Treated Water Tanks"
        if not env["fahm.water.tank"].with_context(active_test=False).search_count(
                [("warehouse_id", "=", warehouse.id)]):
            env["fahm.water.tank"].create({
                "name": "Tank 1",
                "warehouse_id": warehouse.id,
                "company_id": warehouse.company_id.id,
            })
