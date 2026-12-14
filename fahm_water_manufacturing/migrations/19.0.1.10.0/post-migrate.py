from odoo import SUPERUSER_ID, api

# sample filling recipe -> (preform it used, empty bottle it uses now)
SAMPLE_SWAPS = {
    "sample_bom_water_033x24": ("sample_preform_10", "sample_bottle_033"),
    "sample_bom_water_05x24": ("sample_preform_12", "sample_bottle_05"),
    "sample_bom_water_1x12": ("sample_preform_23", "sample_bottle_1"),
    "sample_bom_water_15x6": ("sample_preform_28", "sample_bottle_15"),
    "sample_bom_water_5x2": ("sample_preform_80", "sample_bottle_5"),
}


def migrate(cr, version):
    """Bottles are now blown in their own orders (or bought):
    * the Blow Moulding stage belongs to bottle blowing orders,
    * the sample filling recipes use empty bottles instead of preforms
      (only where the recipe still has the original preform line)."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    stage = env.ref("fahm_water_manufacturing.stage_bottle_blow", raise_if_not_found=False)
    if stage:
        stage.write({"line_type": "blowing", "is_final": True})
    for bom_xmlid, (preform_xmlid, bottle_xmlid) in SAMPLE_SWAPS.items():
        bom = env.ref(f"fahm_water_manufacturing.{bom_xmlid}", raise_if_not_found=False)
        preform = env.ref(f"fahm_water_manufacturing.{preform_xmlid}", raise_if_not_found=False)
        bottle = env.ref(f"fahm_water_manufacturing.{bottle_xmlid}", raise_if_not_found=False)
        if not (bom and preform and bottle):
            continue
        bom.bom_line_ids.filtered(lambda l: l.product_id == preform).write({
            "product_id": bottle.id,
            "product_uom_id": bottle.uom_id.id,
        })
