# -*- coding: utf-8 -*-
from datetime import date, timedelta

from dateutil.relativedelta import relativedelta

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, tagged

from .common import GymCommon


@tagged("post_install", "-at_install")
class TestMembership(GymCommon):

    def setUp(self):
        super().setUp()
        self.today = self.branch._today()

    def test_join_at_the_desk(self):
        plan = self.plan(joining_fee=1000)
        with Form(self.env(user=self.desk)["gym.join"].with_context(default_branch_id=self.branch.id)) as form:
            form.new_name = "New Person"
            form.plan_id = plan
            self.assertEqual((form.price, form.joining_fee, form.end_date), (12000, 1000, self.today + relativedelta(years=1, days=-1)))
        bill = self.env["gym.bill"].browse(form.record.action_join()["res_id"])
        self.assertEqual(bill.amount_total, 15340)
        with self.assertRaises(AccessError):  # the desk cannot lower the joining fee
            self.env(user=self.desk)["gym.join"].create({"member_id": self.other.id, "plan_id": plan.id, "joining_fee": 0}).action_join()
        self.pay(bill)
        member = bill.member_id
        self.env.invalidate_all()
        self.assertEqual((member.status, member.member_until, member.membership_ids.how), ("active", self.today + relativedelta(years=1, days=-1), "new"))
        again = self.env["gym.join"].create({"member_id": member.id, "plan_id": plan.id})
        self.assertEqual((again.joining_fee, again.start_date), (0, member.member_until + timedelta(days=1)))

    def test_free_trial_needs_no_bill(self):
        trial = self.plan(name="Trial", kind="trial", length=3, unit="day", price=0)
        lead = self.env["gym.lead"].create({"name": "Curious", "phone": "+91 90000 77777", "branch_id": self.branch.id})
        self.env["gym.join"].with_context(lead.action_trial()["context"]).create({}).action_join()
        self.env.invalidate_all()
        self.assertEqual((lead.state, lead.member_id.membership_ids.how, lead.member_id._may_enter(self.branch)["ok"]), ("trial", "pass", True))
        self.assertFalse(trial.counts)
        action = lead.action_join()
        self.join(self.plan(), member=lead.member_id)
        self.assertEqual(action["context"]["default_lead_id"], lead.id)
        self.assertEqual(lead.member_id.membership_ids.filtered("plan_id.counts").how, "new")

    def test_end_of_month_plan_has_a_part_price(self):
        plan = self.plan(length=1, price=3000, align="month")
        self.assertEqual(plan._period(date(2027, 4, 16)), (date(2027, 4, 30), 0.5))
        self.assertEqual(plan._period(date(2027, 4, 1)), (date(2027, 4, 30), 1.0))
        bill = self.bill({"kind": "membership", "plan_id": plan.id, "start_date": date(2027, 4, 16)})
        self.assertEqual(bill.amount_untaxed, 1500)

    def test_renewals_and_people_who_come_back(self):
        plan = self.plan(length=1)
        first = self.join(plan, start=self.today - timedelta(days=20))
        second = self.join(plan)
        self.assertEqual((second.date_from, second.how, first.renewed), (first.date_to + timedelta(days=1), "renewal", True))
        old = self.join(plan, member=self.other, start=self.today - timedelta(days=100))
        back = self.join(plan, member=self.other)
        self.assertEqual((back.how, back.previous_id, old.renewed, back.date_from), ("back", old, False, self.today))

    def test_freeze_moves_the_end(self):
        plan = self.plan(freeze_days=10)
        rec = self.join(plan)
        following = self.join(plan)
        end, start = rec.date_to, following.date_from
        desk = rec.with_user(self.desk)
        with self.assertRaises(UserError):
            desk._freeze(self.today, self.today + timedelta(days=10))
        self.env(user=self.desk)["gym.freeze.set"].create({"membership_id": rec.id, "date_from": self.today, "date_to": self.today + timedelta(days=6)}).action_freeze()
        self.env.invalidate_all()
        self.assertEqual((rec.state, rec.date_to, following.date_from), ("frozen", end + timedelta(days=7), start + timedelta(days=7)))
        self.assertEqual(self.member._may_enter(self.branch)["fix"], "unfreeze")
        with self.later(3):
            desk.action_unfreeze()
            self.env.invalidate_all()
            self.assertEqual((rec.date_to, following.date_from, rec.frozen_days), (end + timedelta(days=3), start + timedelta(days=3), 3))
            self.assertTrue(self.member._may_enter(self.branch)["ok"])

    def test_change_to_a_dearer_plan(self):
        rec = self.join(self.plan(length=100, unit="day", price=1000), start=self.today - timedelta(days=50))
        best = self.plan(name="Best", length=100, unit="day", price=3000)
        wizard = self.env(user=self.desk)["gym.membership.change"].create({"membership_id": rec.id, "plan_id": best.id})
        self.assertEqual((wizard.unused_days, wizard.unused_value, wizard.to_pay), (50, 500, 2500))
        bill = self.env["gym.bill"].browse(wizard.action_apply()["res_id"])
        self.assertAlmostEqual(bill.amount_untaxed, 2500, 2)
        self.pay(bill)
        self.env.invalidate_all()
        new = self.member._membership()
        self.assertEqual((new.plan_id, new.how, new.previous_id, rec.date_to), (best, "change", rec, self.today - timedelta(days=1)))
        self.assertAlmostEqual(new.sudo().worth, 3000, 2)

    def test_change_to_a_cheaper_plan_gives_days(self):
        rec = self.join(self.plan(length=100, unit="day", price=5000))
        small = self.plan(name="Small", length=100, unit="day", price=1000)
        wizard = self.env["gym.membership.change"].create({"membership_id": rec.id, "plan_id": small.id})
        self.assertEqual((wizard.to_pay, wizard.extra_days), (0, 400))
        bill = self.env["gym.bill"].browse(wizard.action_apply()["res_id"])
        self.assertEqual(bill.amount_total, 0)
        bill.action_finish()
        self.env.invalidate_all()
        self.assertEqual(self.member._membership().date_to, self.today + timedelta(days=499))
        self.assertTrue(rec.cancelled)
        # The money came in with the first plan, so a later refund goes back to that invoice.
        self.member._membership()._cancel(self.today - timedelta(days=1), "Moved away", 5000, self.cash)
        self.env.invalidate_all()
        self.assertEqual(self.receivable(self.member), 0)

    def test_give_to_someone_else(self):
        rec = self.join(self.plan())
        self.env(user=self.desk)["gym.membership.change"].create({"membership_id": rec.id, "what": "transfer", "target_id": self.other.id}).action_apply()
        self.env.invalidate_all()
        self.assertEqual((self.member.status, self.other.status), ("none", "active"))
        mine = self.join(self.plan())
        with self.assertRaises(UserError):
            mine._transfer(self.other)

    def test_cancel_with_money_back(self):
        plan = self.plan(length=100, unit="day", price=1000, refund="unused")
        rec = self.join(plan, start=self.today - timedelta(days=39))
        wizard = self.env["gym.membership.change"].create({"membership_id": rec.id, "what": "cancel", "journal_id": self.cash.id})
        self.assertEqual((wizard.last_day, wizard.unused_days, wizard.refund), (self.today, 60, 600))
        with self.assertRaises(AccessError):
            wizard.with_user(self.desk).sudo(False).action_apply()
        self.env(user=self.boss)["gym.membership.change"].create({"membership_id": rec.id, "what": "cancel", "journal_id": self.cash.id}).action_apply()
        self.env.invalidate_all()
        self.assertEqual((rec.date_to, rec.sudo().refund_id.amount_total, self.receivable(self.member)), (self.today, 708, 0))
        with self.assertRaises(UserError):
            rec._cancel(self.today)

    def test_cancel_keeps_the_money_as_credit(self):
        rec = self.join(self.plan(length=100, unit="day", price=1000))
        rec._cancel(self.today - timedelta(days=1), "Injury", 500)
        self.env.invalidate_all()
        self.assertEqual((rec.state, self.member.credit_paid, self.receivable(self.member)), ("cancelled", 590, -590))
        bill = self.bill((self.strength, self.asha))
        bill.action_use_credit()
        self.pay(bill)
        self.assertEqual(self.receivable(self.member), 0)

    def test_cancel_settles_what_is_still_owed(self):
        plan = self.plan(length=100, unit="day", price=1000, split_max=2)
        bill = self.bill({"kind": "membership", "plan_id": plan.id}, user=self.desk)
        bill._split(2, 590, self.today + timedelta(days=30))
        bill.with_user(self.boss)._register_payment(590, self.cash)
        bill.action_finish()
        self.env.invalidate_all()
        self.member.membership_ids._cancel(self.today + timedelta(days=49), "Moving", 500, self.cash)
        self.env.invalidate_all()
        self.assertEqual((self.receivable(self.member), bill.balance), (0, 0))

    def test_instalments(self):
        plan = self.plan(price=10000, split_max=3)
        bill = self.bill({"kind": "membership", "plan_id": plan.id}, user=self.desk)
        with self.assertRaises(UserError):
            bill._split(4, 2950, self.today + timedelta(days=30))
        self.env(user=self.desk)["gym.split"].create({"bill_id": bill.id, "count": 3, "first": 3800, "day": self.today + timedelta(days=30)}).action_split()
        self.assertEqual(bill.instalment_ids.mapped("amount"), [3800, 4000, 4000])
        bill._register_payment(3800, self.cash)
        bill.action_finish()
        self.env.invalidate_all()
        self.assertEqual((bill.state, bill.balance, self.member.late_days), ("done", 8000, 0))
        self.check_invoice(bill)
        self.assertEqual(len(bill.invoice_id.line_ids.filtered(lambda l: l.account_id.account_type == "asset_receivable")), 1)
        with self.later(35):
            self.assertEqual(self.member._late_days(), 5)
            bill._register_payment(4000, self.cash)
            self.env.invalidate_all()
            self.assertEqual((self.member._late_days(), bill.instalment_ids.mapped("open")), (0, [0, 0, 4000]))

    def test_reopened_change_puts_the_old_plan_back(self):
        rec = self.join(self.plan(length=100, unit="day", price=1000))
        end = rec.date_to
        wizard = self.env["gym.membership.change"].create({"membership_id": rec.id, "plan_id": self.plan(name="Free", length=100, unit="day", price=1000).id})
        bill = self.env["gym.bill"].browse(wizard.action_apply()["res_id"])
        self.assertEqual(bill.amount_total, 0)
        bill.action_finish()
        self.assertTrue(rec.cancelled)
        bill.with_user(self.boss).action_reopen()
        self.env.invalidate_all()
        self.assertEqual((rec.cancelled, rec.date_to, self.member._membership()), (False, end, rec))

    def test_couple_plan_covers_both(self):
        self.member.family_id = family = self.env["gym.family"].create({"name": "Pair", "payer_id": self.member.id})
        self.other.family_id = family
        rec = self.join(self.plan(people=2))
        self.assertEqual((rec.cover_ids, self.other.status), (self.other, "active"))
        self.assertTrue(self.other._may_enter(self.branch)["ok"])
        third = self.env["gym.member"].create({"name": "Three"})
        with self.assertRaises(ValidationError):
            rec.cover_ids = self.other | third

    def test_included_package_and_credit(self):
        package = self.env["gym.package"].create({"name": "2 Sessions", "price": 1500, "line_ids": [(0, 0, {"service_ids": [(6, 0, self.strength.ids)], "sessions": 2})]})
        self.join(self.plan(package_id=package.id, bonus=500, service_discount=20))
        self.assertEqual((self.member.package_ids.left, self.member.credit_bonus), (2, 500))
        self.assertEqual(self.bill({"kind": "service", "service_id": self.rehab.id, "staff_id": self.asha.id}).amount_untaxed, 1600)

    def test_offers_on_memberships(self):
        plan = self.plan(price=10000)
        offer = self.env["gym.offer"].create({"name": "Welcome", "kind": "percent", "value": 10, "scope": "plans", "who": "new", "company_id": self.company.id})
        rec = self.join(plan)
        self.assertAlmostEqual(rec.sudo().worth, 9000, 2)
        self.assertEqual(self.bill({"kind": "membership", "plan_id": plan.id}).amount_untaxed, 10000)
        offer.who = "renew"
        self.assertEqual(self.bill({"kind": "membership", "plan_id": plan.id}).amount_untaxed, 9000)

    def test_renewal_email_goes_once(self):
        self.branch.remind_email = True
        self.member.write({"email": "one@example.com", "marketing_ok": True})
        rec = self.join(self.plan(length=5, unit="day"))
        quiet = self.join(self.plan(length=5, unit="day"), member=self.other)
        self.env["gym.membership"]._cron_renew()
        self.env["gym.membership"]._cron_renew()
        mail = self.env["mail.mail"].search([("model", "=", "gym.membership"), ("res_id", "in", (rec | quiet).ids)])
        self.assertEqual((len(mail), mail.res_id, rec.reminded, quiet.reminded), (1, rec.id, True, False))
        self.assertIn("Yearly", mail.body_html)

    def test_dates_are_set_by_the_app(self):
        rec = self.join(self.plan())
        with self.assertRaises(AccessError):
            rec.with_user(self.desk).date_to = self.today + timedelta(days=5000)
        with self.assertRaises(AccessError):
            rec.with_user(self.boss).how = "renewal"
        with self.assertRaises(AccessError):
            self.env(user=self.desk)["gym.membership"].create({"plan_id": rec.plan_id.id, "member_id": self.other.id, "date_from": self.today, "date_to": self.today})
