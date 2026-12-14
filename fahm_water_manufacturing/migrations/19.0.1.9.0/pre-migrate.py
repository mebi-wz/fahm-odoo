def migrate(cr, version):
    """The water quality layer (tests, units, sources, inspection fields, certificate,
    Water Quality roles) moved from the separate module fahm_water_quality into this one.

    On databases where fahm_water_quality was installed, take over its records so they
    are updated in place (nothing is recreated or lost), and retire the old module.
    """
    cr.execute("SELECT state FROM ir_module_module WHERE name = 'fahm_water_quality'")
    row = cr.fetchone()
    if not row:
        return
    # names that exist in both modules: keep this module's record
    cr.execute("""
        DELETE FROM ir_model_data q
         WHERE q.module = 'fahm_water_quality'
           AND EXISTS (SELECT 1 FROM ir_model_data m
                        WHERE m.module = 'fahm_water_manufacturing' AND m.name = q.name)
    """)
    cr.execute("""
        UPDATE ir_model_data SET module = 'fahm_water_manufacturing'
         WHERE module = 'fahm_water_quality'
    """)
    cr.execute("""
        UPDATE ir_module_module SET state = 'uninstalled', latest_version = NULL
         WHERE name = 'fahm_water_quality'
    """)
    cr.execute("""
        DELETE FROM ir_module_module_dependency
         WHERE name = 'fahm_water_quality'
           AND module_id = (SELECT id FROM ir_module_module WHERE name = 'fahm_water_manufacturing')
    """)
