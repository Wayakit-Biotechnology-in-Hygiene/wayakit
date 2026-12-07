# -*- coding: utf-8 -*-
from datetime import datetime

from odoo.tests.common import TransactionCase, tagged


# Float costs that product.master requires (a create without them hits the NOT NULL constraint).
REQUIRED_COSTS = ('bottle_cost', 'label_cost', 'microfibers_cost', 'plastic_bag_cost',
                  'labor_cost', 'shipping_cost', 'other_costs')


@tagged('post_install', '-at_install')
class TestSuggestionCompetitors(TransactionCase):
    """Competitor lines of a price suggestion, on the suggestion and on product.master."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        industry = cls.env['product.industry'].create({'name': 'SC test industry'})
        subindustry = cls.env['product.subindustry'].create(
            {'name': 'SC test subindustry', 'industry_id': industry.id})
        cls.classification = cls.env['product.classification'].create({
            'name': 'SC test type', 'category': 'SC test category',
            'subindustry_id': subindustry.id, 'generic_product_type': 'SC test generic'})
        cls.Suggestion = cls.env['product.price.suggestion']
        cls.Line = cls.env['product.price.suggestion.competitor']

    def _master(self, product_id):
        return self.env['product.master'].create({
            'product_id': product_id, 'product_name': product_id, 'label_product_name': product_id,
            'type_of_product_id': self.classification.id,
            **{name: 0.0 for name in REQUIRED_COSTS},
        })

    def _suggestion(self, product_id, date):
        return self.Suggestion.create({
            'product_id_str': product_id, 'suggested_price': 10.0, 'last_update_date': date})

    def _line(self, suggestion, name, per_unit, **flags):
        return self.Line.create({
            'suggestion_id': suggestion.id, 'name': name, 'brand': 'Brand', 'source': 'Noon',
            'url': 'https://example.com/' + name, 'capture_date': '2026-11-24', 'price_sar': per_unit,
            'size': 1.0, 'size_uom': 'L', 'price_per_unit': per_unit, **flags})

    def test_lines_show_on_the_suggestion(self):
        suggestion = self._suggestion('SC-001', datetime(2026, 12, 1))
        self._line(suggestion, 'cheap', 5.0, sets_min=True)
        self._line(suggestion, 'dear', 20.0, sets_max=True)
        self._line(suggestion, 'middle', 12.0, in_ceiling=True)
        self.assertEqual(suggestion.competitor_line_count, 3)
        # Lines that set the band come first: the max, then the min, then the ceiling rows.
        # Read the lines back from the database: the cache keeps them in creation order.
        suggestion.invalidate_recordset(['competitor_ids'])
        self.assertEqual(suggestion.competitor_ids.mapped('name'), ['dear', 'cheap', 'middle'])

    def test_lines_go_with_their_suggestion(self):
        suggestion = self._suggestion('SC-002', datetime(2026, 12, 1))
        line = self._line(suggestion, 'gone', 7.0)
        suggestion.unlink()
        self.assertFalse(line.exists())

    def test_master_shows_the_newest_suggestions_lines_only(self):
        master = self._master('SC-003')
        older = self._suggestion('SC-003', datetime(2026, 11, 1))
        self._line(older, 'old line', 6.0)
        newer = self._suggestion('SC-003', datetime(2026, 12, 1))
        self._line(newer, 'new line', 8.0)
        self.assertEqual(master.ai_competitor_ids.mapped('name'), ['new line'])
        self.assertEqual(master.ai_competitor_count, 1)

    def test_master_without_suggestion_has_no_lines(self):
        master = self._master('SC-004')
        self.assertFalse(master.ai_competitor_ids)
        self.assertEqual(master.ai_competitor_count, 0)

    def test_several_masters_at_once(self):
        first, second = self._master('SC-005'), self._master('SC-006')
        self._line(self._suggestion('SC-005', datetime(2026, 12, 1)), 'a', 1.0)
        suggestion = self._suggestion('SC-006', datetime(2026, 12, 1))
        self._line(suggestion, 'b', 2.0)
        self._line(suggestion, 'c', 3.0)
        both = first | second
        self.assertEqual(both.mapped('ai_competitor_count'), [1, 2])
