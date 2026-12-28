# -*- coding: utf-8 -*-
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.tests import new_test_user

from ..models import compat


class GymCommon(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.env.user.write({"company_ids": [(4, cls.company.id)], "company_id": cls.company.id,
                            compat.OWN_GROUPS_FIELD: [(4, cls.env.ref("scidecs_gym.group_gym_manager").id)]})
        env = cls.env
        cls.branch = env["gym.branch"]._get(cls.company)
        cls.branch.write({"tz": "Asia/Kolkata", "open_from": 9, "open_to": 20, "pay_account_id": cls.company_data["default_account_expense"].id})
        cls.tomorrow = cls.branch._today() + timedelta(days=1)
        cls.tax18 = env["account.tax"].create({"name": "T18", "amount": 18, "type_tax_use": "sale", "company_id": cls.company.id})
        cls.tax5 = env["account.tax"].create({"name": "T5", "amount": 5, "type_tax_use": "sale", "company_id": cls.company.id})
        cls.strength_skill, cls.rehab_skill, cls.yoga_skill = env["gym.skill"].create([{"name": n} for n in ("Strength", "Rehabilitation", "Yoga")])
        cls.senior = env["gym.grade"].create({"name": "Senior"})
        cls.training = env["gym.service.category"].create({"name": "Training"})
        cls.recovery = env["gym.service.category"].create({"name": "Recovery"})
        cls.protein = env["product.product"].create(dict(compat.storable_values(env), name="Protein", standard_price=200, list_price=500, taxes_id=[(6, 0, cls.tax18.ids)]))
        cls.strength = cls._service("Personal Training", cls.training, 1000, 60, cls.strength_skill)
        cls.rehab = cls._service("Rehabilitation", cls.training, 2000, 120, cls.rehab_skill)
        cls.stretch = cls._service("Assisted Stretch", cls.recovery, 3000, 60, cls.yoga_skill, clean_minutes=15, room_kind="training")
        cls.room = env["gym.room"].create({"name": "Corner", "kind": "training", "branch_id": cls.branch.id})
        cls.yoga = cls._service("Yoga", cls.recovery, 300, 60, cls.yoga_skill, kind="class", capacity=2)
        cls.asha = cls._staff("Asha", cls.strength_skill | cls.rehab_skill, gender="female")
        cls.ravi = cls._staff("Ravi", cls.strength_skill, gender="male")
        cls.tara = cls._staff("Tara", cls.yoga_skill, gender="female")
        cls.member = env["gym.member"].create({"name": "Member One", "phone": "+91 90000 12345", "company_id": cls.company.id})
        cls.other = env["gym.member"].create({"name": "Member Two", "company_id": cls.company.id})
        cls.cash = cls.company_data["default_journal_cash"]
        cls.bank = cls.company_data["default_journal_bank"]
        cls.desk = cls._user("gym_desk", "reception")
        cls.boss = cls._user("gym_boss", "manager")
        cls.trainer = cls._user("gym_trainer", "staff")
        cls.asha.user_id = cls.trainer

    @classmethod
    def _user(cls, login, group):
        return new_test_user(cls.env, login=login, groups="scidecs_gym.group_gym_" + group, company_id=cls.company.id, company_ids=[(6, 0, cls.company.ids)])

    @classmethod
    def _service(cls, name, category, price, minutes, skill, **vals):
        return cls.env["gym.service"].create(dict({"name": name, "category_id": category.id, "price": price, "minutes": minutes, "skill_ids": [(6, 0, skill.ids)],
                                                     "tax_ids": [(6, 0, cls.tax18.ids)], "company_id": cls.company.id}, **vals))

    @classmethod
    def _staff(cls, name, skills, **vals):
        return cls.env["gym.staff"].create(dict({"name": name, "skill_ids": [(6, 0, skills.ids)], "branch_ids": [(6, 0, cls.branch.ids)], "company_id": cls.company.id}, **vals))

    def at(self, hour, day=None):
        return self.branch._at(day or self.tomorrow, hour)

    def book(self, *lines, member=None, user=None, **vals):
        """lines: (service, staff, hour) or a dict."""
        env = self.env(user=user) if user else self.env
        return env["gym.booking"].create(dict({
            "member_id": (member or self.member).id, "branch_id": self.branch.id,
            "line_ids": [(0, 0, l if isinstance(l, dict) else {"service_id": l[0].id, "staff_id": l[1].id, "start": self.at(l[2])}) for l in lines]}, **vals))

    def bill(self, *lines, member=None, user=None, finish=False, **vals):
        """lines: (service or product, staff) or a dict."""
        env, out = self.env(user=user) if user else self.env, []
        for l in lines:
            if not isinstance(l, dict):
                item, staff = l
                kind = {"gym.service": "service", "product.product": "product", "gym.package": "package", "gym.membership.plan": "membership"}[item._name]
                l = {"kind": kind, {"service": "service_id", "product": "product_id", "package": "package_id", "membership": "plan_id"}[kind]: item.id, "staff_id": staff.id}
            out.append((0, 0, l))
        bill = env["gym.bill"].create(dict({"member_id": (member or self.member).id, "branch_id": self.branch.id, "line_ids": out}, **vals))
        if finish:
            self.pay(bill)
        return bill

    def pay(self, bill, journal=None):
        if bill.balance > 0:
            bill._register_payment(bill.balance, journal or self.cash)
        bill.action_finish()
        self.assertEqual(bill.state, "done")
        self.check_invoice(bill)
        return bill

    def check_invoice(self, bill):
        move = bill.sudo().invoice_id
        if move:
            self.assertEqual(move.state, "posted")
            self.assertAlmostEqual(move.amount_total, bill.amount_total, 2)
            self.assertAlmostEqual(move.amount_untaxed, bill.amount_untaxed, 2)
            self.assertAlmostEqual(move.amount_residual, max(bill.balance, 0), 2)

    def topup(self, amount=5000, member=None, **kw):
        return self.env["gym.credit"]._topup(member or self.member, amount, self.cash, **kw)

    def receivable(self, member):
        """What accounting says the member owes; below zero is an advance."""
        lines = self.env["account.move.line"].search([("partner_id", "=", member.partner_id.id), ("account_id.account_type", "=", "asset_receivable"), ("parent_state", "=", "posted")])
        return round(sum(lines.mapped("balance")), 2)

    def stock(self, product):
        self.env.invalidate_all()
        return product.with_context(location=self.branch._stock_location().id).qty_available

    def plan(self, **vals):
        return self.env["gym.membership.plan"].create(dict({"name": "Yearly", "length": 12, "unit": "month", "price": 12000, "tax_ids": [(6, 0, self.tax18.ids)],
                                                            "company_id": self.company.id}, **vals))

    def join(self, plan, member=None, start=None, finish=True, **vals):
        """Sell a membership the way the front desk does and return it."""
        member = member or self.member
        self.bill(dict({"kind": "membership", "plan_id": plan.id, "staff_id": self.asha.id, "start_date": start or False}, **vals), member=member, finish=finish)
        self.env.invalidate_all()
        return self.env["gym.membership"].search([("member_id", "=", member.id)], order="id desc", limit=1)

    def lesson(self, hour=18, day=None, service=None, staff=None, **vals):
        return self.env["gym.class"].create(dict({"service_id": (service or self.yoga).id, "branch_id": self.branch.id, "staff_id": (staff or self.tara).id, "start": self.at(hour, day)}, **vals))

    def later(self, days):
        """Pretend some days have passed."""
        self.env.invalidate_all()
        now = fields.Datetime.now() + timedelta(days=days)
        return patch.object(type(self.env["gym.branch"]), "_now", lambda branch: now)
