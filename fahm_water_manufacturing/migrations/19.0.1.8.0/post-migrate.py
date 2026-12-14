from odoo import SUPERUSER_ID, api

# existing standard group -> Water Plant roles it gets, so nobody loses access
MAPPING = {
    "mrp.group_mrp_user": [
        "fahm_water_manufacturing.group_water_operator",
        "fahm_water_manufacturing.group_water_supervisor",
        "fahm_water_manufacturing.group_water_treatment",
    ],
    "mrp.group_mrp_manager": ["fahm_water_manufacturing.group_water_manager"],
    "stock.group_stock_user": ["fahm_water_manufacturing.group_water_store"],
}


def migrate(cr, version):
    """Water Plant roles: give existing manufacturing / inventory users the matching roles."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    for source, targets in MAPPING.items():
        users = env.ref(source).user_ids.filtered(lambda u: not u.share)
        for target in targets:
            env.ref(target).write({"user_ids": [(4, user.id) for user in users]})
