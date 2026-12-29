# -*- coding: utf-8 -*-
import secrets
from datetime import timedelta
from urllib.parse import quote

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from . import code128, compat
from .gym_staff import GENDERS

MANAGER = "scidecs_gym.group_gym_manager"
RECEPTION = "scidecs_gym.group_gym_reception"
# What a trainer may note about the people they train.
TRAINER_FIELDS = {"goal", "goal_weight", "goal_fat", "goal_date", "health_heart", "health_chest", "health_dizzy", "health_joint", "health_medicine", "health_pregnant",
                  "health_notes", "emergency_name", "emergency_phone", "measure_ids"}


class GymTag(models.Model):
    _name = "gym.tag"
    _description = "Member Tag"
    _order = "name"

    name = fields.Char(required=True)
    color = fields.Integer()
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)


class GymFamily(models.Model):
    """People who share a payer, credit or packages: a family, friends or a company."""
    _name = "gym.family"
    _description = "Family or Group"
    _order = "name"
    _check_company_auto = True

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)
    kind = fields.Selection([("family", "Family"), ("friends", "Friends"), ("corporate", "Company")], required=True,
                            default="family")
    payer_id = fields.Many2one("gym.member", string="Payer", required=True, ondelete="restrict", check_company=True)
    member_ids = fields.One2many("gym.member", "family_id", string="Members")
    share_credit = fields.Boolean(string="Members Use the Payer's Credit", default=True)
    share_packages = fields.Boolean(string="Members Use Each Other's Packages", default=True)
    discount = fields.Float(string="Group Discount (%)")

    @api.constrains("discount", "payer_id", "member_ids")
    def _check_family(self):
        for family in self:
            if not 0 <= family.discount <= 100:
                raise ValidationError(self.env._("Percentages go from 0 to 100."))

    @api.model_create_multi
    def create(self, vals_list):
        families = super().create(vals_list)
        families._add_payer()
        return families

    def write(self, vals):
        res = super().write(vals)
        if "payer_id" in vals:
            self._add_payer()
        return res

    def _add_payer(self):
        for family in self:
            if family.payer_id.family_id != family:
                family.payer_id.family_id = family


class GymMember(models.Model):
    _name = "gym.member"
    _description = "Member"
    _inherit = ["mail.thread", "mail.activity.mixin", "image.mixin"]
    _order = "name"
    _rec_names_search = ["name", "phone", "email"]
    _check_company_auto = True

    name = fields.Char(required=True, index="trigram", tracking=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    partner_id = fields.Many2one("res.partner", string="Contact", readonly=True, copy=False, ondelete="restrict", index=True)
    phone = fields.Char(index=True)
    email = fields.Char()
    gender = fields.Selection(GENDERS)
    birthday = fields.Date()
    anniversary = fields.Date()
    branch_id = fields.Many2one("gym.branch", string="Usual Branch", check_company=True)
    tag_ids = fields.Many2many("gym.tag", string="Tags", check_company=True)
    staff_id = fields.Many2one("gym.staff", string="Trainer", check_company=True)
    prefer_gender = fields.Selection([("female", "Female"), ("male", "Male")], string="Trainer Preference")
    card_code = fields.Char(string="Card Number", copy=False, index=True, default=lambda self: self._new_card())
    blocked = fields.Boolean(string="No Entry", tracking=True, groups="scidecs_gym.group_gym_reception", help="Entry is refused until a manager lifts it.")
    blocked_why = fields.Char(string="Why No Entry", groups="scidecs_gym.group_gym_reception")
    # Health questions before training
    health_heart = fields.Boolean(string="Heart Condition or High Blood Pressure")
    health_chest = fields.Boolean(string="Chest Pain During Activity")
    health_dizzy = fields.Boolean(string="Dizziness or Fainting")
    health_joint = fields.Boolean(string="Bone, Joint or Back Problem")
    health_medicine = fields.Boolean(string="Takes Regular Medicine")
    health_pregnant = fields.Boolean(string="Pregnant or Recently Gave Birth")
    health_notes = fields.Char(string="Health Notes", help="Shown to trainers on every session.")
    health_alert = fields.Char(string="Health", compute="_compute_health_alert")
    emergency_name = fields.Char(string="Emergency Contact")
    emergency_phone = fields.Char(string="Emergency Phone")
    waiver_date = fields.Date(string="Waiver Signed On", tracking=True)
    waiver_signature = fields.Binary(string="Signature", copy=False, attachment=True)
    # Goal
    goal = fields.Selection([("lose", "Lose Weight"), ("muscle", "Build Muscle"), ("fit", "Get Fitter"), ("health", "Recover or Stay Healthy"),
                             ("sport", "Train for a Sport")], string="Goal")
    goal_weight = fields.Float(string="Weight Goal (kg)")
    goal_fat = fields.Float(string="Body Fat Goal (%)")
    goal_date = fields.Date(string="Reach It By")
    marketing_ok = fields.Boolean(string="Agreed to Messages")
    source = fields.Selection([("walk_in", "Walk-in"), ("referral", "Friend or Family"), ("google", "Google"),
                               ("social", "Social Media"), ("event", "Event"), ("other", "Other")], string="Found Us Through")
    referred_by_id = fields.Many2one("gym.member", string="Sent By", check_company=True)
    referral_paid = fields.Boolean(readonly=True, copy=False)
    family_id = fields.Many2one("gym.family", string="Family or Group", check_company=True, ondelete="set null", index=True)
    pay_later_limit = fields.Monetary(string="May Owe Up To", tracking=True,
                                      help="Reception can finish a bill with this much unpaid. 0: everything is paid at once.")
    measure_ids = fields.One2many("gym.measure", "member_id", string="Measurements")
    workout_ids = fields.One2many("gym.workout", "member_id", string="Workout Plans")
    diet_ids = fields.One2many("gym.diet", "member_id", string="Food Plans")
    entry_ids = fields.One2many("gym.entry", "member_id", string="Entries")
    class_booking_ids = fields.One2many("gym.class.booking", "member_id", string="Classes")
    booking_ids = fields.One2many("gym.booking", "member_id", string="Bookings")
    line_ids = fields.One2many("gym.booking.line", "member_id", string="Booked Sessions")
    bill_ids = fields.One2many("gym.bill", "member_id", string="Bills", groups="scidecs_gym.group_gym_reception")
    package_ids = fields.One2many("gym.member.package", "member_id", string="Packages")
    membership_ids = fields.One2many("gym.membership", "member_id", string="Memberships")
    covered_ids = fields.Many2many("gym.membership", "gym_membership_cover_rel", "member_id", "membership_id", string="Covered By", readonly=True)
    credit_ids = fields.One2many("gym.credit", "member_id", string="Credit Entries")

    entry_count = fields.Integer(string="Visits", compute="_compute_entries", store=True)
    last_entry = fields.Datetime(string="Last Seen", compute="_compute_entries", store=True)
    member_since = fields.Date(compute="_compute_member_until", store=True)
    member_until = fields.Date(string="Member Until", compute="_compute_member_until", store=True)
    status = fields.Selection([("none", "No Membership"), ("next", "Starts Later"), ("active", "Active"), ("frozen", "Frozen"), ("ended", "Ended")],
                              compute="_compute_status")
    late_days = fields.Integer(string="Payment Overdue (days)", compute="_compute_late_days")
    visit_count = fields.Integer(string="Sessions", compute="_compute_visits", store=True)
    first_visit = fields.Datetime(string="First Session", compute="_compute_visits", store=True)
    last_visit = fields.Datetime(string="Last Session", compute="_compute_visits", store=True)
    no_show_count = fields.Integer(string="No-shows", compute="_compute_visits", store=True)
    due_date = fields.Date(string="Due Again", compute="_compute_visits", store=True)
    spent = fields.Monetary(string="Spent", compute="_compute_spent")
    owes = fields.Monetary(string="Owes", compute="_compute_spent")
    credit_paid = fields.Monetary(string="Paid Credit", compute="_compute_credit")
    credit_bonus = fields.Monetary(string="Bonus Credit", compute="_compute_credit")
    credit_total = fields.Monetary(string="Credit", compute="_compute_credit")
    duplicate_count = fields.Integer(compute="_compute_duplicate_count")
    membership_id = fields.Many2one("gym.membership", string="Membership", compute="_compute_membership_id")
    is_manager = fields.Boolean(compute="_compute_is_manager")

    # ------------------------------------------------------------------ the contact behind the member
    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self._check_manager_fields(vals)
        members = super().create(vals_list)
        for member in members.sudo().filtered(lambda c: not c.partner_id):
            member.partner_id = self.env["res.partner"].sudo().create({
                "name": member.name, "phone": member.phone, "email": member.email, "company_id": member.company_id.id})
        return members

    @api.model
    def _check_manager_fields(self, vals):
        if (vals.get("blocked") or vals.get("blocked_why") or vals.get("pay_later_limit")) and not self.env.su and not self.env.user.has_group(MANAGER):
            raise AccessError(self.env._("Only gym managers can stop entry or let a member pay later."))

    def write(self, vals):
        if not self.env.su and not self.env.user.has_group(MANAGER):
            if {"blocked", "blocked_why", "pay_later_limit"} & set(vals):
                raise AccessError(self.env._("Only gym managers can stop entry or let a member pay later."))
            if not self.env.user.has_group(RECEPTION) and set(vals) - TRAINER_FIELDS - {"message_follower_ids", "message_ids", "activity_ids"}:
                raise AccessError(self.env._("Trainers can change goals, health notes and measurements. Ask reception for the rest."))
        res = super().write(vals)
        same = {k: vals[k] for k in ("name", "phone", "email") if k in vals}
        if same:
            self.sudo().partner_id.write(same)
        return res

    @api.ondelete(at_uninstall=False)
    def _unlink_except_used(self):
        for member in self.sudo():
            if member.booking_ids or member.credit_ids or member.package_ids or member.membership_ids or member.entry_ids or self.env["gym.bill"].sudo().search_count(
                    [("member_id", "=", member.id)]):
                raise UserError(self.env._("%s has visits, bills or credit. Archive the member instead.", member.name))

    @api.model
    def _new_card(self):
        return "%010d" % secrets.randbelow(10 ** 10)

    compat.sql_constraints(locals(), ("card_uniq", "unique(card_code, company_id)", "Another member has this card number."))

    @api.depends("health_heart", "health_chest", "health_dizzy", "health_joint", "health_medicine", "health_pregnant", "health_notes")
    def _compute_health_alert(self):
        names = [n for n in self._fields if n.startswith("health_") and self._fields[n].type == "boolean"]
        for member in self:
            said = [self._fields[n]._description_string(self.env) for n in names if member[n]]
            member.health_alert = ", ".join(filter(None, said + [member.health_notes])) or False

    # ------------------------------------------------------------------ numbers
    @api.depends("entry_ids.time_in")
    def _compute_entries(self):
        for member in self:
            member.entry_count = len(member.entry_ids)
            member.last_entry = max(member.entry_ids.mapped("time_in"), default=False)

    @api.depends("membership_ids.date_from", "membership_ids.date_to", "membership_ids.cancelled", "membership_ids.plan_id",
                 "covered_ids.date_from", "covered_ids.date_to", "covered_ids.cancelled")
    def _compute_member_until(self):
        for member in self:
            mine = (member.membership_ids | member.covered_ids).filtered(lambda m: not m.cancelled and m.plan_id.counts)
            member.member_since = min(mine.mapped("date_from"), default=False)
            member.member_until = max(mine.mapped("date_to"), default=False)

    def _compute_status(self):
        for member in self:
            now, day = member._membership(), member._day()
            later = member.sudo().membership_ids.filtered(lambda m: not m.cancelled and m.date_from > day)
            member.status = ("frozen" if now._frozen_on(day) else "active") if now else "next" if later else "ended" if member.member_until else "none"

    def _day(self):
        return (self.branch_id or self.env["gym.branch"].sudo()._get(self.company_id))._today()

    def _compute_late_days(self):
        for member in self:
            member.late_days = member._late_days()

    def _late_days(self):
        """How long the oldest open payment of this person is overdue."""
        self.ensure_one()
        day = self._day()
        bills = self.env["gym.bill"].sudo().search([("member_id", "=", self._origin.id or 0), ("state", "=", "done"), ("balance", ">", 0)])
        # A company that pays for its people gets its invoice, and nobody is stopped at the door for it.
        payer = self.sudo().family_id
        bills -= bills.filtered(lambda b: payer.kind == "corporate" and b.partner_id == payer.payer_id.partner_id != self.sudo().partner_id)
        due = [i.date for b in bills for i in b.instalment_ids if i.open > 0] + [
            b.branch_id._local(b.visit_at).date() for b in bills if not b.instalment_ids]
        return max([(day - d).days for d in due] + [0])

    @api.depends("line_ids.state", "line_ids.start", "line_ids.service_id", "bill_ids.state", "bill_ids.visit_at", "bill_ids.booking_id", "bill_ids.line_ids.service_id")
    def _compute_visits(self):
        for member in self:
            done = member.line_ids.filtered(lambda l: l.state == "done")
            # Walk-ins are billed without a booking and count as a visit when a service was done.
            walk_ins = member.bill_ids.filtered(lambda b: b.state == "done" and not b.booking_id and b.line_ids.service_id)
            moments = done.mapped("start") + walk_ins.mapped("visit_at")
            member.visit_count = len(done.booking_id) + len(walk_ins)
            member.first_visit = min(moments, default=False)
            member.last_visit = max(moments, default=False)
            member.no_show_count = len(member.line_ids.filtered(lambda l: l.state == "no_show").booking_id)
            latest = {}
            for service, moment in [(l.service_id, l.start) for l in done] + [(l.service_id, b.visit_at) for b in walk_ins for l in b.line_ids]:
                if service.repeat_days:
                    due = moment.date() + timedelta(days=service.repeat_days)
                    latest[service] = max(due, latest.get(service, due))
            member.due_date = min(latest.values(), default=False)

    def _compute_spent(self):
        bills = self.env["gym.bill"].sudo().search([("member_id", "in", self.ids), ("state", "=", "done")])
        for member in self:
            mine = bills.filtered(lambda b: b.member_id == member)
            member.spent = sum(mine.mapped("amount_total"))
            member.owes = sum(mine.mapped("balance"))

    def _compute_credit(self):
        for member in self:
            lots = member._credit_owner().sudo()._open_lots()
            member.credit_paid = sum(lots.filtered(lambda l: l.kind == "paid").mapped("left"))
            member.credit_bonus = sum(lots.filtered(lambda l: l.kind == "bonus").mapped("left"))
            member.credit_total = member.credit_paid + member.credit_bonus

    @api.depends("phone")
    def _compute_duplicate_count(self):
        for member in self:
            digits = "".join(c for c in member.phone or "" if c.isdigit())[-10:]
            member.duplicate_count = self.search_count([
                ("phone", "=", member.phone), ("company_id", "=", member.company_id.id),
                ("id", "!=", member._origin.id or 0)]) if len(digits) >= 6 else 0

    @api.depends_context("uid")
    def _compute_is_manager(self):
        self.is_manager = self.env.user.has_group("scidecs_gym.group_gym_manager")

    def _compute_membership_id(self):
        for member in self:
            member.membership_id = member._membership()

    # ------------------------------------------------------------------ family sharing
    def _credit_owner(self):
        """Whose credit this member spends: the payer's when the family shares it."""
        self.ensure_one()
        family = self.sudo().family_id
        return family.payer_id.with_env(self.env) if family.active and family.share_credit else self

    def _open_lots(self):
        self.ensure_one()
        today = (self.branch_id or self.env["gym.branch"].sudo()._get(self.company_id))._today()
        return self.credit_ids.filtered(lambda l: l.left > 0 and (not l.expiry or l.expiry >= today)).sorted(
            lambda l: (l.expiry or fields.Date.to_date("9999-12-31"), l.id))

    def _memberships(self, day=None):
        """Every membership or pass that runs on a day, the most useful one first."""
        self.ensure_one()
        day = day or self._day()
        found = (self.sudo().membership_ids | self.sudo().covered_ids).filtered(lambda m: not m.cancelled and m.date_from <= day <= m.date_to)
        return found.sorted(lambda m: (bool(m._frozen_on(day)), not m.plan_id.counts, -m.plan_id.service_discount, -m.date_to.toordinal())).with_env(self.env)

    def _membership(self, day=None):
        return self._memberships(day)[:1]

    def _package_people(self):
        self.ensure_one()
        family = self.sudo().family_id
        return family.member_ids if family.active and family.share_packages else self.sudo()

    def _package_lines(self, service=None, day=None):
        """Open package sessions this member may use, the ones that end first in front."""
        self.ensure_one()
        day = day or (self.branch_id or self.env["gym.branch"].sudo()._get(self.company_id))._today()
        lines = self._package_people().package_ids.filtered(
            lambda p: p._usable(day) and (p.member_id == self or p.package_id.shareable)).line_ids
        lines = lines.filtered(lambda l: l.left > 0 and (not service or service in l.service_ids))
        return lines.sorted(lambda l: (l.member_package_id.member_id != self, l.member_package_id.expiry
                                       or fields.Date.to_date("9999-12-31"), l.id))

    # ------------------------------------------------------------------ buttons
    def _open(self, name, model, domain, **context):
        return {"type": "ir.actions.act_window", "name": name, "res_model": model, "view_mode": "list,form",
                "domain": domain, "context": context}

    def action_view_visits(self):
        return self._open(self.env._("Sessions"), "gym.booking", [("member_id", "=", self.id)], default_member_id=self.id)

    def action_view_entries(self):
        return self._open(self.env._("Entries"), "gym.entry", [("member_id", "=", self.id)], create=False)

    def action_view_measures(self):
        act = self._open(self.env._("Progress of %s", self.name), "gym.measure", [("member_id", "=", self.id)], default_member_id=self.id)
        return dict(act, view_mode="graph,list,form")

    def action_view_classes(self):
        return self._open(self.env._("Classes"), "gym.class.booking", [("member_id", "=", self.id)], create=False)

    def action_join(self):
        """Sell a membership to this person."""
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Join or Renew"), "res_model": "gym.join", "view_mode": "form", "target": "new",
                "context": {"default_member_id": self.id, "default_plan_id": (self._membership() or self.membership_ids[:1]).plan_id.id}}

    def action_book_class(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Book a Class"), "res_model": "gym.class.book", "view_mode": "form", "target": "new",
                "context": {"default_member_id": self.id}}

    @api.onchange("waiver_signature")
    def _onchange_waiver_signature(self):
        if self.waiver_signature and not self.waiver_date:
            self.waiver_date = compat.today(self)

    def action_card(self):
        return self.env.ref("scidecs_gym.report_card").report_action(self)

    def action_new_number(self):
        """A lost card stops working as soon as the number changes."""
        for member in self:
            member.card_code = self._new_card()
            member.message_post(body=self.env._("New card number. The old card no longer works."))

    def action_view_bills(self):
        return self._open(self.env._("Bills"), "gym.bill", [("member_id", "=", self.id)], default_member_id=self.id)

    def action_view_credit(self):
        return self._open(self.env._("Credit"), "gym.credit", [("member_id", "=", self._credit_owner().id)], create=False)

    def action_view_duplicates(self):
        return self._open(self.env._("Same Phone Number"), "gym.member", [("phone", "=", self.phone)])

    def action_book(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("New Booking"), "res_model": "gym.book",
                "view_mode": "form", "target": "new", "context": {"default_member_id": self.id}}

    def action_topup(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Add Credit"), "res_model": "gym.topup",
                "view_mode": "form", "target": "new", "context": {"default_member_id": self._credit_owner().id}}

    def action_new_bill(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("New Bill"), "res_model": "gym.bill",
                "view_mode": "form", "context": {"default_member_id": self.id}}

    def _barcode(self):
        """Drawn here, because Odoo's own barcode needs a drawing package that some servers lack."""
        return code128.picture(self.card_code or "")

    def action_whatsapp(self):
        """Open WhatsApp with this number. Nothing is sent by Odoo."""
        self.ensure_one()
        return self._whatsapp(self.env._("Hello %s,", self.name))

    def _whatsapp(self, text):
        digits = "".join(c for c in self.phone or "" if c.isdigit())
        if len(digits) < 8:
            raise UserError(self.env._("Enter the phone number of %s with its country code first.", self.name))
        if not (self.phone or "").strip().startswith(("+", "00")) and len(digits) == 10:
            digits = str(self.company_id.country_id.phone_code or "") + digits
        return {"type": "ir.actions.act_url", "target": "new",
                "url": "https://wa.me/%s?text=%s" % (digits[2:] if digits.startswith("00") else digits, quote(text))}
