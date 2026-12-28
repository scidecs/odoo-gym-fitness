# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from . import compat


class GymPackage(models.Model):
    """Several sessions sold together, for example 12 with a trainer, or 10 yoga classes."""
    _name = "gym.package"
    _description = "Package"
    _inherit = ["gym.product.mixin"]
    _order = "sequence, name"
    _check_company_auto = True

    sequence = fields.Integer(default=10)
    description = fields.Text()
    valid_days = fields.Integer(string="Valid For (days)", default=90, help="0: no end date.")
    shareable = fields.Boolean(string="Family May Use It")
    grade_id = fields.Many2one("gym.grade", string="Only With Trainers of Grade", check_company=True)
    line_ids = fields.One2many("gym.package.line", "package_id", string="Sessions", copy=True)
    normal_price = fields.Monetary(string="Bought One by One", compute="_compute_normal_price")
    saving = fields.Monetary(compute="_compute_normal_price")

    @api.depends("line_ids.sessions", "line_ids.service_ids.price", "price")
    def _compute_normal_price(self):
        for package in self:
            package.normal_price = sum(line._list_value() for line in package.line_ids)
            package.saving = package.normal_price - package.price

    def _sell(self, bill_line):
        """Open the package for the person on a finished bill."""
        self.ensure_one()
        value = bill_line.price_subtotal / (bill_line.quantity or 1)
        for _i in range(int(bill_line.quantity)):
            self._open_for(bill_line._person(), bill_line, value)

    def _open_for(self, member, bill_line, value, expiry=None):
        today = bill_line.bill_id.branch_id._today()
        weights = [(line, line._list_value()) for line in self.line_ids]
        if not weights:
            raise UserError(self.env._("Package %s has no sessions.", self.name))
        total, sessions = sum(w for _line, w in weights), sum(line.sessions for line in self.line_ids)
        return self.env["gym.member.package"].sudo().create({
            "package_id": self.id, "member_id": member.id, "bill_line_id": bill_line.id, "date": today, "seller_id": (bill_line.sold_by_id or bill_line.staff_id).id,
            "expiry": expiry or (today + timedelta(days=self.valid_days) if self.valid_days else False),
            "line_ids": [(0, 0, {
                "service_ids": [(6, 0, line.service_ids.ids)], "sessions": line.sessions,
                # What one session is worth, for commission: its share of the price paid.
                "value": value * (w / total if total else line.sessions / sessions) / line.sessions}) for line, w in weights]})


class GymPackageLine(models.Model):
    _name = "gym.package.line"
    _description = "Package Sessions"

    package_id = fields.Many2one("gym.package", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="package_id.company_id", store=True, index=True)
    service_ids = fields.Many2many("gym.service", string="Sessions or Classes", required=True, help="Several: the member chooses one each time.")
    sessions = fields.Integer(required=True, default=1)

    @api.constrains("sessions", "service_ids")
    def _check_line(self):
        for line in self:
            if line.sessions < 1 or not line.service_ids:
                raise ValidationError(self.env._("Choose a service and at least one session."))

    def _list_value(self):
        return self.sessions * max(self.service_ids.mapped("price"), default=0.0)


class GymMemberPackage(models.Model):
    _name = "gym.member.package"
    _description = "Member Package"
    _order = "expiry, id"
    _check_company_auto = True

    name = fields.Char(related="package_id.name")
    package_id = fields.Many2one("gym.package", required=True, readonly=True, ondelete="restrict", check_company=True)
    member_id = fields.Many2one("gym.member", required=True, readonly=True, ondelete="restrict", index=True, check_company=True)
    company_id = fields.Many2one(related="package_id.company_id", store=True, index=True)
    bill_line_id = fields.Many2one("gym.bill.line", readonly=True, ondelete="set null", index=True)
    bill_id = fields.Many2one(related="bill_line_id.bill_id", string="Bill", store=True)
    date = fields.Date(string="Bought On", required=True, readonly=True)
    seller_id = fields.Many2one("gym.staff", string="Sold By", readonly=True)
    expiry = fields.Date(string="Valid Until")
    cancelled = fields.Boolean(readonly=True)
    line_ids = fields.One2many("gym.member.package.line", "member_package_id", string="Session Lines", readonly=True)
    sessions = fields.Integer(compute="_compute_sessions", store=True)
    left = fields.Integer(compute="_compute_sessions", store=True)
    state = fields.Selection([("active", "Active"), ("used", "Used Up"), ("expired", "Expired"), ("cancelled", "Cancelled")], string="Status",
                             compute="_compute_state")

    @api.depends("line_ids.sessions", "line_ids.left")
    def _compute_sessions(self):
        for rec in self:
            rec.sessions = sum(rec.line_ids.mapped("sessions"))
            rec.left = sum(rec.line_ids.mapped("left"))

    @api.depends("left", "expiry", "cancelled")
    def _compute_state(self):
        today = compat.today(self)
        for rec in self:
            rec.state = ("cancelled" if rec.cancelled else "used" if not rec.left
                         else "expired" if rec.expiry and rec.expiry < today else "active")

    def _usable(self, day):
        self.ensure_one()
        return not self.cancelled and (not self.expiry or self.expiry >= day)


class GymMemberPackageLine(models.Model):
    _name = "gym.member.package.line"
    _description = "Member Package Sessions"

    member_package_id = fields.Many2one("gym.member.package", required=True, ondelete="cascade", index=True)
    member_id = fields.Many2one(related="member_package_id.member_id", store=True, index=True)
    company_id = fields.Many2one(related="member_package_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    service_ids = fields.Many2many("gym.service", string="Service")
    sessions = fields.Integer(required=True)
    value = fields.Float(digits=(16, 6), groups="scidecs_gym.group_gym_manager")
    use_ids = fields.One2many("gym.bill.line", "package_line_id", string="Used On")
    class_use_ids = fields.One2many("gym.class.booking", "package_line_id", string="Used in Classes")
    left = fields.Integer(compute="_compute_left", store=True)

    compat.sql_constraints(locals(), ("left_ok", "CHECK(\"left\" >= 0)", "This package has no sessions left for the service."))

    @api.depends("sessions", "use_ids.quantity", "use_ids.package_line_id", "use_ids.bill_state", "class_use_ids.state", "class_use_ids.package_line_id")
    def _compute_left(self):
        for line in self:
            line.left = line.sessions - int(sum(u.quantity for u in line.use_ids if u.bill_state != "cancelled")) \
                - len(line.class_use_ids.filtered(lambda b: b.state in ("booked", "attended", "no_show", "late")))

    def _compute_display_name(self):
        for line in self:
            line.display_name = self.env._("%(package)s: %(left)s of %(all)s left", package=line.member_package_id.name,
                                           left=line.left, all=line.sessions)
