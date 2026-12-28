# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from . import compat

MANAGER = "scidecs_gym.group_gym_manager"
RECEPTION = "scidecs_gym.group_gym_reception"
STAY = timedelta(hours=4)  # Nobody presses "leave" every time, so a visit counts as over after this.


class GymEntry(models.Model):
    """Someone came in."""
    _name = "gym.entry"
    _description = "Entry"
    _order = "time_in desc, id desc"
    _check_company_auto = True

    member_id = fields.Many2one("gym.member", required=True, readonly=True, index=True, ondelete="restrict", check_company=True)
    guest = fields.Char(string="Guest Name", readonly=True, help="Someone the member brought along.")
    branch_id = fields.Many2one("gym.branch", required=True, readonly=True, index=True, check_company=True)
    company_id = fields.Many2one(related="branch_id.company_id", store=True, index=True)
    membership_id = fields.Many2one("gym.membership", readonly=True, index=True, ondelete="set null")
    plan_id = fields.Many2one(related="membership_id.plan_id", store=True)
    time_in = fields.Datetime(string="In", required=True, readonly=True, index=True)
    time_out = fields.Datetime(string="Out", readonly=True)
    day = fields.Date(required=True, readonly=True, index=True)
    hour = fields.Selection([("%02d" % h, "%02d:00" % h) for h in range(24)], readonly=True, string="Hour of the Day")
    exception = fields.Char(string="Let In Although", readonly=True)

    @api.depends("member_id", "guest", "day")
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = "%s, %s" % (rec.guest or rec.member_id.name, rec.day)

    def action_out(self):
        self.filtered(lambda e: not e.time_out).sudo().write({"time_out": self.env["gym.branch"]._now()})

    @api.ondelete(at_uninstall=False)
    def _unlink_manager(self):
        if not self.env.su and not self.env.user.has_group(MANAGER):
            raise AccessError(self.env._("Only gym managers can delete an entry."))


class GymMember(models.Model):
    _inherit = "gym.member"

    def _inside(self, branch):
        self.ensure_one()
        return self.env["gym.entry"].sudo().search([("member_id", "=", self.id), ("branch_id", "=", branch.id), ("guest", "=", False), ("time_out", "=", False),
                                                    ("time_in", ">", branch._now() - STAY)], limit=1)

    def _may_enter(self, branch):
        """{"ok", "why", "fix", "membership"}: may this person come in now, and if not, what puts it right?"""
        self.ensure_one()
        member, no = self.sudo(), self.env["gym.membership"]
        local = branch._local(branch._now())
        day = local.date()

        def refuse(why, fix, membership=no):
            return {"ok": False, "why": why, "fix": fix, "membership": membership}

        if not member.active or member.blocked:
            return refuse(member.blocked_why or self.env._("Entry was stopped by a manager"), "manager")
        late = max(p._late_days() for p in member | member._memberships(day).sudo().member_id)
        if late > branch.block_days:
            return refuse(self.env._("Payment is %s days overdue", late), "pay")
        first = None
        for membership in member._memberships(day):
            plan = membership.plan_id
            if membership._frozen_on(day):
                answer = refuse(self.env._("The membership is frozen"), "unfreeze", membership)
            elif plan.branch_ids and branch not in plan.branch_ids:
                answer = refuse(self.env._("%s is not valid at this branch", plan.name), "pass", membership)
            elif not plan._open_on(local):
                answer = refuse(self.env._("%s is not valid at this day or time", plan.name), "pass", membership)
            elif plan.visit_limit and not membership._entries().filtered(lambda e: e.day == day and e.member_id == member and not e.guest) \
                    and membership._visits(day) >= plan.visit_limit:
                answer = refuse(self.env._("All %s visits are used", plan.visit_limit), "renew", membership)
            else:
                return {"ok": True, "why": "", "fix": "", "membership": membership}
            first = first or answer
        if first:
            return first
        later = member.membership_ids.filtered(lambda m: not m.cancelled and m.date_from > day).sorted("date_from")[:1]
        if later:
            return refuse(self.env._("The membership starts on %s", fields.Date.to_string(later.date_from)), "pass", later)
        ended = member.membership_ids.filtered(lambda m: not m.cancelled or m.cancelled_on).sorted("date_to")[-1:]
        return refuse(self.env._("The membership ended on %s", fields.Date.to_string(ended.date_to)) if ended else self.env._("No membership yet"), "renew", ended)

    def _enter(self, branch, guest="", force=False):
        """Record a visit. ``force`` lets someone in who would be refused, and keeps the reason."""
        self.ensure_one()
        if not self.env.su and not self.env.user.has_group(RECEPTION):
            raise AccessError(self.env._("Only reception can let people in."))
        # Two scans of the same card at once must not use two visits or two guest passes.
        self.env.cr.execute("UPDATE gym_member SET write_date = write_date WHERE id = %s", [self.id])
        answer = self._may_enter(branch)
        membership = answer["membership"]
        if not answer["ok"] and not force:
            raise UserError("%s: %s." % (self.name, answer["why"]))
        if guest:
            left = membership.plan_id.guest_passes - len(membership._entries().filtered("guest")) if answer["ok"] else 0
            if left <= 0 and not force:
                raise UserError(self.env._("%s has no guest passes left. Sell a day pass instead.", self.name))
        elif self._inside(branch):
            raise UserError(self.env._("%s is already inside.", self.name))
        now = branch._now()
        local = branch._local(now)
        return self.env["gym.entry"].sudo().create({
            "member_id": self.id, "guest": guest or False, "branch_id": branch.id, "membership_id": membership.id if answer["ok"] else False, "time_in": now,
            "day": local.date(), "hour": "%02d" % local.hour, "exception": (answer["why"] or self.env._("No guest passes left")) if force and (guest or not answer["ok"]) else False})


class GymDesk(models.AbstractModel):
    """Data for the front desk, the first screen of the app."""
    _name = "gym.desk"
    _description = "Front Desk"

    @api.model
    def _branch(self, branch_id=False):
        branches = self.env["gym.branch"].search([("company_id", "=", self.env.company.id)])
        return branches, branches.filtered(lambda b: b.id == branch_id) or branches[:1]

    @api.model
    def get_data(self, branch_id=False):
        reception = self.env.user.has_group(RECEPTION)
        branches, branch = self._branch(branch_id)
        if not branch:
            return {"empty": True}
        now, day = branch._now(), branch._today()
        start, end = branch._day_bounds(day)
        Entry, Membership, Member = self.env["gym.entry"], self.env["gym.membership"], self.env["gym.member"]
        inside = Entry.search([("branch_id", "=", branch.id), ("time_out", "=", False), ("time_in", ">", now - STAY)]) if reception else Entry
        lessons = self.env["gym.class"].search([("branch_id", "=", branch.id), ("state", "!=", "cancelled"), ("start", ">=", start), ("start", "<", end)])
        if not reception:
            lessons = lessons.filtered(lambda c: c.staff_id.user_id == self.env.user)
        stats = []
        if reception:
            stats = [{"key": key, "label": label, "count": count} for key, label, count in (
                ("inside", self.env._("inside now"), len(inside)),
                ("today", self.env._("visits today"), Entry.search_count([("branch_id", "=", branch.id), ("day", "=", day)])),
                ("ending", self.env._("ending in 7 days"), Membership.search_count(self._domain("ending", branch))),
                ("due", self.env._("payments due"), self.env["gym.instalment"].search_count(self._domain("due", branch))),
                ("risk", self.env._("not seen lately"), Member.search_count(self._domain("risk", branch))),
                ("leads", self.env._("follow-ups"), self.env["gym.lead"].search_count(self._domain("leads", branch))))]
        return {
            "empty": False, "reception": reception, "manager": self.env.user.has_group(MANAGER), "branch_id": branch.id,
            "branches": [{"id": b.id, "name": b.name} for b in branches], "stats": stats,
            "has_plans": bool(self.env["gym.membership.plan"].search_count([], limit=1)),
            "inside": [{"id": e.id, "member_id": e.member_id.id, "name": e.guest or e.member_id.name, "guest": bool(e.guest), "since": branch._local(e.time_in).strftime("%H:%M"),
                        "plan": e.plan_id.name or ""} for e in inside[:60]],
            "classes": [{"id": c.id, "clock": branch._local(c.start).strftime("%H:%M"), "name": c.service_id.name, "trainer": c.staff_id.name or self.env._("Nobody yet"),
                         "missing": not c.staff_id, "room": c.room_id.name or "", "taken": c.taken, "capacity": c.capacity, "waiting": c.waiting, "done": c.state == "done",
                         "past": c.end < now} for c in lessons]}

    @api.model
    def _domain(self, key, branch):
        day = branch._today()
        soon = fields.Date.to_string(day + timedelta(days=7))
        today = fields.Date.to_string(day)
        if key == "inside":
            return [("branch_id", "=", branch.id), ("time_out", "=", False), ("time_in", ">", fields.Datetime.to_string(branch._now() - STAY))]
        if key == "today":
            return [("branch_id", "=", branch.id), ("day", "=", today)]
        if key == "ending":
            return [("cancelled", "=", False), ("cancelled_on", "=", False), ("renewed", "=", False), ("plan_id.counts", "=", True), ("date_from", "<=", today), ("date_to", ">=", today),
                    ("date_to", "<=", soon), ("branch_id", "=", branch.id)]
        if key == "due":
            return [("open", ">", 0), ("date", "<=", today), ("branch_id", "=", branch.id)]
        if key == "risk":
            since = fields.Datetime.to_string(branch._now() - timedelta(days=branch.risk_days))
            return [("member_until", ">=", today), ("member_since", "<=", fields.Date.to_string(day - timedelta(days=branch.risk_days))),
                    "|", ("last_entry", "=", False), ("last_entry", "<", since), "|", ("branch_id", "=", branch.id), ("branch_id", "=", False)]
        return [("state", "in", ("new", "trial")), ("follow_up", "<=", today), ("branch_id", "=", branch.id)]

    @api.model
    def open_list(self, key, branch_id):
        branch = self.env["gym.branch"].browse(branch_id)
        model, name = {"inside": ("gym.entry", self.env._("Inside Now")), "today": ("gym.entry", self.env._("Visits Today")), "ending": ("gym.membership", self.env._("Ending Soon")),
                       "due": ("gym.instalment", self.env._("Payments Due")), "risk": ("gym.member", self.env._("Not Seen Lately")), "leads": ("gym.lead", self.env._("Follow-ups"))}[key]
        return {"type": "ir.actions.act_window", "name": name, "res_model": model, "views": [[False, "list"], [False, "form"]], "domain": self._domain(key, branch)}

    # ------------------------------------------------------------------ one person at the desk
    @api.model
    def find(self, text, branch_id):
        """A scanned card gives one person, typed text up to eight."""
        text = (text or "").strip()
        if len(text) < 2:
            return []
        Member = self.env["gym.member"]
        exact = Member.search([("card_code", "=", text), ("company_id", "=", self.env.company.id)], limit=1)
        found = exact or Member.search([("company_id", "=", self.env.company.id), "|", "|", ("name", "ilike", text), ("phone", "ilike", text), ("email", "ilike", text)], limit=8)
        return [self.card(m.id, branch_id) for m in found]

    @api.model
    def card(self, member_id, branch_id):
        """Everything the desk needs to know about one person."""
        member = self.env["gym.member"].browse(member_id)
        compat.check_access(member, "read")
        branch = self.env["gym.branch"].browse(branch_id)
        answer, inside = member._may_enter(branch), member._inside(branch)
        membership, now = answer["membership"], branch._now()
        plan, notes = membership.plan_id, []
        if membership and answer["ok"]:
            left = (membership.date_to - branch._today()).days
            if plan.visit_limit:
                notes.append(self.env._("%(used)s of %(all)s visits used", used=membership._visits(branch._today()), all=plan.visit_limit))
            if left <= 7 and not membership.renewed and plan.counts:
                notes.append(self.env._("Ends in %s days", left) if left else self.env._("Ends today"))
        late = member._late_days()
        if late and answer["ok"]:
            notes.append(self.env._("Payment is %s days overdue", late))
        if branch.need_waiver and not member.waiver_date:
            notes.append(self.env._("Waiver not signed"))
        if member.birthday and (member.birthday.month, member.birthday.day) == (branch._today().month, branch._today().day):
            notes.append(self.env._("Birthday today"))
        lessons = self.env["gym.class.booking"].search([("member_id", "=", member.id), ("branch_id", "=", branch.id), ("state", "in", ("booked", "attended")),
                                                        ("start", ">", now - timedelta(minutes=30)), ("start", "<", now + timedelta(hours=3))])
        sessions = self.env["gym.booking.line"].search([("member_id", "=", member.id), ("branch_id", "=", branch.id), ("state", "in", ("confirmed", "arrived")),
                                                        ("start", ">", now - timedelta(minutes=30)), ("start", "<", now + timedelta(hours=3))])
        guests = plan.guest_passes - len(membership._entries().filtered("guest")) if answer["ok"] and plan.guest_passes else 0
        return {
            "id": member.id, "name": member.name, "phone": member.phone or "", "image": bool(member.image_128), "ok": answer["ok"], "why": answer["why"], "fix": answer["fix"],
            "membership_id": membership.id, "plan": plan.name or "", "until": fields.Date.to_string(membership.date_to) if membership else "", "notes": notes, "health": member.health_alert or "",
            "inside": inside.id, "since": branch._local(inside.time_in).strftime("%H:%M") if inside else "", "guests": max(guests, 0),
            "classes": [{"id": b.id, "text": "%s, %s" % (branch._local(b.start).strftime("%H:%M"), b.service_id.name), "came": b.state == "attended"} for b in lessons],
            "sessions": [{"id": s.booking_id.id, "text": "%s, %s" % (branch._local(s.start).strftime("%H:%M"), ", ".join(filter(None, [s.service_id.name, s.staff_id.name])))} for s in sessions]}

    @api.model
    def let_in(self, member_id, branch_id, guest="", force=False):
        member, branch = self.env["gym.member"].browse(member_id), self.env["gym.branch"].browse(branch_id)
        compat.check_access(member, "read")
        if force and not self.env.user.has_group(MANAGER):
            raise AccessError(self.env._("Only gym managers can let someone in who would be refused."))
        member._enter(branch, guest=(guest or "").strip(), force=force)
        return self.card(member_id, branch_id)

    @api.model
    def leave(self, entry_id):
        if not self.env.user.has_group(RECEPTION):
            raise AccessError(self.env._("Only reception can do this."))
        self.env["gym.entry"].browse(entry_id).action_out()
        return True

    @api.model
    def came(self, booking_id, member_id, branch_id):
        self.env["gym.class.booking"].browse(booking_id).action_came()
        return self.card(member_id, branch_id)

    @api.model
    def fix(self, member_id, kind, branch_id):
        """The window that puts a refusal right."""
        member = self.env["gym.member"].browse(member_id)
        branch = self.env["gym.branch"].browse(branch_id)
        if kind == "unfreeze":
            member._memberships().filtered(lambda m: m._frozen_on(branch._today())).action_unfreeze()
            return False
        if kind == "pay":
            bill = self.env["gym.bill"].search([("member_id", "=", member.id), ("state", "=", "done"), ("balance", ">", 0)], order="visit_at", limit=1)
            action = bill.action_pay()
        else:
            action = member.action_join()
            if kind == "pass":
                action["context"]["default_plan_id"] = self.env["gym.membership.plan"].search([("kind", "=", "pass"), ("company_id", "=", self.env.company.id)], order="length, price", limit=1).id
        return dict(action, views=[[False, "form"]])
