# -*- coding: utf-8 -*-
import logging
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import format_datetime

from . import compat
from .gym_branch import DAYS

_logger = logging.getLogger(__name__)
MANAGER = "scidecs_gym.group_gym_manager"
RECEPTION = "scidecs_gym.group_gym_reception"
HOLDS = ("booked", "attended", "no_show", "late")  # a place, or a session, is used


class GymTimetable(models.Model):
    """A class that repeats every week. The app creates the single classes from it."""
    _name = "gym.timetable"
    _description = "Weekly Class"
    _order = "weekday, hour_from, id"
    _check_company_auto = True

    service_id = fields.Many2one("gym.service", string="Class", required=True, check_company=True, domain="[('kind', '=', 'class')]", ondelete="restrict")
    branch_id = fields.Many2one("gym.branch", required=True, check_company=True, default=lambda self: self.env["gym.branch"]._get())
    company_id = fields.Many2one(related="branch_id.company_id", store=True, index=True)
    active = fields.Boolean(default=True)
    weekday = fields.Selection(DAYS, string="Day", required=True, default="0")
    hour_from = fields.Float(string="Starts", required=True, default=18.0)
    minutes = fields.Integer(compute="_compute_from_class", store=True, readonly=False)
    capacity = fields.Integer(string="Places", compute="_compute_capacity", store=True, readonly=False)
    staff_id = fields.Many2one("gym.staff", string="Trainer", check_company=True, domain="[('bookable', '=', True)]", ondelete="restrict")
    room_id = fields.Many2one("gym.room", string="Room", check_company=True, domain="[('branch_id', '=', branch_id)]", ondelete="restrict")
    date_from = fields.Date(string="From", required=True, default=compat.today)
    date_to = fields.Date(string="Until")

    @api.depends("service_id")
    def _compute_from_class(self):
        for rec in self:
            rec.minutes = rec.service_id.minutes

    @api.depends("service_id")
    def _compute_capacity(self):
        for rec in self:
            rec.capacity = rec.service_id.capacity

    @api.depends("service_id", "weekday", "hour_from")
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = "%s, %s %02d:%02d" % (rec.service_id.name or "", dict(self._fields["weekday"]._description_selection(self.env)).get(rec.weekday, ""),
                                                     int(rec.hour_from), round(rec.hour_from % 1 * 60))

    @api.constrains("hour_from", "minutes", "capacity", "date_from", "date_to", "service_id")
    def _check_slot(self):
        for rec in self:
            if not 0 <= rec.hour_from < 24 or not 0 < rec.minutes <= 480 or rec.capacity < 1 or (rec.date_to and rec.date_to < rec.date_from):
                raise ValidationError(self.env._("Check the time, length, places and dates of %s.", rec.service_id.name))
            if rec.service_id.kind != "class":
                raise ValidationError(self.env._("%s is a personal session, not a class.", rec.service_id.name))

    def write(self, vals):
        res = super().write(vals)
        if {"service_id", "branch_id", "weekday", "hour_from", "minutes", "capacity", "staff_id", "room_id", "date_from", "date_to", "active"} & set(vals):
            # Classes nobody booked follow the new plan. Booked ones stay, so nobody is moved without being told.
            self._future().filtered(lambda c: not c.booking_ids).unlink()
            self.filtered("active")._plan()
        return res

    def _future(self):
        return self.env["gym.class"].search([("timetable_id", "in", self.ids), ("state", "=", "planned"), ("start", ">", self.env["gym.branch"]._now())])

    def _plan(self):
        """Create the classes of the coming weeks. Returns the ones that could not be placed, in words."""
        problems = []
        for rec in self:
            branch = rec.branch_id
            today = branch._today()
            day = max(today, rec.date_from)
            day += timedelta(days=(int(rec.weekday) - day.weekday()) % 7)
            last = min(filter(None, [today + timedelta(weeks=branch.weeks_ahead), rec.date_to]))
            have = set(self.env["gym.class"].with_context(active_test=False).search([("timetable_id", "=", rec.id)]).mapped("start"))
            while day <= last:
                start = branch._at(day, rec.hour_from)
                if start not in have and start > branch._now():
                    end = start + timedelta(minutes=rec.minutes)
                    away = rec.staff_id.sudo().time_off_ids.filtered(lambda o: o.date_from < end and o.date_to > start)
                    vals = {"service_id": rec.service_id.id, "branch_id": branch.id, "timetable_id": rec.id, "start": start, "minutes": rec.minutes, "capacity": rec.capacity,
                            "planned_staff_id": rec.staff_id.id, "staff_id": False if away else rec.staff_id.id, "room_id": rec.room_id.id}
                    try:
                        with self.env.cr.savepoint():
                            self.env["gym.class"].create(vals).flush_recordset()
                    except ValidationError as error:
                        problems.append("%s: %s" % (format_datetime(self.env, start, tz=branch.tz), error.args[0]))
                day += timedelta(days=7)
        return problems

    def action_plan(self):
        problems = (self or self.search([]))._plan()
        return {"type": "ir.actions.client", "tag": "display_notification", "params": {
            "type": "warning" if problems else "success", "sticky": bool(problems),
            "message": "\n".join(problems[:8]) or self.env._("The coming weeks are planned."),
            "next": {"type": "ir.actions.act_window_close"}}}

    @api.model
    def _cron_plan(self):
        for problem in self.search([])._plan():
            _logger.info("Class not planned: %s", problem)


class GymClass(models.Model):
    """One class on one day."""
    _name = "gym.class"
    _description = "Class"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "start, id"
    _check_company_auto = True

    service_id = fields.Many2one("gym.service", string="Class", required=True, check_company=True, domain="[('kind', '=', 'class')]", ondelete="restrict", index=True)
    branch_id = fields.Many2one("gym.branch", required=True, check_company=True, default=lambda self: self.env["gym.branch"]._get(), index=True)
    company_id = fields.Many2one(related="branch_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    timetable_id = fields.Many2one("gym.timetable", string="Weekly Class", readonly=True, ondelete="set null", index=True)
    start = fields.Datetime(required=True, index=True, tracking=True)
    minutes = fields.Integer(compute="_compute_minutes", store=True, readonly=False)
    end = fields.Datetime(compute="_compute_end", store=True, index=True)
    capacity = fields.Integer(string="Places", compute="_compute_capacity", store=True, readonly=False, tracking=True)
    staff_id = fields.Many2one("gym.staff", string="Trainer", check_company=True, domain="[('bookable', '=', True)]", index=True, ondelete="restrict", tracking=True)
    planned_staff_id = fields.Many2one("gym.staff", string="Planned Trainer", readonly=True, check_company=True)
    room_id = fields.Many2one("gym.room", check_company=True, domain="[('branch_id', '=', branch_id)]", index=True, ondelete="restrict")
    color = fields.Integer(related="staff_id.color")
    state = fields.Selection([("planned", "Planned"), ("done", "Done"), ("cancelled", "Cancelled")], string="Status", default="planned", required=True, readonly=True, tracking=True, index=True)
    booking_ids = fields.One2many("gym.class.booking", "class_id", string="People")
    taken = fields.Integer(string="Booked", compute="_compute_taken", store=True)
    waiting = fields.Integer(compute="_compute_taken", store=True)
    came = fields.Integer(string="Came", compute="_compute_taken", store=True)
    free = fields.Integer(string="Free Places", compute="_compute_taken", store=True)
    fill = fields.Float(string="Full (%)", compute="_compute_taken", store=True, **compat.aggregator("avg"))
    substitute = fields.Boolean(compute="_compute_substitute", store=True)
    commission_ids = fields.One2many("gym.commission", "class_id", groups=MANAGER)
    note = fields.Char()

    @api.depends("service_id")
    def _compute_minutes(self):
        for rec in self:
            rec.minutes = rec.service_id.minutes

    @api.depends("service_id")
    def _compute_capacity(self):
        for rec in self:
            rec.capacity = rec.service_id.capacity

    @api.depends("start", "minutes")
    def _compute_end(self):
        for rec in self:
            rec.end = rec.start + timedelta(minutes=rec.minutes) if rec.start else False

    @api.depends("booking_ids.state", "capacity")
    def _compute_taken(self):
        for rec in self:
            states = rec.booking_ids.mapped("state")
            rec.taken = len([s for s in states if s in ("booked", "attended", "no_show")])
            rec.waiting = states.count("waiting")
            rec.came = states.count("attended")
            rec.free = max(rec.capacity - rec.taken, 0)
            rec.fill = rec.taken / rec.capacity * 100.0 if rec.capacity else 0.0

    @api.depends("staff_id", "planned_staff_id")
    def _compute_substitute(self):
        for rec in self:
            rec.substitute = bool(rec.staff_id and rec.planned_staff_id and rec.staff_id != rec.planned_staff_id)

    @api.depends("service_id", "start", "branch_id")
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = "%s, %s" % (rec.service_id.name or "", rec._when()) if rec.start else rec.service_id.name or ""

    def _when(self):
        return format_datetime(self.env, self.start, tz=self.branch_id.tz, dt_format="EEE d MMM, HH:mm") if self.start else ""

    # ------------------------------------------------------------------ no double booking, also against personal sessions
    @api.constrains("start", "end", "staff_id", "room_id", "service_id", "state", "capacity")
    def _check_free(self):
        for rec in self.filtered(lambda c: c.state == "planned"):
            if not 0 < rec.minutes <= 480 or rec.capacity < 1:
                raise ValidationError(self.env._("Check the length and places of %s.", rec.display_name))
            if rec.service_id.kind != "class":
                raise ValidationError(self.env._("%s is a personal session, not a class.", rec.service_id.name))
            for table, ids in (("gym_staff", rec.staff_id.ids), ("gym_room", rec.room_id.ids)):
                if ids:
                    self.env.cr.execute("UPDATE %s SET write_date = write_date WHERE id IN %%s" % table, [tuple(ids)])
            self.env.flush_all()
            if rec.staff_id:
                if rec.branch_id not in rec.staff_id.branch_ids:
                    raise ValidationError(self.env._("%(staff)s does not work at %(branch)s.", staff=rec.staff_id.name, branch=rec.branch_id.name))
                if not rec.staff_id._can_do(rec.service_id):
                    raise ValidationError(self.env._("%(staff)s does not have the skills for %(service)s.", staff=rec.staff_id.name, service=rec.service_id.name))
                if rec.staff_id.sudo().time_off_ids.filtered(lambda o: o.date_from < rec.end and o.date_to > rec.start):
                    raise ValidationError(self.env._("%(staff)s is off at %(when)s.", staff=rec.staff_id.name, when=rec._when()))
            rec._check_clash(rec.staff_id, rec.room_id, rec.start, rec.end)
            lines = self.env["gym.booking.line"].sudo().search([
                ("state", "in", ("confirmed", "arrived", "in_service", "done")), ("start", "<", rec.end), ("busy_to", ">", rec.start),
                "|", "|", ("staff_id", "in", rec.staff_id.ids), ("staff2_id", "in", rec.staff_id.ids), ("room_id", "in", rec.room_id.ids)], limit=1)
            if lines:
                raise ValidationError(self.env._("%(what)s is taken by a personal session from %(from)s to %(to)s.", **{
                    "what": rec.staff_id.name if rec.staff_id & (lines.staff_id | lines.staff2_id) else rec.room_id.name, "from": lines._clock(), "to": lines._clock(lines.busy_to)}))
            if rec.taken > rec.capacity:
                raise ValidationError(self.env._("%(count)s people are booked, so %(name)s can't have fewer places.", count=rec.taken, name=rec.display_name))

    def _check_clash(self, people, room, start, end):
        """Another class in the same room or with the same person?"""
        if not people and not room:
            return
        other = self.sudo().search([("id", "not in", self.ids), ("state", "!=", "cancelled"), ("start", "<", end), ("end", ">", start),
                                    "|", ("staff_id", "in", people.ids), ("room_id", "in", room.ids)], limit=1)
        if other:
            raise ValidationError(self.env._("%(what)s is taken by %(name)s.", what=other.staff_id.name if other.staff_id in people else other.room_id.name, name=other.display_name))

    @api.model
    def _check_elsewhere(self, members, start, end):
        """Is someone booked in another class at this time?"""
        other = self.env["gym.class.booking"].sudo().search([
            ("member_id", "in", members.ids), ("state", "in", ("booked", "attended")), ("class_id", "not in", self.ids),
            ("class_id.state", "!=", "cancelled"), ("class_id.start", "<", end), ("class_id.end", ">", start)], limit=1)
        if other:
            raise ValidationError(self.env._("%(member)s is booked in %(name)s at this time.", member=other.member_id.name, name=other.class_id.display_name))

    def write(self, vals):
        if not self.env.su and "state" in vals:
            raise AccessError(self.env._("Use the buttons on the class."))
        if not self.env.su and set(vals) - {"note", "message_follower_ids", "message_ids", "activity_ids"} and not self.env.user.has_group(RECEPTION):
            raise AccessError(self.env._("Only reception can change a class."))
        if {"service_id", "start", "staff_id", "minutes", "branch_id"} & set(vals) and any(c.state != "planned" for c in self):
            raise UserError(self.env._("This class is closed."))
        res = super().write(vals)
        if "capacity" in vals:
            self._fill_places()
        return res

    @api.ondelete(at_uninstall=False)
    def _unlink_except_booked(self):
        if any(c.state == "done" or c.booking_ids for c in self):
            raise UserError(self.env._("People are booked on this class. Cancel it instead."))

    # ------------------------------------------------------------------ booking
    def _cover(self, member):
        """How a person pays for this class: ("plan", membership), ("package", session line) or ("pay", empty)."""
        self.ensure_one()
        local = self.branch_id._local(self.start)
        for membership in member._memberships(local.date()):
            plan = membership.plan_id
            if membership._frozen_on(local.date()) or plan.classes == "none" or (plan.classes == "some" and self.service_id not in plan.class_ids) \
                    or not plan._open_on(local) or (plan.branch_ids and self.branch_id not in plan.branch_ids):
                continue
            if plan.class_limit:
                month = local.date().replace(day=1)
                first, last = self.branch_id._at(month, 0), self.branch_id._at((month + timedelta(days=32)).replace(day=1), 0)
                used = self.env["gym.class.booking"].sudo().search_count([
                    ("membership_id", "=", membership.id), ("member_id", "=", member.id), ("state", "in", HOLDS), ("start", ">=", first), ("start", "<", last)])
                if used >= plan.class_limit:
                    continue
            return "plan", membership
        line = member._package_lines(self.service_id, local.date())[:1]
        return ("package", line) if line else ("pay", self.env["gym.membership"])

    def _book(self, member, wait=True):
        """Give someone a place, or put them on the waiting list when the class is full."""
        self.ensure_one()
        if not self.env.su and not self.env.user.has_group(RECEPTION):
            raise AccessError(self.env._("Only reception can book a place."))
        self.env.cr.execute("UPDATE gym_class SET write_date = write_date WHERE id = %s", [self.id])
        self.invalidate_recordset(["taken", "free", "waiting"])
        if self.state != "planned":
            raise UserError(self.env._("%s is closed.", self.display_name))
        if self.service_id.for_gender != "all" and member.gender != self.service_id.for_gender:
            raise UserError(self.env._("%(name)s is for %(who)s only.", name=self.service_id.name,
                                       who=dict(self.service_id._fields["for_gender"]._description_selection(self.env))[self.service_id.for_gender].lower()))
        booking = self.booking_ids.filtered(lambda b: b.member_id == member)
        if booking and booking.state not in ("cancelled", "late"):
            raise UserError(self.env._("%s is already on the list.", member.name))
        self._check_elsewhere(member, self.start, self.end)
        session = self.env["gym.booking.line"].sudo().search([("state", "in", ("confirmed", "arrived", "in_service")), ("start", "<", self.end), ("end", ">", self.start),
                                                               "|", ("member_id", "=", member.id), ("with_ids", "in", member.ids)], limit=1)
        if session:
            raise UserError(self.env._("%(member)s has %(service)s at this time.", member=member.name, service=session.service_id.name))
        full = self.taken >= self.capacity
        if full and not wait:
            raise UserError(self.env._("%s is full.", self.display_name))
        vals = {"state": "waiting", "cover": False, "membership_id": False, "package_line_id": False, "asked_at": fields.Datetime.now()} if full \
            else dict(self._cover_vals(member), state="booked")
        if booking:
            booking.sudo().write(vals)
        else:
            booking = self.env["gym.class.booking"].sudo().create(dict(vals, class_id=self.id, member_id=member.id))
        return booking.with_env(self.env)

    def _cover_vals(self, member):
        cover, record = self._cover(member)
        return {"cover": cover, "membership_id": record.id if cover == "plan" else False, "package_line_id": record.id if cover == "package" else False}

    def _fill_places(self):
        """Free places go to the people who have waited longest."""
        for rec in self.filtered(lambda c: c.state == "planned" and c.start > c.branch_id._now()):
            for booking in rec.sudo().booking_ids.filtered(lambda b: b.state == "waiting").sorted("asked_at")[:rec.free]:
                booking.write(dict(rec._cover_vals(booking.member_id), state="booked", moved_up=True))
                rec.message_post(body=self.env._("%s moved up from the waiting list.", booking.member_id.name))
                if rec.branch_id.remind_email and booking.member_id.email and booking.member_id.marketing_ok:
                    self.env.ref("scidecs_gym.mail_moved_up").sudo().send_mail(booking.id, email_values={"email_to": booking.member_id.email})

    def action_add_person(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Book a Place"), "res_model": "gym.class.book", "view_mode": "form", "target": "new",
                "context": {"default_class_id": self.id}}

    def action_all_came(self):
        self.booking_ids.filtered(lambda b: b.state == "booked").action_came()

    def action_done(self):
        """The class took place: whoever is not marked as present did not come, and the trainer earns."""
        compat.check_access(self, "write")
        for rec in self:
            if rec.state != "planned":
                raise UserError(self.env._("%s is already closed.", rec.display_name))
            if rec.start > rec.branch_id._now():
                raise UserError(self.env._("%s has not started yet.", rec.display_name))
            if not rec.staff_id:
                raise UserError(self.env._("Choose who taught %s.", rec.display_name))
            bookings = rec.sudo().booking_ids
            bookings.filtered(lambda b: b.state == "booked").write({"state": "no_show"})
            bookings.filtered(lambda b: b.state == "waiting").write({"state": "cancelled"})
            rec.sudo().state = "done"
            self.env["gym.commission"].sudo()._from_class(rec.sudo())
        return True

    def action_reopen(self):
        if not self.env.user.has_group(MANAGER) and not self.env.su:
            raise AccessError(self.env._("Only gym managers can reopen a class."))
        for rec in self.sudo():
            rec.commission_ids._take_back()
            rec.booking_ids.filtered(lambda b: b.state == "no_show").write({"state": "booked"})
            rec.state = "planned"

    def action_cancel(self):
        """The class does not take place. Sessions go back to everyone who was booked."""
        if not self.env.su and not self.env.user.has_group(RECEPTION):
            raise AccessError(self.env._("Only reception can cancel a class."))
        for rec in self:
            if rec.state != "planned":
                raise UserError(self.env._("%s is already closed.", rec.display_name))
            people = rec.sudo().booking_ids.filtered(lambda b: b.state in ("booked", "waiting", "attended"))
            rec.sudo().state = "cancelled"
            people.write({"state": "cancelled", "class_off": True})
        if len(self) == 1 and self.booking_ids.filtered("class_off"):
            return {"type": "ir.actions.act_window", "name": self.env._("People to Tell"), "res_model": "gym.class.booking", "view_mode": "list",
                    "domain": [("class_id", "=", self.id), ("class_off", "=", True)]}
        return True

    def action_open(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.display_name, "res_model": "gym.class", "view_mode": "form", "res_id": self.id}


class GymClassBooking(models.Model):
    _name = "gym.class.booking"
    _description = "Place in a Class"
    _order = "start desc, asked_at, id"
    _check_company_auto = True

    class_id = fields.Many2one("gym.class", required=True, readonly=True, ondelete="cascade", index=True, check_company=True)
    member_id = fields.Many2one("gym.member", required=True, readonly=True, ondelete="restrict", index=True, check_company=True)
    phone = fields.Char(related="member_id.phone")
    health_alert = fields.Char(related="member_id.health_alert")
    company_id = fields.Many2one(related="class_id.company_id", store=True, index=True)
    branch_id = fields.Many2one(related="class_id.branch_id", store=True)
    service_id = fields.Many2one(related="class_id.service_id", string="Type of Class", store=True)
    staff_id = fields.Many2one(related="class_id.staff_id", string="Trainer", store=True)
    start = fields.Datetime(related="class_id.start", store=True, index=True)
    class_state = fields.Selection(related="class_id.state", string="Class Status")
    state = fields.Selection([("booked", "Booked"), ("waiting", "Waiting"), ("attended", "Came"), ("no_show", "Did Not Come"), ("late", "Cancelled Late"),
                              ("cancelled", "Cancelled")], string="Status", default="booked", required=True, readonly=True, index=True)
    asked_at = fields.Datetime(readonly=True, default=fields.Datetime.now)
    moved_up = fields.Boolean(string="From Waiting List", readonly=True)
    class_off = fields.Boolean(string="Class Cancelled", readonly=True)
    cover = fields.Selection([("plan", "Membership"), ("package", "Package"), ("pay", "Pays")], string="Paid With", readonly=True)
    membership_id = fields.Many2one("gym.membership", readonly=True, ondelete="set null", index=True)
    package_line_id = fields.Many2one("gym.member.package.line", readonly=True, ondelete="restrict", index="btree_not_null")
    bill_line_ids = fields.One2many("gym.bill.line", "class_booking_id")
    bill_id = fields.Many2one("gym.bill", compute="_compute_bill_id")
    to_bill = fields.Boolean(compute="_compute_bill_id")

    compat.sql_constraints(locals(), ("once", "unique(class_id, member_id)", "This person is already on the list."))

    @api.depends("cover", "state", "bill_line_ids.bill_state")
    def _compute_bill_id(self):
        for rec in self:
            bills = rec.sudo().bill_line_ids.filtered(lambda l: l.bill_state != "cancelled").bill_id
            rec.bill_id = bills[:1]
            rec.to_bill = rec.cover == "pay" and rec.state in HOLDS and not bills

    @api.depends("member_id", "class_id")
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = "%s, %s" % (rec.member_id.name, rec.class_id.display_name)

    def _touch(self):
        compat.check_access(self.class_id, "write")
        if any(b.class_id.state != "planned" for b in self):
            raise UserError(self.env._("This class is closed."))

    def action_came(self):
        self._touch()
        if any(b.state not in ("booked", "attended", "no_show") for b in self):
            raise UserError(self.env._("Only people with a place can be marked as present."))
        self.sudo().write({"state": "attended"})

    def action_not_came(self):
        self._touch()
        self.filtered(lambda b: b.state == "attended").sudo().write({"state": "booked"})

    def action_cancel(self):
        """In time the session goes back. Late, it stays used, as the house rules say."""
        if not self.env.su and not self.env.user.has_group(RECEPTION):
            raise AccessError(self.env._("Only reception can cancel a place."))
        self._touch()
        for rec in self:
            branch = rec.branch_id
            late = rec.state == "booked" and branch.cancel_hours and rec.start - timedelta(hours=branch.cancel_hours) < branch._now()
            if rec.state not in ("booked", "waiting"):
                raise UserError(self.env._("Only a booked place can be cancelled."))
            rec.sudo().state = "late" if late else "cancelled"
        self.class_id._fill_places()

    def action_forgive(self):
        """Give the session of a late cancellation or missed class back."""
        if not self.env.user.has_group(MANAGER) and not self.env.su:
            raise AccessError(self.env._("Only gym managers can give the session back."))
        self.filtered(lambda b: b.state in ("late", "no_show")).sudo().write({"state": "cancelled"})

    def action_bill(self):
        self.ensure_one()
        if not self.bill_id:
            bill = self.env["gym.bill"].create({"member_id": self.member_id.id, "branch_id": self.branch_id.id})
            self.env["gym.bill.line"].sudo().create({"bill_id": bill.id, "kind": "service", "service_id": self.service_id.id, "staff_id": self.staff_id.id,
                                                     "class_booking_id": self.id, "name": self.class_id.display_name})
            return bill._open_form()
        return self.bill_id._open_form()

    def action_whatsapp(self):
        self.ensure_one()
        text = self.env._("Hello %(member)s, %(name)s will not take place. We are sorry.", member=self.member_id.name, name=self.class_id.display_name) if self.class_off \
            else self.env._("Hello %(member)s, you have a place in %(name)s.", member=self.member_id.name, name=self.class_id.display_name)
        return self.member_id._whatsapp(text)

    def action_open(self):
        return self.class_id.action_open()

    def _value(self):
        """What this place brought in before tax, to pay the trainer a share."""
        self.ensure_one()
        if self.cover == "package":
            return self.sudo().package_line_id.value
        return sum(self.sudo().bill_line_ids.filtered(lambda l: l.bill_state == "done").mapped("price_subtotal"))


class GymTimeOff(models.Model):
    _inherit = "gym.time.off"

    class_count = fields.Integer(string="Classes to Cover", compute="_compute_class_count")

    @api.depends("staff_id", "date_from", "date_to")
    def _compute_class_count(self):
        for off in self:
            off.class_count = self.env["gym.class"].search_count(off._class_domain()) if off.staff_id and off.date_from and off.date_to else 0

    def _class_domain(self):
        return [("staff_id", "in", self.staff_id.ids), ("state", "=", "planned"), ("start", "<", self.date_to), ("end", ">", self.date_from)]

    def action_view_classes(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Classes to Cover"), "res_model": "gym.class", "view_mode": "list,form", "domain": self._class_domain()}
