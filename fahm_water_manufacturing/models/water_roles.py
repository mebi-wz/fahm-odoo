from odoo.exceptions import AccessError

OPERATOR = "fahm_water_manufacturing.group_water_operator"
SUPERVISOR = "fahm_water_manufacturing.group_water_supervisor"
MANAGER = "fahm_water_manufacturing.group_water_manager"
TREATMENT = "fahm_water_manufacturing.group_water_treatment"
STORE = "fahm_water_manufacturing.group_water_store"


def check_role(env, group_xmlid, action):
    """Raise unless the current user holds the Water Plant role (superuser always passes)."""
    if env.su or env.user.has_group(group_xmlid):
        return
    group = env.ref(group_xmlid, raise_if_not_found=False)
    role = group.privilege_id.name if group and group.privilege_id else group_xmlid
    raise AccessError(env._(
        "You need the \"%(role)s\" role to %(action)s.\n\n"
        "Ask an administrator to tick it in your user's Access Rights (Water Plant section).",
        role=role, action=action))
