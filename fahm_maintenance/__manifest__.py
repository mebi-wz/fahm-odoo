{
    "name": "Maintenance",
    "version": "19.0.2.2.0",
    "category": "Operations/Maintenance",
    "summary": "Maintenance of the company's own machines and vehicles: orders, tasks, spare parts, preventive schedules",
    "description": """
Maintenance
===========
Keeps the company's own machines and vehicles running:

* Assets: the vehicles (odometer in km) and machines (working hours) of the Asset module
* Maintenance orders: breakdown repairs and preventive services
* Tasks for technicians with planned and spent hours
* Spare parts issued from the warehouse
* Preventive maintenance charts (service every 5 000 km / 250 hours ...) that
  generate the service tasks and warn when a service is due
* Analysis of maintenance orders, downtime, hours and parts cost
""",
    "author": "Mehbuba",
    "license": "LGPL-3",
    "depends": ["base", "mail", "hr", "product", "stock", "asset_management"],
    "data": [
        "security/maintenance_security.xml",
        "security/ir.model.access.csv",
        "data/sequence_data.xml",
        "data/pm_chart_data.xml",
        "views/product_views.xml",
        "views/asset_views.xml",
        "views/pm_chart_views.xml",
        "views/order_views.xml",
        "views/request_views.xml",
        "views/task_views.xml",
        "views/menus.xml",
    ],
    "installable": True,
    "application": True,
}
