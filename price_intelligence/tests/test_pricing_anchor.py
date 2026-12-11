# -*- coding: utf-8 -*-
from datetime import datetime

from odoo.tests.common import TransactionCase, tagged

# Float costs that product.master requires (a create without them hits the NOT NULL constraint).
REQUIRED_COSTS = ('bottle_cost', 'label_cost', 'microfibers_cost', 'plastic_bag_cost',
                  'labor_cost', 'shipping_cost', 'other_costs')


@tagged('post_install', '-at_install')
class TestPricingAnchor(TransactionCase):
    """The family's gatekeeper (anchor) and the siblings it is derived from."""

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

    # --- The family is the Type of Product, not generic type + subindustry (v17.0.1.4.1) ---

    def _two_products_sharing_the_generic_type(self):
        """Prod case: Home "Disinfectant and cleaner" covers the vegetable sanitizer (H3) and the
        surface disinfectant (H8); the vegetable sanitizer's 700 mL is older and has no suggestion."""
        sanitizer = self._classification('PA vegetable sanitizer')
        surface = self._classification('PA surface disinfectant')
        sanitizer.generic_product_type = surface.generic_product_type = 'PA disinfectant and cleaner'
        return sanitizer, surface

    def test_the_07_anchor_is_the_own_product_not_an_older_one_of_the_generic_type(self):
        sanitizer, surface = self._two_products_sharing_the_generic_type()
        sanitizer_07 = self._master(sanitizer, 0.7, 4.816)  # lower id, no suggestion
        surface_07, surface_4l = self._master(surface, 0.7, 4.816), self._master(surface, 4.0, 16.16)
        self._suggest(surface_07, 16.80, market_min=3.73, market_max=152.16)
        self._suggest(surface_4l, 65.0)
        self.assertEqual(surface_4l._get_anchor_record(), (surface_07, False))
        self._price(sanitizer_07 | surface_07 | surface_4l)
        self.assertFalse(sanitizer_07.is_ai_pricing_active)
        self.assertTrue(surface_07.is_ai_pricing_active and surface_4l.is_ai_pricing_active)
        self.assertAlmostEqual(surface_4l.price_tier_spark, 65.0)

    def test_an_older_placeholder_07_of_the_same_type_does_not_block_the_family(self):
        cls = self._classification('PA surface spray')
        # FP-HOM-02000 in prod: same type, older, packaging type empty, no suggestion
        placeholder = self._master(cls, 0.7, 4.816, packaging=False)
        main, gallon = self._master(cls, 0.7, 4.816), self._master(cls, 4.0, 16.16)
        self._suggest(main, 16.80, market_min=3.73, market_max=152.16)
        self._suggest(gallon, 65.0)
        self.assertEqual(gallon._get_sibling_record(0.7), main)
        self._price(placeholder | main | gallon)
        self.assertTrue(gallon.is_ai_pricing_active)
        self.assertAlmostEqual(gallon.price_tier_spark, 65.0)

    def test_an_invalid_normal_07_is_not_hidden_by_a_valid_refill(self):
        cls = self._classification('PA floor cleaner')
        normal = self._master(cls, 0.7, 5.0)
        refill, gallon = self._master(cls, 0.7, 2.0, packaging='refill'), self._master(cls, 4.0, 16.16)
        self._suggest(normal, 60.0, market_max=50.0)  # above the market max: rejected
        self._suggest(refill, 12.0)  # valid
        # (no own suggestion for the 4 L: with a valid one it would use it, v17.0.1.4.2)
        self.assertEqual(gallon._get_anchor_record(), (normal, False))
        self._price(normal | refill | gallon)
        self.assertFalse(gallon.is_ai_pricing_active)
        # cost-plus 4 L: base 30 % + 4 L variance 15 % + Spark extra 8 %
        self.assertAlmostEqual(gallon.price_tier_spark, 16.16 / (1.0 - 0.53))

    def test_the_4l_sibling_of_a_20l_is_of_the_same_type(self):
        sanitizer, surface = self._two_products_sharing_the_generic_type()
        other_4l = self._master(sanitizer, 4.0, 16.16)
        own_4l, drum = self._master(surface, 4.0, 16.16), self._master(surface, 20.0, 45.44)
        self._suggest(other_4l, 65.0)
        self.assertEqual(drum._get_sibling_record(4.0), own_4l)

    def test_a_family_without_07_only_looks_at_its_own_type(self):
        sanitizer, surface = self._two_products_sharing_the_generic_type()
        other_mid = self._master(sanitizer, 0.5, 6.0)
        small, gallon = self._master(surface, 0.3, 4.0), self._master(surface, 4.0, 16.16)
        self.assertEqual(gallon._get_family_records(), small)
        self.assertEqual(gallon._get_anchor_record(), (small, False))
        self.assertNotIn(other_mid, gallon._get_family_records())

    def test_a_valid_07_of_another_type_does_not_anchor_a_family_without_07(self):
        sanitizer, surface = self._two_products_sharing_the_generic_type()
        other_07 = self._master(sanitizer, 0.7, 4.816)
        self._suggest(other_07, 16.80)  # valid, but another Type of Product
        mid, gallon = self._master(surface, 0.5, 4.0), self._master(surface, 4.0, 16.16)
        self.assertFalse(gallon._get_sibling_record(0.7))
        self.assertEqual(gallon._get_anchor_record(), (mid, False))
        self._price(other_07 | mid | gallon)
        self.assertFalse(gallon.is_ai_pricing_active)  # its own 0.5 L has no suggestion

    def test_an_inactive_own_07_wins_over_an_older_active_07_of_another_type(self):
        sanitizer, surface = self._two_products_sharing_the_generic_type()
        other_07 = self._master(sanitizer, 0.7, 4.816)  # lower id, active
        self._suggest(other_07, 16.80)
        own_07 = self._master(surface, 0.7, 4.816, status='inactive')
        gallon = self._master(surface, 4.0, 16.16)
        self.assertEqual(gallon._get_anchor_record(), (own_07, False))

    def test_the_diluted_prices_follow_the_tier_prices(self):
        cls = self._classification('PA concentrate')
        main, gallon = self._master(cls, 0.7, 4.816), self._master(cls, 4.0, 16.16)
        self._suggest(main, 16.80)
        self._suggest(gallon, 65.0)
        gallon.dilution_rate_ml = 20.0  # 50 L of solution per litre: 200 L per 4 L
        self._price(main | gallon)
        self.assertAlmostEqual(gallon.price_tier_spark, 65.0)
        self.assertAlmostEqual(gallon.diluted_price_spark, 65.0 / 200.0)

    # --- Own 0.7 L without a valid AI price: the rule before v17.0.1.4.1 as fallback (v17.0.1.4.2) ---

    def test_a_family_whose_07_has_no_suggestion_borrows_the_generic_07(self):
        # Prod case: Faith mildew remover 4 L (FP-FAI-01101), its own 700 mL has no suggestion
        other, own = self._two_products_sharing_the_generic_type()
        other_07 = self._master(other, 0.7, 4.816)
        self._suggest(other_07, 16.80)
        own_07, gallon = self._master(own, 0.7, 4.816), self._master(own, 4.0, 16.16)
        self._price(other_07 | own_07 | gallon)
        self.assertFalse(own_07.is_ai_pricing_active)  # a 0.7 L is always its own anchor
        self.assertTrue(gallon.is_ai_pricing_active)
        # 4 L without its own price: margin of the borrowed 0.7 L + 4 L variance 15 %
        margin = (1.0 - 4.816 / 16.80) + 0.15
        self.assertAlmostEqual(gallon.price_tier_spark, 16.16 / (1.0 - margin))

    def test_an_own_07_with_a_rejected_suggestion_borrows_too(self):
        other, own = self._two_products_sharing_the_generic_type()
        other_07 = self._master(other, 0.7, 4.816)
        self._suggest(other_07, 16.80)
        own_07, gallon = self._master(own, 0.7, 5.0), self._master(own, 4.0, 16.16)
        self._suggest(own_07, 60.0, market_max=50.0)  # above the market max: rejected
        self._price(other_07 | own_07 | gallon)
        self.assertFalse(own_07.is_ai_pricing_active)
        self.assertTrue(gallon.is_ai_pricing_active)
        margin = (1.0 - 4.816 / 16.80) + 0.15
        self.assertAlmostEqual(gallon.price_tier_spark, 16.16 / (1.0 - margin))

    def test_big_sizes_use_their_own_price_when_the_07_has_no_ai(self):
        cls = self._classification('PA hvac cleaner')
        main = self._master(cls, 0.7, 5.0)  # no suggestion, nothing to borrow
        gallon, drum, box = (self._master(cls, 4.0, 16.16), self._master(cls, 20.0, 45.44),
                             self._master(cls, 8.4, 57.79))
        self._suggest(gallon, 97.64)
        self._suggest(drum, 442.34)
        self._suggest(box, 245.27)
        self._price(main | gallon | drum | box)
        self.assertFalse(main.is_ai_pricing_active)
        self.assertTrue(gallon.is_ai_pricing_active and drum.is_ai_pricing_active
                        and box.is_ai_pricing_active)
        self.assertAlmostEqual(gallon.price_tier_spark, 97.64)
        self.assertAlmostEqual(drum.price_tier_spark, 442.34)
        self.assertAlmostEqual(box.price_tier_spark, 245.27)

    def test_a_box_with_a_borrowed_07_uses_its_own_price_first(self):
        other, own = self._two_products_sharing_the_generic_type()
        other_07 = self._master(other, 0.7, 4.816)
        self._suggest(other_07, 16.80)
        own_07 = self._master(own, 0.7, 4.816)
        priced_box, plain_box = self._master(own, 8.4, 57.79), self._master(own, 8.5, 57.79)
        self._suggest(priced_box, 245.27)
        self._price(other_07 | own_07 | priced_box | plain_box)
        self.assertAlmostEqual(priced_box.price_tier_spark, 245.27)
        self.assertAlmostEqual(plain_box.price_tier_spark, 16.80 * 12)

    def test_the_borrowed_07_is_the_oldest_one_as_before(self):
        other, own = self._two_products_sharing_the_generic_type()
        placeholder = self._master(other, 0.7, 4.816)  # oldest, no suggestion
        own_07 = self._master(own, 0.7, 4.816)  # no suggestion either
        other_07 = self._master(other, 0.7, 4.816)
        self._suggest(other_07, 16.80)
        gallon = self._master(own, 4.0, 16.16)
        self.assertEqual(gallon._get_generic_sibling_record(0.7), placeholder)
        self._price(placeholder | own_07 | other_07 | gallon)
        self.assertFalse(gallon.is_ai_pricing_active)  # as before: cost-plus

    def test_a_07_of_another_subindustry_is_not_borrowed(self):
        other, own = self._two_products_sharing_the_generic_type()
        industry = self.env['product.industry'].create({'name': 'PA other industry'})
        other.subindustry_id = self.env['product.subindustry'].create(
            {'name': 'PA other subindustry', 'industry_id': industry.id})
        other_07 = self._master(other, 0.7, 4.816)
        self._suggest(other_07, 16.80)
        own_07, gallon = self._master(own, 0.7, 4.816), self._master(own, 4.0, 16.16)
        self.assertNotEqual(gallon._get_generic_sibling_record(0.7), other_07)
        self._price(other_07 | own_07 | gallon)
        self.assertFalse(gallon.is_ai_pricing_active)

    def test_a_box_with_a_valid_own_07_stays_12_times_the_07(self):
        cls = self._classification('PA window cleaner')
        main, box = self._master(cls, 0.7, 4.816), self._master(cls, 8.4, 57.79)
        self._suggest(main, 16.80)
        self._suggest(box, 245.27)
        self._price(main | box)
        self.assertAlmostEqual(box.price_tier_spark, 16.80 * 12)

    def test_a_20l_with_a_borrowed_07_derives_from_the_borrowed_margin(self):
        other, own = self._two_products_sharing_the_generic_type()
        other_07 = self._master(other, 0.7, 4.816)
        self._suggest(other_07, 16.80)
        own_07, drum = self._master(own, 0.7, 4.816), self._master(own, 20.0, 45.44)
        self._price(other_07 | own_07 | drum)
        self.assertTrue(drum.is_ai_pricing_active)
        margin = (1.0 - 4.816 / 16.80) + drum.type_of_product_id.variance_20l
        self.assertAlmostEqual(drum.price_tier_spark, 45.44 / (1.0 - min(margin, 0.99)))

    def test_a_20l_borrows_the_generic_4l_when_its_own_4l_has_no_ai(self):
        # Prod case: FP-RES-02302 hand sanitizer 20 L was 338.52, derived from an older 4 L
        other, own = self._two_products_sharing_the_generic_type()
        other_4l = self._master(other, 4.0, 16.16)
        self._suggest(other_4l, 65.0)
        own_07, own_4l = self._master(own, 0.7, 4.816), self._master(own, 4.0, 16.16)
        self._suggest(own_07, 16.80)
        drum = self._master(own, 20.0, 45.44)
        self._price(other_4l | own_07 | own_4l | drum)
        self.assertTrue(drum.is_ai_pricing_active)
        cls = drum.type_of_product_id
        margin = (1.0 - 16.16 / 65.0) + (cls.variance_20l - cls.variance_4l)
        self.assertAlmostEqual(drum.price_tier_spark, 45.44 / (1.0 - margin))

    def test_a_derived_price_at_the_99_cap_goes_cost_plus(self):
        # Prod case: FP-RES-02301 hand sanitizer 4 L was 5564 = cost x 100
        cls = self._classification('PA hand sanitizer')
        main = self._master(cls, 0.7, 1.0)
        gallon, drum = self._master(cls, 4.0, 16.16), self._master(cls, 20.0, 45.44)
        self._suggest(main, 100.0)  # margin 99 %: 4 L and 20 L derived margins pass 99 %
        self._price(main | gallon | drum)
        self.assertTrue(main.is_ai_pricing_active)
        self.assertFalse(gallon.is_ai_pricing_active or drum.is_ai_pricing_active)
        self.assertAlmostEqual(gallon.price_tier_spark, 16.16 / (1.0 - 0.53))
        self.assertAlmostEqual(drum.price_tier_spark, 45.44 / (1.0 - (0.30 + cls.variance_20l + 0.04)))
