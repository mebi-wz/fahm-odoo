{
    'name': 'Fham Asset, Fleet & Machine Registry',
    'version': '19.0.1.0.0',
    'category': 'Supply Chain/Maintenance',
    'summary': 'Single-source Asset registration synced to Fleet Vehicles, Maintenance Machines & Production Lines',
    'description': """
Single-Source Registry for Vehicles & Machines:
- Register Vehicles and Plant Machines once in Asset (am.asset) with Tag/QR, Serial Number, Cost & Depreciation.
- Automatically creates/syncs Fleet Vehicles (fleet.vehicle) for vehicles.
- Adds Machine Registration (am.asset.machine) and automatically creates/syncs Maintenance Equipment (maintenance.equipment).
- Reverse-fetch support from Fleet and Maintenance back to Source Asset, plus links to Manufacturing Production Lines & Downtime.
    """,
    'author': 'Fham Water ERP',
    'license': 'LGPL-3',
    'depends': [
        'asset_management',
        'fleet',
        'hr_fleet',
        'maintenance',
        'hr_maintenance',
        'stock_maintenance',
        'fahm_water_manufacturing',
    ],
    'data': [
        'security/ir.model.access.csv',
        'views/asset_machine_views.xml',
        'views/asset_views.xml',
        'views/fleet_vehicle_views.xml',
        'views/maintenance_views.xml',
        'views/manufacturing_views.xml',
        'views/menus.xml',
    ],
    'installable': True,
    'application': False,
}
