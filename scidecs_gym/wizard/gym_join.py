# -*- coding: utf-8 -*-
from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from ..models.gym_staff import GENDERS
from .gym_money import MONEY
from ..models import compat

MANAGER = "scidecs_gym.group_gym_manager"


class GymNewMemberMixin(models.AbstractModel):
    """Choose someone, or type the name of a new person."""
    _name = "gym.new.member.mixin"
    _description = "Choose or Add a Member"

    member_id = fields.Many2one("gym.member", string="Member")
    new_name = fields.Char(string="New Member")
    new_phone = fields.Char(string="Phone")
    new_gender = fields.Selection(GENDERS, string="Gender")

    def _get_member(self, branch):
        if not self.member_id:
            if not self.new_name:
                raise UserError(self.env._("Choose a member or type the name of a new one."))
            self.member_id = self.env["gym.member"].create({"name": self.new_name, "phone": self.new_phone, "gender": self.new_gender,
                                                            "company_id": branch.company_id.id, "branch_id": branch.id})
        return self.member_id


class GymJoin(models.TransientModel):
    """Sell a membership, a pass or a trial: works out dates, part price and joining fee, then opens the bill."""
    _name = "gym.join"
    _description = "Join or Renew"
    _inherit = ["gym.new.member.mixin"]

    branch_id = fields.Many2one("gym.branch", required=True, compute="_compute_branch_id", store=True, readonly=False, precompute=True)
    company_id = fields.Many2one(related="branch_id.company_id")
    currency_id = fields.Many2one(related="company_id.currency_id")
    plan_id = fields.Many2one("gym.membership.plan", string="Plan", required=True, domain="[('company_id', '=', company_id)]")
    start_date = fields.Date(string="Starts On", compute="_compute_start_date", store=True, readonly=False)
    end_date = fields.Date(string="Ends On", compute="_compute_price")
    price = fields.Monetary(compute="_compute_price")
    joining_fee = fields.Monetary(compute="_compute_joining_fee", store=True, readonly=False)
    package_ids = fields.Many2many("gym.package", string="Add Packages", domain="[('company_id', '=', company_id)]")
    staff_id = fields.Many2one("gym.staff", string="Sold By", domain="[('company_id', '=', company_id)]")
    lead_id = fields.Many2one("gym.lead")
    info = fields.Char(compute="_compute_info")

    @api.depends("member_id")
    def _compute_branch_id(self):
        for rec in self:
            rec.branch_id = rec.branch_id or rec.member_id.branch_id or self.env["gym.branch"]._get()

    @api.depends("member_id", "plan_id", "branch_id")
    def _compute_start_date(self):
        for rec in self:
            today = rec.branch_id._today() if rec.branch_id else compat.today(self)
            rec.start_date = rec.plan_id._next_start(rec.member_id._origin, today) if rec.plan_id else today

    @api.depends("plan_id", "start_date")
    def _compute_price(self):
        for rec in self:
            end, part = rec.plan_id._period(rec.start_date) if rec.plan_id and rec.start_date else (False, 1.0)
            rec.end_date, rec.price = end, rec.plan_id.price * part

    def _fee_due(self):
        """The joining fee is for people who were never a member."""
        return self.plan_id.joining_fee if self.plan_id and not self.member_id.sudo().member_until else 0.0

    @api.depends("plan_id", "member_id")
    def _compute_joining_fee(self):
        for rec in self:
            rec.joining_fee = rec._fee_due()

    @api.depends("member_id", "plan_id", "start_date", "branch_id")
    def _compute_info(self):
        for rec in self:
            notes, member = [], rec.member_id
            if member and rec.branch_id and rec.start_date and rec.plan_id.counts and rec.start_date > rec.branch_id._today() and member.member_until:
                notes.append(self.env._("Continues the membership that ends on %s", fields.Date.to_string(member.member_until)))
            if member and rec.branch_id.need_waiver and not member.waiver_date:
                notes.append(self.env._("Waiver not signed yet"))
            if member.health_alert:
                notes.append(self.env._("Health: %s", member.health_alert))
            rec.info = ". ".join(notes)

    def action_join(self):
        self.ensure_one()
        branch, plan = self.branch_id, self.plan_id
        manager = self.env.user.has_group(MANAGER)
        today = branch._today()
        if self.start_date < today and not manager:
            raise AccessError(self.env._("Only gym managers can start a membership in the past."))
        if self.joining_fee < 0 or (self.currency_id.compare_amounts(self.joining_fee, self._fee_due()) < 0 and not manager):
            raise AccessError(self.env._("Only gym managers can lower the joining fee."))
        member = self._get_member(branch)
        bill = self.env["gym.bill"].create({"member_id": member.id, "branch_id": branch.id})
        lines = [{"kind": "membership", "plan_id": plan.id, "start_date": self.start_date, "staff_id": self.staff_id.id, "sequence": 1}]
        if self.joining_fee:
            lines.append({"kind": "fee", "plan_id": plan.id, "product_id": self.env.ref("scidecs_gym.product_joining").id, "name": self.env._("Joining fee"),
                          "price_unit": self.joining_fee, "tax_ids": [(6, 0, plan.tax_ids.ids)], "sequence": 2})
        lines += [{"kind": "package", "package_id": package.id, "staff_id": self.staff_id.id, "sequence": 10} for package in self.package_ids]
        # The fee and the enquiry are fields the app keeps for itself; everything about them was checked above.
        self.env["gym.bill.line"].sudo().create([dict(line, bill_id=bill.id) for line in lines])
        if self.lead_id:
            bill.sudo().lead_id = self.lead_id
        if self.currency_id.is_zero(bill.amount_total):
            bill.action_finish()
            return {"type": "ir.actions.act_window", "res_model": "gym.member", "res_id": member.id, "view_mode": "form", "name": member.name}
        return bill._open_form()


class GymSplit(models.TransientModel):
    _name = "gym.split"
    _description = "Pay in Instalments"

    bill_id = fields.Many2one("gym.bill", required=True, readonly=True)
    currency_id = fields.Many2one(related="bill_id.currency_id")
    balance = fields.Monetary(related="bill_id.balance", string="To Pay")
    count = fields.Integer(string="Number of Instalments", required=True, default=2)
    first = fields.Monetary(string="Pay Today", compute="_compute_first", store=True, readonly=False)
    day = fields.Date(string="Next Payment On", required=True, default=lambda self: compat.today(self) + relativedelta(months=1), help="Then every month on this day.")

    @api.depends("count", "bill_id")
    def _compute_first(self):
        for rec in self:
            rec.first = rec.currency_id.round(rec.balance / rec.count) if rec.count > 0 and rec.currency_id else rec.balance

    def action_split(self):
        self.ensure_one()
        self.bill_id._split(self.count, self.first, self.day)
        return {"type": "ir.actions.act_window_close"}


class GymFreezeSet(models.TransientModel):
    _name = "gym.freeze.set"
    _description = "Freeze a Membership"

    membership_id = fields.Many2one("gym.membership", required=True, readonly=True)
    date_from = fields.Date(string="From", required=True, default=compat.today)
    date_to = fields.Date(string="To", required=True, default=lambda self: compat.today(self) + timedelta(days=6))
    days = fields.Integer(compute="_compute_days")
    left = fields.Integer(string="Freeze Days Left", compute="_compute_days")
    new_end = fields.Date(string="Membership Then Ends", compute="_compute_days")
    reason = fields.Char()

    @api.depends("date_from", "date_to", "membership_id")
    def _compute_days(self):
        for rec in self:
            rec.days = (rec.date_to - rec.date_from).days + 1 if rec.date_from and rec.date_to else 0
            rec.left = max(rec.membership_id.plan_id.freeze_days - rec.membership_id.frozen_days, 0)
            rec.new_end = rec.membership_id.date_to + timedelta(days=max(rec.days, 0)) if rec.membership_id else False

    def action_freeze(self):
        self.ensure_one()
        self.membership_id._freeze(self.date_from, self.date_to, self.reason or "")
        return {"type": "ir.actions.act_window_close"}


class GymMembershipChange(models.TransientModel):
    """Another plan, another person, or the end of a membership."""
    _name = "gym.membership.change"
    _description = "Change a Membership"

    membership_id = fields.Many2one("gym.membership", required=True, readonly=True)
    member_id = fields.Many2one(related="membership_id.member_id")
    company_id = fields.Many2one(related="membership_id.company_id")
    currency_id = fields.Many2one(related="company_id.currency_id")
    what = fields.Selection([("plan", "Change the plan"), ("transfer", "Give it to someone else"), ("cancel", "Cancel it")], required=True, default="plan", readonly=True)
    unused_days = fields.Integer(compute="_compute_unused")
    unused_value = fields.Monetary(string="Value of Unused Days", compute="_compute_unused", help="Price paid, by day. Before or after tax, as in your price list.")
    # Another plan
    plan_id = fields.Many2one("gym.membership.plan", string="New Plan", domain="[('company_id', '=', company_id), ('kind', '=', 'member')]")
    price = fields.Monetary(string="Price of the New Plan", compute="_compute_price")
    to_pay = fields.Monetary(string="Difference to Pay", compute="_compute_price")
    extra_days = fields.Integer(string="Days Added Instead", compute="_compute_price")
    end_date = fields.Date(string="Then Ends On", compute="_compute_price")
    staff_id = fields.Many2one("gym.staff", string="Sold By", domain="[('company_id', '=', company_id)]")
    # Another person
    target_id = fields.Many2one("gym.member", string="Give To", domain="[('company_id', '=', company_id), ('id', '!=', member_id)]")
    # The end
    last_day = fields.Date(compute="_compute_last_day", store=True, readonly=False)
    refund = fields.Monetary(string="Give Back", compute="_compute_refund", store=True, readonly=False, help="Before or after tax, as in your price list. What is still owed is settled first.")
    journal_id = fields.Many2one("account.journal", string="Paid From", domain=MONEY, help="Empty: the member keeps it as credit.")
    reason = fields.Char()

    def _start(self):
        membership = self.membership_id
        return max(membership.branch_id._today(), membership.date_from)

    @api.depends("membership_id", "what", "last_day")
    def _compute_unused(self):
        for rec in self:
            day = rec.last_day + timedelta(days=1) if rec.what == "cancel" and rec.last_day else rec._start() if rec.membership_id else False
            rec.unused_days, rec.unused_value = rec.membership_id._unused(day) if day else (0, 0.0)

    @api.depends("plan_id", "membership_id")
    def _compute_price(self):
        for rec in self:
            rec.price = rec.to_pay = rec.extra_days = 0
            rec.end_date = False
            if rec.plan_id and rec.membership_id:
                start = rec._start()
                end, part = rec.plan_id._period(start)
                rec.price = rec.currency_id.round(rec.plan_id.price * part)
                value = rec.membership_id._unused(start)[1]
                rec.to_pay = max(rec.price - value, 0.0)
                if value > rec.price > 0:
                    rec.extra_days = int((value - rec.price) / (rec.price / ((end - start).days + 1)))
                rec.end_date = end + timedelta(days=rec.extra_days)

    @api.depends("membership_id")
    def _compute_last_day(self):
        for rec in self:
            rec.last_day = min(rec.membership_id.branch_id._today() + timedelta(days=rec.membership_id.plan_id.notice_days), rec.membership_id.date_to) if rec.membership_id else False

    @api.depends("membership_id", "last_day")
    def _compute_refund(self):
        for rec in self:
            pays = rec.membership_id.plan_id.refund == "unused" and rec.last_day
            rec.refund = rec.membership_id._unused(rec.last_day + timedelta(days=1))[1] if pays else 0.0

    def action_apply(self):
        self.ensure_one()
        membership = self.membership_id
        if self.what == "transfer":
            if not self.target_id:
                raise UserError(self.env._("Choose who gets the membership."))
            membership._transfer(self.target_id)
            return {"type": "ir.actions.act_window_close"}
        if self.what == "cancel":
            if not self.env.user.has_group(MANAGER):
                raise AccessError(self.env._("Only gym managers can cancel a membership."))
            membership._cancel(self.last_day, self.reason or "", self.refund, self.journal_id)
            return {"type": "ir.actions.act_window_close"}
        plan, start = self.plan_id, self._start()
        if not plan or plan == membership.plan_id:
            raise UserError(self.env._("Choose another plan."))
        if membership.cancelled or membership.cancelled_on or membership.replaced_to or membership.date_to < start:
            raise UserError(self.env._("This membership has ended. Sell a new one instead."))
        if membership._frozen_on(start):
            raise UserError(self.env._("End the freeze first."))
        bill = self.env["gym.bill"].create({"member_id": membership.member_id.id, "branch_id": membership.branch_id.id})
        self.env["gym.bill.line"].sudo().create({
            "bill_id": bill.id, "kind": "membership", "plan_id": plan.id, "person_id": membership.member_id.id, "start_date": start, "replaces_id": membership.id,
            "trade_in": membership._unused(start)[1], "extra_days": self.extra_days, "staff_id": self.staff_id.id})
        return bill._open_form()


class GymClassBook(models.TransientModel):
    _name = "gym.class.book"
    _description = "Book a Place in a Class"
    _inherit = ["gym.new.member.mixin"]

    class_id = fields.Many2one("gym.class", string="Class", required=True,
                               domain=lambda self: [("state", "=", "planned"), ("start", ">", fields.Datetime.to_string(fields.Datetime.now() - timedelta(hours=1)))])
    info = fields.Char(compute="_compute_info")

    @api.depends("class_id", "member_id")
    def _compute_info(self):
        for rec in self:
            notes, lesson = [], rec.class_id
            if lesson:
                notes.append(self.env._("Full. The person goes on the waiting list") if lesson.taken >= lesson.capacity else self.env._("%s places free", lesson.free))
            if lesson and rec.member_id:
                cover, _record = lesson._cover(rec.member_id)
                notes.append({"plan": self.env._("included in the membership"), "package": self.env._("one package session is used"),
                              "pay": self.env._("not included, so the class is paid")}[cover])
            rec.info = ", ".join(notes)

    def action_book(self):
        self.ensure_one()
        self.class_id._book(self._get_member(self.class_id.branch_id))
        return {"type": "ir.actions.act_window_close"}


class GymWorkoutGive(models.TransientModel):
    _name = "gym.workout.give"
    _description = "Give a Workout Plan"

    workout_id = fields.Many2one("gym.workout", required=True, readonly=True)
    member_ids = fields.Many2many("gym.member", string="Members", required=True)

    def action_give(self):
        self.ensure_one()
        plans = self.env["gym.workout"].browse()
        for member in self.member_ids:
            plans |= self.workout_id._for(member)
        return {"type": "ir.actions.act_window", "name": self.env._("Workout Plans"), "res_model": "gym.workout", "view_mode": "list,form", "domain": [("id", "in", plans.ids)]}
