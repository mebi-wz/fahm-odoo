/** @odoo-module **/

import { registry } from "@web/core/registry";
import { standardFieldProps } from "@web/views/fields/standard_field_props";
import { useService } from "@web/core/utils/hooks";
import { Component, useRef } from "@odoo/owl";

export class PmsChart extends Component {
    static template = "workshop_management.PmsChart";
    static props = {
        ...standardFieldProps,
        options: { type: Object, optional: true },
    };

    setup() {
        this.rootRef = useRef("root");
        this.orm = useService("orm");
    }

    async onColumnClick(ev) {
        
        // Find closest element with data-km attribute
        const target = ev.target.closest('[data-km]');
        if (target && target.dataset.km) {
            const km = parseInt(target.dataset.km, 10);
            if (!isNaN(km) && this.props.record.resId) {
                // Call the python method via ORM silently
                await this.orm.call("workshop.order", "action_select_pms_interval", [[this.props.record.resId], km]);
                // Silently reload the Odoo form so it immediately shows warning banners/highlights
                await this.props.record.load();
            }
        }
    }
}

export const pmsChartField = {
    component: PmsChart,
    supportedTypes: ["html"],
    extractProps: ({ options }) => ({
        options: options || {},
    }),
};

registry.category("fields").add("pms_chart", pmsChartField);
