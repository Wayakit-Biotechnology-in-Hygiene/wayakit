# -*- coding: utf-8 -*-
"""Recompute the stored pricing of every product.master (v17.0.1.4.1).

The 0.7 L anchor now comes from the same Type of Product (before: any SKU of the same generic
type and subindustry). `_compute_pricing_list` does not depend on the siblings, so stored prices
only change when something touches each record; this script recomputes all of them, and the
diluted prices (`_compute_dilution_data`), which are computed from the tier prices: a value set
inside a compute does not trigger the fields that depend on it.

It also leaves a before/after report of the records whose AI flag or Spark price changed, sorted
by the size of the Spark change (%): in the server log and as the attachment
`price_intelligence_recompute_17.0.1.4.1.csv` (Settings > Technical > Attachments).
"""
import base64
import csv
import io
import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)

REPORT_NAME = 'price_intelligence_recompute_17.0.1.4.1.csv'
READ_FIELDS = ['product_id', 'product_name', 'status', 'volume_liters',
               'is_ai_pricing_active', 'price_tier_spark']


def _report_rows(before, after):
    rows = []
    for rec_id, old in before.items():
        new = after[rec_id]
        old_spark, new_spark = old['price_tier_spark'] or 0.0, new['price_tier_spark'] or 0.0
        if old['is_ai_pricing_active'] == new['is_ai_pricing_active'] and abs(new_spark - old_spark) < 0.005:
            continue
        pct = (new_spark - old_spark) / old_spark * 100.0 if old_spark else None
        rows.append({
            'id': rec_id, 'product_id': old['product_id'], 'product_name': old['product_name'],
            'status': old['status'], 'volume_liters': old['volume_liters'],
            'ai_before': old['is_ai_pricing_active'], 'ai_after': new['is_ai_pricing_active'],
            'spark_before': round(old_spark, 2), 'spark_after': round(new_spark, 2),
            'change_pct': round(pct, 1) if pct is not None else '',
        })
    # Biggest change first; a Spark that was 0 before has no %, it goes first
    rows.sort(key=lambda r: -(abs(r['change_pct']) if r['change_pct'] != '' else float('inf')))
    return rows


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    Master = env['product.master'].with_context(active_test=False)
    records = Master.search([])
    before = {r['id']: r for r in records.read(READ_FIELDS)}

    for field in Master._fields.values():
        if field.compute in ('_compute_pricing_list', '_compute_dilution_data'):
            env.add_to_compute(field, records)
    env.flush_all()
    records.invalidate_recordset()
    after = {r['id']: r for r in records.read(READ_FIELDS)}

    rows = _report_rows(before, after)
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=['id', 'product_id', 'product_name', 'status',
                                                'volume_liters', 'ai_before', 'ai_after',
                                                'spark_before', 'spark_after', 'change_pct'])
    writer.writeheader()
    writer.writerows(rows)
    env['ir.attachment'].create({
        'name': REPORT_NAME,
        'type': 'binary',
        'mimetype': 'text/csv',
        'datas': base64.b64encode(output.getvalue().encode('utf-8')),
    })
    top = '\n'.join('%(product_id)s %(product_name)s: AI %(ai_before)s -> %(ai_after)s, '
                    'Spark %(spark_before)s -> %(spark_after)s (%(change_pct)s %%)' % r for r in rows[:20])
    _logger.info('price_intelligence 17.0.1.4.1: recomputed %s product.master, %s changed '
                 '(%s now AI, %s now cost-plus); full report in attachment %s. Top 20:\n%s',
                 len(records), len(rows),
                 sum(1 for r in rows if r['ai_after'] and not r['ai_before']),
                 sum(1 for r in rows if r['ai_before'] and not r['ai_after']),
                 REPORT_NAME, top)
