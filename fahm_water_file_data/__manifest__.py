{
    "name": "Fahm Water - Plant Sheet Data",
    "version": "19.0.1.0.0",
    "category": "Supply Chain/Manufacturing",
    "summary": "Products and bills of materials taken from the plant's own stock sheets",
    "description": """
Products and bills of materials built from the plant's stock sheets
("RAW MATERIALS AND FINISHED GOOD STOKE FORMAT.xlsx", Jul 2017 - Apr 2019).

For every finished product (2L, 1L, 600ML, 600ML Kaldis, 330ML packs, 10L and 20L jars) the
bill of materials uses the average the sheets show: total issued to production divided by
total produced. Install it on a demo or test server; edit the quantities when the real
recipes are known.
""",
    "author": "Mehbuba",
    "license": "LGPL-3",
    "depends": ["fahm_water_manufacturing"],
    "data": ["data/file_products_bom.xml"],
    "installable": True,
    "application": False,
}
