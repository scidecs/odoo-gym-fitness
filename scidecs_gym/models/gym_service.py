# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import ValidationError

from . import compat
from .gym_branch import ROOM_KINDS


class GymProductMixin(models.AbstractModel):
    """Sessions, classes, packages and membership plans are billed through a product that the app keeps in step."""
    _name = "gym.product.mixin"
    _description = "Billed Through a Product"

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    price = fields.Monetary(required=True)
    tax_ids = fields.Many2many("account.tax", string="Taxes", check_company=True,
                               default=lambda self: self.env.company.sudo().account_sale_tax_id,
                               domain="[('type_tax_use', '=', 'sale'), ('company_id', '=', company_id)]")
    product_id = fields.Many2one("product.product", string="Product", readonly=True, copy=False, ondelete="restrict",
                                 help="Set the income account and the HSN or SAC code here.")

    @api.constrains("price")
    def _check_price(self):
        for rec in self:
            if rec.price < 0:
                raise ValidationError(self.env._("The price of %s can't be negative.", rec.name))

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._sync_product()
        return records

    def write(self, vals):
        res = super().write(vals)
        if {"name", "price", "tax_ids", "active", "company_id"} & set(vals):
            self._sync_product()
        return res

    def _sync_product(self):
        # Gym managers need no product rights: the product mirrors a record they may change.
        for rec in self.sudo():
            vals = {"name": rec.name, "list_price": rec.price, "taxes_id": [(6, 0, rec.tax_ids.ids)], "active": rec.active}
            if rec.product_id:
                rec.product_id.with_company(rec.company_id).write(vals)
            else:
                rec.product_id = self.env["product.product"].sudo().with_company(rec.company_id).create(dict(
                    vals, type="service", sale_ok=True, purchase_ok=False, company_id=rec.company_id.id))


class GymServiceCategory(models.Model):
    _name = "gym.service.category"
    _description = "Category"
    _order = "sequence, name"

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    color = fields.Integer()
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)


class GymService(models.Model):
    """What is trained: a personal session with a trainer, or a group class."""
    _name = "gym.service"
    _description = "Session or Class"
    _inherit = ["gym.product.mixin"]
    _order = "category_id, sequence, name"
    _check_company_auto = True

    sequence = fields.Integer(default=10)
    category_id = fields.Many2one("gym.service.category", required=True, check_company=True, ondelete="restrict", index=True)
    kind = fields.Selection([("personal", "Personal Session"), ("class", "Group Class")], string="Type", required=True, default="personal")
    capacity = fields.Integer(string="Places in a Class", default=15)
    max_people = fields.Integer(string="People Training Together, Up To", default=1)
    extra_price = fields.Monetary(string="Price per Extra Person")
    level = fields.Selection([("all", "All Levels"), ("beginner", "Beginner"), ("middle", "Intermediate"), ("advanced", "Advanced")], default="all")
    image_128 = fields.Image(max_width=256, max_height=256)
    description = fields.Text(string="What Is Included")
    advice = fields.Text(string="Not Advised When", help="Shown while booking, for example pregnancy or a knee injury.")
    minutes = fields.Integer(string="Minutes", required=True, default=60)
    clean_minutes = fields.Integer(string="Break After (min)", help="Keeps the trainer and the room free after the session.")
    staff_needed = fields.Selection([("1", "One person"), ("2", "Two people")], default="1", required=True)
    room_kind = fields.Selection(ROOM_KINDS, string="Needs")
    for_gender = fields.Selection([("all", "Everyone"), ("female", "Women"), ("male", "Men")], default="all", required=True)
    skill_ids = fields.Many2many("gym.skill", string="Skills Needed", check_company=True)
    grade_ids = fields.One2many("gym.service.grade", "service_id", string="Price by Grade", copy=True)
    addon_ids = fields.Many2many("gym.service", "gym_service_addon_rel", "service_id", "addon_id", string="Offer With It",
                                 check_company=True, help="Suggested on the booking. Sales made from there count as upsell.")
    upgrade_id = fields.Many2one("gym.service", string="Upgrade To", check_company=True)
    repeat_days = fields.Integer(string="Due Again After (days)", help="For example 30 for a progress check. Members appear in the Due Again list.")
    summary = fields.Char(compute="_compute_summary")

    @api.constrains("minutes", "clean_minutes", "upgrade_id", "addon_ids", "repeat_days", "capacity", "max_people", "extra_price")
    def _check_times(self):
        for rec in self:
            if not 0 < rec.minutes <= 720:
                raise ValidationError(self.env._("%s must take between 1 minute and 12 hours.", rec.name))
            if min(rec.clean_minutes, rec.repeat_days, rec.extra_price) < 0:
                raise ValidationError(self.env._("Times and prices can't be negative."))
            if rec.capacity < 1 or rec.max_people < 1:
                raise ValidationError(self.env._("%s needs at least one place.", rec.name))
            if rec in rec.addon_ids or rec.upgrade_id == rec:
                raise ValidationError(self.env._("%s can't be offered with itself.", rec.name))

    @api.depends("minutes")
    def _compute_summary(self):
        for rec in self:
            rec.summary = self.env._("%s min", rec.minutes)

    def action_add_to_booking(self):
        """Button on the suggestions of a booking."""
        self.ensure_one()
        booking = self.env["gym.booking"].browse(self.env.context.get("booking_id")).exists()
        booking.with_context(service_id=self.id).action_add_suggestions()

    def _for_staff(self, staff):
        """(price, minutes) of the service when this person does it."""
        self.ensure_one()
        line = self.grade_ids.filtered(lambda g: g.grade_id == staff.grade_id)[:1] if staff.grade_id else False
        if line:
            return line.price, line.minutes or self.minutes
        return self.price, self.minutes


class GymServiceGrade(models.Model):
    _name = "gym.service.grade"
    _description = "Price by Trainer Grade"
    _order = "service_id, id"

    service_id = fields.Many2one("gym.service", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="service_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="service_id.currency_id")
    grade_id = fields.Many2one("gym.grade", required=True, ondelete="cascade")
    price = fields.Monetary(required=True)
    minutes = fields.Integer(string="Minutes", help="0: the normal duration.")

    compat.sql_constraints(locals(), (
        "grade_uniq", "unique(service_id, grade_id)", "This grade already has a price for the service."), (
        "positive", "CHECK(price >= 0 AND minutes >= 0)", "Prices and durations can't be negative."))
