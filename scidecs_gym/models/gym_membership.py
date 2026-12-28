# -*- coding: utf-8 -*-
import calendar
from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from .gym_offer import DAY_FIELDS
from . import compat

MANAGER = "scidecs_gym.group_gym_manager"
RECEPTION = "scidecs_gym.group_gym_reception"


class GymMembershipPlan(models.Model):
    """What is sold: a yearly or monthly membership, a visit card, a trial or a day pass."""
    _name = "gym.membership.plan"
    _description = "Membership Plan"
    _inherit = ["gym.product.mixin"]
    _order = "sequence, price"
    _check_company_auto = True

    sequence = fields.Integer(default=10)
    description = fields.Text(string="What Is Included")
    kind = fields.Selection([("member", "Membership"), ("pass", "Day Pass or Visit Card"), ("trial", "Trial")], string="Type", required=True, default="member",
                            help="Passes and trials don't change your member numbers.")
    counts = fields.Boolean(compute="_compute_counts", store=True)
    length = fields.Integer(required=True, default=1)
    unit = fields.Selection([("day", "Days"), ("week", "Weeks"), ("month", "Months")], required=True, default="month")
    align = fields.Selection([("join", "From the day of joining"), ("month", "To the end of the month, with a part price for the first month")],
                             string="Runs", required=True, default="join")
    joining_fee = fields.Monetary(help="Added to the first bill of a new member.")
    people = fields.Integer(string="People Covered", default=1, help="2 for a couple, 4 for a family of four.")

    # Entry
    hour_from = fields.Float(string="Entry From", default=0.0)
    hour_to = fields.Float(string="Entry Until", default=24.0)
    on_mon = fields.Boolean(string="Monday", default=True)
    on_tue = fields.Boolean(string="Tuesday", default=True)
    on_wed = fields.Boolean(string="Wednesday", default=True)
    on_thu = fields.Boolean(string="Thursday", default=True)
    on_fri = fields.Boolean(string="Friday", default=True)
    on_sat = fields.Boolean(string="Saturday", default=True)
    on_sun = fields.Boolean(string="Sunday", default=True)
    branch_ids = fields.Many2many("gym.branch", string="Only at These Branches", check_company=True)
    visit_limit = fields.Integer(string="Visits Allowed", help="0: as often as they like.")
    visit_per = fields.Selection([("all", "In Total"), ("week", "Per Week"), ("month", "Per Month")], string="Counted", default="all", required=True)
    guest_passes = fields.Integer(help="Guests a member may bring free of charge while the membership runs.")

    # Classes and extras
    classes = fields.Selection([("all", "All Classes"), ("some", "Chosen Classes"), ("none", "No Classes")], string="Classes Included", required=True, default="all")
    class_ids = fields.Many2many("gym.service", string="Chosen Classes", check_company=True, domain="[('kind', '=', 'class')]")
    class_limit = fields.Integer(string="Classes per Month", help="0: no limit.")
    package_id = fields.Many2one("gym.package", string="Sessions Included", check_company=True)
    service_discount = fields.Float(string="Off Sessions (%)")
    product_discount = fields.Float(string="Off Products (%)")
    bonus = fields.Monetary(string="Credit on Joining")
    bonus_days = fields.Integer(string="Credit Valid For (days)", default=90)

    # Rules
    freeze_days = fields.Integer(string="Freeze Up To (days)", default=30)
    notice_days = fields.Integer(string="Notice Before Cancelling (days)")
    refund = fields.Selection([("none", "Nothing Back"), ("unused", "Value of the Unused Days")], string="On Cancelling", required=True, default="none")
    split_max = fields.Integer(string="Instalments Up To", default=1)
    active_count = fields.Integer(string="Members", compute="_compute_active_count")

    @api.depends("kind")
    def _compute_counts(self):
        for plan in self:
            plan.counts = plan.kind == "member"

    @api.constrains("length", "service_discount", "product_discount", "hour_from", "hour_to", "people", "visit_limit", "class_limit", "freeze_days", "notice_days",
                    "split_max", "guest_passes", "classes", "class_ids", "align", "unit", "joining_fee")
    def _check_plan(self):
        for plan in self:
            if plan.length < 1 or plan.people < 1 or plan.split_max < 1:
                raise ValidationError(self.env._("The length, people covered and instalments of %s must be at least 1.", plan.name))
            if any(not 0 <= v <= 100 for v in (plan.service_discount, plan.product_discount)):
                raise ValidationError(self.env._("Percentages go from 0 to 100."))
            if min(plan.visit_limit, plan.class_limit, plan.freeze_days, plan.notice_days, plan.guest_passes, plan.joining_fee) < 0:
                raise ValidationError(self.env._("Limits and fees of %s can't be negative.", plan.name))
            if not 0 <= plan.hour_from < plan.hour_to <= 24:
                raise ValidationError(self.env._("The entry hours of %s are not right.", plan.name))
            if plan.classes == "some" and not plan.class_ids:
                raise ValidationError(self.env._("Choose the classes included in %s.", plan.name))
            if plan.align == "month" and plan.unit != "month":
                raise ValidationError(self.env._("Only plans counted in months can run to the end of the month."))

    def _compute_active_count(self):
        today = compat.today(self)
        for plan in self:
            plan.active_count = self.env["gym.membership"].search_count([
                ("plan_id", "=", plan.id), ("cancelled", "=", False), ("date_from", "<=", today), ("date_to", ">=", today)])

    def _period(self, start):
        """(last day, part of the price) of a membership that starts on a day."""
        self.ensure_one()
        if self.unit != "month":
            return start + timedelta(days=self.length * (7 if self.unit == "week" else 1) - 1), 1.0
        if self.align == "join":
            return start + relativedelta(months=self.length) - timedelta(days=1), 1.0
        days = calendar.monthrange(start.year, start.month)[1]
        part = (days - start.day + 1) / days
        return start + relativedelta(months=self.length - 1, day=31), (part + self.length - 1) / self.length

    def _open_on(self, local):
        """Does the plan let someone in at this local time?"""
        self.ensure_one()
        return self[DAY_FIELDS[local.weekday()]] and self.hour_from <= local.hour + local.minute / 60.0 < self.hour_to

    def _next_start(self, member, today):
        """Right after the current membership, so renewing early loses no days."""
        self.ensure_one()
        running = member.sudo().membership_ids.filtered(lambda m: not m.cancelled and m.date_to >= today and m.plan_id.counts) if self.counts else False
        return max(running.mapped("date_to")) + timedelta(days=1) if running else today

    def _sell(self, line):
        """Start the membership of a finished bill line."""
        self.ensure_one()
        bill, member = line.bill_id, line._person()
        start = line.start_date or self._next_start(member, bill.branch_id._today())
        old = line.replaces_id.sudo()
        before = member.sudo().membership_ids.filtered(lambda m: not m.cancelled and m.plan_id.counts and m.date_from < start).sorted("date_to")[-1:]
        if old:
            how = "change"
        elif not self.counts:
            how, before = "pass", before.browse()
        elif not before:
            how = "new"
        else:
            how = "renewal" if before.date_to >= start - timedelta(days=31) else "back"
        people = member.sudo().family_id.member_ids - member if self.people > 1 and member.family_id.active else member.browse()
        membership = self.env["gym.membership"].sudo().create({
            "plan_id": self.id, "member_id": member.id, "bill_line_id": line.id, "branch_id": bill.branch_id.id, "date_from": start, "sold_on": bill.branch_id._today(),
            "date_to": self._period(start)[0] + timedelta(days=line.extra_days), "how": how, "previous_id": (old or before).id,
            "staff_id": (line.sold_by_id or line.staff_id).id, "worth": line.net_unit + line.trade_in,
            "cover_ids": [(6, 0, (old.cover_ids or people)[:self.people - 1].ids)]})
        if old:
            old._replaced(start)
        if self.package_id:
            self.package_id._open_for(member, line, self.package_id.price, membership.date_to)
        if self.bonus and not old:
            self.env["gym.credit"]._give_bonus(member, self.bonus, "membership", self.name, self.bonus_days, bill_id=bill.id)
        return membership


class GymMembership(models.Model):
    _name = "gym.membership"
    _description = "Membership"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "date_to desc, id desc"
    _check_company_auto = True

    plan_id = fields.Many2one("gym.membership.plan", required=True, readonly=True, ondelete="restrict", check_company=True, index=True)
    member_id = fields.Many2one("gym.member", required=True, readonly=True, ondelete="restrict", index=True, check_company=True, tracking=True)
    phone = fields.Char(related="member_id.phone")
    cover_ids = fields.Many2many("gym.member", "gym_membership_cover_rel", "membership_id", "member_id", string="Also Covers", check_company=True)
    people = fields.Integer(related="plan_id.people")
    company_id = fields.Many2one(related="plan_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    branch_id = fields.Many2one("gym.branch", string="Sold At", readonly=True, check_company=True)
    bill_line_id = fields.Many2one("gym.bill.line", readonly=True, ondelete="set null", index=True)
    bill_id = fields.Many2one(related="bill_line_id.bill_id", string="Bill", store=True, index=True)
    staff_id = fields.Many2one("gym.staff", string="Sold By", readonly=True)
    date_from = fields.Date(string="From", required=True, tracking=True)
    date_to = fields.Date(string="To", required=True, tracking=True, index=True)
    sold_on = fields.Date(readonly=True, index=True)
    reminded = fields.Boolean(readonly=True)
    how = fields.Selection([("new", "New"), ("renewal", "Renewal"), ("back", "Came Back"), ("change", "Changed Plan"), ("pass", "Pass or Trial")],
                           string="Kind", readonly=True, required=True, default="new")
    previous_id = fields.Many2one("gym.membership", string="Before This", readonly=True, ondelete="set null", index=True)
    next_ids = fields.One2many("gym.membership", "previous_id", string="After This")
    renewed = fields.Boolean(compute="_compute_renewed", store=True)
    worth = fields.Float(readonly=True, groups=RECEPTION, digits=(16, 6), help="Price paid, in the terms of the price list, to value unused days.")
    freeze_ids = fields.One2many("gym.freeze", "membership_id", string="Freezes", readonly=True)
    frozen_days = fields.Integer(string="Days Frozen", compute="_compute_frozen_days", store=True)
    cancelled = fields.Boolean(readonly=True, tracking=True)
    cancelled_on = fields.Date(string="Cancelled On", readonly=True)
    cancel_reason = fields.Char(readonly=True)
    replaced_to = fields.Date(readonly=True, help="Last day before the plan was changed.")
    refund_id = fields.Many2one("account.move", string="Credit Note", readonly=True, copy=False, groups="account.group_account_invoice")
    state = fields.Selection([("next", "Starts Later"), ("active", "Active"), ("frozen", "Frozen"), ("ended", "Ended"), ("cancelled", "Cancelled")], string="Status",
                             compute="_compute_state")
    days_left = fields.Integer(compute="_compute_state")
    visits_used = fields.Integer(string="Visits Used", compute="_compute_visits_used")
    guests_used = fields.Integer(string="Guests Brought", compute="_compute_visits_used")

    @api.constrains("date_from", "date_to", "cover_ids")
    def _check_membership(self):
        for rec in self:
            if rec.date_from > rec.date_to:
                raise ValidationError(self.env._("A membership can't end before it starts."))
            if len(rec.cover_ids) > rec.plan_id.people - 1 or rec.member_id in rec.cover_ids:
                raise ValidationError(self.env._("%(plan)s covers %(people)s people in all.", plan=rec.plan_id.name, people=rec.plan_id.people))

    @api.depends("next_ids.cancelled", "next_ids.how")
    def _compute_renewed(self):
        for rec in self:
            rec.renewed = any(not n.cancelled and n.how in ("renewal", "change") for n in rec.next_ids)

    @api.depends("freeze_ids.date_from", "freeze_ids.date_to")
    def _compute_frozen_days(self):
        for rec in self:
            rec.frozen_days = sum((f.date_to - f.date_from).days + 1 for f in rec.freeze_ids)

    @api.depends("date_from", "date_to", "cancelled", "freeze_ids.date_from", "freeze_ids.date_to")
    def _compute_state(self):
        today = compat.today(self)
        for rec in self:
            rec.state = ("cancelled" if rec.cancelled else "next" if rec.date_from and rec.date_from > today
                         else "ended" if rec.date_to and rec.date_to < today else "frozen" if rec._frozen_on(today) else "active")
            rec.days_left = max((rec.date_to - max(today, rec.date_from)).days + 1, 0) if rec.date_to and rec.date_from and not rec.cancelled else 0

    def _compute_visits_used(self):
        for rec in self:
            rec.visits_used = rec._visits(rec.branch_id._today() if rec.branch_id else compat.today(self))
            rec.guests_used = len(rec.sudo()._entries().filtered("guest"))

    @api.depends("plan_id", "date_to")
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = self.env._("%(plan)s until %(date)s", plan=rec.plan_id.name, date=fields.Date.to_string(rec.date_to)) if rec.date_to else rec.plan_id.name

    def write(self, vals):
        # Dates follow from the sale, freezes and changes, so the buttons do the sums. Managers may correct the last day.
        if not self.env.su and set(vals) - {"cover_ids", "message_follower_ids", "message_ids", "activity_ids"}:
            if set(vals) - {"cover_ids", "date_to"} or not self.env.user.has_group(MANAGER):
                raise AccessError(self.env._("Use the buttons on the membership."))
        return super().write(vals)

    # ------------------------------------------------------------------ freezing
    def _frozen_on(self, day):
        return any(f.date_from <= day <= f.date_to for f in self.sudo().freeze_ids)

    def _later(self):
        self.ensure_one()
        return self.sudo().member_id.membership_ids.filtered(lambda m: not m.cancelled and m != self and m.date_from > self.date_to and m.plan_id.counts)

    def _move_end(self, days):
        """Give or take days at the end, and move memberships already sold after this one along."""
        self.ensure_one()
        later = self._later()
        self.sudo().date_to += timedelta(days=days)
        for rec in later:
            rec.write({"date_from": rec.date_from + timedelta(days=days), "date_to": rec.date_to + timedelta(days=days)})

    def _freeze(self, start, end, reason=""):
        self.ensure_one()
        manager = self.env.su or self.env.user.has_group(MANAGER)
        today = (self.branch_id or self.env["gym.branch"]._get(self.company_id))._today()
        if self.cancelled or not self.date_from <= start <= self.date_to or end < start:
            raise UserError(self.env._("A freeze must start while the membership runs."))
        if start < today and not manager:
            raise UserError(self.env._("Only managers can freeze days that have passed."))
        if any(f.date_from <= end and f.date_to >= start for f in self.freeze_ids):
            raise UserError(self.env._("Part of this time is already frozen."))
        if self._entries().filtered(lambda e: start <= e.day <= end):
            raise UserError(self.env._("%s was here during this time.", self.member_id.name))
        days = (end - start).days + 1
        if self.frozen_days + days > self.plan_id.freeze_days and not manager:
            raise UserError(self.env._("%(plan)s may be frozen for %(limit)s days, and %(used)s are used. Ask a manager for more.",
                                       plan=self.plan_id.name, limit=self.plan_id.freeze_days, used=self.frozen_days))
        self.env["gym.freeze"].sudo().create({"membership_id": self.id, "date_from": start, "date_to": end, "reason": reason})
        self._move_end(days)
        self.sudo().message_post(body=self.env._("Frozen from %(from)s to %(to)s. %(days)s days were added at the end.", **{"from": start, "to": end, "days": days}))

    def action_unfreeze(self):
        """Back earlier than planned: the frozen days not used come off the end again."""
        if not self.env.su and not self.env.user.has_group(RECEPTION):
            raise AccessError(self.env._("Only reception can end a freeze."))
        for rec in self:
            today = (rec.branch_id or self.env["gym.branch"]._get(rec.company_id))._today()
            for freeze in rec.sudo().freeze_ids.filtered(lambda f: f.date_to >= today):
                unused = (freeze.date_to - max(freeze.date_from, today)).days + 1
                if freeze.date_from >= today:
                    freeze.unlink()
                else:
                    freeze.date_to = today - timedelta(days=1)
                rec._move_end(-unused)
                rec.sudo().message_post(body=self.env._("Freeze ended. %s days came off the end again.", unused))
        return True

    # ------------------------------------------------------------------ visits
    def _entries(self):
        return self.env["gym.entry"].sudo().search([("membership_id", "in", self.ids)])

    def _visits(self, day):
        """Days used in the period the plan counts, a second entry on the same day being free."""
        self.ensure_one()
        per = self.plan_id.visit_per
        start = self.date_from if per == "all" else day - timedelta(days=day.weekday()) if per == "week" else day.replace(day=1)
        return len({(e.member_id.id, e.day) for e in self._entries() if e.day >= start and not e.guest})

    # ------------------------------------------------------------------ value of the days left
    def _unused(self, day):
        """(days not used from a day on, their value) in the terms of the price list."""
        self.ensure_one()
        rec = self.sudo()
        first = max(day, rec.date_from)
        frozen = sum(max((f.date_to - max(f.date_from, first)).days + 1, 0) for f in rec.freeze_ids)
        left = max((rec.date_to - first).days + 1 - frozen, 0)
        paid = (rec.date_to - rec.date_from).days + 1 - rec.frozen_days
        return left, rec.worth * left / paid if paid > 0 else 0.0

    def _replaced(self, start):
        """Another plan takes over from a day on."""
        self.ensure_one()
        self.replaced_to = self.date_to
        if start <= self.date_from:
            self.cancelled = True
        else:
            self.date_to = start - timedelta(days=1)

    def _put_back(self):
        """The bill that changed the plan was reopened."""
        for rec in self.filtered("replaced_to"):
            rec.write({"date_to": rec.replaced_to, "replaced_to": False, "cancelled": False})

    # ------------------------------------------------------------------ transfer and cancelling
    def _transfer(self, target):
        self.ensure_one()
        if self.cancelled or target == self.member_id or target.company_id != self.company_id:
            raise UserError(self.env._("Choose another person of the same company."))
        if target.sudo().membership_ids.filtered(lambda m: not m.cancelled and m.plan_id.counts and m.date_from <= self.date_to and m.date_to >= self.date_from):
            raise UserError(self.env._("%s already has a membership in this time.", target.name))
        giver = self.member_id
        self.sudo().write({"member_id": target.id, "cover_ids": [(5, 0, 0)]})
        text = self.env._("%(plan)s went from %(giver)s to %(target)s.", plan=self.plan_id.name, giver=giver.name, target=target.name)
        for rec in (self, giver, target):
            rec.sudo().message_post(body=text)

    def _cancel(self, last_day, reason="", refund=0.0, journal=None):
        """End the membership after a day. ``refund`` is in the terms of the price list; without a journal it becomes credit."""
        self.ensure_one()
        rec = self.sudo()
        if rec.cancelled or rec.cancelled_on:
            raise UserError(self.env._("This membership is already cancelled."))
        today = (rec.branch_id or self.env["gym.branch"].sudo()._get(rec.company_id))._today()
        share = refund / rec.worth if rec.worth else 0.0
        if refund < 0 or share > 1.0001:
            raise UserError(self.env._("The refund can't be more than what was paid."))
        vals = {"cancelled_on": today, "cancel_reason": reason}
        if last_day < rec.date_from:
            vals["cancelled"] = True
        elif last_day < rec.date_to:
            vals["date_to"] = last_day
        rec.write(vals)
        rec.freeze_ids.filtered(lambda f: f.date_from > rec.date_to).unlink()
        if refund > 0:
            rec._credit_note(refund, journal)
            rec.bill_line_id.bill_id.commission_ids.filtered(lambda c: c.bill_line_id == rec.bill_line_id)._take_back_share(share)
        rec.message_post(body=self.env._("Cancelled. Last day: %(day)s. %(reason)s", day=last_day, reason=reason or ""))

    def _credit_note(self, unit, journal):
        """Credit the unused part, pay what is still owed with it, and give the rest back."""
        paid = self
        while not paid.bill_id.invoice_id and paid.how == "change" and paid.previous_id:
            paid = paid.previous_id  # a change that cost nothing: the money came in with the plan before it
        line, branch = paid.bill_line_id, self.branch_id
        bill = line.bill_id
        if not bill.invoice_id:
            raise UserError(self.env._("This membership was not invoiced, so there is nothing to give back."))
        vals = bill._invoice_vals()
        vals.update({"move_type": "out_refund", "invoice_origin": bill.name, "gym_bill_id": False, "ref": self.env._("Cancelled: %s", self.plan_id.name), "invoice_line_ids": [(0, 0, {
            "product_id": self.plan_id.product_id.id, "name": self.env._("Unused days of %s", self.plan_id.name), "quantity": 1, "price_unit": unit, "discount": 0.0,
            "tax_ids": [(6, 0, line.tax_ids.ids)]})]})
        move = self.env["account.move"].with_company(self.company_id).create(vals)
        move.action_post()
        self.refund_id = move
        theirs = move.line_ids.filtered(lambda l: l.account_id.account_type == "asset_receivable")
        owed = bill.invoice_id.line_ids.filtered(lambda l: l.account_id == theirs.account_id and not l.reconciled)
        if owed:
            (theirs | owed).reconcile()
        rest = -theirs.amount_residual
        if self.currency_id.compare_amounts(rest, 0) <= 0:
            return
        if journal:
            payment = branch._pay(bill.partner_id, rest, journal, self.env._("Refund, %s", self.member_id.name), inbound=False)
            (theirs | payment._gym_party_line()).reconcile()
        else:
            owner = self.env["gym.member"].sudo().search([("partner_id", "=", bill.partner_id.id)], limit=1) or self.member_id
            self.env["gym.credit"].sudo().create({
                "name": self.env._("Unused days of %s", self.plan_id.name), "member_id": owner.id, "kind": "paid", "reason": "refund", "date": branch._today(),
                "amount": rest, "advance_ids": [(6, 0, theirs.ids)]})

    # ------------------------------------------------------------------ buttons
    def _wizard(self, name, model, **context):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": name, "res_model": model, "view_mode": "form", "target": "new",
                "context": dict({"default_membership_id": self.id}, **{"default_" + k: v for k, v in context.items()})}

    def action_freeze(self):
        return self._wizard(self.env._("Freeze"), "gym.freeze.set")

    def action_change(self):
        return self._wizard(self.env._("Change Plan"), "gym.membership.change", what="plan")

    def action_transfer(self):
        return self._wizard(self.env._("Give to Someone Else"), "gym.membership.change", what="transfer")

    def action_cancel(self):
        return self._wizard(self.env._("Cancel Membership"), "gym.membership.change", what="cancel")

    def action_renew(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Join or Renew"), "res_model": "gym.join", "view_mode": "form", "target": "new",
                "context": {"default_member_id": self.member_id.id, "default_plan_id": self.plan_id.id}}

    def action_whatsapp(self):
        self.ensure_one()
        return self.member_id._whatsapp(self.env._("Hello %(member)s, your membership %(plan)s ends on %(day)s. Shall we renew it?",
                                                   member=self.member_id.name, plan=self.plan_id.name, day=self.date_to))

    @api.model
    def _cron_renew(self):
        """One email a week before the end, to members who agreed to messages and have not renewed."""
        template = self.env.ref("scidecs_gym.mail_renew").sudo()
        for branch in self.env["gym.branch"].sudo().search([("remind_email", "=", True)]):
            today = branch._today()
            for rec in self.sudo().search([("branch_id", "=", branch.id), ("cancelled", "=", False), ("cancelled_on", "=", False), ("renewed", "=", False), ("reminded", "=", False),
                                           ("plan_id.counts", "=", True), ("date_to", ">=", today), ("date_to", "<=", today + timedelta(days=7)),
                                           ("member_id.email", "!=", False), ("member_id.marketing_ok", "=", True)]):
                template.send_mail(rec.id, email_values={"email_to": rec.member_id.email})
                rec.reminded = True

    def action_open(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.display_name, "res_model": "gym.membership", "view_mode": "form", "res_id": self.id}


class GymFreeze(models.Model):
    _name = "gym.freeze"
    _description = "Freeze"
    _order = "date_from desc"

    membership_id = fields.Many2one("gym.membership", required=True, ondelete="cascade", index=True)
    member_id = fields.Many2one(related="membership_id.member_id", store=True)
    company_id = fields.Many2one(related="membership_id.company_id", store=True, index=True)
    date_from = fields.Date(string="From", required=True)
    date_to = fields.Date(string="To", required=True)
    reason = fields.Char()
