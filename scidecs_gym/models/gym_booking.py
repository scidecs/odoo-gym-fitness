# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import format_datetime

from . import compat

STATES = [("confirmed", "Booked"), ("arrived", "Arrived"), ("in_service", "Training"), ("done", "Done"),
          ("cancelled", "Cancelled"), ("no_show", "Did Not Come")]
TAKES_TIME = ("confirmed", "arrived", "in_service", "done")
MANAGER = "scidecs_gym.group_gym_manager"


def overlap(a, b):
    return any(x[0] < y[1] and x[1] > y[0] for x in a for y in b)


class GymBooking(models.Model):
    """Personal sessions of one member, alone or together with others."""
    _name = "gym.booking"
    _description = "Session Booking"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "start desc, id desc"
    _check_company_auto = True

    name = fields.Char(string="Booking No.", required=True, readonly=True, copy=False, default="New", index=True)
    member_id = fields.Many2one("gym.member", required=True, check_company=True, tracking=True, index=True, ondelete="restrict")
    branch_id = fields.Many2one("gym.branch", required=True, check_company=True, index=True,
                                default=lambda self: self.env["gym.branch"]._get())
    company_id = fields.Many2one(related="branch_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    state = fields.Selection(STATES, string="Status", required=True, default="confirmed", readonly=True, copy=False, tracking=True, index=True)
    line_ids = fields.One2many("gym.booking.line", "booking_id", string="Sessions", copy=True)
    start = fields.Datetime(compute="_compute_times", store=True, index=True)
    end = fields.Datetime(compute="_compute_times", store=True)
    people = fields.Integer(string="People", default=1, help="Members in this booking, for groups.")
    source = fields.Selection([("phone", "Phone"), ("walk_in", "Walk-in"), ("whatsapp", "WhatsApp"), ("social", "Social Media"),
                               ("repeat", "Repeat Booking"), ("other", "Other")], default="phone", string="Booked By")
    note = fields.Text()
    cancel_reason = fields.Char(copy=False)
    late_cancel = fields.Boolean(readonly=True, copy=False)
    allow_exception = fields.Boolean(string="Allowed by Manager", copy=False, tracking=True,
                                     help="Lets this booking lie outside working hours.")
    bill_ids = fields.One2many("gym.bill", "booking_id", string="Bills")
    bill_count = fields.Integer(compute="_compute_bill_count")
    deposit_ids = fields.One2many("gym.credit", "booking_id", string="Deposits")
    deposit = fields.Monetary(compute="_compute_deposit")
    amount = fields.Monetary(string="Price", compute="_compute_amount", store=True)
    warning = fields.Text(compute="_compute_warning")
    suggestion_ids = fields.Many2many("gym.service", string="Offer These Too", compute="_compute_suggestion_ids")
    phone = fields.Char(related="member_id.phone")
    reminded = fields.Boolean(readonly=True, copy=False)
    can_edit = fields.Boolean(compute="_compute_can_edit")
    is_manager = fields.Boolean(compute="_compute_can_edit")

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not self.env.su:
                vals.pop("state", None)
            if vals.get("name", "New") == "New":
                branch = self.env["gym.branch"].browse(vals.get("branch_id")) or self.env["gym.branch"]._get()
                vals["name"] = self.env["ir.sequence"].with_company(branch.company_id).next_by_code("gym.booking") or "New"
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su:
            if {"state", "name", "late_cancel"} & set(vals):
                raise AccessError(self.env._("Use the buttons on the booking."))
            if "allow_exception" in vals and not self.env.user.has_group(MANAGER):
                raise AccessError(self.env._("Only gym managers can allow an exception."))
            if {"member_id", "branch_id"} & set(vals) and any(b.state in ("done", "cancelled", "no_show") for b in self):
                raise UserError(self.env._("This visit is closed."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_used(self):
        if any(b.state in ("in_service", "done") or b.bill_ids or b.deposit_ids for b in self):
            raise UserError(self.env._("A visit that took place, has a bill or a deposit can't be deleted. Cancel it instead."))

    # ------------------------------------------------------------------ shown on the form
    @api.depends("line_ids.start", "line_ids.end")
    def _compute_times(self):
        for booking in self:
            booking.start = min(booking.line_ids.filtered("start").mapped("start"), default=False)
            booking.end = max(booking.line_ids.filtered("end").mapped("end"), default=False)

    @api.depends("line_ids.price", "line_ids.package_line_id")
    def _compute_amount(self):
        for booking in self:
            booking.amount = sum(l.price for l in booking.line_ids if not l.package_line_id)

    @api.depends("state")
    @api.depends_context("uid")
    def _compute_can_edit(self):
        reception = self.env.user.has_group("scidecs_gym.group_gym_reception")
        for booking in self:
            booking.is_manager = self.env.user.has_group(MANAGER)
            booking.can_edit = reception and booking.state in ("confirmed", "arrived", "in_service")

    def _compute_bill_count(self):
        for booking in self:
            booking.bill_count = len(booking.bill_ids)

    @api.depends("deposit_ids.amount")
    def _compute_deposit(self):
        for booking in self:
            booking.deposit = sum(booking.sudo().deposit_ids.filtered(lambda l: l.kind == "paid").mapped("amount"))

    @api.depends("member_id", "line_ids.service_id", "line_ids.person_id", "line_ids.with_ids", "branch_id")
    def _compute_warning(self):
        for booking in self:
            notes = []
            for member in (booking.member_id | booking.line_ids.person_id | booking.line_ids.with_ids):
                if member.health_alert:
                    notes.append("%s: %s" % (member.name, member.health_alert))
            for line in booking.line_ids:
                if line.service_id.advice:
                    notes.append(self.env._("%(service)s is not advised when: %(advice)s", service=line.service_id.name, advice=line.service_id.advice))
            if booking.member_id.no_show_count:
                notes.append(self.env._("Did not come %s time(s) before.", booking.member_id.no_show_count))
            booking.warning = "\n".join(dict.fromkeys(notes)) or False

    @api.depends("line_ids.service_id")
    def _compute_suggestion_ids(self):
        for booking in self:
            chosen = booking.line_ids.service_id
            booking.suggestion_ids = ((chosen.addon_ids | chosen.upgrade_id).filtered(lambda s: s.kind == "personal")) - chosen

    # ------------------------------------------------------------------ the visit, step by step
    def _to(self, state, allowed, **vals):
        compat.check_access(self, "write")
        for booking in self:
            if booking.state not in allowed:
                raise UserError(self.env._("%(name)s is %(state)s, so this isn't possible.", name=booking.name,
                                           state=dict(booking._fields["state"]._description_selection(self.env))[booking.state].lower()))
        self.sudo().write(dict(vals, state=state))

    def action_arrived(self):
        self._to("arrived", ("confirmed",))

    def action_start(self):
        for booking in self:
            if not booking.line_ids:
                raise UserError(self.env._("Add a session first."))
        self._to("in_service", ("confirmed", "arrived"))

    def action_finish(self):
        """The session was given."""
        for booking in self:
            if booking.state in ("confirmed", "arrived"):
                booking.action_start()
            booking._to("done", ("in_service",))
            booking._use_packages()
        return True

    def _use_packages(self):
        """Sessions paid in advance are taken off the package at once, so nobody has to open a bill for them."""
        self.ensure_one()
        booking = self.sudo()
        if booking.bill_ids.filtered(lambda b: b.state != "cancelled") or not all(
                l.package_line_id.left > 0 or (not l.guest and l.member_id._package_lines(l.service_id)) for l in booking.line_ids):
            return
        bill = self.env["gym.bill"].sudo()._from_booking(booking)
        if all(l.package_line_id for l in bill.line_ids):
            bill.action_finish()

    def action_bill(self):
        """Finish if needed, then open the bill of the visit."""
        self.ensure_one()
        if self.state != "done":
            self.action_finish()
        bill = self.bill_ids.filtered(lambda b: b.state != "cancelled")[:1]
        if not bill:
            bill = self.env["gym.bill"]._from_booking(self)
        return bill._open_form()

    def action_view_bills(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Bills"), "res_model": "gym.bill", "view_mode": "list,form",
                "domain": [("booking_id", "=", self.id)]}

    def action_cancel(self):
        now = self.env["gym.branch"]._now()
        for booking in self:
            late = bool(booking.start and booking.branch_id.cancel_hours
                        and booking.start - timedelta(hours=booking.branch_id.cancel_hours) < now)
            booking._to("cancelled", ("confirmed", "arrived"), late_cancel=late)
        return self._show_waiting()

    def action_no_show(self):
        self._to("no_show", ("confirmed",))
        return self._show_waiting()

    def action_reopen(self):
        """Put a cancelled booking back if the time is still free."""
        self._to("confirmed", ("cancelled", "no_show"), late_cancel=False)

    def _show_waiting(self):
        """After a place opens, say who is waiting for it."""
        waiting = self.env["gym.waiting"]
        for booking in self:
            waiting |= waiting._matches(booking)
        if not waiting:
            return True
        return {"type": "ir.actions.act_window", "name": self.env._("Waiting for This Time"), "res_model": "gym.waiting",
                "view_mode": "list,form", "domain": [("id", "in", waiting.ids)]}

    def action_charge_fee(self):
        self.ensure_one()
        if self.state != "no_show" and not (self.state == "cancelled" and self.late_cancel):
            raise UserError(self.env._("A fee is for members who did not come or cancelled late."))
        if not self.branch_id.fee_percent:
            raise UserError(self.env._("Set the fee for %s in Settings, Branches.", self.branch_id.name))
        bill = self.bill_ids.filtered(lambda b: b.state != "cancelled")[:1]
        if not bill:
            bill = self.env["gym.bill"].create({"member_id": self.member_id.id, "branch_id": self.branch_id.id, "booking_id": self.id})
            self.env["gym.bill.line"].sudo().create({
                "bill_id": bill.id, "kind": "fee", "quantity": 1,
                "product_id": self.env.ref("scidecs_gym.product_fee").id,
                "name": self.env._("Did not come: %s", self.name) if self.state == "no_show" else self.env._("Late cancellation: %s", self.name),
                "price_unit": self.currency_id.round(self.amount * self.branch_id.fee_percent / 100.0),
                "tax_ids": [(6, 0, self.branch_id.fee_tax_ids.ids)]})
        return bill._open_form()

    def action_deposit(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Take Deposit"), "res_model": "gym.topup", "view_mode": "form",
                "target": "new", "context": {"default_member_id": self.member_id._credit_owner().id, "default_booking_id": self.id}}

    def action_repeat(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Repeat This Booking"), "res_model": "gym.repeat",
                "view_mode": "form", "target": "new", "context": {"default_booking_id": self.id}}

    def action_move(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Move Booking"), "res_model": "gym.move",
                "view_mode": "form", "target": "new", "context": {"default_booking_id": self.id, "default_start": self.start}}

    def _shift(self, start):
        """Move the whole visit, keeping the order of its services."""
        for booking in self:
            if booking.state not in ("confirmed", "arrived"):
                raise UserError(self.env._("Only a visit that has not started can be moved."))
            delta = start - booking.start
            # All lines at once, so they are checked against other visits and not against each other's old times.
            for line in booking.line_ids.with_context(gym_skip_check=True):
                line.start += delta
            booking.line_ids._check_free()
            booking.message_post(body=self.env._("Moved to %s.", booking._when()))

    def _when(self):
        self.ensure_one()
        return format_datetime(self.env, self.start, tz=self.branch_id.tz) if self.start else ""

    def action_whatsapp(self):
        """Open WhatsApp with the booking details ready. Nothing is sent by Odoo."""
        self.ensure_one()
        return self.member_id._whatsapp(self.env._(
            "Hello %(member)s, your booking at %(branch)s is on %(when)s: %(services)s.", member=self.member_id.name,
            branch=self.branch_id.name, when=self._when(), services=", ".join(self.line_ids.service_id.mapped("name"))))

    def action_add_suggestions(self):
        """Add one suggested service from the form (its id comes in the context)."""
        self.ensure_one()
        service = self.env["gym.service"].browse(self.env.context.get("service_id")).exists()
        if service not in self.suggestion_ids:
            raise UserError(self.env._("Choose one of the suggested services."))
        last = self.line_ids.sorted("end")[-1:]
        staff = last.staff_id if last.staff_id._can_do(service) else self.env["gym.staff"]
        self.env["gym.booking.line"].create({"booking_id": self.id, "service_id": service.id, "staff_id": staff.id,
                                               "start": last.busy_to, "upsell": True, "sold_by_id": last.staff_id.id})

    @api.model
    def _cron_remind(self):
        """Email tomorrow's members, for branches that switched it on."""
        for branch in self.env["gym.branch"].search([("remind_email", "=", True)]):
            start, end = branch._day_bounds(branch._today() + timedelta(days=1))
            for booking in self.search([("branch_id", "=", branch.id), ("state", "=", "confirmed"), ("reminded", "=", False),
                                        ("start", ">=", start), ("start", "<", end)]):
                booking.reminded = True
                if booking.member_id.email and booking.member_id.marketing_ok:
                    self.env.ref("scidecs_gym.mail_reminder").send_mail(booking.id, email_values={"email_to": booking.member_id.email})


class GymBookingLine(models.Model):
    _name = "gym.booking.line"
    _description = "Personal Session"
    _order = "start, id"
    _check_company_auto = True

    booking_id = fields.Many2one("gym.booking", required=True, ondelete="cascade", index=True, check_company=True)
    branch_id = fields.Many2one(related="booking_id.branch_id", store=True, index=True)
    company_id = fields.Many2one(related="booking_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    state = fields.Selection(related="booking_id.state", store=True, index=True)
    person_id = fields.Many2one("gym.member", string="For", check_company=True, help="Empty: the member of the booking.")
    guest = fields.Char(string="Guest Name", help="For someone who is not a member yet.")
    with_ids = fields.Many2many("gym.member", string="Together With", check_company=True, help="Other members in the same session.")
    member_id = fields.Many2one("gym.member", compute="_compute_member_id", store=True, index=True)
    service_id = fields.Many2one("gym.service", string="Session", required=True, check_company=True, ondelete="restrict", index=True,
                                 domain="[('kind', '=', 'personal')]")
    staff_id = fields.Many2one("gym.staff", string="With", check_company=True, index=True, ondelete="restrict",
                               domain="[('bookable', '=', True)]")
    staff2_id = fields.Many2one("gym.staff", string="Second Person", check_company=True, index=True, ondelete="restrict",
                                domain="[('bookable', '=', True)]")
    room_id = fields.Many2one("gym.room", string="Room", check_company=True, index=True, ondelete="restrict",
                              domain="[('branch_id', '=', branch_id)]")
    start = fields.Datetime(required=True, index=True)
    minutes = fields.Integer(string="Min", compute="_compute_minutes", store=True, readonly=False)
    end = fields.Datetime(compute="_compute_end", store=True, index=True)
    busy_to = fields.Datetime(string="Free Again", compute="_compute_end", store=True, index=True)
    price = fields.Monetary(compute="_compute_price", store=True, readonly=False)
    package_line_id = fields.Many2one("gym.member.package.line", string="From Package", check_company=True)
    package_choice_ids = fields.Many2many("gym.member.package.line", compute="_compute_package_choice_ids")
    upsell = fields.Boolean(string="Upsell", help="Sold on top of what the member asked for.")
    sold_by_id = fields.Many2one("gym.staff", string="Sold By", check_company=True)
    workout = fields.Text(string="What Was Trained")
    color = fields.Integer(related="staff_id.color")
    health_alert = fields.Char(related="member_id.health_alert")

    @api.depends("person_id", "booking_id.member_id")
    def _compute_member_id(self):
        for line in self:
            line.member_id = line.person_id or line.booking_id.member_id

    # One method per field, so that giving a price does not leave the minutes empty, or the other way round.
    @api.depends("service_id", "staff_id")
    def _compute_minutes(self):
        for line in self:
            line.minutes = line.service_id._for_staff(line.staff_id)[1] if line.service_id else 0

    @api.depends("service_id", "staff_id", "with_ids")
    def _compute_price(self):
        for line in self:
            line.price = line.service_id._for_staff(line.staff_id)[0] + line.service_id.extra_price * len(line.with_ids) if line.service_id else 0.0

    @api.depends("start", "minutes", "service_id")
    def _compute_end(self):
        for line in self:
            if not line.start:
                line.end = line.busy_to = False
                continue
            line.end = line.start + timedelta(minutes=line.minutes)
            line.busy_to = line.end + timedelta(minutes=line.service_id.clean_minutes)

    @api.depends("service_id", "person_id", "booking_id.member_id")
    def _compute_package_choice_ids(self):
        for line in self:
            member = (line.person_id or line.booking_id.member_id)._origin
            line.package_choice_ids = member._package_lines(line.service_id._origin) if member and line.service_id else False

    @api.depends("service_id", "guest", "member_id")
    @api.depends_context("gym_service_only")
    def _compute_display_name(self):
        for line in self:
            who = "" if self.env.context.get("gym_service_only") else line.guest or line.member_id.name
            line.display_name = ", ".join(filter(None, [who, line.service_id.name]))

    @api.onchange("service_id")
    def _onchange_service_id(self):
        if self.service_id and not self.start:
            others = self.booking_id.line_ids.filtered("busy_to")
            self.start = max(others.mapped("busy_to"), default=False) or fields.Datetime.now().replace(second=0)

    # ------------------------------------------------------------------ no double booking
    def _staff_busy(self):
        """When the trainer is occupied, break included."""
        self.ensure_one()
        return [(self.start, self.busy_to)]

    # Not on "minutes": it is computed while the end is, and the end would still be missing here. write() covers it.
    @api.constrains("start", "busy_to", "staff_id", "staff2_id", "room_id", "service_id", "state", "with_ids", "person_id")
    def _check_free(self):
        if self.env.context.get("gym_skip_check"):
            return
        lines = self.filtered(lambda l: l.state in ("confirmed", "arrived", "in_service"))
        if not lines:
            return
        staff, rooms = lines.staff_id | lines.staff2_id, lines.room_id
        # Two people booking the same person or room at once: the second waits, Odoo tries again and then sees the first booking.
        for table, ids in (("gym_staff", staff.ids), ("gym_room", rooms.ids)):
            if ids:
                self.env.cr.execute("UPDATE %s SET write_date = write_date WHERE id IN %%s" % table, [tuple(sorted(ids))])
        self.env.flush_all()
        everyone = self.sudo().with_context(active_test=False)
        for line in lines:
            if not 0 < line.minutes <= 720:
                raise ValidationError(self.env._("%s must take between 1 minute and 12 hours.", line.service_id.name))
            branch, people = line.branch_id, line.staff_id | line.staff2_id
            if line.staff2_id and line.staff2_id == line.staff_id:
                raise ValidationError(self.env._("Choose two different people for %s.", line.service_id.name))
            if line.service_id.kind != "personal":
                raise ValidationError(self.env._("%s is a group class. Book a place in Classes.", line.service_id.name))
            if 1 + len(line.with_ids) > line.service_id.max_people:
                raise ValidationError(self.env._("%(service)s is for up to %(people)s people.", service=line.service_id.name, people=line.service_id.max_people))
            day = branch._local(line.start).date()
            for person in people:
                if branch not in person.branch_ids:
                    raise ValidationError(self.env._("%(staff)s does not work at %(branch)s.", staff=person.name, branch=branch.name))
                if not person._can_do(line.service_id):
                    raise ValidationError(self.env._("%(staff)s does not have the skills for %(service)s.", staff=person.name, service=line.service_id.name))
                if line.state == "confirmed" and not line.booking_id.allow_exception:
                    windows = person._windows(branch, day)
                    if not all(any(a <= s and e <= b for a, b in windows) for s, e in line._staff_busy_visible()):
                        raise ValidationError(self.env._("%(staff)s is not working at %(when)s.", staff=person.name, when=line._clock()))
            members = line.member_id | line.with_ids
            if members and not line.booking_id.allow_exception:
                # Lines of one booking may overlap when it is for several people.
                twice = everyone.search([("id", "!=", line.id), ("state", "in", TAKES_TIME), ("start", "<", line.end), ("end", ">", line.start),
                                         "|", ("member_id", "in", members.ids), ("with_ids", "in", members.ids)])
                twice = twice.filtered(lambda o: o.booking_id != line.booking_id or line.booking_id.people < 2)[:1]
                if twice:
                    raise ValidationError(self.env._("%(member)s already has a session from %(from)s to %(to)s.", **{
                        "member": (members & (twice.member_id | twice.with_ids))[0].name, "from": twice._clock(), "to": twice._clock(twice.end)}))
                self.env["gym.class"]._check_elsewhere(members, line.start, line.end)
            near = everyone.search([("id", "!=", line.id), ("state", "in", TAKES_TIME), ("start", "<", line.busy_to), ("busy_to", ">", line.start),
                                    "|", "|", ("staff_id", "in", people.ids), ("staff2_id", "in", people.ids), ("room_id", "in", line.room_id.ids)])
            for other in near:
                shared = people & (other.staff_id | other.staff2_id)
                if shared and overlap(line._staff_busy(), other._staff_busy()):
                    raise ValidationError(self.env._("%(staff)s is already booked from %(from)s to %(to)s.", **{
                        "staff": shared[0].name, "from": other._clock(), "to": other._clock(other.busy_to)}))
            self.env["gym.class"]._check_clash(people, line.room_id, line.start, line.busy_to)
            if line.room_id:
                if line.room_id.branch_id != branch:
                    raise ValidationError(self.env._("%s belongs to another branch.", line.room_id.name))
                inside = near.filtered(lambda o: o.room_id == line.room_id)
                # Enough places at every moment: it can only get fuller when another visit starts.
                for moment in [line.start] + [o.start for o in inside if o.start > line.start]:
                    if 1 + sum(o.start <= moment < o.busy_to for o in inside) > line.room_id.places:
                        raise ValidationError(self.env._("%(room)s is taken at %(when)s.", room=line.room_id.name, when=line._clock(moment)))

    def _staff_busy_visible(self):
        """Working hours must cover the session itself; the break may run past closing time."""
        return [(self.start, self.end)]

    def _clock(self, moment=None):
        return self.branch_id._local(moment or self.start).strftime("%H:%M")

    @api.constrains("package_line_id", "service_id", "person_id")
    def _check_package(self):
        for line in self.filtered("package_line_id"):
            package = line.sudo().package_line_id
            if line.service_id not in package.service_ids or package.member_package_id.member_id not in line.member_id._package_people():
                raise ValidationError(self.env._("This package does not cover %s for this member.", line.service_id.name))

    # ------------------------------------------------------------------ rights and closed visits
    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        for line in lines:
            if line.booking_id.state in ("cancelled", "no_show") or (line.booking_id.state == "done" and not self.env.su):
                raise UserError(self.env._("This visit is closed."))
            if not line.room_id and line.service_id.room_kind:
                line.room_id = line._free_room()
        return lines

    def write(self, vals):
        if not self.env.su:
            fixed = {"service_id", "staff_id", "staff2_id", "start", "minutes", "price", "booking_id", "package_line_id", "with_ids"} & set(vals)
            if fixed and any(l.booking_id.state in ("done", "cancelled", "no_show") for l in self):
                raise UserError(self.env._("This visit is closed."))
            if not self.env.user.has_group("scidecs_gym.group_gym_reception") and set(vals) - {"workout"}:
                raise AccessError(self.env._("Ask reception to change the booking."))
        res = super().write(vals)
        if "minutes" in vals:
            self._check_free()
        return res

    @api.ondelete(at_uninstall=False)
    def _unlink_except_done(self):
        if any(l.state == "done" for l in self):
            raise UserError(self.env._("This visit is closed."))

    def _free_room(self):
        self.ensure_one()
        rooms = self.env["gym.room"].search([("branch_id", "=", self.branch_id.id), ("kind", "=", self.service_id.room_kind)])
        near = self.sudo().search([("id", "!=", self.id), ("state", "in", TAKES_TIME), ("start", "<", self.busy_to),
                                   ("busy_to", ">", self.start), ("room_id", "in", rooms.ids)])
        return next((r for r in rooms if len(near.filtered(lambda l: l.room_id == r)) < r.places), self.env["gym.room"])

    def action_open(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.booking_id.name, "res_model": "gym.booking", "view_mode": "form", "res_id": self.booking_id.id}

    # ------------------------------------------------------------------ find a free time
    @api.model
    def _find_times(self, branch, day, wishes, gender=False, limit=60):
        """Free start times on a day for services done one after the other.

        ``wishes`` is [(service, staff or empty)]. Each answer is (start, [(service, staff, second person, room, start)]).
        """
        Staff = self.env["gym.staff"]
        team = Staff.search([("branch_ids", "in", branch.ids), ("bookable", "=", True)])
        rooms = self.env["gym.room"].search([("branch_id", "=", branch.id)])
        day_start, day_end = branch._day_bounds(day)
        taken = self.sudo().search([("state", "in", TAKES_TIME), ("start", "<", day_end), ("busy_to", ">", day_start),
                                    "|", "|", ("staff_id", "in", team.ids), ("staff2_id", "in", team.ids), ("room_id", "in", rooms.ids)])
        busy = {person: [] for person in team}
        room_busy = {room: [] for room in rooms}
        for line in taken:
            for person in line.staff_id | line.staff2_id:
                if person in busy:
                    busy[person] += line._staff_busy()
            if line.room_id in room_busy:
                room_busy[line.room_id].append((line.start, line.busy_to))
        for lesson in self.env["gym.class"].sudo().search([("state", "!=", "cancelled"), ("start", "<", day_end), ("end", ">", day_start),
                                                           "|", ("staff_id", "in", team.ids), ("room_id", "in", rooms.ids)]):
            if lesson.staff_id in busy:
                busy[lesson.staff_id].append((lesson.start, lesson.end))
            if lesson.room_id in room_busy:
                room_busy[lesson.room_id] += [(lesson.start, lesson.end)] * lesson.room_id.places
        windows = {person: person._windows(branch, day) for person in team}
        step = timedelta(minutes=int(branch.slot_minutes))
        now, moment, found = self.env["gym.branch"]._now(), branch._at(day, branch.open_from), []
        starts = [a for w in windows.values() for a, _b in w]
        moment = min(starts + [moment])
        last = max([b for w in windows.values() for _a, b in w], default=moment)
        load = {person: sum((b - a).total_seconds() for a, b in busy[person]) for person in team}
        while moment < last and len(found) < limit:
            if moment >= now - step:
                plan = self._plan_from(moment, wishes, team, rooms, busy, room_busy, windows, load, gender)
                if plan:
                    found.append((moment, plan))
            moment += step
        return found

    @api.model
    def _plan_from(self, moment, wishes, team, rooms, busy, room_busy, windows, load, gender):
        plan, mine, my_rooms, previous = [], {}, {}, None
        for service, wanted in wishes:
            chosen = []
            order = sorted(team, key=lambda p: (p != previous, load[p], p.sequence, p.id))
            for person in ([wanted] if wanted else order) + (order if service.staff_needed == "2" else []):
                if person in chosen or person not in windows or not person._can_do(service, gender if person != wanted else False):
                    continue
                minutes = service._for_staff(chosen[0] if chosen else person)[1]
                end = moment + timedelta(minutes=minutes)
                clean = end + timedelta(minutes=service.clean_minutes)
                work, hands = [(moment, end)], [(moment, clean)]
                if all(any(x <= s and e <= y for x, y in windows[person]) for s, e in work if s < e) and not overlap(
                        hands, busy[person] + mine.get(person, [])):
                    chosen.append(person)
                    times = (end, clean, hands)
                if len(chosen) == int(service.staff_needed):
                    break
            if len(chosen) < int(service.staff_needed):
                return None
            end, clean, hands = times
            room = self.env["gym.room"]
            fitting = rooms.filtered(lambda r: r.kind == service.room_kind) if service.room_kind else room
            if fitting:
                room = next((r for r in fitting if sum(overlap([(moment, clean)], [slot]) for slot in room_busy[r] + my_rooms.get(r, [])) < r.places), None)
                if room is None:
                    return None
                my_rooms.setdefault(room, []).append((moment, clean))
            for person in chosen:
                mine.setdefault(person, []).extend(hands)
            plan.append((service, chosen[0], chosen[1] if len(chosen) > 1 else self.env["gym.staff"], room, moment))
            previous, moment = chosen[0], end
        return plan


class GymWaiting(models.Model):
    _name = "gym.waiting"
    _description = "Waiting List"
    _order = "date_from, id"
    _check_company_auto = True

    member_id = fields.Many2one("gym.member", required=True, check_company=True, ondelete="cascade")
    phone = fields.Char(related="member_id.phone")
    branch_id = fields.Many2one("gym.branch", required=True, check_company=True, default=lambda self: self.env["gym.branch"]._get())
    company_id = fields.Many2one(related="branch_id.company_id", store=True, index=True)
    service_ids = fields.Many2many("gym.service", string="Sessions", required=True, check_company=True)
    staff_id = fields.Many2one("gym.staff", string="Only With", check_company=True)
    date_from = fields.Date(string="From", required=True, default=compat.today)
    date_to = fields.Date(string="Until", required=True, default=compat.today)
    note = fields.Char()
    state = fields.Selection([("waiting", "Waiting"), ("booked", "Booked"), ("dropped", "Dropped")], string="Status", default="waiting", required=True)

    @api.constrains("date_from", "date_to")
    def _check_dates(self):
        for rec in self:
            if rec.date_from > rec.date_to:
                raise ValidationError(self.env._("The last day must not be before the first."))

    @api.model
    def _matches(self, booking):
        """People waiting for a day, a person and a service like the ones that just became free."""
        if not booking.start:
            return self.browse()
        day = booking.branch_id._local(booking.start).date()
        found = self.search([("state", "=", "waiting"), ("branch_id", "=", booking.branch_id.id), ("date_from", "<=", day), ("date_to", ">=", day)])
        staff, minutes = booking.line_ids.staff_id, sum(booking.line_ids.mapped("minutes"))
        return found.filtered(lambda w: (not w.staff_id or w.staff_id in staff) and min(w.service_ids.mapped("minutes"), default=0) <= minutes)

    def action_book(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("New Booking"), "res_model": "gym.book", "view_mode": "form",
                "target": "new", "context": {
                    "default_member_id": self.member_id.id, "default_branch_id": self.branch_id.id, "default_waiting_id": self.id,
                    "default_staff_id": self.staff_id.id, "default_service_ids": [(6, 0, self.service_ids.ids)],
                    "default_day": max(self.date_from, self.branch_id._today())}}

    def action_drop(self):
        self.state = "dropped"


class GymBranch(models.Model):
    _inherit = "gym.branch"

    def _stock_out(self, items, origin, usage="customer", back=False):
        """Take sold products from the branch. ``back`` returns them."""
        self.ensure_one()
        items = [(product, quantity) for product, quantity in items if compat.is_stocked(product) and quantity > 0]
        if not items:
            return self.env["stock.move"].sudo()
        source = self._stock_location()
        Location = self.env["stock.location"].sudo()
        company = [("company_id", "in", (self.company_id.id, False))]
        target = Location.search([("usage", "=", usage)] + company, limit=1) or Location.search([("usage", "=", "inventory")] + company, limit=1)
        if back:
            source, target = target, source
        Move = self.env["stock.move"].sudo().with_company(self.company_id)
        moves = Move
        for product, quantity in items:
            vals = {"product_id": product.id, "product_uom_qty": quantity, compat.move_uom_field(self.env): product.uom_id.id,
                    "location_id": source.id, "location_dest_id": target.id, "company_id": self.company_id.id, "origin": origin}
            if compat.has_field(self.env, "stock.move", "name"):
                vals["name"] = origin
            moves |= Move.create(vals)
        moves._action_confirm(merge=False)
        moves._action_assign()
        for move in moves:
            move.quantity = move.product_uom_qty
            move.picked = True
        moves._action_done()
        return moves
