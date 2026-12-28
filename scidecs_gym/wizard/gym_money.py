# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

MONEY = "[('type', 'in', ('cash', 'bank', 'credit')), ('company_id', '=', company_id)]"


class GymJournalMixin(models.AbstractModel):
    _name = "gym.journal.mixin"
    _description = "Choose How It Was Paid"

    @api.model
    def _first_journal(self, company):
        return self.env["account.journal"].search([("type", "in", ("cash", "bank", "credit")), ("company_id", "=", company.id)],
                                                  order="type desc, sequence, id", limit=1)


class GymPayment(models.TransientModel):
    """Take one or several payments and finish the bill."""
    _name = "gym.payment"
    _description = "Bill Payment"
    _inherit = ["gym.journal.mixin"]

    bill_id = fields.Many2one("gym.bill", required=True, readonly=True)
    company_id = fields.Many2one(related="bill_id.company_id")
    currency_id = fields.Many2one(related="bill_id.currency_id")
    balance = fields.Monetary(related="bill_id.balance", string="To Pay")
    state = fields.Selection(related="bill_id.state")
    refund = fields.Boolean(compute="_compute_refund")
    line_ids = fields.One2many("gym.payment.line", "wizard_id", string="Payments")
    left = fields.Monetary(string="Left to Pay", compute="_compute_left")

    @api.model
    def default_get(self, names):
        res = super().default_get(names)
        bill = self.env["gym.bill"].browse(res.get("bill_id"))
        if bill and "line_ids" in names and not bill.currency_id.is_zero(bill.balance):
            res["line_ids"] = [(0, 0, {"journal_id": self._first_journal(bill.company_id).id, "amount": abs(bill.balance)})]
        return res

    @api.depends("bill_id")
    def _compute_refund(self):
        for rec in self:
            rec.refund = rec.bill_id.balance < 0

    @api.depends("line_ids.amount", "bill_id")
    def _compute_left(self):
        for rec in self:
            rec.left = abs(rec.bill_id.balance) - sum(rec.line_ids.mapped("amount"))

    def _pay(self):
        self.ensure_one()
        inbound = not self.refund
        for line in self.line_ids.filtered("amount"):
            self.bill_id._register_payment(line.amount, line.journal_id, inbound=inbound, reference=line.reference or "")

    def action_pay(self):
        self._pay()
        return {"type": "ir.actions.act_window_close"}

    def action_pay_finish(self):
        self._pay()
        self.bill_id.action_finish()
        return {"type": "ir.actions.act_window_close"}


class GymPaymentLine(models.TransientModel):
    _name = "gym.payment.line"
    _description = "Payment"
    _inherit = ["gym.journal.mixin"]

    wizard_id = fields.Many2one("gym.payment", required=True, ondelete="cascade")
    company_id = fields.Many2one(related="wizard_id.company_id")
    currency_id = fields.Many2one(related="wizard_id.currency_id")
    journal_id = fields.Many2one("account.journal", string="Paid By", required=True, domain=MONEY)
    amount = fields.Monetary(required=True)
    reference = fields.Char(help="For example the card slip or UPI number.")


class GymTopup(models.TransientModel):
    _name = "gym.topup"
    _description = "Add Credit"
    _inherit = ["gym.journal.mixin"]

    member_id = fields.Many2one("gym.member", required=True)
    booking_id = fields.Many2one("gym.booking")
    company_id = fields.Many2one(related="member_id.company_id")
    currency_id = fields.Many2one(related="company_id.currency_id")
    plan_id = fields.Many2one("gym.topup.plan", string="Top-up Plan", domain="[('company_id', '=', company_id)]")
    amount = fields.Monetary(string="Member Pays", compute="_compute_amount", store=True, readonly=False)
    bonus = fields.Monetary(related="plan_id.bonus")
    journal_id = fields.Many2one("account.journal", string="Paid By", required=True, domain=MONEY,
                                 compute="_compute_journal_id", store=True, readonly=False, precompute=True)
    staff_id = fields.Many2one("gym.staff", string="Sold By", domain="[('company_id', '=', company_id)]")
    reference = fields.Char()

    @api.depends("plan_id")
    def _compute_amount(self):
        for rec in self:
            rec.amount = rec.plan_id.pay or rec.amount

    @api.depends("member_id")
    def _compute_journal_id(self):
        for rec in self:
            rec.journal_id = rec.journal_id or self._first_journal(rec.company_id or self.env.company)

    def action_topup(self):
        self.ensure_one()
        if self.plan_id and self.currency_id.compare_amounts(self.amount, self.plan_id.pay):
            raise UserError(self.env._("%s costs a fixed amount. Remove the plan to take another amount.", self.plan_id.name))
        self.env["gym.credit"]._topup(
            self.member_id, self.amount, self.journal_id, plan=self.plan_id, reason="deposit" if self.booking_id else "topup",
            branch=self.booking_id.branch_id or None, reference=self.reference or "", staff_id=self.staff_id.id, booking_id=self.booking_id.id)
        return {"type": "ir.actions.act_window_close"}


class GymCreditChange(models.TransientModel):
    """Give credit back, hand it to someone else, or give and remove bonus credit."""
    _name = "gym.credit.change"
    _description = "Change Credit"
    _inherit = ["gym.journal.mixin"]

    member_id = fields.Many2one("gym.member", required=True)
    company_id = fields.Many2one(related="member_id.company_id")
    currency_id = fields.Many2one(related="company_id.currency_id")
    credit_paid = fields.Monetary(related="member_id.credit_paid")
    credit_bonus = fields.Monetary(related="member_id.credit_bonus")
    what = fields.Selection([("transfer", "Give paid credit to someone else"), ("refund", "Give paid credit back as money"),
                             ("bonus", "Give bonus credit"), ("remove", "Remove bonus credit")], string="Do This", required=True, default="transfer")
    amount = fields.Monetary(required=True)
    target_id = fields.Many2one("gym.member", string="To", domain="[('company_id', '=', company_id), ('id', '!=', member_id)]")
    journal_id = fields.Many2one("account.journal", string="Paid From", domain=MONEY)
    days = fields.Integer(string="Valid For (days)", default=90)
    reason = fields.Char()

    def action_apply(self):
        self.ensure_one()
        if not self.env.user.has_group("scidecs_gym.group_gym_manager"):
            raise AccessError(self.env._("Only gym managers can change credit."))
        if self.currency_id.compare_amounts(self.amount, 0) <= 0:
            raise UserError(self.env._("Enter an amount above zero."))
        Credit, member = self.env["gym.credit"], self.member_id._credit_owner()
        if self.what == "transfer":
            if not self.target_id:
                raise UserError(self.env._("Choose who receives the credit."))
            Credit._transfer(member, self.target_id, self.amount)
        elif self.what == "refund":
            if not self.journal_id:
                raise UserError(self.env._("Choose how the money is given back."))
            Credit._refund(member, self.amount, self.journal_id)
        elif self.what == "bonus":
            Credit._give_bonus(member, self.amount, "goodwill", self.reason or self.env._("Given by %s", self.env.user.name), self.days)
        else:
            member.sudo()._open_lots().filtered(lambda l: l.kind == "bonus")._spend(self.amount, "removed", member=member)
        return {"type": "ir.actions.act_window_close"}


class GymGiftSell(models.TransientModel):
    _name = "gym.gift.sell"
    _description = "Sell a Gift Card"
    _inherit = ["gym.journal.mixin"]

    buyer_id = fields.Many2one("gym.member", string="Bought By", required=True)
    company_id = fields.Many2one(related="buyer_id.company_id")
    currency_id = fields.Many2one(related="company_id.currency_id")
    amount = fields.Monetary(required=True)
    recipient = fields.Char(string="For")
    message = fields.Char()
    journal_id = fields.Many2one("account.journal", string="Paid By", required=True, domain=MONEY,
                                 default=lambda self: self._first_journal(self.env.company))

    def action_sell(self):
        self.ensure_one()
        card = self.env["gym.gift.card"]._sell(self.buyer_id, self.amount, self.journal_id, self.recipient, self.message)
        return {"type": "ir.actions.act_window", "res_model": "gym.gift.card", "res_id": card.id, "view_mode": "form", "name": self.env._("Gift Card")}


class GymGiftClaim(models.TransientModel):
    _name = "gym.gift.claim"
    _description = "Use a Gift Card"

    code = fields.Char(required=True)
    member_id = fields.Many2one("gym.member", string="Member", required=True)

    def action_claim(self):
        self.ensure_one()
        digits = "".join(c for c in self.code if c.isdigit())
        code = "-".join(digits[i:i + 4] for i in range(0, len(digits), 4))
        card = self.env["gym.gift.card"].search([("name", "=", code), ("company_id", "=", self.member_id.company_id.id)], limit=1)
        if not card:
            raise UserError(self.env._("No gift card has this code."))
        card._claim(self.member_id)
        return {"type": "ir.actions.act_window", "res_model": "gym.member", "res_id": self.member_id.id, "view_mode": "form", "name": self.member_id.name}


class GymCode(models.TransientModel):
    _name = "gym.code"
    _description = "Offer Code"

    bill_id = fields.Many2one("gym.bill", required=True)
    code = fields.Char(required=True)

    def action_use(self):
        self.ensure_one()
        self.bill_id._use_code(self.code)
        return {"type": "ir.actions.act_window_close"}


class GymStaffPayment(models.TransientModel):
    """Pay a statement, or give an advance."""
    _name = "gym.staff.payment"
    _description = "Pay Staff"
    _inherit = ["gym.journal.mixin"]

    statement_id = fields.Many2one("gym.pay.statement")
    staff_id = fields.Many2one("gym.staff", string="Person")
    company_id = fields.Many2one("res.company", default=lambda self: self.env.company)
    currency_id = fields.Many2one(related="company_id.currency_id")
    to_pay = fields.Monetary(related="statement_id.to_pay")
    amount = fields.Monetary()
    note = fields.Char()
    journal_id = fields.Many2one("account.journal", string="Paid From", required=True, domain=MONEY,
                                 default=lambda self: self._first_journal(self.env.company))

    def action_pay(self):
        self.ensure_one()
        if self.statement_id:
            self.statement_id._pay(self.journal_id)
            return {"type": "ir.actions.act_window_close"}
        if not self.staff_id:
            raise UserError(self.env._("Choose who gets the advance."))
        if not self.env.user.has_group("scidecs_gym.group_gym_manager"):
            raise AccessError(self.env._("Only gym managers can pay staff."))
        branch = self.staff_id.branch_ids[:1]
        payment = branch._pay(self.staff_id._pay_partner(), self.amount, self.journal_id, self.env._("Advance, %s", self.staff_id.name), inbound=False, supplier=True)
        self.env["gym.advance"].sudo().create({"staff_id": self.staff_id.id, "date": branch._today(), "amount": self.amount, "note": self.note, "payment_id": payment.id})
        return {"type": "ir.actions.act_window", "name": self.env._("Advances"), "res_model": "gym.advance", "view_mode": "list"}
