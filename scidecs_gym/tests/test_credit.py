# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import GymCommon


@tagged("post_install", "-at_install")
class TestCredit(GymCommon):

    def test_topup_with_extra(self):
        plan = self.env["gym.topup.plan"].create({"name": "Gold", "pay": 5000, "bonus": 1000, "bonus_days": 30})
        wizard = self.env(user=self.desk)["gym.topup"].create({"member_id": self.member.id, "plan_id": plan.id, "journal_id": self.cash.id})
        self.assertEqual(wizard.amount, 5000)
        wizard.action_topup()
        self.assertEqual((self.member.credit_paid, self.member.credit_bonus), (5000, 1000))
        self.assertEqual(self.receivable(self.member), -5000)  # an advance in accounting, only for the money received
        with self.later(31):
            self.assertEqual((self.member.credit_paid, self.member.credit_bonus), (5000, 0))

    def test_credit_pays_part_of_a_bill(self):
        self.topup(5000)
        bill = self.bill((self.strength, self.asha))
        bill.action_use_credit()
        self.assertEqual((bill.paid_use, bill.balance), (1180, 0))
        self.pay(bill)
        self.env.invalidate_all()
        self.assertEqual((self.member.credit_paid, self.receivable(self.member)), (3820, -3820))

    def test_part_credit_part_cash(self):
        self.topup(1000)
        self.topup(1000)
        bill = self.bill((self.rehab, self.asha))  # 2360
        bill.paid_use = 1500
        self.assertEqual(bill.balance, 860)
        self.pay(bill)
        self.env.invalidate_all()
        self.assertEqual((self.member.credit_paid, self.receivable(self.member)), (500, -500))

    def test_credit_with_money_still_owed(self):
        self.topup(1000)
        bill = self.bill((self.rehab, self.asha))
        bill.paid_use = 400
        bill.action_finish()
        self.check_invoice(bill)
        self.assertEqual(bill.balance, 1960)
        self.env.invalidate_all()
        self.assertEqual(self.member.credit_paid, 600)

    def test_bonus_lowers_the_bill(self):
        self.env["gym.credit"]._give_bonus(self.member, 590, "goodwill", "Sorry", 30)
        bill = self.bill((self.strength, self.asha))
        bill.action_use_credit()
        self.assertAlmostEqual(bill.amount_total, 590, delta=0.02)
        self.pay(bill)
        self.env.invalidate_all()
        self.assertLess(self.member.credit_bonus, 0.03)

    def test_not_more_than_there_is(self):
        self.topup(100)
        bill = self.bill((self.strength, self.asha))
        bill.paid_use = 500
        with self.assertRaises(UserError):
            bill.action_finish()

    def test_family_shares_credit(self):
        family = self.env["gym.family"].create({"name": "Family", "payer_id": self.member.id})
        self.other.family_id = family
        self.topup(2000)
        self.assertEqual(self.other.credit_paid, 2000)
        bill = self.bill((self.strength, self.asha), member=self.other)
        bill.action_use_credit()
        self.pay(bill)
        self.env.invalidate_all()
        self.assertEqual((self.member.credit_paid, self.receivable(self.member), self.receivable(self.other)), (820, -820, 0))

    def test_family_credit_and_own_cash(self):
        """The bill moves to the payer when their credit is used, together with what the member paid."""
        self.other.family_id = self.env["gym.family"].create({"name": "Family", "payer_id": self.member.id})
        self.topup(500)
        bill = self.bill((self.strength, self.asha), member=self.other)
        bill.paid_use = 500
        self.pay(bill)
        self.assertEqual((self.receivable(self.member), self.receivable(self.other)), (0, 0))

    def test_refund(self):
        self.topup(1000)
        self.env["gym.credit"]._give_bonus(self.member, 300, "goodwill", "Sorry")
        with self.assertRaises(UserError):
            self.env["gym.credit"]._refund(self.member, 1200, self.cash)
        change = {"member_id": self.member.id, "what": "refund", "amount": 400, "journal_id": self.cash.id}
        with self.assertRaises(AccessError):
            self.env(user=self.desk)["gym.credit.change"].create(change)
        self.env(user=self.boss)["gym.credit.change"].create(change).action_apply()
        self.env.invalidate_all()
        self.assertEqual((self.member.credit_paid, self.member.credit_bonus, self.receivable(self.member)), (600, 300, -600))
        bill = self.bill((self.strength, self.asha))
        bill.paid_use = 600
        self.pay(bill)
        self.assertEqual(self.receivable(self.member), 0)

    def test_transfer(self):
        self.topup(1000)
        self.env["gym.credit"]._transfer(self.member, self.other, 400)
        self.env.invalidate_all()
        self.assertEqual((self.member.credit_paid, self.other.credit_paid), (600, 400))
        self.assertEqual((self.receivable(self.member), self.receivable(self.other)), (-600, -400))
        bill = self.bill((self.strength, self.asha), member=self.other)
        bill.action_use_credit()
        self.pay(bill)
        self.assertEqual(self.receivable(self.other), 0)

    def test_gift_card(self):
        card = self.env["gym.gift.card"].browse(self.env(user=self.desk)["gym.gift.sell"].create({
            "buyer_id": self.member.id, "amount": 1500, "journal_id": self.cash.id}).action_sell()["res_id"])
        claim = self.env(user=self.desk)["gym.gift.claim"].create({"code": card.name.replace("-", " "), "member_id": self.other.id})
        claim.action_claim()
        self.env.invalidate_all()
        self.assertEqual((card.state, self.other.credit_paid), ("claimed", 1500))
        self.assertEqual((self.receivable(self.member), self.receivable(self.other)), (0, -1500))
        with self.assertRaises(UserError):
            claim.action_claim()

    def test_deposit(self):
        booking = self.book((self.strength, self.asha, 10))
        context = booking.action_deposit()["context"]
        self.env["gym.topup"].with_context(context).create({"amount": 300, "journal_id": self.cash.id}).action_topup()
        self.env.invalidate_all()
        self.assertEqual((booking.deposit, self.member.credit_paid), (300, 300))

    def test_cashback_and_referral(self):
        self.branch.write({"cashback_percent": 10, "referral_bonus": 250})
        self.member.referred_by_id = self.other
        self.bill((self.strength, self.asha), finish=True)
        self.env.invalidate_all()
        self.assertEqual((self.member.credit_bonus, self.other.credit_bonus), (118, 250))
        self.bill((self.strength, self.asha), finish=True)
        self.env.invalidate_all()
        self.assertEqual(self.other.credit_bonus, 250)

    def test_credit_list_filter(self):
        Credit = self.env["gym.credit"]
        self.topup(500)
        Credit._give_bonus(self.member, 100, "goodwill", "Sorry", 10)
        mine = [("member_id", "=", self.member.id)]
        self.assertEqual(Credit.search_count(mine + [("state", "=", "open")]), 2)
        self.assertEqual(Credit.search_count(mine + [("state", "!=", "open")]), 0)
        self.assertEqual(Credit.search_count(mine + [("state", "in", ["open", "expired"])]), 2)
        self.assertEqual(Credit.search_count(mine + [("state", "=", "used")]), 0)
        bill = self.bill((self.strength, self.asha))
        bill.action_use_credit()
        self.pay(bill)
        self.assertEqual(Credit.search_count(mine + [("state", "=", "used")]), 1)
