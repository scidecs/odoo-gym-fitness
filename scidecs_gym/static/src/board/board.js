/** @odoo-module **/
// Written for OWL 2 (Odoo 17 to 19) and OWL 3 (Odoo 20): plain hooks, no static props on OWL 3, "this." in templates.
import * as owl from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { _t } from "@web/core/l10n/translation";

const reactive = owl.proxy || owl.useState;
const HOUR = 64; // pixels

export class GymBoard extends owl.Component {
    static template = "scidecs_gym.Board";

    setup() {
        this.orm = useService("orm");
        this.actionService = useService("action");
        this.notification = useService("notification");
        this.state = reactive({ data: null, person: 0 });
        owl.onWillStart(() => this.load());
        owl.onMounted(() => {
            // Two receptionists see each other's bookings without reloading the page.
            this.timer = setInterval(() => {
                if (!document.hidden && !document.querySelector(".modal")) {
                    this.load();
                }
            }, 60000);
        });
        owl.onWillUnmount(() => clearInterval(this.timer));
    }

    async load(day, branch) {
        const data = this.state.data || {};
        this.state.data = await this.orm.call("gym.board", "get_data", [day || data.day || false, branch || data.branch_id || false]);
    }

    get hours() {
        const { from, to } = this.state.data;
        return Array.from({ length: to - from }, (_x, i) => from + i);
    }

    get height() {
        return `height: ${this.hours.length * HOUR}px;`;
    }

    // On a phone one person is shown at a time.
    get columns() {
        const all = this.state.data.columns;
        if (window.innerWidth >= 768 || all.length < 2) {
            return all;
        }
        return [all.find((c) => c.id === this.state.person) || all[0]];
    }

    get phone() {
        return window.innerWidth < 768 && this.state.data.columns.length > 1;
    }

    clock(hour) {
        return `${String(hour).padStart(2, "0")}:00`;
    }

    span(from, to) {
        const zero = this.state.data.from * 60;
        return `top: ${((from - zero) * HOUR) / 60}px; height: ${Math.max(((to - from) * HOUR) / 60, 2)}px;`;
    }

    itemStyle(item) {
        const width = 100 / item.lanes;
        return `${this.span(item.from, item.to)} left: ${item.lane * width}%; width: calc(${width}% - 3px);`;
    }

    // Hours outside someone's work are shaded.
    closed(column) {
        const { from, to } = this.state.data;
        const gaps = [];
        let at = from * 60;
        for (const [a, b] of column.work) {
            if (a > at) {
                gaps.push([at, a]);
            }
            at = Math.max(at, b);
        }
        if (at < to * 60) {
            gaps.push([at, to * 60]);
        }
        return gaps.map(([a, b]) => ({ key: a, style: this.span(a, b) }));
    }

    shift(days) {
        const date = new Date(this.state.data.day + "T12:00:00Z");
        date.setUTCDate(date.getUTCDate() + days);
        return this.load(date.toISOString().slice(0, 10));
    }

    goTo(ev) {
        if (ev.target.value) {
            this.load(ev.target.value);
        }
    }

    pickBranch(ev) {
        this.load(this.state.data.day, parseInt(ev.target.value));
    }

    pickPerson(ev) {
        this.state.person = parseInt(ev.target.value);
    }

    dialog(name, context) {
        return this.actionService.doAction(
            { type: "ir.actions.act_window", name, res_model: "gym.book", views: [[false, "form"]], target: "new", context },
            { onClose: () => this.load() }
        );
    }

    newBooking() {
        const { day, today, branch_id } = this.state.data;
        return this.dialog(_t("New Booking"), { default_branch_id: branch_id, default_day: day < today ? today : day });
    }

    async clickColumn(ev, column) {
        const data = this.state.data;
        if (!data.reception || !column.id || ev.target.closest(".o_gym_item")) {
            return;
        }
        const box = ev.currentTarget.getBoundingClientRect();
        const minute = data.from * 60 + ((ev.clientY - box.top) / HOUR) * 60;
        const at = Math.floor(minute / data.step) * data.step;
        const start = await this.orm.call("gym.branch", "board_time", [[data.branch_id], data.day, at]);
        if (!start) {
            this.notification.add(_t("That time has passed."), { type: "warning" });
            return;
        }
        return this.dialog(_t("New Booking"), {
            default_branch_id: data.branch_id, default_day: data.day, default_staff_id: column.id, default_start: start,
        });
    }

    openItem(item) {
        return this.actionService.doAction({
            type: "ir.actions.act_window", res_model: item.class_id ? "gym.class" : "gym.booking", res_id: item.class_id || item.booking_id, views: [[false, "form"]], target: "current",
        });
    }

    async openList(kind) {
        const { day, branch_id } = this.state.data;
        this.actionService.doAction(await this.orm.call("gym.board", "open_list", [kind, day, branch_id]));
    }

    async starter() {
        await this.orm.call("gym.board", "load_starter", []);
        this.notification.add(_t("Added. Set your prices next."), { type: "success" });
        return this.actionService.doAction("scidecs_gym.action_gym_membership_plan");
    }

    addStaff() {
        return this.actionService.doAction("scidecs_gym.action_gym_staff");
    }
}

if (!owl.useProps) {
    GymBoard.props = ["*"];
}

registry.category("actions").add("scidecs_gym.board", GymBoard);
