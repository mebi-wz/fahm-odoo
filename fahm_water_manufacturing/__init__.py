from . import models


def post_init_hook(env):
    """Create the tank, production floor and water production operation for every
    warehouse, and attach existing finished-water BoMs to that operation."""
    warehouses = env["stock.warehouse"].search([])
    warehouses._fahm_ensure_water_setup()
    env["mrp.bom"].search([])._fahm_set_water_operation()
    for warehouse in warehouses:
        if not env["fahm.water.tank"].search_count([("warehouse_id", "=", warehouse.id)]):
            env["fahm.water.tank"].create({
                "name": "Tank 1",
                "warehouse_id": warehouse.id,
                "company_id": warehouse.company_id.id,
            })
