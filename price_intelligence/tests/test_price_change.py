# -*- coding: utf-8 -*-
from datetime import datetime

from odoo.tests.common import TransactionCase, tagged

from ..models.price_change_logic import price_change


# Float costs that product.master requires (a create without them hits the NOT NULL constraint).
REQUIRED_COSTS = ('bottle_cost', 'label_cost', 'microfibers_cost', 'plastic_bag_cost',
                  'labor_cost', 'shipping_cost', 'other_costs')


@tagged('post_install', '-at_install')
class TestPriceChangeLogic(TransactionCase):
    """The pure comparison (no records)."""

    def test_previous_is_the_last_different_price(self):
        history = [(17.97, 'd3'), (17.97, 'd2'), (29.82, 'd1'), (29.76, 'd0')]
        result = price_change(17.97, history)
        self.assertEqual(result['count'], 4)
        self.assertEqual((result['prev_price'], result['prev_date']), (29.82, 'd1'))
        self.assertEqual(result['diff'], -11.85)
        self.assertAlmostEqual(result['diff_pct'], -11.85 / 29.82)
        self.assertEqual(result['trend'], '▼')

    def test_price_up(self):
        result = price_change(30.0, [(25.0, 'd0')])
        self.assertEqual((result['diff'], result['trend']), (5.0, '▲'))
        self.assertAlmostEqual(result['diff_pct'], 0.2)

    def test_no_history_or_unchanged_price_has_no_previous(self):
        for history in ([], [(10.0, 'd1'), (10.004, 'd0')]):
            result = price_change(10.0, history)
            self.assertEqual((result['prev_price'], result['prev_date'], result['diff'],
                              result['diff_pct'], result['trend']), (0.0, False, 0.0, 0.0, ''))
        self.assertEqual(price_change(10.0, []) ['count'], 0)

    def test_previous_price_zero_has_no_percentage(self):
        result = price_change(5.0, [(0.0, 'd0')])
        self.assertEqual((result['prev_price'], result['diff'], result['diff_pct']), (0.0, 5.0, 0.0))
        self.assertEqual(result['prev_date'], 'd0')


@tagged('post_install', '-at_install')
class TestPriceChangeFields(TransactionCase):
    """The computed fields on product.master and product.price.suggestion."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        industry = cls.env['product.industry'].create({'name': 'PC test industry'})
        subindustry = cls.env['product.subindustry'].create(
            {'name': 'PC test subindustry', 'industry_id': industry.id})
        cls.classification = cls.env['product.classification'].create({
            'name': 'PC test type', 'category': 'PC test category',
            'subindustry_id': subindustry.id, 'generic_product_type': 'PC test generic'})
        cls.History = cls.env['product.price.suggestion.history']
        cls.Suggestion = cls.env['product.price.suggestion']

    def _master(self, product_id):
        return self.env['product.master'].create({
            'product_id': product_id, 'product_name': product_id, 'label_product_name': product_id,
            'type_of_product_id': self.classification.id,
            **{name: 0.0 for name in REQUIRED_COSTS},
        })

    def _history(self, product_id, price, date):
        return self.History.create({
            'product_id_str': product_id, 'suggested_price': price, 'original_create_date': date})

    def _suggestion(self, product_id, price, date):
        return self.Suggestion.create({
            'product_id_str': product_id, 'suggested_price': price, 'last_update_date': date})

    def test_several_runs(self):
        master = self._master('PC-001')
        self._history('PC-001', 29.76, datetime(2026, 11, 15))
        self._history('PC-001', 29.82, datetime(2026, 11, 22))
        self._history('PC-001', 17.97, datetime(2026, 11, 29))
        suggestion = self._suggestion('PC-001', 17.97, datetime(2026, 12, 1))
        for record in (master, suggestion):
            self.assertEqual(record.curr_price_date, datetime(2026, 12, 1))
            self.assertEqual(record.prev_price, 29.82)
            self.assertEqual(record.prev_price_date, datetime(2026, 11, 22))
            self.assertEqual(record.price_diff, -11.85)
            # The field rounds to its 4 digits.
            self.assertAlmostEqual(record.price_diff_pct, -11.85 / 29.82, places=4)
            self.assertEqual(record.price_trend, '▼')
            self.assertEqual(record.price_history_count, 3)

    def test_matches_history_rows(self):
        master = self._master('PC-002')
        rows = [self._history('PC-002', price, datetime(2026, 10, day))
                for day, price in ((1, 10.0), (8, 11.0), (15, 12.5))]
        self._suggestion('PC-002', 13.0, datetime(2026, 10, 22))
        previous = max(rows, key=lambda row: row.original_create_date)
        self.assertEqual(master.prev_price, previous.suggested_price)
        self.assertEqual(master.prev_price_date, previous.original_create_date)

    def test_single_run_has_no_previous(self):
        master = self._master('PC-003')
        suggestion = self._suggestion('PC-003', 20.0, datetime(2026, 12, 1))
        for record in (master, suggestion):
            self.assertEqual(record.curr_price_date, datetime(2026, 12, 1))
            self.assertEqual((record.prev_price, record.price_diff, record.price_diff_pct,
                              record.price_trend, record.price_history_count), (0.0, 0.0, 0.0, '', 0))
            self.assertFalse(record.prev_price_date)

    def test_product_without_suggestion_is_empty(self):
        master = self._master('PC-004')
        self._history('PC-004', 9.0, datetime(2026, 11, 1))  # history only: no current price
        self.assertFalse(master.curr_price_date)
        self.assertEqual((master.prev_price, master.price_diff, master.price_trend), (0.0, 0.0, ''))

    def test_several_products_at_once(self):
        first, second = self._master('PC-005'), self._master('PC-006')
        self._history('PC-005', 10.0, datetime(2026, 11, 1))
        self._suggestion('PC-005', 12.0, datetime(2026, 12, 1))
        self._history('PC-006', 50.0, datetime(2026, 11, 1))
        self._suggestion('PC-006', 40.0, datetime(2026, 12, 1))
        both = first | second
        self.assertEqual(both.mapped('price_diff'), [2.0, -10.0])
        self.assertEqual(both.mapped('price_trend'), ['▲', '▼'])

    def test_history_action_filters_by_product(self):
        master = self._master('PC-007')
        self._history('PC-007', 10.0, datetime(2026, 11, 1))
        action = master.action_open_price_history()
        self.assertEqual(action['res_model'], 'product.price.suggestion.history')
        self.assertEqual(action['domain'], [('product_id_str', '=', 'PC-007')])
