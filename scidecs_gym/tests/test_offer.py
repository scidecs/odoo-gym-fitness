# -*- coding: utf-8 -*-
from datetime import datetime, timedelta

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from .common import GymCommon


@tagged("post_install", "-at_install")
class TestOffer(GymCommon):

    def offer(self, **vals):
        return self.env["gym.offer"].create(dict({"name": "Offer", "scope": "services", "company_id": self.company.id}, **vals))

    def untaxed(self, *lines, **kw):
        return self.bill(*lines, **kw).amount_untaxed

    def test_kinds(self):
        offer = self.offer(kind="percent", value=20)
        self.assertEqual(self.untaxed((self.strength, self.asha), (self.protein, self.asha)), 1300)
        offer.write({"kind": "amount", "value": 300, "scope": "all"})
        self.assertEqual(self.untaxed((self.strength, self.asha), (self.protein, self.asha)), 1200)
        offer.write({"kind": "price", "value": 750, "scope": "services", "service_ids": [(6, 0, self.strength.ids)]})
        self.assertEqual(self.untaxed((self.strength, self.asha), (self.rehab, self.asha)), 2750)
        offer.write({"kind": "combo", "value": 2500, "service_ids": [(6, 0, (self.strength | self.rehab).ids)]})
        self.assertEqual(self.untaxed((self.strength, self.asha), (self.rehab, self.asha)), 2500)
        self.assertEqual(self.untaxed((self.strength, self.asha)), 1000)
        offer.write({"kind": "buy_get", "buy_qty": 2, "get_qty": 1, "service_ids": [(5, 0, 0)], "scope": "all"})
        self.assertEqual(self.untaxed((self.strength, self.asha), (self.rehab, self.asha), (self.protein, self.asha)), 3000)

    def test_best_one_wins(self):
        self.offer(name="Ten", kind="percent", value=10)
        best = self.offer(name="Thirty", kind="percent", value=30)
        bill = self.bill((self.strength, self.asha))
        self.assertEqual((bill.offer_id, bill.amount_untaxed, bill.discount_note), (best, 700, "Thirty"))
        bill.no_offer = True
        self.assertEqual(bill.amount_untaxed, 1000)

    def test_member_rate_or_offer(self):
        plan = self.env["gym.membership.plan"].create({"name": "Gold", "length": 1, "price": 0, "service_discount": 20})
        self.bill((plan, self.asha)).action_finish()
        offer = self.offer(kind="percent", value=10)
        bill = self.bill((self.strength, self.asha))
        self.assertEqual((bill.amount_untaxed, bill.discount_note), (800, "Gold"))
        offer.with_member = True
        bill = self.bill((self.strength, self.asha))
        self.assertEqual(bill.amount_untaxed, 720)
        self.pay(bill)

    def test_code(self):
        self.offer(name="Festive", kind="amount", value=200, code="Fest_1", min_amount=900)
        bill = self.bill((self.protein, self.asha))
        self.assertEqual(bill.amount_untaxed, 500)
        with self.assertRaises(UserError):
            bill._use_code("fest_1")
        with self.assertRaises(UserError):
            bill._use_code("FestX1")  # an underscore is not a wildcard
        bill = self.bill((self.strength, self.asha), user=self.desk)
        bill._use_code(" FEST_1 ")
        self.assertEqual(bill.amount_untaxed, 800)
        bill.action_remove_code()
        self.assertEqual(bill.amount_untaxed, 1000)
        with self.assertRaises(ValidationError):
            self.offer(code="FEST_1")

    def test_limits(self):
        offer = self.offer(kind="percent", value=50, limit_member=1, limit_total=2)
        self.bill((self.strength, self.asha), finish=True)
        self.assertEqual(self.untaxed((self.strength, self.asha)), 1000)
        third = self.env["gym.member"].create({"name": "Three"})
        waiting = self.bill((self.strength, self.asha), member=third)
        self.assertEqual(waiting.amount_untaxed, 500)
        self.bill((self.strength, self.asha), member=self.other, finish=True)
        self.assertEqual(offer.used_count, 2)
        with self.assertRaises(UserError):
            waiting.action_finish()

    def test_who(self):
        first = self.offer(name="First", kind="percent", value=50, who="first")
        self.bill((self.strength, self.asha), finish=True)
        self.assertEqual(self.untaxed((self.strength, self.asha)), 1000)
        first.write({"who": "birthday", "birthday_days": 3})
        today = self.branch._today()
        self.member.birthday = (today + timedelta(days=2)).replace(year=1992)
        self.assertEqual(self.untaxed((self.strength, self.asha)), 500)
        self.member.birthday = (today + timedelta(days=20)).replace(year=1992)
        self.assertEqual(self.untaxed((self.strength, self.asha)), 1000)
        tag = self.env["gym.tag"].create({"name": "VIP"})
        first.write({"who": "tag", "tag_ids": [(6, 0, tag.ids)]})
        self.assertEqual(self.untaxed((self.strength, self.asha)), 1000)
        self.member.tag_ids = tag
        self.assertEqual(self.untaxed((self.strength, self.asha)), 500)
        first.who = "lapsed"
        self.assertEqual(self.untaxed((self.strength, self.asha)), 1000)
        self.assertEqual(self.untaxed((self.strength, self.asha), visit_at=fields.Datetime.now() + timedelta(days=120)), 500)

    def test_happy_hours(self):
        # Wednesday 3 March 2027, on the clock of the branch.
        self.offer(kind="percent", value=50, hour_from=10, hour_to=13, on_thu=False)
        for day, hour, price in ((3, 11, 500), (3, 13, 1000), (3, 9.9, 1000), (4, 11, 1000)):
            self.assertEqual(self.untaxed((self.strength, self.asha), visit_at=self.branch._at(datetime(2027, 3, day).date(), hour)), price)

    def test_leap_birthday(self):
        offer = self.offer(who="birthday", birthday_days=1)
        born = fields.Date.to_date("1996-02-29")
        self.assertTrue(offer._near_birthday(born, fields.Date.to_date("2027-02-28")))
        self.assertTrue(offer._near_birthday(born, fields.Date.to_date("2028-02-29")))
        self.assertTrue(offer._near_birthday(fields.Date.to_date("1990-12-31"), fields.Date.to_date("2027-01-01")))

    def test_group_offer(self):
        self.offer(kind="percent", value=25, min_people=3)
        booking = self.book((self.strength, self.asha, 10), people=3)
        bill = self.env["gym.bill"].browse(booking.action_bill()["res_id"])
        self.assertEqual(bill.amount_untaxed, 750)
