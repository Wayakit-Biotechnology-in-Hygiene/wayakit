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

    def _master(self, classification, volume, cost, packaging='new', status='active'):
        type(self).counter += 1
        code = 'PA-%03d' % self.counter
        return self.Master.create({
            'product_id': code, 'product_name': code, 'label_product_name': code,
            'type_of_product_id': classification.id, 'volume_liters': volume, 'type': packaging,
            'status': status,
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

    def test_families_with_07_small_sizes_use_their_own_price(self):
        cls = self._classification('PA disinfectant')
        main, small = self._master(cls, 0.7, 5.0), self._master(cls, 0.3, 3.0)
        gallon, box = self._master(cls, 4.0, 15.0), self._master(cls, 8.4, 60.0)
        self._suggest(main, 15.0)
        self._suggest(small, 9.0)  # valid: inside the market range, margin 1 - 3/9 >= 30 %
        self.assertEqual(gallon._get_anchor_record(), (main, False))
        self._price(main | small | gallon | box)
        self.assertTrue(small.is_ai_pricing_active and box.is_ai_pricing_active)
        self.assertAlmostEqual(main.price_tier_spark, 15.0)
        self.assertAlmostEqual(small.price_tier_spark, 9.0)
        self.assertAlmostEqual(box.price_tier_spark, 180.0)

    def test_a_small_size_with_a_rejected_price_stays_cost_plus(self):
        cls = self._classification('PA baby spray')
        main, small, tiny = (self._master(cls, 0.7, 5.0), self._master(cls, 0.3, 3.0),
                             self._master(cls, 0.02, 3.0))
        self._suggest(main, 15.0)
        self._suggest(small, 60.0, market_max=50.0)  # above the market max
        self._suggest(tiny, 4.0)  # margin 1 - 3/4 < 30 %
        self._price(main | small | tiny)
        self.assertTrue(small.is_ai_pricing_active and tiny.is_ai_pricing_active)
        self.assertAlmostEqual(small.price_tier_spark, 3.0 / (1.0 - 0.30))
        self.assertAlmostEqual(tiny.price_tier_spark, 3.0 / (1.0 - 0.30))

    def test_an_inactive_07_base_record_does_not_block_the_family(self):
        cls = self._classification('PA all purpose')
        # The oldest 0.7 L is an inactive base record without a suggestion (FP-HOM-00100 in prod)
        base = self._master(cls, 0.7, 5.0, packaging='not_applicable', status='inactive')
        main, gallon = self._master(cls, 0.7, 5.0), self._master(cls, 4.0, 10.0)
        self._suggest(main, 12.0)
        self._suggest(gallon, 50.0, market_min=24.0, market_max=300.0)
        self.assertEqual(gallon._get_sibling_record(0.7), main)
        self.assertEqual(base._get_sibling_record(0.7), main)
        self._price(base | main | gallon)
        self.assertTrue(gallon.is_ai_pricing_active)
        self.assertAlmostEqual(gallon.price_tier_spark, 50.0)

    def test_the_07_sibling_is_taken_from_the_same_type_of_product(self):
        # Two types share the generic type (kitchen degreaser and oven cleaner in prod)
        oven, kitchen = self._classification('PA oven cleaner'), self._classification('PA kitchen')
        kitchen.generic_product_type = oven.generic_product_type = 'PA degreaser'
        oven_07 = self._master(oven, 0.7, 5.0)
        kitchen_07, kitchen_4l = self._master(kitchen, 0.7, 5.0), self._master(kitchen, 4.0, 10.0)
        self._suggest(oven_07, 50.0)
        self._suggest(kitchen_07, 15.0)
        self.assertEqual(kitchen_4l._get_sibling_record(0.7), kitchen_07)

    def test_the_07_sibling_prefers_a_suggestion_then_a_normal_sku(self):
        cls = self._classification('PA glass cleaner')
        no_suggestion = self._master(cls, 0.7, 5.0)
        refill, normal = self._master(cls, 0.7, 2.0, packaging='refill'), self._master(cls, 0.7, 5.0)
        gallon = self._master(cls, 4.0, 10.0)
        self._suggest(refill, 9.0)
        self._suggest(normal, 12.0)
        self.assertEqual(gallon._get_sibling_record(0.7), normal)
        self.assertNotEqual(gallon._get_sibling_record(0.7), no_suggestion)

    def test_a_family_box_without_07_uses_its_own_price(self):
        cls = self._classification('PA odor spray')
        mid, box = self._master(cls, 0.5, 6.0), self._master(cls, 8.4, 60.0)
        self._suggest(mid, 20.0)
        self._suggest(box, 150.0)
        self._price(mid | box)
        self.assertAlmostEqual(box.price_tier_spark, 150.0)

    def test_a_box_with_a_valid_price_of_its_own_uses_it(self):
        cls = self._classification('PA restaurant degreaser')
        main, box = self._master(cls, 0.7, 10.0), self._master(cls, 8.4, 120.0)
        self._suggest(main, 79.6)
        self._suggest(box, 267.0)  # before 17.0.1.5.0 the box got 79.6 x 12 = 955.2
        self._price(main | box)
        self.assertTrue(box.is_ai_pricing_active)
        self.assertAlmostEqual(box.price_tier_spark, 267.0)

    def test_a_box_with_a_rejected_price_of_its_own_is_12_times_the_07(self):
        cls = self._classification('PA restaurant sanitizer')
        main, box = self._master(cls, 0.7, 5.0), self._master(cls, 8.4, 60.0)
        self._suggest(main, 15.0)
        self._suggest(box, 300.0, market_max=250.0)  # above the market max
        self._price(main | box)
        self.assertAlmostEqual(box.price_tier_spark, 180.0)

    def test_a_gallon_is_never_priced_at_100_times_its_cost(self):
        cls = self._classification('PA pet odor')
        main, gallon = self._master(cls, 0.7, 3.0), self._master(cls, 4.0, 10.0)
        self._suggest(main, 100.0)  # 0.7 L margin 0.97 (+ 0.15 for the 4 L: 1.12, was capped at 0.99)
        self._price(main | gallon)
        self.assertTrue(gallon.is_ai_pricing_active)
        self.assertAlmostEqual(gallon.price_tier_spark, 10.0 / (1.0 - (0.30 + 0.15 + 0.08)))
        self.assertLess(gallon.price_tier_spark, 10.0 * 10)

    def test_an_anchor_without_cost_does_not_turn_the_family_smart(self):
        cls = self._classification('PA no cost')
        main, gallon = self._master(cls, 0.7, 0.0), self._master(cls, 4.0, 10.0)
        self._suggest(main, 15.0)
        self._price(main | gallon)
        self.assertFalse(gallon.is_ai_pricing_active)
        self.assertAlmostEqual(gallon.price_tier_spark, 10.0 / (1.0 - (0.30 + 0.15 + 0.08)))

    def test_an_07_above_the_market_max_at_pi_margin_floor_is_accepted(self):
        cls = self._classification('PA hotel spray')
        main, gallon = self._master(cls, 0.7, 10.0), self._master(cls, 4.0, 20.0)
        self._suggest(main, 15.0, market_max=9.0)  # PI's floor: 10 x 1.05 / 0.7 = 15.00
        self._price(main | gallon)
        self.assertTrue(main.is_ai_pricing_active and gallon.is_ai_pricing_active)
        self.assertAlmostEqual(main.price_tier_spark, 15.0)

    def test_an_07_above_the_market_max_and_above_pi_margin_floor_is_rejected(self):
        cls = self._classification('PA hotel model only')
        main = self._master(cls, 0.7, 10.0)
        self._suggest(main, 25.0, market_max=12.0)  # model-only price, 1-2 competitors
        self._price(main)
        self.assertFalse(main.is_ai_pricing_active)
        self.assertAlmostEqual(main.price_tier_spark, 10.0 / (1.0 - 0.55))
