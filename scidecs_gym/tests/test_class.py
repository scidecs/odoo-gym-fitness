# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged

from .common import GymCommon


@tagged("post_install", "-at_install")
class TestClass(GymCommon):

    def test_timetable_plans_the_weeks(self):
        self.branch.weeks_ahead = 2
        slot = self.env["gym.timetable"].create({"service_id": self.yoga.id, "branch_id": self.branch.id, "weekday": str(self.tomorrow.weekday()), "hour_from": 18, "staff_id": self.tara.id, "room_id": self.room.id})
        slot._plan()
        planned = self.env["gym.class"].search([("timetable_id", "=", slot.id)], order="start")
        self.assertEqual(planned[0].start, self.at(18))
        count = len(planned)
        self.env["gym.timetable"]._cron_plan()
        self.assertEqual(self.env["gym.class"].search_count([("timetable_id", "=", slot.id)]), count)
        planned[0]._book(self.member)
        slot.hour_from = 19
        after = self.env["gym.class"].search([("timetable_id", "=", slot.id)], order="start")
        self.assertEqual(after.filtered("booking_ids").start, self.at(18))  # people are booked, so it stays

    def test_classes_and_sessions_share_trainers_and_rooms(self):
        self.lesson(10, room_id=self.room.id)
        with self.assertRaises(ValidationError):
            self.book((self.stretch, self.tara, 10))
        nina = self._staff("Nina", self.yoga_skill)
        with self.assertRaises(ValidationError):
            self.book({"service_id": self.stretch.id, "staff_id": nina.id, "start": self.at(10), "room_id": self.room.id})
        with self.assertRaises(ValidationError):
            self.lesson(10.5)
        self.book((self.stretch, self.tara, 14))
        with self.assertRaises(ValidationError):
            self.lesson(14)
        found = self.env["gym.booking.line"]._find_times(self.branch, self.tomorrow, [(self.stretch, self.tara)], limit=100)
        self.assertFalse([m for m, _p in found if self.at(9) < m < self.at(11)])

    def test_nobody_is_in_two_places(self):
        self.lesson(10)._book(self.member)
        nina = self._staff("Nina", self.yoga_skill)
        with self.assertRaises(ValidationError):
            self.lesson(10.5, staff=nina)._book(self.member)
        with self.assertRaises(ValidationError):
            self.book((self.strength, self.asha, 10.5))
        self.book((self.strength, self.asha, 14))
        with self.assertRaises(UserError):
            self.lesson(14)._book(self.member)

    def test_who_pays_for_a_place(self):
        lesson = self.lesson()
        self.assertEqual(lesson._cover(self.member)[0], "pay")
        package = self.env["gym.package"].create({"name": "5 Classes", "price": 1000, "line_ids": [(0, 0, {"service_ids": [(6, 0, self.yoga.ids)], "sessions": 5})]})
        self.bill((package, self.asha), finish=True)
        self.assertEqual(lesson._cover(self.member)[0], "package")
        plan = self.plan(class_limit=1)
        self.join(plan)
        booking = lesson._book(self.member)
        self.assertEqual((booking.cover, self.member.package_ids.left), ("plan", 5))
        other = self.lesson(19.5)
        second = other._book(self.member)
        if self.branch._local(other.start).month == self.branch._local(lesson.start).month:
            self.assertEqual((second.cover, self.member.package_ids.left), ("package", 4))
        plan.classes = "none"
        self.assertEqual(self.lesson(8 + 1)._cover(self.member)[0], "package")

    def test_waiting_list_moves_up(self):
        self.branch.write({"remind_email": True, "cancel_hours": 0})
        third = self.env["gym.member"].create({"name": "Three", "email": "three@example.com", "marketing_ok": True})
        lesson = self.lesson().with_user(self.desk)
        first, second, waiting = lesson._book(self.member), lesson._book(self.other), lesson._book(third)
        self.assertEqual((waiting.state, lesson.taken, lesson.waiting), ("waiting", 2, 1))
        with self.assertRaises(UserError):
            lesson._book(self.member)
        first.action_cancel()
        self.assertEqual((waiting.state, waiting.moved_up, first.state), ("booked", True, "cancelled"))
        self.assertIn("next on the waiting list", self.env["mail.mail"].search([("model", "=", "gym.class.booking"), ("res_id", "=", waiting.id)]).body_html)
        self.assertEqual(lesson._book(self.member).state, "waiting")
        lesson.with_user(self.boss).capacity = 3
        self.assertEqual(lesson.waiting, 0)
        self.assertEqual(second.state, "booked")

    def test_late_cancellation_uses_the_session(self):
        self.branch.cancel_hours = 72
        package = self.env["gym.package"].create({"name": "5 Classes", "price": 1000, "line_ids": [(0, 0, {"service_ids": [(6, 0, self.yoga.ids)], "sessions": 5})]})
        self.bill((package, self.asha), finish=True)
        booking = self.lesson()._book(self.member)
        booking.with_user(self.desk).action_cancel()
        self.assertEqual((booking.state, self.member.package_ids.left), ("late", 4))
        with self.assertRaises(AccessError):
            booking.with_user(self.desk).action_forgive()
        booking.with_user(self.boss).action_forgive()
        self.assertEqual((booking.state, self.member.package_ids.left), ("cancelled", 5))

    def test_trainer_is_paid_for_the_class(self):
        self.asha.plan_id = self.env["gym.pay.plan"].create({"name": "Coach", "terms": "commission", "class_amount": 300, "class_head": 50, "class_from": 2, "class_share": 50})
        core = self._service("Core", self.training, 200, 30, self.strength_skill, kind="class", capacity=5)
        lesson = self.lesson(12, staff=self.asha, service=core)
        package = self.env["gym.package"].create({"name": "5 Classes", "price": 1000, "line_ids": [(0, 0, {"service_ids": [(6, 0, core.ids)], "sessions": 5})]})
        self.bill((package, self.ravi), finish=True)
        came, paid, missed = lesson._book(self.member), lesson._book(self.other), lesson._book(self.env["gym.member"].create({"name": "Three"}))
        with self.assertRaises(UserError):
            lesson.action_done()  # not started yet
        own = lesson.with_user(self.trainer)
        with self.later(2):
            (came | paid).with_user(self.trainer).action_came()
            own.action_done()
        self.assertEqual((lesson.came, missed.state), (2, "no_show"))
        self.assertEqual(lesson.sudo().commission_ids.amount, 300 + 50 + 100)  # fixed, one person above the first, half of a session worth 200
        bill = self.env["gym.bill"].browse(paid.with_user(self.desk).action_bill()["res_id"])
        self.assertEqual(bill.amount_untaxed, 200)
        self.pay(bill)
        self.assertEqual(sum(bill.sudo().commission_ids.mapped("amount")), 100)
        self.assertFalse(paid.to_bill)
        with self.assertRaises(AccessError):
            own.action_reopen()
        lesson.with_user(self.boss).action_reopen()
        self.assertEqual((lesson.state, len(lesson.sudo().commission_ids)), ("planned", 0))

    def test_cancelled_class_gives_everything_back(self):
        lesson = self.lesson()
        booking = lesson._book(self.member)
        action = lesson.with_user(self.desk).action_cancel()
        self.assertEqual((booking.state, booking.class_off, action["res_model"]), ("cancelled", True, "gym.class.booking"))
        self.assertIn("will%20not%20take%20place", booking.action_whatsapp()["url"].replace("+", "%20")) if self.member.phone else None

    def test_time_off_names_the_classes(self):
        self.lesson(10)
        off = self.env["gym.time.off"].create({"staff_id": self.tara.id, "date_from": self.at(9), "date_to": self.at(12)})
        self.assertEqual(off.class_count, 1)

    def test_targets_for_a_gym(self):
        base = {"staff_id": self.asha.id, "goal": 1}
        new, renewal = self.env["gym.target"].create([dict(base, measure="new", step_ids=[(0, 0, {"percent": 100, "kind": "each", "reward": 200})]), dict(base, measure="renewal")])
        plan = self.plan(length=1)
        self.join(plan)
        self.join(plan, member=self.other)
        self.join(plan)
        self.env.invalidate_all()
        self.assertEqual((new.reached, new.reward, renewal.reached), (2, 400, 1))

    def test_trainer_limits(self):
        lesson = self.lesson(staff=self.asha, service=self._service("Core", self.training, 200, 30, self.strength_skill, kind="class"))
        foreign = self.lesson(10)
        env = self.env(user=self.trainer)
        self.assertEqual(env["gym.class"].search([]), lesson)
        with self.assertRaises(AccessError):
            foreign.with_user(self.trainer).read(["note"])
        own = lesson.with_user(self.trainer)
        own.note = "Bring mats"
        for step in (lambda: own._book(self.member), lambda: own.action_cancel(), lambda: own.write({"capacity": 99})):
            with self.assertRaises(AccessError):
                step()
        lesson._book(self.member)
        mine = self.member.with_user(self.trainer)
        mine.goal = "fit"
        env["gym.measure"].create({"member_id": self.member.id, "weight": 80})
        with self.assertRaises(AccessError):
            mine.phone = "1"
        with self.assertRaises(AccessError):
            mine.read(["blocked"])
        with self.assertRaises(AccessError):
            self.member.with_user(self.desk).blocked = True
        with self.assertRaises(AccessError):
            env["gym.measure"].create({"member_id": self.other.id, "weight": 80})
        with self.assertRaises(AccessError):
            env["gym.membership"].create({"member_id": self.member.id})
