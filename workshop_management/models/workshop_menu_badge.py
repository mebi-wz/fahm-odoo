import logging

from odoo import api, fields, models
from odoo.tools.safe_eval import safe_eval

_logger = logging.getLogger(__name__)

# Menus that show a "pending work" counter badge in the navbar.
# Value: optional domain override; None means "use the menu action's own domain"
# so the badge always matches what the user sees when opening the menu.
BADGE_MENUS = {
    # Customer service
    'workshop_management.menu_workshop_job_request': [('status', '=', 'approved'), ('workshop_order_id', '=', False)],
    'workshop_management.menu_workshop_order_new': None,
    'workshop_management.menu_field_work_order_new': None,
    # Inspector
    'workshop_management.menu_workshop_order_inspector': None,
    # Technical manager
    'workshop_management.menu_workshop_order_manager': None,
    'workshop_management.menu_field_work_order_manager': None,
    # Section lead
    'workshop_management.menu_workshop_task_section_lead': None,
    # Technician
    'workshop_management.menu_my_workshop_tasks': None,
    # Outsourcing
    'workshop_management.menu_workshop_outsource_request': [('state', 'in', ('submitted', 'pending'))],
    # Approvals assigned to the current user
    'workshop_management.menu_approval_job_request': None,
    'workshop_management.menu_approval_outsource_request': None,
    'workshop_management.menu_approval_mrcv': None,
    'workshop_management.menu_approval_mrv': None,
}


class WorkshopMenuBadge(models.AbstractModel):
    _name = 'workshop.menu.badge'
    _description = 'Workshop Menu Pending Counters'

    @api.model
    def get_menu_counts(self):
        """Return {menu_xmlid: count} for the badge menus visible to the
        current user. Counts run as the user, so record rules apply and the
        number matches the list the menu opens."""
        visible_ids = self.env['ir.ui.menu']._visible_menu_ids()
        eval_ctx = {
            'uid': self.env.uid,
            'user': self.env.user,
            'context_today': fields.Date.context_today,
            'context': dict(self.env.context),
        }
        counts = {}
        for xmlid, domain_override in BADGE_MENUS.items():
            menu = self.env.ref(xmlid, raise_if_not_found=False)
            if not menu or menu.id not in visible_ids or not menu.action:
                continue
            action = menu.action
            if action._name != 'ir.actions.act_window':
                continue
            try:
                if domain_override is not None:
                    domain = domain_override
                else:
                    domain = safe_eval(action.domain or '[]', eval_ctx)
                model = self.env[action.res_model]
                if not model.has_access('read'):
                    continue
                counts[xmlid] = model.search_count(domain)
            except Exception:  # never break the navbar over a bad domain
                _logger.exception("Workshop menu badge: could not count %s", xmlid)
        return counts
