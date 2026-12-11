# -*- coding: utf-8 -*-
"""Recompute the stored pricing of every product.master (v17.0.1.4.1).

The 0.7 L anchor now comes from the same Type of Product (before: any SKU of the same generic
type and subindustry). See `product.master._recompute_all_pricing` for the before/after report.
"""
from odoo import api, SUPERUSER_ID


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    env['product.master']._recompute_all_pricing('17.0.1.4.1')
