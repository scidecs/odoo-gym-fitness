# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import api, fields, models

from . import compat
from .gym_booking import TAKES_TIME


class GymBoard(models.AbstractModel):
    """Data for the day board, the first screen of the app."""
    _name = "gym.board"
    _description = "Day Board"

    @api.model
    def get_data(self, day=False, branch_id=False):
        Line = self.env["gym.booking.line"]
        compat.check_access(Line, "read")
        reception = self.env.user.has_group("scidecs_gym.group_gym_reception")
        manager = self.env.user.has_group("scidecs_gym.group_gym_manager")
        branches = self.env["gym.branch"].search([("company_id", "=", self.env.company.id)])
        branch = branches.filtered(lambda b: b.id == branch_id) or branches[:1]
        if not branch:
            return {"empty": True, "manager": manager}
        day = fields.Date.to_date(day) or branch._today()
        start, end = branch._day_bounds(day)
        lines = Line.search([("branch_id", "=", branch.id), ("state", "in", TAKES_TIME + ("no_show",)), ("start", "<", end), ("end", ">", start)])
        team = self.env["gym.staff"].search([("branch_ids", "in", branch.ids), ("bookable", "=", True)])
        if not reception:
            team = team.filtered(lambda s: s.user_id == self.env.user)

        def minute(moment):
            """Minutes after midnight on the branch's clock."""
            return int((branch._local(moment) - fields.Datetime.to_datetime(day)).total_seconds() // 60)

        lessons = self.env["gym.class"].search([("branch_id", "=", branch.id), ("state", "!=", "cancelled"), ("start", "<", end), ("end", ">", start)])
        if not reception:
            lessons = lessons.filtered(lambda c: c.staff_id in team)
        columns, opens, closes = [], [branch.open_from * 60], [branch.open_to * 60]
        for person in team:
            work = [(minute(a), minute(b)) for a, b in person._windows(branch, day)]
            opens += [a for a, _b in work]
            closes += [b for _a, b in work]
            mine = lines.filtered(lambda l: person in (l.staff_id | l.staff2_id))
            columns.append({"id": person.id, "name": person.name, "role": dict(person._fields["role"]._description_selection(self.env))[person.role],
                            "image": bool(person.image_128), "color": person.color, "work": work, "items": self._lanes([self._item(l, minute) for l in mine] + [self._class_item(c, minute, branch) for c in lessons if c.staff_id == person])})
        loose = lines.filtered(lambda l: not l.staff_id)
        nobody = lessons.filtered(lambda c: not c.staff_id)
        if loose or nobody:
            columns.append({"id": 0, "name": self.env._("Nobody yet"), "role": "", "image": False, "color": 0, "work": [], "items": self._lanes([self._item(l, minute) for l in loose] + [self._class_item(c, minute, branch) for c in nobody])})
        opens += [minute(l.start) for l in lines] + [minute(c.start) for c in lessons]
        closes += [minute(l.busy_to) for l in lines] + [minute(c.end) for c in lessons]
        now = self.env["gym.branch"]._now()
        bookings = lines.booking_id
        return {
            "empty": False, "manager": manager, "reception": reception, "day": fields.Date.to_string(day), "today": fields.Date.to_string(branch._today()),
            "title": day.strftime("%A, %d %B %Y"), "branch_id": branch.id, "branches": [{"id": b.id, "name": b.name} for b in branches],
            "from": max(int(min(opens) // 60), 0), "to": min(-int(-max(closes) // 60), 24), "now": minute(now) if start <= now < end else -1,
            "step": int(branch.slot_minutes), "columns": columns, "has_services": bool(self.env["gym.service"].search_count([], limit=1)),
            "stats": {
                "booked": len(bookings.filtered(lambda b: b.state == "confirmed")), "here": len(bookings.filtered(lambda b: b.state in ("arrived", "in_service"))),
                "done": len(bookings.filtered(lambda b: b.state == "done")),
                "waiting": self.env["gym.waiting"].search_count([("state", "=", "waiting"), ("branch_id", "=", branch.id), ("date_from", "<=", day), ("date_to", ">=", day)]) if reception else 0},
        }

    @api.model
    def _item(self, line, minute):
        return {
            "id": line.id, "booking_id": line.booking_id.id, "from": minute(line.start), "to": minute(line.end), "free": minute(line.busy_to),
            "clock": line._clock(), "class_id": 0,
            "member": line.guest or line.member_id.name, "service": line.service_id.name, "room": line.room_id.name or "", "state": line.state,
            "alert": bool(line.member_id.health_alert), "package": bool(line.package_line_id), "lane": 0, "lanes": 1}

    @api.model
    def _class_item(self, lesson, minute, branch):
        return {
            "id": "class%s" % lesson.id, "class_id": lesson.id, "booking_id": 0, "from": minute(lesson.start), "to": minute(lesson.end), "free": minute(lesson.end),
            "clock": branch._local(lesson.start).strftime("%H:%M"), "member": lesson.service_id.name,
            "service": self.env._("%(taken)s of %(places)s places", taken=lesson.taken, places=lesson.capacity) + (self.env._(", %s waiting", lesson.waiting) if lesson.waiting else ""),
            "room": lesson.room_id.name or "", "state": "class_done" if lesson.state == "done" else "class", "alert": False, "package": False, "lane": 0, "lanes": 1}

    @api.model
    def _lanes(self, items):
        """Side by side where two sessions share the time."""
        items.sort(key=lambda i: (i["from"], -i["to"]))
        group, until = [], -1
        for item in items:
            if item["from"] >= until:
                group, until = [], -1
            taken = {i["lane"] for i in group if i["free"] > item["from"]}
            item["lane"] = next(n for n in range(len(items) + 1) if n not in taken)
            group.append(item)
            until = max(until, item["free"])
            wide = max(i["lane"] for i in group) + 1
            for i in group:
                i["lanes"] = wide
        return items

    @api.model
    def open_list(self, kind, day, branch_id):
        branch = self.env["gym.branch"].browse(branch_id)
        day = fields.Date.to_date(day)
        start, end = branch._day_bounds(day)
        if kind == "waiting":
            return {"type": "ir.actions.act_window", "name": self.env._("Waiting List"), "res_model": "gym.waiting", "views": [[False, "list"], [False, "form"]],
                    "domain": [("state", "=", "waiting"), ("branch_id", "=", branch.id), ("date_from", "<=", day), ("date_to", ">=", day)]}
        states = {"booked": ("confirmed",), "here": ("arrived", "in_service"), "done": ("done",)}[kind]
        return {"type": "ir.actions.act_window", "name": self.env._("Bookings"), "res_model": "gym.booking", "views": [[False, "list"], [False, "form"]],
                "domain": [("branch_id", "=", branch.id), ("state", "in", states), ("start", "<", end), ("end", ">", start)]}

    @api.model
    def load_starter(self):
        """Common sessions, classes, plans and exercises, so a new gym has something to start with. Prices are for the owner to set."""
        self.env["gym.service"].check_access_rights("create") if compat.ODOO_MAJOR < 18 else self.env["gym.service"].check_access("create")
        if self.env["gym.service"].with_context(active_test=False).search_count([("company_id", "=", self.env.company.id)], limit=1):
            return False
        env = self.env
        sets = [
            (self.env._("Personal Training"), "personal", [(self.env._("Personal Training"), 60, 1, False), (self.env._("Partner Training"), 60, 2, False), (self.env._("Fitness Assessment"), 45, 1, False)]),
            (self.env._("Strength and Cardio"), "class", [(self.env._("Circuit Training"), 45, 20, "studio"), (self.env._("Indoor Cycling"), 45, 15, "studio"), (self.env._("Core and Abs"), 30, 20, "studio")]),
            (self.env._("Mind and Body"), "class", [(self.env._("Yoga"), 60, 20, "studio"), (self.env._("Pilates"), 60, 12, "studio"), (self.env._("Stretching"), 30, 20, "studio")]),
            (self.env._("Dance"), "class", [(self.env._("Dance Fitness"), 60, 25, "studio")])]
        for i, (name, kind, items) in enumerate(sets):
            category = env["gym.service.category"].create({"name": name, "sequence": (i + 1) * 10, "color": i + 1})
            for j, (label, minutes, places, room) in enumerate(items):
                env["gym.service"].create({"name": label, "category_id": category.id, "kind": kind, "minutes": minutes, "room_kind": room, "price": 0.0, "sequence": j * 10,
                                           "max_people" if kind == "personal" else "capacity": places})
        if not env["gym.membership.plan"].with_context(active_test=False).search_count([("company_id", "=", env.company.id)], limit=1):
            for j, (label, kind, length, unit) in enumerate((
                    (self.env._("Monthly"), "member", 1, "month"), (self.env._("Quarterly"), "member", 3, "month"), (self.env._("Half-yearly"), "member", 6, "month"), (self.env._("Yearly"), "member", 12, "month"),
                    (self.env._("Free Trial, 3 Days"), "trial", 3, "day"), (self.env._("Day Pass"), "pass", 1, "day"))):
                env["gym.membership.plan"].create({"name": label, "kind": kind, "length": length, "unit": unit, "price": 0.0, "sequence": (j + 1) * 10, "freeze_days": 30 if length >= 6 else 0})
        if not env["gym.exercise"].with_context(active_test=False).search_count([("company_id", "=", env.company.id)], limit=1):
            for muscle, labels in (
                    ("chest", (self.env._("Bench Press"), self.env._("Push-up"), self.env._("Chest Fly"))), ("back", (self.env._("Lat Pulldown"), self.env._("Seated Row"), self.env._("Deadlift"))),
                    ("legs", (self.env._("Squat"), self.env._("Leg Press"), self.env._("Lunge"), self.env._("Calf Raise"))), ("shoulders", (self.env._("Shoulder Press"), self.env._("Lateral Raise"))),
                    ("arms", (self.env._("Biceps Curl"), self.env._("Triceps Pushdown"))), ("core", (self.env._("Plank"), self.env._("Crunch"), self.env._("Russian Twist"))),
                    ("cardio", (self.env._("Treadmill"), self.env._("Cycling"), self.env._("Rowing Machine"), self.env._("Skipping"))), ("stretch", (self.env._("Hamstring Stretch"), self.env._("Hip Stretch")))):
                env["gym.exercise"].create([{"name": label, "muscle": muscle} for label in labels])
        return True


class GymBranch(models.Model):
    _inherit = "gym.branch"

    def board_time(self, day, minute):
        """UTC moment of a click on the day board, or False when it has passed."""
        self.ensure_one()
        moment = self._at(fields.Date.to_date(day), int(minute) / 60.0)
        return False if moment < self._now() - timedelta(minutes=int(self.slot_minutes)) else fields.Datetime.to_string(moment)
