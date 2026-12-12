"""Give the sample materials a cost (only where the cost is still 0), so store issues
post to Work in Progress. Sample data is noupdate, so existing databases get it here."""

SAMPLE_COSTS = {
    "sample_treated_water": 0.002,
    "sample_preform_10": 0.03,
    "sample_preform_12": 0.035,
    "sample_preform_23": 0.06,
    "sample_preform_28": 0.07,
    "sample_preform_80": 0.2,
    "sample_bottle_033": 0.05,
    "sample_bottle_05": 0.06,
    "sample_bottle_1": 0.09,
    "sample_bottle_15": 0.11,
    "sample_bottle_5": 0.3,
    "sample_cap_28": 0.02,
    "sample_cap_48": 0.05,
    "sample_cap_55": 0.1,
    "sample_label_033": 0.01,
    "sample_label_05": 0.012,
    "sample_label_1": 0.015,
    "sample_label_15": 0.018,
    "sample_label_5": 0.03,
    "sample_label_20": 0.05,
    "sample_neck_seal_20": 0.02,
    "sample_shrink_film": 2.5,
    "sample_jar_20": 3.0,
}


def migrate(cr, version):
    from odoo import SUPERUSER_ID, api

    env = api.Environment(cr, SUPERUSER_ID, {})
    for xmlid, cost in SAMPLE_COSTS.items():
        template = env.ref(f"fahm_water_manufacturing.{xmlid}", raise_if_not_found=False)
        for product in template or []:
            if not product.standard_price:
                product.standard_price = cost
