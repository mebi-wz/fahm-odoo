/** @odoo-module **/

import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { serializeDate } from "@web/core/l10n/dates";
import { Component, onWillStart, onWillUnmount, useState } from "@odoo/owl";

const { DateTime } = luxon;

const OPEN_JOB_STATES = [
    "created", "inspector", "image_taken", "pms_checked", "assigned", "inprogress", "finished",
];
const CLOSED_JOB_STATES = ["inspected", "closed", "proforma", "invoiced"];

const REFRESH_INTERVAL_MS = 60 * 1000;

export class WorkshopDashboard extends Component {
    static template = "workshop_management.WorkshopDashboard";
    static props = { "*": true };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.state = useState({
            loading: true,
            error: null,
            lastUpdated: null,
            autoRefresh: true,
            stats: {
                total_jobs: 0,
                open_jobs: 0,
                closed_jobs: 0,
                jobs_created_today: 0,
                jobs_finished_today: 0,
                tasks_completed_today: 0,
                pending_mrcvs: 0,
                pending_mrvs: 0,
                used_part_receptions: {
                    draft: 0,
                    pending: 0,
                    approved: 0,
                    confirmed_today: 0,
                },
                used_part_issues: {
                    draft: 0,
                    pending: 0,
                    approved: 0,
                    confirmed_today: 0,
                },
                total_idle_time: 0,
                total_task_time: 0,
                utilisation: 0,
                idle_count: 0,
                working_count: 0,
                technician_count: 0,
                sections: [],
            },
        });

        onWillStart(async () => {
            await this.fetchData();
        });

        // Cleared on unmount so the timer cannot keep firing RPCs against a
        // destroyed component after the user navigates away.
        this.refreshTimer = setInterval(() => {
            if (this.state.autoRefresh && !this.state.loading) {
                this.fetchData({ silent: true });
            }
        }, REFRESH_INTERVAL_MS);

        onWillUnmount(() => clearInterval(this.refreshTimer));
    }

    async fetchData({ silent = false } = {}) {
        if (!silent) {
            this.state.loading = true;
        }
        this.state.error = null;
        try {
            const data = await this.orm.call("workshop.order", "get_dashboard_data", []);
            Object.assign(this.state.stats, data);
            this.state.lastUpdated = DateTime.local().toFormat("HH:mm:ss");
        } catch (error) {
            this.state.error = error.data?.message || error.message || "Unknown error";
            if (!silent) {
                this.notification.add(this.state.error, {
                    title: "Could not load the Workshop dashboard",
                    type: "danger",
                });
            }
        } finally {
            this.state.loading = false;
        }
    }

    toggleAutoRefresh() {
        this.state.autoRefresh = !this.state.autoRefresh;
    }

    // ─── Derived values ─────────────────────────────────────────────────

    formatHours(value) {
        return `${(value || 0).toFixed(1)} hrs`;
    }

    formatPercent(value) {
        return `${Math.round(value || 0)}%`;
    }

    get todayLabel() {
        return DateTime.local().toFormat("cccc, dd LLLL yyyy");
    }

    /** Share of tracked time spent on tasks, clamped for use as a bar width. */
    get utilisationPct() {
        return Math.min(100, Math.max(0, this.state.stats.utilisation || 0));
    }

    get idlePct() {
        return 100 - this.utilisationPct;
    }

    /** Percentage of all jobs that are still open, for the progress bar. */
    get openJobsPct() {
        const { total_jobs, open_jobs } = this.state.stats;
        return total_jobs ? (open_jobs / total_jobs) * 100 : 0;
    }

    get hasTechnicians() {
        return this.state.stats.sections.some((s) => s.technicians.length);
    }

    get totalPendingVouchers() {
        return this.state.stats.pending_mrcvs + this.state.stats.pending_mrvs;
    }

    get totalPendingUsedPartActions() {
        const reception = this.state.stats.used_part_receptions;
        const issue = this.state.stats.used_part_issues;
        return reception.draft + reception.pending + reception.approved
            + issue.draft + issue.pending + issue.approved;
    }

    initials(name) {
        return (name || "?")
            .split(/\s+/)
            .filter(Boolean)
            .slice(0, 2)
            .map((part) => part[0].toUpperCase())
            .join("");
    }

    /** Share of a technician's tracked day spent on tasks. */
    techUtilisation(tech) {
        const tracked = (tech.task_time || 0) + (tech.idle_time || 0);
        return tracked ? ((tech.task_time || 0) / tracked) * 100 : 0;
    }

    utilisationTone(value) {
        if (value >= 75) {
            return "strong";
        }
        if (value >= 45) {
            return "steady";
        }
        return "low";
    }

    // ─── Actions ────────────────────────────────────────────────────────

    async openAction(xmlid, domain = [], extra = {}) {
        const action = await this.action.loadAction(xmlid, extra);
        await this.action.doAction({
            ...action,
            context: {
                ...(action.context || {}),
                ...extra,
            },
            domain,
        });
    }

    /** Today's date in the *user's* timezone; toISOString() would give UTC. */
    get todayStr() {
        return serializeDate(DateTime.local().startOf("day"));
    }

    createJob() {
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "workshop.order",
            views: [[false, "form"]],
            target: "current",
        });
    }

    viewAllJobs() {
        this.openAction("workshop_management.action_workshop_order_all");
    }

    viewOpenJobs() {
        this.openAction("workshop_management.action_workshop_order_all", [
            ["status", "in", OPEN_JOB_STATES],
        ]);
    }

    viewClosedJobs() {
        this.openAction("workshop_management.action_workshop_order_all", [
            ["status", "in", CLOSED_JOB_STATES],
        ]);
    }

    viewPendingMRCVs() {
        this.openAction("workshop_management.action_mrcv_header", [
            ["state", "in", ["draft", "pending"]],
        ]);
    }

    viewPendingMRVs() {
        this.openAction("workshop_management.action_mrv_header", [
            ["state", "in", ["draft", "pending"]],
        ]);
    }

    viewUsedPartReceptions(domain = []) {
        this.openAction("workshop_management.action_workshop_used_part_receive", domain);
    }

    viewUsedPartIssues(domain = []) {
        this.openAction("workshop_management.action_workshop_used_part_issue", domain);
    }

    viewJobsCreatedToday() {
        const todayStr = this.todayStr;
        this.openAction("workshop_management.action_workshop_order_all", [
            ["create_date", ">=", todayStr + " 00:00:00"],
            ["create_date", "<=", todayStr + " 23:59:59"],
        ]);
    }

    viewJobsFinishedToday() {
        this.openAction("workshop_management.action_workshop_order_all", [
            ["job_close_date", "=", this.todayStr],
        ]);
    }

    viewTasksCompletedToday() {
        const todayStr = this.todayStr;
        this.action.doAction({
            type: "ir.actions.act_window",
            name: "Tasks Completed Today",
            res_model: "workshop.task",
            views: [[false, "list"], [false, "form"]],
            domain: [
                ["status", "in", ["completed", "reviewed", "closed"]],
                ["write_date", ">=", todayStr + " 00:00:00"],
                ["write_date", "<=", todayStr + " 23:59:59"],
            ],
            target: "current",
        });
    }

    viewTechnicians() {
        this.openAction("workshop_management.action_workshop_technician_report");
    }

    viewPerformance() {
        this.openAction("workshop_management.action_workshop_report_performance");
    }
}

registry.category("actions").add("workshop_dashboard_main", WorkshopDashboard);
