# -*- coding: utf-8 -*-
from odoo.tests import Form, tagged

from .common import GymCommon


@tagged("post_install", "-at_install")
class TestScreens(GymCommon):

    def test_all_views_load(self):
        """Every action in the app menu opens for the people who see it."""
        root = self.env.ref("scidecs_gym.menu_scidecs_gym_root")
        for user in (self.trainer, self.desk, self.boss):
            env = self.env(user=user)
            for menu in env["ir.ui.menu"].search([("id", "child_of", root.id), ("id", "in", list(env["ir.ui.menu"]._visible_menu_ids()))]):
                action = menu.sudo().action
                if not action or action._name != "ir.actions.act_window" or not action.res_model.startswith("gym."):
                    continue
                views = [(False, mode) for mode in action.view_mode.split(",")] + [(False, "search")]
                with self.subTest(user=user.login, menu=menu.name):
                    env[action.res_model].get_views(views)

    def test_member_card_barcode(self):
        Report = self.env["ir.actions.report"]
        html = Report._render_qweb_html("scidecs_gym.card_document", self.member.ids)[0].decode()
        self.assertIn('src="%s"' % self.member._barcode(), html)
        self.assertTrue(self.member._barcode().startswith("data:image/svg+xml;base64,"))
        self.assertNotIn("/report/barcode/", html)
        # A card number that no barcode can hold: the card is printed with the number alone.
        self.member.card_code = "\u0634-7"
        html = Report._render_qweb_html("scidecs_gym.card_document", self.member.ids)[0].decode()
        self.assertNotIn('alt="Barcode"', html)
        self.assertIn("\u0634-7", html)

    def test_booking_form(self):
        with Form(self.env(user=self.desk)["gym.booking"]) as form:
            form.member_id = self.member
            with form.line_ids.new() as line:
                line.service_id = self.strength
                self.assertEqual((line.minutes, line.price), (60, 1000))
                line.start = self.at(10)
                line.staff_id = self.asha
            with form.line_ids.new() as line:
                line.service_id = self.strength
                self.assertEqual(line.start, self.at(11))
                line.staff_id = self.ravi
        self.assertEqual(form.record.amount, 2000)

    def test_bill_form(self):
        with Form(self.env(user=self.desk)["gym.bill"]) as form:
            form.member_id = self.member
            with form.line_ids.new() as line:
                line.service_id = self.strength
                line.staff_id = self.asha
            with form.line_ids.new() as line:
                line.kind = "product"
                line.product_id = self.protein
                line.quantity = 2
            with form.line_ids.new() as line:
                line.kind = "tip"
                line.price_unit = 50
            self.assertEqual(form.amount_total, 2410)
        self.assertEqual(form.record.amount_total, 2410)

    def test_booking_wizard_form(self):
        with Form(self.env(user=self.desk)["gym.book"]) as form:
            form.member_id = self.member
            form.day = self.tomorrow
            form.service_ids.add(self.strength)
            self.assertTrue(len(form.time_ids))
        form.record.action_book_first()

    def test_payment_dialog(self):
        bill = self.bill((self.strength, self.asha), user=self.desk)
        with Form(self.env(user=self.desk)["gym.payment"].with_context(default_bill_id=bill.id)) as form:
            self.assertEqual((form.balance, form.left), (1180, 0))
        form.record.action_pay_finish()
        self.assertEqual(bill.state, "done")

    def test_suggestions(self):
        self.strength.addon_ids = self.rehab
        booking = self.book((self.strength, self.asha, 10), user=self.desk)
        self.assertEqual(booking.suggestion_ids, self.rehab)
        self.rehab.with_user(self.desk).with_context(booking_id=booking.id).action_add_to_booking()
        line = booking.line_ids.filtered("upsell")
        self.assertEqual((line.start, line.staff_id, line.sold_by_id), (self.at(11), self.asha, self.asha))

    def test_reports_render(self):
        bill = self.bill((self.strength, self.asha), finish=True)
        card = self.env["gym.gift.card"]._sell(self.member, 500, self.cash, "Mina")
        self.asha.plan_id = self.env["gym.pay.plan"].create({"name": "P"})
        statement = self.env["gym.pay.statement"].create({"staff_id": self.asha.id})
        statement.action_calculate()
        squat = self.env["gym.exercise"].create({"name": "Squat", "muscle": "legs"})
        workout = self.env["gym.workout"].create({"name": "Start", "member_id": self.member.id, "line_ids": [(0, 0, {"day": "1", "exercise_id": squat.id})]})
        diet = self.env["gym.diet"].create({"name": "Lean", "member_id": self.member.id, "avoid": "Peanuts", "line_ids": [(0, 0, {"hour": 7.5, "name": "Breakfast", "food": "Oats"})]})
        for user, name, record, text in ((self.desk, "card_document", self.member, self.member.card_code), (self.desk, "workout_document", workout, "Squat"), (self.desk, "diet_document", diet, "07:30"),
                                         (self.desk, "bill_document", bill, "not a tax invoice"), (self.desk, "gift_card_document", card, card.name),
                                         (self.boss, "statement_document", statement, "To pay")):
            html = self.env["ir.actions.report"].with_user(user)._render_qweb_html("scidecs_gym." + name, record.ids)[0].decode()
            self.assertIn(text, html)
