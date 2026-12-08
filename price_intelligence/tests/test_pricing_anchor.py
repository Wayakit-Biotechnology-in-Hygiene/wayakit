# -*- coding: utf-8 -*-
from datetime import datetime

from odoo.tests.common import TransactionCase, tagged

# Float costs that product.master requires (a create without them hits the NOT NULL constraint).
REQUIRED_COSTS = ('bottle_cost', 'label_cost', 'microfibers_cost', 'plastic_bag_cost',
                  'labor_cost', 'shipping_cost', 'other_costs')


@tagged('post_install', '-at_install')
class TestPricingAnchor(TransactionCase):
    """The family's gatekeeper (anchor) when the family has no 0.7 L SKU."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        industry = cls.env['product.industry'].create({'name': 'PA test industry'})
        cls.subindustry = cls.env['product.subindustry'].create(
            {'name': 'PA test subindustry', 'industry_id': industry.id})
        cls.Master = cls.env['product.master']
        cls.Suggestion = cls.env['product.price.suggestion']
        cls.counter = 0

    def _classification(self, generic):
        return self.env['product.classification'].create({
            'name': 'PA %s' % generic, 'category': 'PA test category',
            'subindustry_id': self.subindustry.id, 'generic_product_type': generic,
            'base_margin_07': 0.30})

    def _master(self, classification, volume, cost, packaging='new'):
        type(self).counter += 1
        code = 'PA-%03d' % self.counter
        return self.Master.create({
            'product_id': code, 'product_name': code, 'label_product_name': code,
            'type_of_product_id': classification.id, 'volume_liters': volume, 'type': packaging,
            # liquid_cost is computed (formula), so the whole unit cost goes in bottle_cost.
            **{name: 0.0 for name in REQUIRED_COSTS}, 'bottle_cost': cost,
        })

    def _suggest(self, master, price, market_min=1.0, market_max=1000.0):
        self.Suggestion.create({
            'product_id_str': master.product_id, 'suggested_price': price,
            'market_min_found': market_min, 'market_max_found': market_max,
            'last_update_date': datetime(2026, 12, 7)})

    def _price(self, masters):
        masters._compute_pricing_list()

    def test_family_without_07_is_anchored_on_the_size_closest_to_07(self):
        cls = self._classification('PA cooling spray')
        small, mid = self._master(cls, 0.3, 4.0), self._master(cls, 0.5, 6.0)
        self.assertEqual(small._get_anchor_record(), (mid, False))
        self.assertEqual(mid._get_anchor_record()[1], True)
        self._suggest(small, 20.0)
        self._suggest(mid, 25.0)
        self._price(small | mid)
        self.assertTrue(small.is_ai_pricing_active and mid.is_ai_pricing_active)
        self.assertAlmostEqual(mid.price_tier_spark, 25.0)
        self.assertAlmostEqual(small.price_tier_spark, 20.0)

    def test_a_rejected_anchor_turns_the_family_to_cost_plus(self):
        cls = self._classification('PA foam wash')
        small, mid = self._master(cls, 0.3, 4.0), self._master(cls, 0.5, 6.0)
        self._suggest(small, 20.0)
        self._suggest(mid, 7.0)  # margin 1 - 6/7 < 30 %
        self._price(small | mid)
        self.assertFalse(small.is_ai_pricing_active or mid.is_ai_pricing_active)
        self.assertAlmostEqual(small.price_tier_spark, 4.0 / (1.0 - 0.34))

    def test_families_with_07_are_unchanged(self):
        cls = self._classification('PA disinfectant')
        main, small = self._master(cls, 0.7, 5.0), self._master(cls, 0.3, 3.0)
        gallon, box = self._master(cls, 4.0, 15.0), self._master(cls, 8.4, 60.0)
        self._suggest(main, 15.0)
        self._suggest(small, 9.0)  # valid, but a 300 mL next to a 0.7 L stays cost-plus as before
        self.assertEqual(gallon._get_anchor_record(), (main, False))
        self._price(main | small | gallon | box)
        self.assertTrue(small.is_ai_pricing_active and box.is_ai_pricing_active)
        self.assertAlmostEqual(main.price_tier_spark, 15.0)
        self.assertAlmostEqual(small.price_tier_spark, 3.0 / (1.0 - 0.30))
        self.assertAlmostEqual(box.price_tier_spark, 180.0)

    def test_a_family_box_without_07_uses_its_own_price(self):
        cls = self._classification('PA odor spray')
        mid, box = self._master(cls, 0.5, 6.0), self._master(cls, 8.4, 60.0)
        self._suggest(mid, 20.0)
        self._suggest(box, 150.0)
        self._price(mid | box)
        self.assertAlmostEqual(box.price_tier_spark, 150.0)
