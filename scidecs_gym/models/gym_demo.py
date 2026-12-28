# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import api, models

from . import compat


class GymDemo(models.AbstractModel):
    """Example data, loaded only into databases created with demo data. Every name is invented."""
    _inherit = "gym.board"

    @api.model
    def _load_demo(self):
        env, company = self.env, self.env.company
        branch = env["gym.branch"]._get(company)
        branch.write({"open_from": 5, "open_to": 23, "fee_percent": 50, "referral_bonus": 500, "need_waiver": True, "phone": "+91 90000 10000"})
        rooms = {n: env["gym.room"].create(dict(name=n, kind=k, places=p, branch_id=branch.id)) for n, k, p in (
            ("Gym Floor", "floor", 10), ("Studio A", "studio", 1), ("Studio B", "studio", 1), ("Training Corner", "training", 2))}
        grades = {n: env["gym.grade"].create({"name": n}) for n in ("Trainer", "Senior", "Master")}
        skills = {n: env["gym.skill"].create({"name": n, "color": i + 1}) for i, n in enumerate(("Strength", "Weight Loss", "Yoga", "Dance", "Cycling", "Rehabilitation"))}
        cats = {n: env["gym.service.category"].create({"name": n, "color": i + 1}) for i, n in enumerate(("Personal Training", "Strength and Cardio", "Mind and Body", "Dance"))}
        services = {}
        for name, cat, kind, price, minutes, skill, vals in (
                ("Personal Training", "Personal Training", "personal", 1000, 60, "Strength", {"grade_ids": [(0, 0, {"grade_id": grades["Master"].id, "price": 1500})]}),
                ("Partner Training", "Personal Training", "personal", 1000, 60, "Strength", {"max_people": 2, "extra_price": 500}),
                ("Fitness Assessment", "Personal Training", "personal", 500, 45, "Weight Loss", {"repeat_days": 60}),
                ("Morning Yoga", "Mind and Body", "class", 300, 60, "Yoga", {"capacity": 15, "room_kind": "studio"}),
                ("Indoor Cycling", "Strength and Cardio", "class", 350, 45, "Cycling", {"capacity": 12, "room_kind": "studio", "level": "middle"}),
                ("Dance Fitness", "Dance", "class", 300, 60, "Dance", {"capacity": 20, "room_kind": "studio"}),
                ("Circuit Training", "Strength and Cardio", "class", 300, 45, "Strength", {"capacity": 16, "room_kind": "studio"})):
            services[name] = env["gym.service"].create(dict(vals, name=name, category_id=cats[cat].id, kind=kind, price=price, minutes=minutes, skill_ids=[(6, 0, skills[skill].ids)]))
        services["Personal Training"].addon_ids = services["Fitness Assessment"]
        env["product.product"].create([dict(compat.storable_values(env), name=n, standard_price=c, list_price=p) for n, c, p in (
            ("Whey Protein 1 kg", 1800, 2499), ("Shaker Bottle", 120, 299), ("Training Gloves", 250, 599))])

        Pay = env["gym.pay.plan"]
        both = Pay.create({"name": "Salary and Commission", "terms": "both", "class_amount": 300, "class_head": 20, "class_from": 9, "class_max": 500, "rule_ids": [
            (0, 0, {"applies": "services", "value": 20}), (0, 0, {"applies": "package", "value": 5}), (0, 0, {"applies": "membership", "value": 3}), (0, 0, {"applies": "products", "value": 5})],
            "slab_ids": [(0, 0, {"amount": 60000, "rate": 25}), (0, 0, {"amount": 120000, "rate": 30})]})
        share = Pay.create({"name": "Share of Sessions", "terms": "share", "share": 50, "class_share": 40})
        Pay.create({"name": "Fixed Salary", "terms": "salary"})
        people = {}
        for i, (name, role, grade, gender, has, plan, salary) in enumerate((
                ("Aarti Nair", "trainer", "Master", "female", ("Strength", "Weight Loss"), both, 30000), ("Rohan Das", "trainer", "Senior", "male", ("Strength", "Cycling"), both, 24000),
                ("Meera Iyer", "instructor", "Senior", "female", ("Yoga", "Rehabilitation"), share, 0), ("Kabir Sen", "instructor", "Trainer", "male", ("Dance", "Weight Loss"), both, 18000))):
            people[name] = env["gym.staff"].create({"name": name, "role": role, "grade_id": grades[grade].id, "gender": gender, "plan_id": plan.id, "salary": salary, "color": i + 1,
                "skill_ids": [(6, 0, sum((skills[s] for s in has), env["gym.skill"]).ids)]})
        today = branch._today()
        members = {}
        for i, (name, gender, goal, trainer, health) in enumerate((
                ("Ananya Rao", "female", "lose", "Aarti Nair", {}), ("Vivek Menon", "male", "muscle", "Rohan Das", {}), ("Sara Thomas", "female", "fit", "Meera Iyer", {"health_joint": True, "health_notes": "Left knee"}),
                ("Priya Kulkarni", "female", "lose", "Aarti Nair", {}), ("Arjun Bose", "male", "muscle", "Rohan Das", {}), ("Nisha Verma", "female", "fit", False, {}),
                ("Leela Joseph", "female", "health", "Meera Iyer", {}), ("Farhan Ali", "male", "fit", False, {}), ("Dev Malhotra", "male", "muscle", "Aarti Nair", {}), ("Ritu Shah", "female", "fit", False, {}))):
            members[name] = env["gym.member"].create(dict(health, name=name, phone="+91 90000 2%04d" % i, gender=gender, goal=goal, marketing_ok=True, branch_id=branch.id,
                                                          staff_id=people[trainer].id if trainer else False, waiver_date=today - timedelta(days=40) if i % 4 else False))
        env["gym.family"].create({"name": "Rao Family", "payer_id": members["Ananya Rao"].id, "discount": 5})
        env["gym.topup.plan"].create([{"name": "Silver Credit", "pay": 5000, "bonus": 500}, {"name": "Gold Credit", "pay": 10000, "bonus": 1500}])
        training = [(6, 0, (services["Personal Training"] | services["Partner Training"]).ids)]
        packages = env["gym.package"].create([
            {"name": "12 Personal Sessions", "price": 10800, "valid_days": 120, "line_ids": [(0, 0, {"service_ids": training, "sessions": 12})]},
            {"name": "10 Classes", "price": 2500, "valid_days": 60, "line_ids": [(0, 0, {"service_ids": [(6, 0, (services["Morning Yoga"] | services["Indoor Cycling"] | services["Dance Fitness"] | services["Circuit Training"]).ids)], "sessions": 10})]}])
        Plan = env["gym.membership.plan"]
        plans = {vals["name"]: Plan.create(dict(vals, sequence=i)) for i, vals in enumerate((
            {"name": "Monthly", "length": 1, "unit": "month", "price": 2500, "joining_fee": 1000, "classes": "none"},
            {"name": "Quarterly", "length": 3, "unit": "month", "price": 6500, "joining_fee": 1000, "class_limit": 8, "freeze_days": 7},
            {"name": "Yearly", "length": 12, "unit": "month", "price": 18000, "joining_fee": 0, "freeze_days": 30, "guest_passes": 4, "split_max": 3, "refund": "unused", "service_discount": 10},
            {"name": "Off-peak Monthly", "length": 1, "unit": "month", "price": 1500, "hour_from": 11, "hour_to": 16, "classes": "none"},
            {"name": "Couple Yearly", "length": 12, "unit": "month", "price": 30000, "people": 2, "freeze_days": 30, "split_max": 3},
            {"name": "Free Trial, 3 Days", "kind": "trial", "length": 3, "unit": "day", "price": 0},
            {"name": "Day Pass", "kind": "pass", "length": 1, "unit": "day", "price": 300, "classes": "none"}))}
        env["gym.offer"].create([
            {"name": "New Year Offer", "kind": "percent", "value": 10, "scope": "plans", "who": "new", "plan_ids": [(6, 0, plans["Yearly"].ids)]},
            {"name": "Renew and Save", "kind": "percent", "value": 5, "scope": "plans", "who": "renew"},
            {"name": "Welcome Code", "kind": "amount", "value": 500, "code": "WELCOME500", "min_amount": 5000}])

        exercises = {n: env["gym.exercise"].create({"name": n, "muscle": m}) for n, m in (
            ("Squat", "legs"), ("Leg Press", "legs"), ("Bench Press", "chest"), ("Push-up", "chest"), ("Lat Pulldown", "back"), ("Seated Row", "back"), ("Shoulder Press", "shoulders"), ("Plank", "core"), ("Treadmill", "cardio"))}
        workout = env["gym.workout"].create({"name": "Beginner, 3 Days a Week", "template": True, "staff_id": people["Aarti Nair"].id, "line_ids": [
            (0, 0, {"day": d, "sequence": i, "exercise_id": exercises[n].id, "sets": s, "reps": r, "weight": w}) for i, (d, n, s, r, w) in enumerate((
                ("1", "Treadmill", 1, "10 min", ""), ("1", "Squat", 3, "12", "20 kg"), ("1", "Bench Press", 3, "10", "20 kg"), ("2", "Lat Pulldown", 3, "12", "25 kg"), ("2", "Seated Row", 3, "12", "25 kg"),
                ("2", "Plank", 3, "30 s", ""), ("3", "Leg Press", 3, "12", "40 kg"), ("3", "Shoulder Press", 3, "10", "10 kg"), ("3", "Push-up", 3, "10", "")))]})
        workout._for(members["Ananya Rao"])
        members["Ananya Rao"].write({"goal_weight": 62, "goal_fat": 24})
        env["gym.measure"].create([{"member_id": members["Ananya Rao"].id, "date": today - timedelta(days=30 * (3 - i)), "height": 164, "weight": w, "fat": f, "waist": c, "staff_id": people["Aarti Nair"].id}
                                   for i, (w, f, c) in enumerate(((72, 32, 88), (70.2, 30.5, 86), (68.4, 29, 83), (67.1, 27.8, 81)))])
        env["gym.diet"].create({"name": "Lose Weight, Vegetarian", "member_id": members["Ananya Rao"].id, "staff_id": people["Aarti Nair"].id, "kcal": 1600, "protein": 90, "avoid": "Peanuts", "line_ids": [
            (0, 0, {"hour": h, "name": n, "food": t}) for h, n, t in ((7.5, "Breakfast", "Oats with milk and one fruit"), (13, "Lunch", "Two rotis, dal, vegetables and curd"), (17, "Snack", "Roasted chickpeas and tea"), (20, "Dinner", "Paneer salad and soup"))]})
        env["gym.locker"].create([dict({"name": "%02d" % n, "branch_id": branch.id}, **({"member_id": members["Vivek Menon"].id, "until": today + timedelta(days=20), "key": True} if n == 3 else {})) for n in range(1, 9)])
        env["gym.equipment"].create([{"name": n, "branch_id": branch.id, "room_id": rooms[r].id, "every_days": 90, "bought": today - timedelta(days=d)} for n, r, d in (
            ("Treadmill 1", "Gym Floor", 200), ("Treadmill 2", "Gym Floor", 40), ("Spin Bikes", "Studio B", 60), ("Cable Machine", "Gym Floor", 30))])
        env["gym.lead"].create([{"name": n, "phone": "+91 90000 3%04d" % i, "branch_id": branch.id, "source": s, "interest": w, "follow_up": today + timedelta(days=d), "staff_id": people["Kabir Sen"].id} for i, (n, s, w, d) in enumerate((
            ("Kavya Reddy", "google", "Weight loss before a wedding", 0), ("Imran Sheikh", "walk_in", "Strength training", -1), ("Maya Pillai", "referral", "Yoga in the morning", 2)))])

        # The week's timetable, and people in today's classes.
        for weekday in range(7):
            for name, hour, person, room in (("Morning Yoga", 7, "Meera Iyer", "Studio A"), ("Indoor Cycling", 8, "Rohan Das", "Studio B"), ("Dance Fitness", 18, "Kabir Sen", "Studio A"), ("Circuit Training", 19, "Aarti Nair", "Studio B")):
                if weekday != 6 or name == "Morning Yoga":
                    env["gym.timetable"].create({"service_id": services[name].id, "branch_id": branch.id, "weekday": str(weekday), "hour_from": hour, "staff_id": people[person].id, "room_id": rooms[room].id})
        env["gym.timetable"].search([("branch_id", "=", branch.id)])._plan()
        month = today.replace(day=1)
        last = (month + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        env["gym.target"].create([{"staff_id": people["Aarti Nair"].id, "date_from": month, "date_to": last, "measure": "service", "goal": 6000, "step_ids": [(0, 0, {"percent": 80, "reward": 2000}), (0, 0, {"percent": 100, "reward": 5000})]},
                                  {"staff_id": people["Kabir Sen"].id, "date_from": month, "date_to": last, "measure": "new", "goal": 10, "step_ids": [(0, 0, {"percent": 100, "kind": "each", "reward": 200})]}])

        # Money needs a chart of accounts, which a new company may not have yet.
        journal = env["account.journal"].search([("type", "in", ("cash", "bank")), ("company_id", "=", company.id)], limit=1)
        if journal and members["Ananya Rao"].partner_id.property_account_receivable_id:
            for name, plan, ago, seller, extra in (
                    ("Ananya Rao", "Yearly", 100, "Aarti Nair", packages[0]), ("Vivek Menon", "Quarterly", 85, "Rohan Das", packages[0]), ("Sara Thomas", "Quarterly", 40, "Meera Iyer", False),
                    ("Priya Kulkarni", "Monthly", 26, "Aarti Nair", False), ("Arjun Bose", "Yearly", 200, "Rohan Das", False), ("Nisha Verma", "Off-peak Monthly", 10, "Kabir Sen", False),
                    ("Leela Joseph", "Quarterly", 30, "Meera Iyer", packages[1]), ("Farhan Ali", "Monthly", 45, "Kabir Sen", False), ("Dev Malhotra", "Yearly", 60, "Aarti Nair", False)):
                self._demo_sale(branch, members[name], plans[plan], today - timedelta(days=ago), people[seller], extra, journal)
            for back in (2, 5, 9, 12, 16):
                for name, seller, hour in (("Ananya Rao", "Aarti Nair", 9), ("Vivek Menon", "Rohan Das", 10)):
                    day = today - timedelta(days=back)
                    booking = env["gym.booking"].create({"member_id": members[name].id, "branch_id": branch.id, "allow_exception": True, "line_ids": [
                        (0, 0, {"service_id": services["Personal Training"].id, "staff_id": people[seller].id, "start": branch._at(day, hour)})]})
                    booking.action_finish()
                    booking.bill_ids.write({"visit_at": branch._at(day, hour + 1)}) if booking.bill_ids.state == "draft" else None
                    booking.bill_ids.commission_ids.write({"date": day})

        for member, service, person, hour, step in (
                ("Ananya Rao", "Personal Training", "Aarti Nair", 9, 3), ("Dev Malhotra", "Personal Training", "Aarti Nair", 11, 1), ("Priya Kulkarni", "Fitness Assessment", "Aarti Nair", 16, 0),
                ("Vivek Menon", "Personal Training", "Rohan Das", 10, 2), ("Arjun Bose", "Partner Training", "Rohan Das", 17, 0)):
            line = {"service_id": services[service].id, "staff_id": people[person].id, "start": branch._at(today, hour)}
            if service == "Partner Training":
                line["with_ids"] = [(6, 0, members["Farhan Ali"].ids)]
            booking = env["gym.booking"].create({"member_id": members[member].id, "branch_id": branch.id, "allow_exception": True, "line_ids": [(0, 0, line)]})
            if step:
                booking.action_arrived()
            if step > 1:
                booking.action_start()
            if step > 2:
                booking.action_finish()
        if journal and members["Ananya Rao"].partner_id.property_account_receivable_id:
            env["gym.credit"]._topup(members["Ananya Rao"], 5000, journal, plan=env["gym.topup.plan"].search([("name", "=", "Silver Credit")], limit=1))
            now = branch._now()
            for i, name in enumerate(("Ananya Rao", "Vivek Menon", "Sara Thomas", "Arjun Bose", "Leela Joseph", "Dev Malhotra", "Priya Kulkarni")):
                for back in range(1, 13):
                    if (back + i) % (2 + i % 3) == 0 and name != "Dev Malhotra":
                        self._demo_visit(branch, members[name], branch._at(today - timedelta(days=back), 7 + (i * 3 + back) % 13))
                if i in (0, 1, 3):
                    env["gym.entry"].sudo().create({"member_id": members[name].id, "branch_id": branch.id, "membership_id": members[name]._membership().id, "time_in": now - timedelta(minutes=15 * (i + 1)),
                                                    "day": today, "hour": "%02d" % branch._local(now).hour})
            for lesson in env["gym.class"].search([("branch_id", "=", branch.id), ("start", ">", now), ("start", "<", now + timedelta(days=3))]):
                for name in ("Ananya Rao", "Sara Thomas", "Vivek Menon", "Leela Joseph", "Arjun Bose", "Dev Malhotra")[: 3 + lesson.id % 4]:
                    lesson._book(members[name])
        return True

    @api.model
    def _demo_sale(self, branch, member, plan, start, seller, package, journal):
        lines = [(0, 0, {"kind": "membership", "plan_id": plan.id, "start_date": start, "staff_id": seller.id})]
        if package:
            lines.append((0, 0, {"kind": "package", "package_id": package.id, "staff_id": seller.id}))
        bill = self.env["gym.bill"].create({"member_id": member.id, "branch_id": branch.id, "visit_at": branch._at(start, 12), "line_ids": lines})
        bill._register_payment(bill.balance, journal)
        bill.action_finish()
        # As if everything was entered on the day itself.
        bill.commission_ids.write({"date": start})
        self.env["gym.membership"].sudo().search([("bill_id", "=", bill.id)]).write({"sold_on": start})
        for sold in self.env["gym.member.package"].sudo().search([("bill_line_id", "in", bill.line_ids.ids)]):
            sold.write({"date": start, "expiry": start + timedelta(days=sold.package_id.valid_days)})

    @api.model
    def _demo_visit(self, branch, member, moment):
        local = branch._local(moment)
        self.env["gym.entry"].sudo().create({"member_id": member.id, "branch_id": branch.id, "membership_id": member._membership(local.date()).id, "time_in": moment,
                                             "time_out": moment + timedelta(minutes=70), "day": local.date(), "hour": "%02d" % local.hour})
