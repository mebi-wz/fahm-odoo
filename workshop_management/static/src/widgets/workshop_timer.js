/** @odoo-module **/

import { registry } from "@web/core/registry";
import { standardFieldProps } from "@web/views/fields/standard_field_props";
import { deserializeDateTime } from "@web/core/l10n/dates";
import { Component, useState, onWillUpdateProps, onMounted, onWillDestroy } from "@odoo/owl";

const { DateTime } = luxon;

function formatTime(hours) {
    if (hours === false || hours === undefined || hours === null) {
        return "00:00:00";
    }
    const totalSeconds = Math.max(0, Math.round(hours * 3600));
    const hh = Math.floor(totalSeconds / 3600);
    const mm = Math.floor((totalSeconds % 3600) / 60);
    const ss = totalSeconds % 60;
    return `${hh.toString().padStart(2, '0')}:${mm.toString().padStart(2, '0')}:${ss.toString().padStart(2, '0')}`;
}

export class WorkshopTimer extends Component {
    static template = "workshop_management.WorkshopTimer";
    static props = {
        value: { optional: true },
        ongoing: { type: Boolean, optional: true },
        timerStart: { optional: true },
        label: { type: String, optional: true },
        mode: { type: String, optional: true },
        compact: { type: Boolean, optional: true },
    };
    static defaultProps = { ongoing: false, label: "Task Timer", mode: "task", compact: false };

    setup() {
        this.timer = null;
        this._prevOngoing = this.props.ongoing;

        this.state = useState({
            displayDuration: this._calcDuration(this.props),
        });

        onMounted(() => {
            if (this.props.ongoing) {
                this._startInterval();
            }
        });

        onWillUpdateProps((nextProps) => {
            const wasOngoing = this._prevOngoing;
            const isOngoing = nextProps.ongoing;
            this._prevOngoing = isOngoing;

            if (!wasOngoing && isOngoing) {
                // Timer just started
                this.state.displayDuration = this._calcDuration(nextProps);
                this._startInterval();
            } else if (wasOngoing && !isOngoing) {
                // Timer just stopped
                this._stopInterval();
                this.state.displayDuration = nextProps.value || 0;
            } else if (!isOngoing) {
                // Static value update
                this.state.displayDuration = nextProps.value || 0;
            } else {
                this.state.displayDuration = this._calcDuration(nextProps);
            }
        });

        onWillDestroy(() => this._stopInterval());
    }

    _calcDuration(props) {
        let duration = props.value || 0;
        if (props.ongoing && props.timerStart) {
            try {
                let start = props.timerStart;
                if (typeof start === 'string') {
                    start = deserializeDateTime(start);
                }
                if (start && start.isValid) {
                    const now = DateTime.utc();
                    const diffSeconds = now.diff(start, 'seconds').seconds;
                    if (diffSeconds > 0) {
                        duration += diffSeconds / 3600.0;
                    }
                }
            } catch (e) {
                console.error("WorkshopTimer calc error:", e);
            }
        }
        return duration;
    }

    _tick() {
        this.state.displayDuration = this._calcDuration(this.props);
    }

    _startInterval() {
        this._stopInterval();
        this.timer = setInterval(() => this._tick(), 1000);
    }

    _stopInterval() {
        if (this.timer) {
            clearInterval(this.timer);
            this.timer = null;
        }
    }

    get durationFormatted() {
        return formatTime(this.state.displayDuration);
    }

    get label() {
        return this.props.label || (this.props.mode === 'idle' ? 'Idle Counter' : 'Task Timer');
    }

    get mode() {
        return this.props.mode || 'task';
    }
}

class WorkshopTimerField extends Component {
    static template = "workshop_management.WorkshopTimerField";
    static components = { WorkshopTimer };
    static props = standardFieldProps;

    get value() {
        return this.props.record.data[this.props.name];
    }

    get ongoing() {
        return this.props.record.data.is_working;
    }

    get timerStart() {
        return this.props.record.data.current_log_start;
    }

    get label() {
        return "Task Timer";
    }

    get mode() {
        return "task";
    }
}

class WorkshopIdleTimerField extends Component {
    static template = "workshop_management.WorkshopIdleTimerField";
    static components = { WorkshopTimer };
    static props = standardFieldProps;

    get value() {
        return this.props.record.data[this.props.name] || 0;
    }

    get ongoing() {
        if ("is_idle" in this.props.record.data) {
            return Boolean(this.props.record.data.is_idle);
        }
        if ("is_working" in this.props.record.data) {
            return !Boolean(this.props.record.data.is_working);
        }
        return true;
    }

    get timerStart() {
        return this.props.record.data.current_idle_start || this.props.record.data.write_date;
    }

    get label() {
        return "Idle Counter";
    }

    get mode() {
        return "idle";
    }
}

class WorkshopTimerCompactField extends Component {
    static template = "workshop_management.WorkshopTimerCompactField";
    static components = { WorkshopTimer };
    static props = standardFieldProps;

    get value() {
        return this.props.record.data[this.props.name] || 0;
    }

    get ongoing() {
        return Boolean(this.props.record.data.is_working);
    }

    get timerStart() {
        return this.props.record.data.current_log_start;
    }

    get label() {
        return "Task Timer";
    }

    get mode() {
        return "task";
    }
}

export const workshopTimerField = {
    component: WorkshopTimerField,
    supportedTypes: ["float"],
};

export const workshopIdleTimerField = {
    component: WorkshopIdleTimerField,
    supportedTypes: ["float"],
};

export const workshopTimerCompactField = {
    component: WorkshopTimerCompactField,
    supportedTypes: ["float"],
};

registry.category("fields").add("workshop_timer", workshopTimerField);
registry.category("fields").add("workshop_idle_timer", workshopIdleTimerField);
registry.category("fields").add("workshop_timer_compact", workshopTimerCompactField);
registry.category("formatters").add("workshop_timer", formatTime);
