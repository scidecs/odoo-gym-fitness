/** @odoo-module **/
// Written for OWL 2 (Odoo 17 to 19) and OWL 3 (Odoo 20): plain hooks, no static props on OWL 3, "this." in templates.
import * as owl from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { _t } from "@web/core/l10n/translation";

const reactive = owl.proxy || owl.useState;

export class GymDesk extends owl.Component {
    static template = "scidecs_gym.Desk";

    setup() {
        this.orm = useService("orm");
        this.actionService = useService("action");
        this.notification = useService("notification");
        this.state = reactive({ data: null, text: "", people: [], searched: false, guest: "" });
        owl.onWillStart(() => this.load());
        owl.onMounted(() => {
            this.focus();
            this.timer = setInterval(() => {
                if (!document.hidden && !document.querySelector(".modal")) {
                    this.load();
                }
            }, 60000);
        });
        owl.onWillUnmount(() => {
            clearInterval(this.timer);
            clearTimeout(this.wait);
        });
    }

    // A card scanner types into the field that has the focus.
    focus() {
        const box = document.querySelector(".o_gym_desk input[type=search]");
        if (box) {
            box.focus();
        }
    }

    async load(branch) {
        const data = this.state.data || {};
        this.state.data = await this.orm.call("gym.desk", "get_data", [branch || data.branch_id || false]);
    }

    pickBranch(ev) {
        this.clear();
        return this.load(parseInt(ev.target.value));
    }

    type(ev) {
        this.state.text = ev.target.value;
        clearTimeout(this.wait);
        this.wait = setTimeout(() => this.find(false), 300);
    }

    key(ev) {
        if (ev.key === "Enter") {
            clearTimeout(this.wait);
            this.state.text = ev.target.value;
            this.find(true);
        }
    }

    async find(enter) {
        const text = this.state.text.trim();
        if (text.length < 2) {
            this.state.people = [];
            this.state.searched = false;
            return;
        }
        const people = await this.orm.call("gym.desk", "find", [text, this.state.data.branch_id]);
        if (text !== this.state.text.trim()) {
            return;
        }
        this.state.people = people;
        this.state.searched = true;
        // A scanned card of someone who may come in opens the door without another click.
        if (enter && /^\d{10}$/.test(text) && people.length === 1 && people[0].ok && !people[0].inside) {
            await this.letIn(people[0]);
            this.state.text = "";
        }
    }

    clear() {
        this.state.text = "";
        this.state.people = [];
        this.state.searched = false;
        this.focus();
    }

    async show(id) {
        this.state.people = [await this.orm.call("gym.desk", "card", [id, this.state.data.branch_id])];
        this.state.searched = true;
    }

    replace(card) {
        this.state.people = this.state.people.map((p) => (p.id === card.id ? card : p));
    }

    async letIn(person, force) {
        this.replace(await this.orm.call("gym.desk", "let_in", [person.id, this.state.data.branch_id, "", Boolean(force)]));
        this.notification.add(_t("%s is in.", person.name), { type: "success" });
        await this.load();
    }

    setGuest(ev) {
        this.state.guest = ev.target.value;
    }

    async bringGuest(person) {
        if (!this.state.guest.trim()) {
            this.notification.add(_t("Type the name of the guest."), { type: "warning" });
            return;
        }
        this.replace(await this.orm.call("gym.desk", "let_in", [person.id, this.state.data.branch_id, this.state.guest, false]));
        this.state.guest = "";
        await this.load();
    }

    async leave(entry, person) {
        await this.orm.call("gym.desk", "leave", [entry]);
        await this.load();
        if (person) {
            await this.show(person.id);
        }
    }

    async came(person, booking) {
        this.replace(await this.orm.call("gym.desk", "came", [booking.id, person.id, this.state.data.branch_id]));
        await this.load();
    }

    async fix(person) {
        const action = await this.orm.call("gym.desk", "fix", [person.id, person.fix, this.state.data.branch_id]);
        const again = async () => {
            await this.show(person.id);
            await this.load();
        };
        return action ? this.actionService.doAction(action, { onClose: again }) : again();
    }

    fixLabel(person) {
        return { pay: _t("Take Payment"), unfreeze: _t("End Freeze"), renew: _t("Join or Renew"), pass: _t("Sell a Day Pass") }[person.fix] || "";
    }

    window(name, model, context) {
        return this.actionService.doAction(
            { type: "ir.actions.act_window", name, res_model: model, views: [[false, "form"]], target: "new", context: context || {} },
            { onClose: () => this.load() }
        );
    }

    join() {
        return this.window(_t("Join or Renew"), "gym.join", { default_branch_id: this.state.data.branch_id });
    }

    enquiry() {
        return this.actionService.doAction({
            type: "ir.actions.act_window", name: _t("New Enquiry"), res_model: "gym.lead", views: [[false, "form"]], target: "current",
            context: { default_branch_id: this.state.data.branch_id },
        });
    }

    book() {
        return this.window(_t("New Booking"), "gym.book", { default_branch_id: this.state.data.branch_id });
    }

    open(model, id) {
        return this.actionService.doAction({ type: "ir.actions.act_window", res_model: model, res_id: id, views: [[false, "form"]], target: "current" });
    }

    async openList(key) {
        return this.actionService.doAction(await this.orm.call("gym.desk", "open_list", [key, this.state.data.branch_id]));
    }

    async starter() {
        await this.orm.call("gym.board", "load_starter", []);
        this.notification.add(_t("Added. Set your prices next."), { type: "success" });
        return this.actionService.doAction("scidecs_gym.action_gym_membership_plan");
    }
}

if (!owl.useProps) {
    GymDesk.props = ["*"];
}

registry.category("actions").add("scidecs_gym.desk", GymDesk);
