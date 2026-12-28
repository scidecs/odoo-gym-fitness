# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from . import compat

DAY_NAMES = [(str(n), "Day %s" % n) for n in range(1, 8)]


class GymMeasure(models.Model):
    _name = "gym.measure"
    _description = "Measurement"
    _order = "date desc, id desc"
    _check_company_auto = True

    member_id = fields.Many2one("gym.member", required=True, ondelete="cascade", index=True, check_company=True)
    company_id = fields.Many2one(related="member_id.company_id", store=True, index=True)
    date = fields.Date(required=True, default=compat.today)
    staff_id = fields.Many2one("gym.staff", string="Measured By", check_company=True)
    height = fields.Float(string="Height (cm)", compute="_compute_height", store=True, readonly=False, **compat.aggregator("avg"))
    weight = fields.Float(string="Weight (kg)", **compat.aggregator("avg"))
    bmi = fields.Float(string="BMI", compute="_compute_bmi", store=True, digits=(16, 1), **compat.aggregator("avg"))
    fat = fields.Float(string="Body Fat (%)", **compat.aggregator("avg"))
    muscle = fields.Float(string="Muscle (kg)", **compat.aggregator("avg"))
    chest = fields.Float(string="Chest (cm)", **compat.aggregator("avg"))
    waist = fields.Float(string="Waist (cm)", **compat.aggregator("avg"))
    hips = fields.Float(string="Hips (cm)", **compat.aggregator("avg"))
    arm = fields.Float(string="Arm (cm)", **compat.aggregator("avg"))
    thigh = fields.Float(string="Thigh (cm)", **compat.aggregator("avg"))
    rest_pulse = fields.Integer(string="Resting Pulse", **compat.aggregator("avg"))
    note = fields.Char()
    change = fields.Float(string="Since the First (kg)", compute="_compute_change", digits=(16, 1))
    to_goal = fields.Float(string="To the Goal (kg)", compute="_compute_change", digits=(16, 1))

    compat.sql_constraints(locals(), (
        "numbers", "CHECK(COALESCE(weight, 0) >= 0 AND COALESCE(height, 0) >= 0 AND COALESCE(fat, 0) >= 0 AND COALESCE(fat, 0) <= 100)", "Check the measurements."))

    @api.depends("member_id")
    def _compute_height(self):
        for rec in self:
            rec.height = rec.height or rec.member_id.measure_ids.filtered("height").sorted("date")[-1:].height

    @api.depends("weight", "height")
    def _compute_bmi(self):
        for rec in self:
            rec.bmi = rec.weight / (rec.height / 100.0) ** 2 if rec.weight and rec.height else 0.0

    @api.depends("weight", "member_id.goal_weight", "member_id.measure_ids.weight", "member_id.measure_ids.date")
    def _compute_change(self):
        for rec in self:
            first = rec.member_id.measure_ids.filtered("weight").sorted("date")[:1]
            rec.change = rec.weight - first.weight if rec.weight and first else 0.0
            rec.to_goal = rec.member_id.goal_weight - rec.weight if rec.weight and rec.member_id.goal_weight else 0.0


class GymExercise(models.Model):
    _name = "gym.exercise"
    _description = "Exercise"
    _order = "muscle, name"

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)
    muscle = fields.Selection([("chest", "Chest"), ("back", "Back"), ("legs", "Legs"), ("shoulders", "Shoulders"), ("arms", "Arms"), ("core", "Core"),
                               ("cardio", "Cardio"), ("stretch", "Stretching"), ("full", "Full Body")], string="Works On", required=True, default="full")
    how = fields.Text(string="How to Do It")
    link = fields.Char(string="Video Link")


class GymWorkout(models.Model):
    _name = "gym.workout"
    _description = "Workout Plan"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "date_from desc, id desc"
    _check_company_auto = True

    name = fields.Char(required=True)
    template = fields.Boolean(string="Template", help="Templates are copied for members.")
    member_id = fields.Many2one("gym.member", ondelete="cascade", index=True, check_company=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)
    staff_id = fields.Many2one("gym.staff", string="Trainer", check_company=True, default=lambda self: self.env["gym.staff"].search([("user_id", "=", self.env.uid)], limit=1))
    date_from = fields.Date(string="From", default=compat.today)
    date_to = fields.Date(string="Until")
    note = fields.Text(string="Notes")
    health_alert = fields.Char(related="member_id.health_alert")
    line_ids = fields.One2many("gym.workout.line", "workout_id", string="Exercises", copy=True)

    @api.constrains("template", "member_id", "date_from", "date_to")
    def _check_workout(self):
        for rec in self:
            if bool(rec.template) == bool(rec.member_id):
                raise ValidationError(self.env._("A workout plan is either a template or made for one member."))
            if rec.date_from and rec.date_to and rec.date_to < rec.date_from:
                raise ValidationError(self.env._("The plan ends before it starts."))

    def action_copy_for(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Give This Plan to a Member"), "res_model": "gym.workout.give", "view_mode": "form", "target": "new",
                "context": {"default_workout_id": self.id}}

    def _for(self, member):
        return self.copy({"template": False, "member_id": member.id, "name": self.name, "company_id": member.company_id.id, "date_from": compat.today(self), "date_to": False})

    def action_print(self):
        return self.env.ref("scidecs_gym.report_workout").report_action(self)

    def _by_day(self):
        """[(day label, lines)] for the printed plan."""
        self.ensure_one()
        labels = dict(self.env["gym.workout.line"]._fields["day"]._description_selection(self.env))
        return [(labels[d], self.line_ids.filtered(lambda l: l.day == d)) for d in sorted(set(self.line_ids.mapped("day")))]


class GymWorkoutLine(models.Model):
    _name = "gym.workout.line"
    _description = "Workout Exercise"
    _order = "workout_id, day, sequence, id"

    workout_id = fields.Many2one("gym.workout", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="workout_id.company_id", store=True, index=True)
    day = fields.Selection(DAY_NAMES, required=True, default="1")
    sequence = fields.Integer(default=10)
    exercise_id = fields.Many2one("gym.exercise", required=True, ondelete="restrict")
    sets = fields.Integer(default=3)
    reps = fields.Char(string="Reps or Time", default="10")
    weight = fields.Char(help="For example 40 kg, or body weight.")
    rest = fields.Integer(string="Rest (seconds)", default=60)
    note = fields.Char()


class GymDiet(models.Model):
    _name = "gym.diet"
    _description = "Food Plan"
    _order = "date desc, id desc"
    _check_company_auto = True

    name = fields.Char(required=True, default=lambda self: self.env._("Food Plan"))
    member_id = fields.Many2one("gym.member", required=True, ondelete="cascade", index=True, check_company=True)
    company_id = fields.Many2one(related="member_id.company_id", store=True, index=True)
    staff_id = fields.Many2one("gym.staff", string="Written By", check_company=True)
    date = fields.Date(required=True, default=compat.today)
    kcal = fields.Integer(string="Energy per Day (kcal)")
    protein = fields.Integer(string="Protein per Day (g)")
    avoid = fields.Char(string="Allergies and Food to Avoid")
    note = fields.Text(string="Notes")
    line_ids = fields.One2many("gym.diet.line", "diet_id", string="Meals", copy=True)

    def action_print(self):
        return self.env.ref("scidecs_gym.report_diet").report_action(self)


class GymDietLine(models.Model):
    _name = "gym.diet.line"
    _description = "Meal"
    _order = "diet_id, hour, id"

    diet_id = fields.Many2one("gym.diet", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="diet_id.company_id", store=True, index=True)
    hour = fields.Float(string="Time", default=8.0)
    name = fields.Char(string="Meal", required=True)
    food = fields.Text(string="What to Eat", required=True)


class GymLocker(models.Model):
    _name = "gym.locker"
    _description = "Locker"
    _order = "branch_id, sequence, name"
    _check_company_auto = True

    name = fields.Char(string="Number", required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    branch_id = fields.Many2one("gym.branch", required=True, ondelete="cascade", index=True, check_company=True, default=lambda self: self.env["gym.branch"]._get())
    company_id = fields.Many2one(related="branch_id.company_id", store=True, index=True)
    member_id = fields.Many2one("gym.member", string="Given To", check_company=True, ondelete="set null", index=True)
    until = fields.Date(string="Until")
    key = fields.Boolean(string="Key Is Out")
    note = fields.Char()
    late = fields.Boolean(string="Time to Give Back", compute="_compute_late", search="_search_late")

    compat.sql_constraints(locals(), ("name_uniq", "unique(name, branch_id)", "This branch already has a locker with this number."))

    @api.depends("until", "member_id")
    def _compute_late(self):
        today = compat.today(self)
        for rec in self:
            rec.late = bool(rec.member_id and rec.until and rec.until < today)

    @api.model
    def _search_late(self, operator, value):
        want = (operator in ("=", "in")) == (True in value if not isinstance(value, bool) else value)
        ids = self.search([("member_id", "!=", False), ("until", "<", compat.today(self))]).ids
        return [("id", "in" if want else "not in", ids)]

    def action_free(self):
        self.write({"member_id": False, "until": False, "key": False})


class GymEquipment(models.Model):
    _name = "gym.equipment"
    _description = "Equipment"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "next_service, name"
    _check_company_auto = True

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    branch_id = fields.Many2one("gym.branch", required=True, index=True, check_company=True, default=lambda self: self.env["gym.branch"]._get())
    company_id = fields.Many2one(related="branch_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    room_id = fields.Many2one("gym.room", check_company=True, domain="[('branch_id', '=', branch_id)]")
    maker = fields.Char()
    serial = fields.Char(string="Serial No.")
    bought = fields.Date(string="Bought On")
    warranty = fields.Date(string="Warranty Until")
    every_days = fields.Integer(string="Service Every (days)", default=90)
    out_of_order = fields.Boolean(tracking=True)
    log_ids = fields.One2many("gym.equipment.log", "equipment_id", string="Service and Repairs")
    last_service = fields.Date(compute="_compute_service", store=True)
    next_service = fields.Date(compute="_compute_service", store=True)
    cost = fields.Monetary(string="Spent on It", compute="_compute_service", store=True)

    @api.depends("log_ids.date", "log_ids.kind", "log_ids.cost", "every_days", "bought")
    def _compute_service(self):
        for rec in self:
            rec.last_service = max(rec.log_ids.filtered(lambda l: l.kind == "service").mapped("date"), default=False)
            since = rec.last_service or rec.bought
            rec.next_service = fields.Date.add(since, days=rec.every_days) if since and rec.every_days > 0 else False
            rec.cost = sum(rec.log_ids.mapped("cost"))

    def action_out(self):
        self.write({"out_of_order": True})

    def action_back(self):
        self.write({"out_of_order": False})


class GymEquipmentLog(models.Model):
    _name = "gym.equipment.log"
    _description = "Service or Repair"
    _order = "date desc, id desc"

    equipment_id = fields.Many2one("gym.equipment", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="equipment_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    date = fields.Date(required=True, default=compat.today)
    kind = fields.Selection([("service", "Service"), ("repair", "Repair")], required=True, default="service")
    name = fields.Char(string="What Was Done", required=True)
    who = fields.Char(string="Done By")
    cost = fields.Monetary()


class GymLead(models.Model):
    """Someone who asked at the desk, by phone or online, and has not joined yet."""
    _name = "gym.lead"
    _description = "Enquiry"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "follow_up, id desc"
    _check_company_auto = True

    name = fields.Char(required=True)
    phone = fields.Char()
    email = fields.Char()
    branch_id = fields.Many2one("gym.branch", required=True, check_company=True, index=True, default=lambda self: self.env["gym.branch"]._get())
    company_id = fields.Many2one(related="branch_id.company_id", store=True, index=True)
    source = fields.Selection(selection=lambda self: self.env["gym.member"]._fields["source"]._description_selection(self.env), string="Found Us Through")
    interest = fields.Char(string="Interested In")
    plan_id = fields.Many2one("gym.membership.plan", string="Plan Discussed", check_company=True)
    staff_id = fields.Many2one("gym.staff", string="Looked After By", check_company=True)
    follow_up = fields.Date(string="Follow Up On", default=lambda self: fields.Date.add(compat.today(self), days=2), index=True, tracking=True)
    state = fields.Selection([("new", "New"), ("trial", "On Trial"), ("joined", "Joined"), ("lost", "Lost")], string="Status", default="new", required=True, tracking=True, index=True,
                             group_expand=lambda self, *args: [key for key, _label in self._fields["state"].selection])
    lost_reason = fields.Selection([("price", "Too Expensive"), ("place", "Too Far Away"), ("time", "No Time"), ("other", "Joined Another Gym"), ("silent", "No Answer")])
    member_id = fields.Many2one("gym.member", readonly=True, check_company=True, ondelete="set null")
    note = fields.Text()

    def _member(self):
        self.ensure_one()
        if not self.member_id:
            self.member_id = self.env["gym.member"].create({
                "name": self.name, "phone": self.phone, "email": self.email, "branch_id": self.branch_id.id, "company_id": self.company_id.id, "source": self.source})
        return self.member_id

    def _join(self, plan):
        action = self._member().action_join()
        action["context"].update(default_plan_id=plan.id, default_lead_id=self.id, default_staff_id=self.staff_id.id)
        return action

    def action_trial(self):
        self.ensure_one()
        plan = self.env["gym.membership.plan"].search([("kind", "=", "trial"), ("company_id", "=", self.company_id.id)], limit=1)
        if not plan:
            raise UserError(self.env._("Add a plan of the type Trial first."))
        return self._join(plan)

    def action_join(self):
        self.ensure_one()
        return self._join(self.plan_id)

    def action_lost(self):
        self.write({"state": "lost", "follow_up": False})

    def action_whatsapp(self):
        self.ensure_one()
        digits = self.env["gym.member"].new({"name": self.name, "phone": self.phone, "company_id": self.company_id.id})
        return digits._whatsapp(self.env._("Hello %s, thank you for your interest in our gym.", self.name))
