# -*- coding: utf-8 -*-
from datetime import datetime, time, timedelta

import pytz

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

DAYS = [("0", "Monday"), ("1", "Tuesday"), ("2", "Wednesday"), ("3", "Thursday"), ("4", "Friday"), ("5", "Saturday"),
        ("6", "Sunday")]
OPEN = ("open_mon", "open_tue", "open_wed", "open_thu", "open_fri", "open_sat", "open_sun")
ROOM_KINDS = [("floor", "Gym Floor"), ("studio", "Studio"), ("training", "Training Area"), ("pool", "Pool"), ("court", "Court"),
              ("room", "Treatment Room")]


class GymBranch(models.Model):
    """One place where members train, with its hours, rooms, stock and house rules."""
    _name = "gym.branch"
    _description = "Gym Branch"
    _order = "sequence, id"
    _check_company_auto = True

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    phone = fields.Char()
    tz = fields.Selection(lambda self: [(tz, tz) for tz in pytz.common_timezones], string="Time Zone", required=True,
                          default=lambda self: self.env.user.tz or "UTC")
    open_from = fields.Float(string="Opens", default=6.0, required=True)
    open_to = fields.Float(string="Closes", default=22.0, required=True)
    open_mon = fields.Boolean(string="Monday", default=True)
    open_tue = fields.Boolean(string="Tuesday", default=True)
    open_wed = fields.Boolean(string="Wednesday", default=True)
    open_thu = fields.Boolean(string="Thursday", default=True)
    open_fri = fields.Boolean(string="Friday", default=True)
    open_sat = fields.Boolean(string="Saturday", default=True)
    open_sun = fields.Boolean(string="Sunday", default=True)
    slot_minutes = fields.Selection([("10", "10 minutes"), ("15", "15 minutes"), ("30", "30 minutes")],
                                    string="Booking Steps", default="15", required=True)
    room_ids = fields.One2many("gym.room", "branch_id", string="Rooms")
    location_id = fields.Many2one("stock.location", string="Stock Taken From", check_company=True,
                                  domain="[('usage', '=', 'internal'), ('company_id', '=', company_id)]",
                                  help="Products sold leave this location.")

    # House rules
    discount_limit = fields.Float(string="Discount Reception May Give (%)", default=10.0)
    cancel_hours = fields.Integer(string="Late Cancellation (hours before)", default=4)
    fee_percent = fields.Float(string="Fee for No-show or Late Cancellation (%)", default=0.0,
                               help="Percentage of the booked price that the Charge Fee button puts on a bill.")
    fee_tax_ids = fields.Many2many("account.tax", "gym_branch_fee_tax_rel", string="Taxes on the Fee", check_company=True,
                                   domain="[('type_tax_use', '=', 'sale'), ('company_id', '=', company_id)]")
    cashback_percent = fields.Float(string="Credit Back on Each Bill (%)",
                                    help="Given as bonus credit on what the member really paid for services and products.")
    cashback_days = fields.Integer(string="Credit Back Valid For (days)", default=90)
    referral_bonus = fields.Monetary(string="Referral Bonus", help="Bonus credit for the member who sent a new member, "
                                                                    "given after the new member's first paid bill.")
    referral_days = fields.Integer(string="Referral Bonus Valid For (days)", default=90)
    lapsed_days = fields.Integer(string="Member Counts as Lapsed After (days)", default=90)
    remind_email = fields.Boolean(string="Email a Reminder the Day Before",
                                  help="Sent to members with an email address who agreed to messages.")
    risk_days = fields.Integer(string="At Risk When Not Seen For (days)", default=14, help="Active members who stay away this long are listed for a call.")
    block_days = fields.Integer(string="Stop Entry When Overdue For (days)", default=7, help="Counted from the day an instalment or a bill was due.")
    need_waiver = fields.Boolean(string="Warn When the Waiver Is Not Signed", default=True)
    weeks_ahead = fields.Integer(string="Plan Classes Ahead (weeks)", default=3)
    away_days = fields.Integer(string="Classes Missed Before a Warning", default=3, help="Missed classes in the last 30 days.")

    # Staff pay
    pay_journal_id = fields.Many2one("account.journal", string="Pay Journal", check_company=True,
                                     domain="[('type', '=', 'general'), ('company_id', '=', company_id)]")
    pay_account_id = fields.Many2one("account.account", string="Staff Cost Account",
                                     domain="[('account_type', 'in', ('expense', 'expense_direct_cost'))]")

    @api.constrains("open_from", "open_to")
    def _check_hours(self):
        for branch in self:
            if not 0 <= branch.open_from < branch.open_to <= 24:
                raise ValidationError(self.env._("%s must open before it closes.", branch.name))

    @api.constrains("discount_limit", "fee_percent", "cashback_percent", "risk_days", "block_days", "away_days", "weeks_ahead")
    def _check_percent(self):
        for branch in self:
            if any(not 0 <= value <= 100 for value in (branch.discount_limit, branch.fee_percent, branch.cashback_percent)) \
                    or min(branch.risk_days, branch.block_days, branch.away_days) < 0 or not 0 <= branch.weeks_ahead <= 12:
                raise ValidationError(self.env._("Percentages go from 0 to 100, days can't be negative, and classes are planned up to 12 weeks ahead."))

    # ------------------------------------------------------------------ set-up
    @api.model
    def _setup_all(self):
        """Every company starts with one branch, so the first screen works right after installing."""
        for company in self.env["res.company"].sudo().search([]):
            self._get(company)

    @api.model
    def _get(self, company=None):
        company = company or self.env.company
        branch = self.search([("company_id", "=", company.id)], limit=1)
        if not branch:
            tz = company.partner_id.tz or self.env.user.tz
            branch = self.sudo().create({"name": company.name, "company_id": company.id,
                                         "tz": tz if tz in pytz.all_timezones_set else "UTC"}).with_env(self.env)
        return branch

    def _stock_location(self):
        self.ensure_one()
        location = self.sudo().location_id or self.env["stock.warehouse"].sudo().search(
            [("company_id", "=", self.company_id.id)], limit=1).lot_stock_id
        if not location:
            raise UserError(self.env._("Choose the stock location of %s in Settings, Branches.", self.name))
        return location

    # ------------------------------------------------------------------ time
    @api.model
    def _now(self):
        return fields.Datetime.now()

    def _today(self):
        return self._local(self._now()).date()

    def _zone(self):
        return pytz.timezone(self.tz or "UTC") if self else pytz.utc

    def _local(self, moment):
        """A stored UTC moment as the clock on the wall of the branch shows it."""
        return pytz.utc.localize(moment).astimezone(self._zone()).replace(tzinfo=None)

    def _utc(self, moment):
        zone = self._zone()
        return zone.normalize(zone.localize(moment)).astimezone(pytz.utc).replace(tzinfo=None)

    def _at(self, day, hour):
        """UTC moment of a time given as a number, such as 9.5 for 09:30, on a day at the branch."""
        minutes = int(round(hour * 60))
        return self._utc(datetime.combine(day, time()) + timedelta(minutes=minutes))

    def _day_bounds(self, day):
        return self._at(day, 0), self._at(day + timedelta(days=1), 0)

    def _is_open(self, day):
        return bool(self[OPEN[day.weekday()]])


class GymRoom(models.Model):
    _name = "gym.room"
    _description = "Room"
    _order = "branch_id, sequence, name"
    _check_company_auto = True

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    branch_id = fields.Many2one("gym.branch", required=True, ondelete="cascade", index=True, check_company=True,
                                default=lambda self: self.env["gym.branch"]._get())
    company_id = fields.Many2one(related="branch_id.company_id", store=True, index=True)
    kind = fields.Selection(ROOM_KINDS, required=True, default="studio")
    places = fields.Integer(string="Sessions at a Time", default=1, help="Personal sessions at the same time. A class takes the whole room.")

    @api.constrains("places")
    def _check_places(self):
        for room in self:
            if room.places < 1:
                raise ValidationError(self.env._("%s needs at least one place.", room.name))
