# -*- coding: utf-8 -*-
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import GymCommon


@tagged("post_install", "-at_install")
class TestAccess(GymCommon):

    def test_trainer_sees_own_work(self):
        mine = self.book((self.strength, self.asha, 10))
        theirs = self.book((self.strength, self.ravi, 10), member=self.other)
        env = self.env(user=self.trainer)
        self.assertEqual(env["gym.booking"].search([]), mine)
        self.assertEqual(env["gym.booking.line"].search([]), mine.line_ids)
        self.assertEqual(env["gym.member"].search([]), self.member)
        with self.assertRaises(AccessError):
            theirs.with_user(self.trainer).read(["note"])
        for model in ("gym.bill", "gym.credit", "gym.pay.plan"):
            with self.assertRaises(AccessError):
                env[model].search([])
        with self.assertRaises(AccessError):
            self.ravi.with_user(self.trainer).read(["salary"])

    def test_trainer_does_the_visit(self):
        booking = self.book((self.rehab, self.asha, 10), (self.stretch, self.tara, 12))
        own = booking.with_user(self.trainer)
        own.action_arrived()
        own.action_start()
        line = self.env(user=self.trainer)["gym.booking.line"].search([("booking_id", "=", booking.id)])
        self.assertEqual(line.staff_id, self.asha)
        line.workout = "Knee bends, 3 x 12"
        with self.assertRaises(AccessError):
            line.price = 1
        own.action_finish()
        self.assertEqual(booking.state, "done")
        with self.assertRaises(AccessError):
            own.action_bill()

    def test_trainer_sees_own_pay(self):
        self.bill((self.strength, self.asha), (self.strength, self.ravi), finish=True)
        env = self.env(user=self.trainer)
        self.assertEqual(env["gym.commission"].search([]).staff_id, self.asha)
        self.asha.plan_id = self.env["gym.pay.plan"].create({"name": "P"})
        self.asha.salary = 1000
        record = self.env["gym.pay.statement"].create({"staff_id": self.asha.id})
        record.action_calculate()
        self.assertFalse(env["gym.pay.statement"].search([]))
        record.action_confirm()
        env.invalidate_all()
        self.assertEqual(env["gym.pay.statement"].search([]).line_ids.amount, 1000)
        with self.assertRaises(AccessError):
            env["gym.pay.statement"].search([]).line_ids.amount = 5000

    def test_reception_cannot_touch_prices_or_pay(self):
        env = self.env(user=self.desk)
        for model, vals in (("gym.offer", {"name": "Free", "value": 100}), ("gym.pay.statement", {"staff_id": self.asha.id}), ("gym.package", {"name": "P", "price": 1})):
            with self.assertRaises(AccessError):
                env[model].create(vals)
        with self.assertRaises(AccessError):
            self.strength.with_user(self.desk).price = 1
        with self.assertRaises(AccessError):
            self.asha.with_user(self.desk).read(["salary"])
        with self.assertRaises(AccessError):
            env["gym.credit"].create({"name": "Free", "member_id": self.member.id, "kind": "bonus", "reason": "goodwill", "date": "2027-01-01", "amount": 999})
        with self.assertRaises(AccessError):
            env["gym.pay.plan"].search([])

    def test_fields_the_app_sets(self):
        booking = self.book((self.strength, self.asha, 10), user=self.desk)
        with self.assertRaises(AccessError):
            booking.state = "done"
        bill = self.bill((self.strength, self.asha), user=self.desk, state="done")
        self.assertEqual(bill.state, "draft")
        with self.assertRaises(AccessError):
            bill.line_ids.net_unit = 1
        with self.assertRaises(AccessError):
            self.bill({"kind": "fee", "product_id": self.env.ref("scidecs_gym.product_fee").id, "price_unit": 1}, user=self.desk)
        with self.assertRaises(AccessError):
            bill.with_user(self.trainer).action_finish()

    def test_companies_are_separate(self):
        other = self.env["res.company"].create({"name": "Second Gym"})
        branch = self.env["gym.branch"]._get(other)
        member = self.env["gym.member"].create({"name": "Elsewhere", "company_id": other.id, "branch_id": branch.id})
        self.assertNotIn(member, self.env(user=self.boss)["gym.member"].search([]))
        with self.assertRaises(UserError):
            self.book((self.strength, self.asha, 10), member=member)
