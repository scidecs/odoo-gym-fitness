# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged

from .common import GymCommon


@tagged("post_install", "-at_install")
class TestBooking(GymCommon):

    def test_no_double_booking(self):
        self.book((self.strength, self.asha, 10))
        with self.assertRaises(ValidationError):
            self.book((self.strength, self.asha, 10.5), member=self.other)
        self.book((self.strength, self.asha, 11), member=self.other)
        with self.assertRaises(ValidationError):  # nor can the member be in two places
            self.book((self.strength, self.ravi, 10.5), member=self.other)
        self.book((self.strength, self.ravi, 10.5), member=self.env["gym.member"].create({"name": "Three"}))

    def test_cancelled_time_is_free_again(self):
        booking = self.book((self.strength, self.asha, 10))
        booking.action_cancel()
        self.book((self.strength, self.asha, 10), member=self.other)
        with self.assertRaises(ValidationError):
            booking.action_reopen()

    def test_room_and_break(self):
        nina = self._staff("Nina", self.yoga_skill)
        first = self.book((self.stretch, self.tara, 10))
        self.assertEqual(first.line_ids.room_id, self.room)
        second = self.book((self.stretch, nina, 10.5), member=self.other)
        self.assertFalse(second.line_ids.room_id)
        with self.assertRaises(ValidationError):
            second.line_ids.room_id = self.room
        third = self.env["gym.member"].create({"name": "Three"})
        with self.assertRaises(ValidationError):  # 15 minutes of break
            self.book((self.stretch, self.tara, 11), member=third)
        self.book((self.stretch, self.tara, 11.25), member=third)

    def test_area_for_two(self):
        pair = self.env["gym.room"].create({"name": "Pair Corner", "kind": "training", "places": 2, "branch_id": self.branch.id})
        nina, omar = self._staff("Nina", self.yoga_skill), self._staff("Omar", self.yoga_skill)
        line = lambda staff: {"service_id": self.stretch.id, "staff_id": staff.id, "start": self.at(10), "room_id": pair.id}
        self.book(line(self.tara), line(nina), people=2)
        with self.assertRaises(ValidationError):
            self.book(line(omar), member=self.other)

    def test_two_people_needed(self):
        assisted = self._service("Assisted Stretching", self.recovery, 5000, 60, self.yoga_skill, staff_needed="2")
        found = self.env["gym.booking.line"]._find_times(self.branch, self.tomorrow, [(assisted, self.env["gym.staff"])])
        self.assertFalse(found)
        nina = self._staff("Nina", self.yoga_skill)
        moment, plan = self.env["gym.booking.line"]._find_times(self.branch, self.tomorrow, [(assisted, self.env["gym.staff"])])[0]
        self.assertEqual(plan[0][1] | plan[0][2], self.tara | nina)
        self.book({"service_id": assisted.id, "staff_id": self.tara.id, "staff2_id": nina.id, "start": moment})
        with self.assertRaises(ValidationError):
            self.book({"service_id": self.stretch.id, "staff_id": nina.id, "start": moment}, member=self.other)

    def test_skills_hours_and_time_off(self):
        with self.assertRaises(ValidationError):
            self.book((self.rehab, self.ravi, 10))
        with self.assertRaises(ValidationError):
            self.book((self.strength, self.ravi, 19.5))
        self.book((self.strength, self.ravi, 19.5), allow_exception=True)
        self.env["gym.time.off"].create({"staff_id": self.asha.id, "date_from": self.at(13), "date_to": self.at(15)})
        with self.assertRaises(ValidationError):
            self.book((self.strength, self.asha, 14))
        self.book((self.strength, self.asha, 12))

    def test_split_shift(self):
        day = str(self.tomorrow.weekday())
        self.ravi.shift_ids = [(0, 0, {"weekday": day, "hour_from": 9, "hour_to": 12}), (0, 0, {"weekday": day, "hour_from": 16, "hour_to": 20})]
        with self.assertRaises(ValidationError):
            self.book((self.strength, self.ravi, 11.5))
        self.book((self.strength, self.ravi, 16))
        with self.assertRaises(ValidationError):
            self.ravi.shift_ids = [(0, 0, {"weekday": day, "hour_from": 11, "hour_to": 13})]

    def test_find_times(self):
        Line = self.env["gym.booking.line"]
        self.book((self.strength, self.asha, 9), (self.strength, self.ravi, 9), people=2)
        found = Line._find_times(self.branch, self.tomorrow, [(self.strength, self.env["gym.staff"])])
        self.assertEqual(found[0][0], self.at(10))
        found = Line._find_times(self.branch, self.tomorrow, [(self.strength, self.env["gym.staff"])], gender="male")
        self.assertTrue(all(plan[0][1] == self.ravi for _m, plan in found))
        moment, plan = Line._find_times(self.branch, self.tomorrow, [(self.strength, self.asha), (self.stretch, self.env["gym.staff"])])[0]
        self.assertEqual((plan[1][1], plan[1][3], plan[1][4]), (self.tara, self.room, moment + timedelta(hours=1)))

    def test_every_offered_time_can_be_booked(self):
        """The search and the check must agree."""
        self.book((self.rehab, self.asha, 10), (self.strength, self.ravi, 13))
        self.env["gym.time.off"].create({"staff_id": self.asha.id, "date_from": self.at(15), "date_to": self.at(16)})
        self.branch.slot_minutes = "30"
        for wishes in ([(self.strength, self.asha)], [(self.rehab, self.asha)], [(self.strength, self.env["gym.staff"]), (self.stretch, self.tara)]):
            found = self.env["gym.booking.line"]._find_times(self.branch, self.tomorrow, wishes, limit=100)
            self.assertTrue(found)
            for _moment, plan in found:
                booking = self.book(*[{"service_id": s.id, "staff_id": p.id, "room_id": r.id, "start": at} for s, p, _second, r, at in plan], member=self.other)
                booking.sudo().state = "cancelled"

    def test_grade_price_and_time(self):
        self.strength.grade_ids = [(0, 0, {"grade_id": self.senior.id, "price": 1500, "minutes": 75})]
        self.asha.grade_id = self.senior
        line = self.book((self.strength, self.asha, 10)).line_ids
        self.assertEqual((line.price, line.minutes), (1500, 75))
        line.staff_id = self.ravi
        self.assertEqual((line.price, line.minutes), (1000, 60))
        line = self.book({"service_id": self.strength.id, "staff_id": self.asha.id, "start": self.at(14), "price": 900}).line_ids
        self.assertEqual((line.price, line.minutes), (900, 75))

    def test_no_show_fee(self):
        self.branch.write({"fee_percent": 50, "fee_tax_ids": [(6, 0, self.tax18.ids)]})
        booking = self.book((self.strength, self.asha, 10))
        with self.assertRaises(UserError):
            booking.action_charge_fee()
        booking.action_no_show()
        booking.with_user(self.desk).action_charge_fee()
        self.assertEqual(booking.bill_ids.amount_total, 590)
        self.assertEqual(self.member.no_show_count, 1)
        self.pay(booking.bill_ids)

    def test_late_cancellation(self):
        self.branch.write({"cancel_hours": 48, "fee_percent": 20})
        booking = self.book((self.strength, self.asha, 10))
        booking.action_cancel()
        self.assertTrue(booking.late_cancel)
        self.branch.cancel_hours = 1
        early = self.book((self.strength, self.asha, 19))
        early.action_cancel()
        self.assertFalse(early.late_cancel)

    def test_waiting_list(self):
        booking = self.book((self.strength, self.asha, 10))
        waiting = self.env["gym.waiting"].create({"member_id": self.other.id, "branch_id": self.branch.id, "service_ids": [(6, 0, self.strength.ids)],
                                                    "date_from": self.tomorrow, "date_to": self.tomorrow})
        action = booking.action_cancel()
        self.assertEqual(self.env[action["res_model"]].search(action["domain"]), waiting)
        wizard = self.env["gym.book"].with_context(waiting.action_book()["context"]).create({})
        wizard.action_book_first()
        self.assertEqual(waiting.state, "booked")

    def test_move_whole_booking(self):
        booking = self.book((self.strength, self.asha, 10), (self.strength, self.ravi, 11))
        booking._shift(self.at(10.5))
        self.assertEqual(booking.line_ids.sorted("start").mapped("start"), [self.at(10.5), self.at(11.5)])
        self.book((self.strength, self.ravi, 14), member=self.other)
        with self.assertRaises(ValidationError):
            booking._shift(self.at(13))

    def test_repeat(self):
        booking = self.book((self.strength, self.asha, 10))
        self.book({"service_id": self.strength.id, "staff_id": self.asha.id, "start": self.at(10, self.tomorrow + timedelta(days=14))}, member=self.other)
        self.env["gym.repeat"].create({"booking_id": booking.id, "every": 1, "unit": "7", "times": 3}).action_repeat()
        self.assertEqual(self.env["gym.booking"].search_count([("member_id", "=", self.member.id)]), 3)

    def test_wizard_books_new_member(self):
        wizard = self.env(user=self.desk)["gym.book"].create({"branch_id": self.branch.id, "new_name": "Walk In", "new_phone": "+91 90000 55555",
                                                                "service_ids": [(6, 0, (self.strength | self.stretch).ids)], "day": self.tomorrow})
        self.assertTrue(wizard.time_ids)
        self.assertEqual(wizard.time_ids[0].price, 4000)
        booking = self.env["gym.booking"].browse(wizard.time_ids[0].action_book()["res_id"])
        self.assertEqual((booking.member_id.name, len(booking.line_ids)), ("Walk In", 2))
        self.assertTrue(booking.member_id.partner_id)

    def test_board(self):
        self.book((self.rehab, self.asha, 10))
        lesson = self.lesson(12, staff=self.asha, service=self._service("Core", self.training, 200, 30, self.strength_skill, kind="class"))
        data = self.env["gym.board"].get_data(str(self.tomorrow), self.branch.id)
        column = next(c for c in data["columns"] if c["id"] == self.asha.id)
        self.assertEqual([(i["from"], i["class_id"]) for i in column["items"]], [(600, 0), (720, lesson.id)])
        self.assertEqual(self.branch.board_time(str(self.tomorrow), 600), str(self.at(10)))
        self.assertFalse(self.branch.board_time(str(self.tomorrow - timedelta(days=3)), 600))

    def test_training_together(self):
        with self.assertRaises(ValidationError):
            self.book({"service_id": self.strength.id, "staff_id": self.asha.id, "start": self.at(10), "with_ids": [(6, 0, self.other.ids)]})
        self.strength.write({"max_people": 2, "extra_price": 400})
        booking = self.book({"service_id": self.strength.id, "staff_id": self.asha.id, "start": self.at(10), "with_ids": [(6, 0, self.other.ids)]})
        self.assertEqual(booking.line_ids.price, 1400)
        with self.assertRaises(ValidationError):  # the partner cannot be in two places
            self.book((self.strength, self.ravi, 10.5), member=self.other)

    def test_no_class_as_a_session(self):
        with self.assertRaises(ValidationError):
            self.book((self.yoga, self.tara, 10))

    def test_health_note_is_shown(self):
        self.member.write({"health_joint": True, "health_notes": "Left knee"})
        self.assertIn("Left knee", self.book((self.strength, self.asha, 10)).warning)

    def test_reminder(self):
        self.branch.remind_email = True
        self.member.write({"email": "one@example.com", "marketing_ok": True})
        booking = self.book((self.strength, self.asha, 10))
        quiet = self.book((self.strength, self.ravi, 10), member=self.other)
        self.env["gym.booking"]._cron_remind()
        self.assertTrue(booking.reminded and quiet.reminded)
        mail = self.env["mail.mail"].search([("model", "=", "gym.booking"), ("res_id", "in", (booking | quiet).ids)])
        self.assertEqual(mail.res_id, booking.id)
        self.assertIn("one@example.com", mail.email_to)
        self.assertIn("Asha", mail.body_html)
