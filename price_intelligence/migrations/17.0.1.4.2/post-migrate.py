# -*- coding: utf-8 -*-
"""Recompute the stored pricing of every product.master (v17.0.1.4.2).

A family whose own 0.7 L has no valid AI price borrows the 0.7 L found by the rule before
v17.0.1.4.1 (same generic type and subindustry), and a 4 L / 20 L / box with its own valid AI
price uses it even when the 0.7 L has none. See `product.master._recompute_all_pricing` for the
before/after report (attachment `price_intelligence_recompute_17.0.1.4.2.csv`).

When main goes 17.0.1.4.0 -> 17.0.1.4.2, both scripts run with this code: the 17.0.1.4.1 report
holds the whole change and this one comes out empty.
"""
from odoo import api, SUPERUSER_ID


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    env['product.master']._recompute_all_pricing('17.0.1.4.2')
