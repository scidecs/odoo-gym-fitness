# -*- coding: utf-8 -*-
{
    "name": "Gym & Fitness Manager",
    "summary": "Memberships, front desk, classes, trainers, packages and commission",
    "description": """
Gym & Fitness Manager
=====================
Memberships, a front desk that says who may come in, group classes, personal training, packages, member credit, offers and
trainer commission for gyms, studios and fitness clubs. Free, for Odoo 17, 18, 19 and 20, Community and Enterprise.
""",
    "version": "18.0.1.0.0",
    "category": "Services",
    "author": "Scidecs",
    "maintainer": "Scidecs",
    "website": "https://www.scidecs.com/contact?source=odoo-store-gym-fitness",
    "support": "hello@scidecs.com",
    "license": "LGPL-3",
    "depends": ["base", "web", "mail", "product", "account", "stock"],
    "data": [
        "security/gym_groups.xml",
        "security/ir.model.access.csv",
        "security/ir_rule_data.xml",
        "data/gym_data.xml",
        "report/gym_reports.xml",
        "views/gym_wizard_views.xml",
        "views/gym_setup_views.xml",
        "views/gym_staff_views.xml",
        "views/gym_member_views.xml",
        "views/gym_booking_views.xml",
        "views/gym_class_views.xml",
        "views/gym_entry_views.xml",
        "views/gym_training_views.xml",
        "views/gym_bill_views.xml",
        "views/gym_offer_views.xml",
        "views/gym_pay_views.xml",
        "views/menus.xml",
        "data/scidecs_usage_data.xml",
        "data/gym_setup.xml",
    ],
    "demo": ["demo/gym_demo.xml"],
    "assets": {
        "web.assets_backend": [
            "scidecs_gym/static/src/desk/desk.scss",
            "scidecs_gym/static/src/desk/desk.js",
            "scidecs_gym/static/src/desk/desk.xml",
            "scidecs_gym/static/src/board/board.scss",
            "scidecs_gym/static/src/board/board.js",
            "scidecs_gym/static/src/board/board.xml",
        ],
    },
    "images": ["static/description/cover.png"],
    "application": True,
    "installable": True,
    "auto_install": False,
}
