# -*- coding: utf-8 -*-
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests import TransactionCase, tagged
from odoo.tools.convert import convert_file


@tagged("post_install", "-at_install")
class TestDemo(TransactionCase):
    """The demo gym loads, whatever the hour, and the starter list fills an empty gym."""

    def setUp(self):
        super().setUp()
        if self.env["gym.booking"].search_count([]):
            self.skipTest("Needs an empty gym.")

    def _load(self, hours=0):
        now = fields.Datetime.now() + timedelta(hours=hours)
        with patch.object(type(self.env["gym.branch"]), "_now", lambda branch: now):
            convert_file(self.env, "scidecs_gym", "demo/gym_demo.xml", {}, "init", noupdate=True)
            data = self.env["gym.board"].get_data()
            desk = self.env["gym.desk"].get_data()
        self.assertGreaterEqual(sum(len(c["items"]) for c in data["columns"]), 5)
        self.assertTrue(desk["has_plans"])
        self.assertTrue(self.env["gym.class"].search_count([]))

    def test_demo(self):
        self._load()

    def test_demo_other_hour(self):
        self._load(11)

    def test_starter_services(self):
        self.env["gym.service"].search([]).unlink()
        self.assertTrue(self.env["gym.board"].load_starter())
        count = self.env["gym.service"].search_count([])
        self.assertEqual(count, 10)
        self.assertFalse(self.env["gym.board"].load_starter())
        self.assertEqual(self.env["gym.service"].search_count([]), count)


@tagged("post_install", "-at_install")
class TestCron(TransactionCase):

    def test_scheduled_actions_repeat(self):
        for name in ("cron_gym_remind", "cron_gym_timetable", "cron_gym_renew", "cron_scidecs_usage"):
            cron = self.env.ref("scidecs_gym." + name)
            self.assertTrue(cron.active)
            if "numbercall" in cron._fields:
                self.assertEqual(cron.numbercall, -1)
