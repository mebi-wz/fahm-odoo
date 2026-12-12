"""Remove the Part Number / Secondary Part Number / Additional Image fields.

Views of the Fahm modules that still mention the removed fields would fail
Odoo's view validation while the modules update, so they are deleted here;
the updated versions are re-created from the modules' XML files.
The same idempotent script ships with every module that was touched, because
Odoo may update them in any order.
"""
import re

REMOVED = (
    "part_number", "part_number_id", "secondary_part_number_ids", "all_part_number_ids",
    "secondary_parts_display", "has_secondary_parts", "secondary_parts_count",
    "additional_image", "action_view_secondary_part_numbers",
)
MODULES = (
    "ibms_product", "ibms_sale", "ibms_sale_return", "procurement_base",
    "procurement_store_requisition", "procurement_foreign_rfq",
    "procurement_foreign_purchase", "procurement_local_purchase", "procurement_local_rfq",
)


def migrate(cr, version):
    pattern = "(%s)" % "|".join(REMOVED)
    cr.execute(
        """
        SELECT v.id, d.id
          FROM ir_ui_view v
          JOIN ir_model_data d ON d.model = 'ir.ui.view' AND d.res_id = v.id
         WHERE d.module IN %s AND v.arch_db::text ~ %s
        """,
        (MODULES, r"\y%s\y" % pattern),
    )
    view_ids = {r[0] for r in cr.fetchall()}
    if view_ids:
        # also drop the child views that extend those views, whatever module owns them
        # only when they belong to the modules above (they are re-created on update)
        cr.execute(
            """
            WITH RECURSIVE tree AS (
                SELECT id FROM ir_ui_view WHERE id IN %s
                UNION
                SELECT v.id FROM ir_ui_view v JOIN tree t ON v.inherit_id = t.id
            )
            SELECT id FROM tree
            """,
            (tuple(view_ids),),
        )
        view_ids = {r[0] for r in cr.fetchall()}
        cr.execute("DELETE FROM ir_model_data WHERE model = 'ir.ui.view' AND res_id IN %s", (tuple(view_ids),))
        cr.execute("DELETE FROM ir_ui_view WHERE id IN %s", (tuple(view_ids),))
    cr.execute(
        "DELETE FROM ir_filters WHERE domain ~ %s OR context ~ %s OR sort ~ %s",
        (r"\y%s\y" % pattern,) * 3,
    )
