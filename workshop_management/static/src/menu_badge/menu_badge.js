/** @odoo-module **/
/**
 * Pending-work counters on navbar menus (e.g. "Inspections 3" for inspectors).
 * Counts come from workshop.menu.badge.get_menu_counts(), which evaluates each
 * menu's action domain as the logged-in user, so the badge matches the list.
 */
import { reactive, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { debounce } from "@web/core/utils/timing";
import { patch } from "@web/core/utils/patch";
import { NavBar } from "@web/webclient/navbar/navbar";

const REFRESH_INTERVAL_MS = 60000;

export const workshopMenuBadgeService = {
    dependencies: ["orm"],
    start(env, { orm }) {
        const state = reactive({ counts: {} });
        let inFlight = false;

        async function refresh() {
            if (inFlight) {
                return;
            }
            inFlight = true;
            try {
                state.counts = await orm.silent.call("workshop.menu.badge", "get_menu_counts", []);
            } catch {
                // Badges are informational only; ignore failures (e.g. module not upgraded yet).
            } finally {
                inFlight = false;
            }
        }
        const debouncedRefresh = debounce(refresh, 800);

        refresh();
        // Counts change as users act on records: refresh after navigation and periodically.
        env.bus.addEventListener("MENUS:APP-CHANGED", debouncedRefresh);
        env.bus.addEventListener("ACTION_MANAGER:UI-UPDATED", debouncedRefresh);
        setInterval(refresh, REFRESH_INTERVAL_MS);

        return { state, refresh };
    },
};
registry.category("services").add("workshop_menu_badge", workshopMenuBadgeService);

patch(NavBar.prototype, {
    setup() {
        super.setup(...arguments);
        this.workshopBadgeState = useState(useService("workshop_menu_badge").state);
    },
    /** Badge count for a menu; a parent menu shows the sum of its children. */
    workshopBadge(menu) {
        if (!menu) {
            return 0;
        }
        const counts = this.workshopBadgeState.counts || {};
        if (menu.childrenTree && menu.childrenTree.length) {
            return menu.childrenTree.reduce((sum, child) => sum + this.workshopBadge(child), 0);
        }
        return counts[menu.xmlid] || 0;
    },
});
