/** @odoo-module **/

import { registry } from "@web/core/registry";
import { standardFieldProps } from "@web/views/fields/standard_field_props";
import { useService } from "@web/core/utils/hooks";
import { Component, useState, onWillStart } from "@odoo/owl";

const VEHICLE_ZONES = [
    { id: "front",      label: "Front",                description: "Front View" },
    { id: "rear",       label: "Rear",                 description: "Rear View" },
    { id: "left",       label: "Left Side",            description: "Left Side View" },
    { id: "right",      label: "Right Side",           description: "Right Side View" },
    { id: "dashboard",  label: "Dashboard / Odometer", description: "Dashboard / Odometer" },
    { id: "front_seat", label: "Front Seat",           description: "Front Seat Area" },
    { id: "rear_seat",  label: "Rear Seat",            description: "Rear Seat Area" },
];

const MACHINE_ZONES = [
    { id: "front",      label: "Front",                description: "Front View" },
    { id: "rear",       label: "Rear / Engine",        description: "Rear / Engine View" },
    { id: "left",       label: "Left Track",           description: "Left Track View" },
    { id: "right",      label: "Right Track",          description: "Right Track View" },
    { id: "dashboard",  label: "Dashboard / Odometer", description: "Dashboard / Odometer" },
    { id: "front_seat", label: "Cabin Seat",           description: "Cabin Seat Area" },
    { id: "rear_seat",  label: "Cab Rear",             description: "Cab Rear Area" },
];

export class VehicleInspectionDiagram extends Component {
    static template = "workshop_management.VehicleInspectionDiagram";
    static props = {
        ...standardFieldProps,
        options: { type: Object, optional: true },
    };

    setup() {
        this.action = useService("action");
        this.orm = useService("orm");
        this.notification = useService("notification");

        const isMachine = this.props.record.data.vehicle_type === "machine";
        this.zones = isMachine ? MACHINE_ZONES : VEHICLE_ZONES;

        // Robust image model detection
        const fieldName = this.props.name;
        const options = this.props.options || this.props.record.activeFields?.[fieldName]?.options || {};
        this.imageModel = options.image_model || (fieldName.includes('final') ? "workshop.order.final.image" : "workshop.order.image");
        this.options = options;

        const currentValue = this.props.record.data[fieldName] || "";
        const activeZone = this.zones.find(z => z.description === currentValue);

        this.state = useState({
            activeZoneId: activeZone ? activeZone.id : null,
            description: currentValue || (isMachine ? "Click a machine section to take a photo" : "Click a vehicle section to take a photo"),
            currentPhotoUrl: null,
            capturedZones: new Set(),
        });

        onWillStart(async () => {
            if (this.recordId) {
                await this.fetchCapturedZones();
            }
            if (this.state.activeZoneId) {
                await this.updatePreviewData();
            }
        });
    }

    get isFinal() {
        return this.imageModel === "workshop.order.final.image";
    }

    get isMachine() {
        return this.props.record.data.vehicle_type === "machine";
    }

    get diagramTitle() {
        return this.isFinal ? "Final Quality Inspection" : "Initial Vehicle Inspection";
    }

    async fetchCapturedZones() {
        if (!this.recordId) return;
        const images = await this.orm.searchRead(
            this.imageModel,
            [["job_order_id", "=", this.recordId], ["image", "!=", false]],
            ["name"]
        );
        const capturedNames = new Set(images.map(img => img.name));
        this.state.capturedZones = new Set(
            this.zones.filter(z => capturedNames.has(z.description)).map(z => z.id)
        );
    }

    get readonly() {
        return this.props.readonly;
    }

    get recordId() {
        return this.props.record.resId;
    }

    async updatePreviewData() {
        const zone = this.zones.find(z => z.id === this.state.activeZoneId);
        if (!zone || !this.recordId) return;

        const images = await this.orm.searchRead(
            this.imageModel,
            [["job_order_id", "=", this.recordId], ["name", "=", zone.description]],
            ["image"]
        );

        if (images && images.length > 0 && images[0].image) {
            this.state.currentPhotoUrl = `data:image/png;base64,${images[0].image}`;
        } else {
            this.state.currentPhotoUrl = null;
        }
    }

    async onZoneClick(zone) {
        if (this.readonly) return;

        // Highlight the zone
        this.state.activeZoneId = zone.id;
        this.state.description = zone.description;

        // Save the selected section to the record
        this.props.record.update({ [this.props.name]: zone.description });

        if (!this.recordId) {
            this.notification.add(
                "Please save the record first before capturing photos.",
                { type: "warning" }
            );
            return;
        }

        // Check for existing photo to avoid duplicates
        const existingImages = await this.orm.searchRead(
            this.imageModel,
            [["job_order_id", "=", this.recordId], ["name", "=", zone.description]],
            ["id"]
        );

        let imageId;
        if (existingImages && existingImages.length > 0) {
            imageId = existingImages[0].id;
        } else {
            // Create new if none exists
            const imageIds = await this.orm.create(this.imageModel, [{
                job_order_id: this.recordId,
                name: zone.description,
            }]);
            imageId = Array.isArray(imageIds) ? imageIds[0] : imageIds;
        }

        // Open the image form in a dialog
        let formViewRef = this.options.form_view_ref;
        if (!formViewRef) {
            if (this.imageModel === "workshop.order.final.image") {
                formViewRef = "workshop_management.view_workshop_order_final_image_capture_form";
            } else if (this.imageModel === "am.asset.audit.image") {
                formViewRef = "asset_management.view_am_asset_audit_image_form";
            } else {
                formViewRef = "workshop_management.view_workshop_order_image_capture_form";
            }
        }

        await this.action.doAction({
            type: "ir.actions.act_window",
            name: `📸 Capture: ${zone.description}`,
            res_model: this.imageModel,
            res_id: imageId,
            view_mode: "form",
            views: [[false, "form"]],
            target: "new",
            context: {
                form_view_ref: formViewRef,
            },
        }, {
            onClose: async () => {
                await this.fetchCapturedZones();
                await this.updatePreviewData();
                await this.props.record.model.root.load();
            },
        });
    }

    isActive(zoneId) {
        return this.state.activeZoneId === zoneId;
    }

    isCaptured(zoneId) {
        return this.state.capturedZones.has(zoneId);
    }
}

export const vehicleInspectionDiagramField = {
    component: VehicleInspectionDiagram,
    supportedTypes: ["char"],
    extractProps: ({ options }) => ({
        options: options || {},
    }),
};

registry.category("fields").add("vehicle_inspection_diagram", vehicleInspectionDiagramField);
