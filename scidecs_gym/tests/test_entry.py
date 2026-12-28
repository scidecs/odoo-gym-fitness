# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import GymCommon


@tagged("post_install", "-at_install")
class TestEntry(GymCommon):

    def setUp(self):
        super().setUp()
        self.front = self.env(user=self.desk)["gym.desk"]

    def answer(self, member=None):
        self.env.invalidate_all()
        return (member or self.member)._may_enter(self.branch)

    def test_card_opens_the_door(self):
        self.assertEqual((self.answer()["ok"], self.answer()["fix"]), (False, "renew"))
        rec = self.join(self.plan())
        self.assertTrue(self.member.card_code.isdigit() and len(self.member.card_code) == 10)
        found = self.front.find(self.member.card_code, self.branch.id)
        self.assertEqual([(p["id"], p["ok"]) for p in found], [(self.member.id, True)])
        card = self.front.let_in(self.member.id, self.branch.id)
        self.assertTrue(card["inside"])
        with self.assertRaises(UserError):
            self.front.let_in(self.member.id, self.branch.id)
        self.assertEqual(self.front.get_data(self.branch.id)["inside"][0]["name"], self.member.name)
        self.front.leave(card["inside"])
        self.assertFalse(self.front.card(self.member.id, self.branch.id)["inside"])
        self.env.invalidate_all()
        self.assertEqual((self.member.entry_count, rec.visits_used), (1, 1))

    def test_new_card_number(self):
        old = self.member.card_code
        self.member.with_user(self.desk).action_new_number()
        self.assertNotEqual(self.member.card_code, old)
        self.assertFalse(self.front.find(old, self.branch.id))

    def test_who_is_refused(self):
        self.join(self.plan(name="Morning", hour_from=0, hour_to=24))
        self.assertTrue(self.answer()["ok"])
        local = self.branch._local(self.branch._now())
        plan = self.member._membership().plan_id
        plan["on_" + ("mon", "tue", "wed", "thu", "fri", "sat", "sun")[local.weekday()]] = False
        self.assertEqual(self.answer()["fix"], "pass")
        plan.write({"on_" + d: True for d in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")})
        plan.branch_ids = self.env["gym.branch"].create({"name": "North", "company_id": self.company.id})
        self.assertEqual(self.answer()["fix"], "pass")
        plan.branch_ids = False
        self.member.with_user(self.boss).write({"blocked": True, "blocked_why": "Broke the rules"})
        self.assertEqual((self.answer()["ok"], self.answer()["why"]), (False, "Broke the rules"))

    def test_visit_card(self):
        card = self.plan(name="2 Visits", kind="pass", length=30, unit="day", price=500, visit_limit=2)
        self.join(card, start=self.branch._today() - timedelta(days=5))
        for days in (0, 1):
            with self.later(days):
                entry = self.member._enter(self.branch)
                entry.action_out()
                self.member._enter(self.branch).action_out()  # again on the same day is free
        with self.later(2):
            self.assertEqual(self.answer()["fix"], "renew")
            with self.assertRaises(UserError):
                self.member._enter(self.branch)

    def test_overdue_payment_stops_entry(self):
        self.branch.block_days = 3
        plan = self.plan(price=1000, split_max=2)
        bill = self.bill({"kind": "membership", "plan_id": plan.id})
        bill._split(2, 590, self.branch._today() + timedelta(days=10))
        bill._register_payment(590, self.cash)
        bill.action_finish()
        with self.later(12):
            self.assertTrue(self.answer()["ok"])
            self.assertTrue(any("overdue" in n for n in self.front.card(self.member.id, self.branch.id)["notes"]))
        with self.later(15):
            self.assertEqual(self.answer()["fix"], "pay")
            self.assertEqual(self.front.fix(self.member.id, "pay", self.branch.id)["context"]["default_bill_id"], bill.id)
            bill._register_payment(590, self.cash)
            self.assertTrue(self.answer()["ok"])

    def test_manager_may_make_an_exception(self):
        with self.assertRaises(AccessError):
            self.front.let_in(self.member.id, self.branch.id, "", True)
        self.env(user=self.boss)["gym.desk"].let_in(self.member.id, self.branch.id, "", True)
        self.assertEqual(self.env["gym.entry"].search([("member_id", "=", self.member.id)]).exception, "No membership yet")

    def test_guest_passes(self):
        self.join(self.plan(guest_passes=1))
        self.assertEqual(self.front.card(self.member.id, self.branch.id)["guests"], 1)
        self.front.let_in(self.member.id, self.branch.id, "Friend")
        with self.assertRaises(UserError):
            self.front.let_in(self.member.id, self.branch.id, "Second Friend")

    def test_trainers_let_nobody_in(self):
        with self.assertRaises(AccessError):
            self.env(user=self.trainer)["gym.desk"].let_in(self.member.id, self.branch.id)
        self.assertEqual(self.env(user=self.trainer)["gym.desk"].get_data(self.branch.id)["stats"], [])

    def test_lists_behind_the_numbers(self):
        self.join(self.plan(length=5, unit="day"))
        self.env["gym.lead"].create({"name": "Curious", "branch_id": self.branch.id, "follow_up": self.branch._today()})
        data = self.front.get_data(self.branch.id)
        self.assertEqual({s["key"]: s["count"] for s in data["stats"]}, {"inside": 0, "today": 0, "ending": 1, "due": 0, "risk": 0, "leads": 1})
        for stat in data["stats"]:
            action = self.front.open_list(stat["key"], self.branch.id)
            self.assertEqual(self.env(user=self.desk)[action["res_model"]].search_count(action["domain"]), stat["count"])

    def test_not_seen_lately(self):
        self.join(self.plan(), start=self.branch._today() - timedelta(days=60))
        risk = self.front._domain("risk", self.branch)
        self.assertEqual(self.env["gym.member"].search(risk), self.member)
        self.member._enter(self.branch)
        self.env.invalidate_all()
        self.assertFalse(self.env["gym.member"].search(risk))

    def test_progress_and_plans(self):
        self.member.goal_weight = 70
        first, second = self.env["gym.measure"].create([{"member_id": self.member.id, "date": self.branch._today() - timedelta(days=30), "height": 170, "weight": 80},
                                                        {"member_id": self.member.id, "weight": 77}])
        self.assertEqual((second.height, round(second.bmi, 1), round(second.change, 1), round(second.to_goal, 1)), (170, 26.6, -3, -7))
        squat = self.env["gym.exercise"].create({"name": "Squat", "muscle": "legs"})
        workout = self.env["gym.workout"].create({"name": "Start", "template": True, "line_ids": [(0, 0, {"day": "1", "exercise_id": squat.id, "reps": "12"})]})
        self.env["gym.workout.give"].create({"workout_id": workout.id, "member_ids": [(6, 0, (self.member | self.other).ids)]}).action_give()
        self.assertEqual(self.member.workout_ids.line_ids.exercise_id, squat)
        self.assertFalse(self.member.workout_ids.template)

    def test_equipment_and_lockers(self):
        machine = self.env["gym.equipment"].create({"name": "Treadmill", "branch_id": self.branch.id, "bought": self.branch._today() - timedelta(days=100), "every_days": 90})
        self.assertEqual(machine.next_service, self.branch._today() - timedelta(days=10))
        machine.log_ids = [(0, 0, {"kind": "service", "name": "Belt", "cost": 500})]
        self.assertEqual((machine.next_service, machine.cost), (self.branch._today() + timedelta(days=90), 500))
        locker = self.env["gym.locker"].create({"name": "1", "branch_id": self.branch.id, "member_id": self.member.id, "until": self.branch._today() - timedelta(days=1), "key": True})
        self.assertEqual(self.env["gym.locker"].search([("late", "=", True)]), locker)
        locker.action_free()
        self.assertFalse(locker.member_id or locker.key)
