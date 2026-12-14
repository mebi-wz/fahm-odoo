{
    "name": "Fahm Water Manufacturing",
    "version": "19.0.1.13.0",
    "category": "Supply Chain/Manufacturing",
    "summary": "Packaged drinking water production: lines, shifts, material requests, stages and batch release",
    "description": """
Fahm Water Manufacturing
========================
Extends Odoo Manufacturing for a packaged drinking water plant:

* Step-by-step production: plan → request materials → manager approval →
  store issue → production stages → QC → close → hand over to store
* Water treatment batches (meter readings, treated water into the tank after QC)
* Water product classification (finished water, preforms, caps, labels, ...)
* Production lines and shifts on manufacturing orders
* Batch release: orders for QC-required products cannot be closed before QC passes
* Finished goods staging and handover to the store
* Line downtime recording: stops, reasons, duration and downtime analysis
* Production analysis: litres, efficiency, rejects by line and shift

Quality control runs on the OCA community quality engine through Fahm Water
Quality (water tests, inspections, certificates).
""",
    "author": "Mehbuba",
    "license": "AGPL-3",
    "depends": [
        "mrp",
        "stock_account",
        "product_expiry",
        "quality_control_oca",
        "quality_control_stock_oca",
    ],
    "data": [
        "security/water_security.xml",
        "security/ir.model.access.csv",
        "data/sequence_data.xml",
        # "data/shift_data.xml",
        # "data/scrap_reason_data.xml",
        # "data/downtime_reason_data.xml",
        "data/qc_test_data.xml",
         "data/production_stage_data.xml",
        # "data/sample_products_data.xml",
        # "report/qc_certificate_report.xml",
        "views/product_views.xml",
        "views/water_source_views.xml",
        "views/mrp_workcenter_views.xml",
        "views/production_shift_views.xml",
        "views/qc_inspection_views.xml",
        "views/water_tank_views.xml",
        "views/water_treatment_views.xml",
        "views/material_request_views.xml",
        "views/production_stage_views.xml",
        "views/fg_handover_views.xml",
        "views/fg_release_views.xml",
        "views/mrp_production_views.xml",
        "views/production_report_views.xml",
        "views/production_downtime_views.xml",
        "views/wip_accounting_views.xml",
        "views/production_variance_views.xml",
        "views/menus.xml",
    ],
    "post_init_hook": "post_init_hook",
    "installable": True,
    "application": False,
}
