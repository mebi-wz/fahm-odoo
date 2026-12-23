def migrate(cr, version):
    """Orders choose a vehicle or machine record of the Asset module: fill them from the order's asset."""
    cr.execute("""
        UPDATE fahm_maint_order o SET vehicle_id = v.id
          FROM am_asset_vehicle v
         WHERE o.asset_type = 'vehicle' AND o.vehicle_id IS NULL AND v.asset_id = o.asset_id""")
    cr.execute("""
        UPDATE fahm_maint_order o SET machine_id = m.id
          FROM am_asset_machine m
         WHERE o.asset_type = 'machine' AND o.machine_id IS NULL AND m.asset_id = o.asset_id""")
