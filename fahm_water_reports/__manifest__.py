{
    "name": "Fahm Water Reports",
    "version": "19.0.1.1.0",
    "category": "Supply Chain/Manufacturing",
    "summary": "Daily, weekly and monthly stock movement reports of the water plant, with promotion issues",
    "description": """
Fahm Water Reports
==================
Replaces the paper weekly / monthly stock reports of the store:

* Stock Movement Summary for any day, week, month or period: beginning balance,
  received, received from production, issued to production, sold / issued to
  others, rejects, promotion, count adjustments and ending balance of every
  raw material and finished good.
* Promotion: goods given away free for promotion are issued with the
  "Promotion" operation, so they are reported apart from sales.
* Daily Reject Report: rejected preforms, caps, labels, polysheet and handles per
  SKU and shift against the standard reject of each material (red when above).
* Daily Production Report: planned, produced per shift and efficiency per item.
* Print any report or export it to Excel.
""",
    "author": "Mehbuba",
    "license": "LGPL-3",
    "depends": ["fahm_water_manufacturing", "stock"],
    "data": [
        "security/ir.model.access.csv",
        "data/promotion_data.xml",
        "report/stock_summary_report.xml",
        "report/plant_reports.xml",
        "wizard/stock_summary_views.xml",
        "wizard/plant_reports_views.xml",
        "views/menus.xml",
    ],
    "post_init_hook": "post_init_hook",
    "installable": True,
    "application": False,
}
