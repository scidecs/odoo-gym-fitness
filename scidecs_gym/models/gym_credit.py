# -*- coding: utf-8 -*-
import secrets
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from . import compat

REASONS = [("topup", "Top-up"), ("deposit", "Deposit"), ("plan", "Extra Credit"), ("cashback", "Credit Back"),
           ("referral", "Referral"), ("membership", "Membership"), ("gift", "Gift Card"), ("transfer", "Transfer"),
           ("goodwill", "Given by Manager"), ("refund", "Membership Refund")]


class GymTopupPlan(models.Model):
    """Pay 5,000 and get 6,000 to spend."""
    _name = "gym.topup.plan"
    _description = "Top-up Plan"
    _order = "sequence, pay"

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    pay = fields.Monetary(string="Member Pays", required=True)
    bonus = fields.Monetary(string="Extra Credit")
    bonus_days = fields.Integer(string="Extra Credit Valid For (days)", default=180, help="0: never expires.")
    total = fields.Monetary(string="Member Can Spend", compute="_compute_total")

    compat.sql_constraints(locals(), (
        "positive", "CHECK(pay > 0 AND bonus >= 0 AND bonus_days >= 0)", "The member must pay something, and extra credit can't be negative."))

    @api.depends("pay", "bonus")
    def _compute_total(self):
        for plan in self:
            plan.total = plan.pay + plan.bonus


class GymCredit(models.Model):
    """An amount a member can spend.

    Paid credit is money already received: a customer advance in accounting, which settles an invoice and never expires.
    Bonus credit was given by the gym: it lowers a bill like a discount and may expire.
    """
    _name = "gym.credit"
    _description = "Member Credit"
    _order = "id desc"
    _check_company_auto = True

    name = fields.Char(string="Description", required=True, readonly=True)
    member_id = fields.Many2one("gym.member", required=True, readonly=True, index=True, ondelete="restrict", check_company=True)
    company_id = fields.Many2one(related="member_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    kind = fields.Selection([("paid", "Paid"), ("bonus", "Bonus")], required=True, readonly=True)
    reason = fields.Selection(REASONS, required=True, readonly=True)
    date = fields.Date(required=True, readonly=True)
    expiry = fields.Date(readonly=True)
    amount = fields.Monetary(required=True, readonly=True)
    use_ids = fields.One2many("gym.credit.use", "credit_id", readonly=True)
    left = fields.Monetary(compute="_compute_left", store=True)
    state = fields.Selection([("open", "Available"), ("used", "Used"), ("expired", "Expired")], string="Status", compute="_compute_state",
                             search="_search_state")
    booking_id = fields.Many2one("gym.booking", readonly=True, ondelete="set null", index="btree_not_null")
    bill_id = fields.Many2one("gym.bill", string="From Bill", readonly=True, ondelete="set null", index="btree_not_null")
    staff_id = fields.Many2one("gym.staff", string="Sold By", readonly=True)
    advance_ids = fields.Many2many("account.move.line", string="Advance in Accounting", readonly=True,
                                   groups="account.group_account_invoice")
    payment_id = fields.Many2one("account.payment", readonly=True, groups="account.group_account_invoice")

    compat.sql_constraints(locals(), (
        "amounts", "CHECK(amount >= 0 AND \"left\" >= 0)", "There is not enough credit left."))

    @api.depends("amount", "use_ids.amount")
    def _compute_left(self):
        for lot in self:
            lot.left = lot.currency_id.round(lot.amount - sum(lot.use_ids.mapped("amount")))

    @api.depends("left", "expiry")
    def _compute_state(self):
        today = compat.today(self)
        for lot in self:
            lot.state = "used" if lot.left <= 0 else "expired" if lot.expiry and lot.expiry < today else "open"

    @api.model
    def _search_state(self, operator, value):
        values = {value} if isinstance(value, (str, bool)) else set(value)
        today = compat.today(self)
        domains = {"used": [("left", "<=", 0)], "expired": ["&", ("left", ">", 0), ("expiry", "<", today)],
                   "open": ["&", ("left", ">", 0), "|", ("expiry", "=", False), ("expiry", ">=", today)]}
        fits = [d for key, d in domains.items() if (key in values) == (operator in ("=", "in"))]
        return ["|"] * (len(fits) - 1) + sum(fits, []) if fits else [("id", "=", 0)]

    @api.model
    def _give_bonus(self, member, amount, reason, name, days=0, **extra):
        owner = member._credit_owner()
        branch = member.branch_id or self.env["gym.branch"].sudo()._get(member.company_id)
        today = branch._today()
        amount = owner.currency_id.round(amount)
        if amount <= 0:
            return self.browse()
        return self.sudo().create(dict({
            "name": name, "member_id": owner.id, "kind": "bonus", "reason": reason, "date": today, "amount": amount,
            "expiry": today + timedelta(days=days) if days else False}, **extra))

    @api.model
    def _topup(self, member, amount, journal, plan=None, reason="topup", branch=None, reference="", **extra):
        """Take money now for services later."""
        compat.check_access(member, "read")
        if not self.env.su and not self.env.user.has_group("scidecs_gym.group_gym_reception"):
            raise AccessError(self.env._("Only reception and managers can take payments."))
        branch = branch or member.branch_id or self.env["gym.branch"]._get(member.company_id)
        label = plan.name if plan else dict(self._fields["reason"]._description_selection(self.env))[reason]
        partner = member.sudo().partner_id
        payment = branch._pay(partner, amount, journal, " ".join(filter(None, [label, member.name, reference])))
        lot = self.sudo().create(dict({
            "name": label, "member_id": member.id, "kind": "paid", "reason": reason, "date": branch._today(), "amount": amount,
            "payment_id": payment.id, "advance_ids": [(6, 0, payment._gym_party_line().ids)]}, **extra))
        if plan and plan.bonus:
            self._give_bonus(member, plan.bonus, "plan", self.env._("Extra credit: %s", plan.name), plan.bonus_days)
        member.message_post(body=self.env._("%(label)s: %(amount)s received (%(journal)s).", label=label,
                                            amount=branch._money(amount), journal=journal.sudo().name))
        if lot.staff_id:
            self.env["gym.commission"]._from_topup(lot, branch)
        return lot

    def _spend(self, amount, why, bill=None, member=None):
        """Use up to ``amount`` from these lots in order. Returns [(lot, amount)]."""
        # Two receptionists can't spend the same credit: the second one waits here and then sees what is left.
        if self:
            self.env.cr.execute("UPDATE gym_credit SET write_date = write_date WHERE id IN %s", [tuple(self.ids)])
        used = []
        for lot in self.sudo():
            take = min(lot.left, amount)
            if lot.currency_id.compare_amounts(take, 0) <= 0:
                continue
            self.env["gym.credit.use"].sudo().create({
                "credit_id": lot.id, "amount": take, "why": why, "bill_id": bill.id if bill else False,
                "used_by_id": member.id if member else lot.member_id.id})
            used.append((lot, take))
            amount = lot.currency_id.round(amount - take)
        if (self.currency_id[:1] or self.env.company.currency_id).compare_amounts(amount, 0) > 0:
            raise UserError(self.env._("There is not enough credit left."))
        return used

    def _advance_parts(self, amount):
        """The open advance lines of a paid lot that make up ``amount``: [(line, part)]."""
        self.ensure_one()
        parts = []
        for line in self.sudo().advance_ids.filtered(lambda l: not l.reconciled and l.amount_residual < 0).sorted("id"):
            part = min(-line.amount_residual, amount)
            if self.currency_id.compare_amounts(part, 0) > 0:
                parts.append((line, part))
                amount = self.currency_id.round(amount - part)
        if self.currency_id.compare_amounts(amount, 0) > 0:
            raise UserError(self.env._("The advance behind this credit was changed in accounting. Ask your accountant to check %s.",
                                       self.member_id.name))
        return parts

    def _settle(self, invoice, amount, branch):
        """Pay exactly ``amount`` of an invoice from this lot's advance."""
        for line, part in self._advance_parts(amount):
            owed = invoice.line_ids.filtered(lambda l: l.account_id.account_type == "asset_receivable" and not l.reconciled)
            if self.currency_id.compare_amounts(part, -line.amount_residual) and self.currency_id.compare_amounts(
                    part, sum(owed.mapped("amount_residual"))):
                # Only part of the advance pays only part of the invoice: cut that part off first.
                line = branch._move_advance(line, line.partner_id, part, self.name)
                self.sudo().advance_ids |= line
            (line | owed).reconcile()

    def _refund(self, member, amount, journal):
        """Give unused paid credit back as money."""
        branch = member.branch_id or self.env["gym.branch"]._get(member.company_id)
        lots = member.sudo()._open_lots().filtered(lambda l: l.kind == "paid")
        if member.currency_id.compare_amounts(amount, sum(lots.mapped("left"))) > 0:
            raise UserError(self.env._("Only paid credit can be given back, and there is not that much of it."))
        used = lots._spend(amount, "refund", member=member)
        payment = branch._pay(member.sudo().partner_id, amount, journal, self.env._("Credit given back %s", member.name), inbound=False)
        out = payment._gym_party_line()
        for lot, take in used:
            for line, _part in lot._advance_parts(take):
                (line | out).reconcile()
        member.message_post(body=self.env._("%s of credit given back.", branch._money(amount)))
        return payment

    def _transfer(self, member, target, amount):
        """Give paid credit to someone else."""
        if member == target or member.company_id != target.company_id:
            raise UserError(self.env._("Choose another member of the same company."))
        branch = member.branch_id or self.env["gym.branch"]._get(member.company_id)
        lots = member.sudo()._open_lots().filtered(lambda l: l.kind == "paid")
        memo = self.env._("Credit from %(giver)s to %(receiver)s", giver=member.name, receiver=target.name)
        new = self.browse()
        for lot, take in lots._spend(amount, "transfer", member=member):
            lines = self.env["account.move.line"].sudo()
            for line, part in lot._advance_parts(take):
                lines |= branch._move_advance(line, target.sudo().partner_id, part, memo)
            new |= self.sudo().create({"name": memo, "member_id": target.id, "kind": "paid", "reason": "transfer",
                                       "date": branch._today(), "amount": take, "advance_ids": [(6, 0, lines.ids)]})
        for who in (member, target):
            who.message_post(body="%s: %s" % (memo, branch._money(amount)))
        return new


class GymCreditUse(models.Model):
    _name = "gym.credit.use"
    _description = "Use of Credit"
    _order = "id desc"

    credit_id = fields.Many2one("gym.credit", required=True, readonly=True, ondelete="cascade", index=True)
    member_id = fields.Many2one(related="credit_id.member_id", store=True, index=True)
    company_id = fields.Many2one(related="credit_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="credit_id.currency_id")
    kind = fields.Selection(related="credit_id.kind")
    amount = fields.Monetary(required=True, readonly=True)
    why = fields.Selection([("bill", "Bill"), ("refund", "Given Back"), ("transfer", "Given to Someone Else"),
                            ("removed", "Removed")], required=True, readonly=True)
    bill_id = fields.Many2one("gym.bill", readonly=True, index="btree_not_null", ondelete="restrict")
    used_by_id = fields.Many2one("gym.member", string="Used By", readonly=True)


class GymGiftCard(models.Model):
    """Bought by one person, turned into credit by whoever brings the code."""
    _name = "gym.gift.card"
    _description = "Gift Card"
    _order = "id desc"
    _check_company_auto = True

    name = fields.Char(string="Code", required=True, readonly=True, copy=False, index=True,
                       default=lambda self: "-".join("%04d" % secrets.randbelow(10000) for _i in range(4)))
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True, readonly=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    buyer_id = fields.Many2one("gym.member", string="Bought By", required=True, readonly=True, check_company=True,
                               ondelete="restrict")
    recipient = fields.Char(string="For")
    message = fields.Char()
    amount = fields.Monetary(required=True, readonly=True)
    date = fields.Date(required=True, readonly=True, default=compat.today)
    state = fields.Selection([("active", "Not Used Yet"), ("claimed", "Used")], string="Status", default="active", required=True, readonly=True)
    member_id = fields.Many2one("gym.member", string="Used By", readonly=True, check_company=True)
    claimed_on = fields.Date(readonly=True)
    line_id = fields.Many2one("account.move.line", readonly=True, ondelete="restrict", groups="account.group_account_invoice")

    compat.sql_constraints(locals(), ("code_uniq", "unique(name, company_id)", "This code already exists."))

    @api.model
    def _sell(self, buyer, amount, journal, recipient="", message=""):
        branch = buyer.branch_id or self.env["gym.branch"]._get(buyer.company_id)
        payment = branch._pay(buyer.sudo().partner_id, amount, journal, self.env._("Gift card, %s", buyer.name))
        return self.sudo().create({
            "company_id": buyer.company_id.id, "buyer_id": buyer.id, "amount": amount, "recipient": recipient, "message": message,
            "date": branch._today(), "line_id": payment._gym_party_line().id}).with_env(self.env)

    def _claim(self, member):
        self.ensure_one()
        self.env.cr.execute("UPDATE gym_gift_card SET write_date = write_date WHERE id = %s", [self.id])
        card = self.sudo()
        if card.state != "active":
            raise UserError(self.env._("This gift card was already used on %s.", card.claimed_on))
        branch = member.branch_id or self.env["gym.branch"]._get(member.company_id)
        line, partner = card.line_id, member.sudo().partner_id
        name = self.env._("Gift card %s", card.name)
        if partner != line.partner_id:
            line = branch._move_advance(line, partner, card.amount, name)
        card.write({"state": "claimed", "member_id": member.id, "claimed_on": branch._today()})
        return self.env["gym.credit"].sudo().create({
            "name": name, "member_id": member.id, "kind": "paid", "reason": "gift", "date": branch._today(),
            "amount": card.amount, "advance_ids": [(6, 0, line.ids)]})
