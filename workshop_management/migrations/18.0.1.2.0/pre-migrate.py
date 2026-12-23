def migrate(cr, version):
    """Ensure required database columns exist in PostgreSQL tables prior to ORM loading xml records."""
    cr.execute("""
        ALTER TABLE res_company 
        ADD COLUMN IF NOT EXISTS workshop_outsource_margin double precision DEFAULT 15.0;

        ALTER TABLE approval_step
        ADD COLUMN IF NOT EXISTS is_audit_step boolean DEFAULT false,
        ADD COLUMN IF NOT EXISTS is_employee_step boolean DEFAULT false;

        ALTER TABLE workshop_order
        ADD COLUMN IF NOT EXISTS is_field_work boolean DEFAULT false,
        ADD COLUMN IF NOT EXISTS field_work_location varchar,
        ADD COLUMN IF NOT EXISTS perdiem_approved boolean DEFAULT false,
        ADD COLUMN IF NOT EXISTS perdiem_count integer DEFAULT 0,
        ADD COLUMN IF NOT EXISTS technician_id integer;

        ALTER TABLE perdiem_request
        ADD COLUMN IF NOT EXISTS workshop_order_id integer;

        UPDATE stock_warehouse
        SET is_workshop = true
        WHERE is_workshop IS NOT TRUE
          AND (
            name ILIKE '%workshop%'
            OR name ILIKE '%garadje%'
            OR code ILIKE '%J%'
          );
    """)


