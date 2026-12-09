"""Standalone self-check for the pure pricing rules of the product form (no Odoo needed).

Run:  python3 price_intelligence/tests/test_pricing_logic.py

Not imported in tests/__init__.py (that package holds the Odoo TransactionCase tests).
"""
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "models"))
import pricing_logic as pl  # noqa: E402

MARGINS = {'base_margin_07': 0.30, 'variance_box': 0.0, 'variance_4l': 0.15, 'variance_20l': 0.20}


def close(a, b):
    return math.isclose(a, b, rel_tol=1e-12, abs_tol=1e-12)


def spark(cost, vol, anchor_price=15.0, anchor_cost=5.0, is_anchor=False, anchor_is_07=True,
          own_ai=(0.0, False), gallon_ai=None, margins=MARGINS):
    return pl.smart_spark(cost, vol, margins, is_anchor, anchor_is_07, anchor_price, anchor_cost,
                          own_ai=own_ai, gallon_ai=gallon_ai)


# --- validate_ai_price -------------------------------------------------------

def test_valid_price_inside_the_market_with_30_pct_margin():
    assert pl.validate_ai_price(15.0, 5.0, 1.0, 100.0) == (15.0, True)


def test_price_zero_or_negative_is_rejected():
    assert pl.validate_ai_price(0.0, 5.0) == (0.0, False)
    assert pl.validate_ai_price(-1.0, 5.0) == (0.0, False)


def test_price_outside_the_market_range_is_rejected():
    assert pl.validate_ai_price(15.0, 5.0, market_min=16.0) == (0.0, False)
    assert pl.validate_ai_price(15.0, 5.0, market_max=14.0) == (0.0, False)


def test_a_zero_market_bound_is_not_checked():
    # PI uploads market_min_found = 0 for sizes above the market on purpose (2026-12-08)
    assert pl.validate_ai_price(15.0, 5.0, market_min=0.0, market_max=0.0) == (15.0, True)


def test_margin_under_30_pct_is_rejected():
    assert pl.validate_ai_price(7.0, 6.0) == (0.0, False)
    assert pl.validate_ai_price(10.0, 7.01) == (0.0, False)
    assert pl.validate_ai_price(10.0, 6.99) == (10.0, True)


def test_pi_margin_floor_price_passes():
    # PI's floor: cost x 1.05 / 0.7 rounded up to the cent (cost 10.0 -> 15.0)
    assert pl.validate_ai_price(15.0, 10.0) == (15.0, True)


def test_pi_margin_floor_matches_pi():
    # cost 10.02 x 1.05 / 0.7 = 15.03 rounds to 15.03, a margin of 0.29999 on cost x 1.05 -> 15.04
    assert pl.pi_margin_floor(10.02) == 15.04
    assert pl.pi_margin_floor(10.0) == 15.0
    assert pl.pi_margin_floor(0.0) == 0.0 and pl.pi_margin_floor(None) == 0.0


def test_above_market_max_is_accepted_only_at_pi_margin_floor():
    # Every competitor (max 9.00) is cheaper than our floor: the floor price is accepted
    assert pl.validate_ai_price(15.04, 10.02, market_max=9.0) == (15.04, True)
    # Under the floor (cost rose after the PI run) but still a 30 % margin: accepted
    assert pl.validate_ai_price(14.9, 10.02, market_max=9.0) == (14.9, True)
    # A cent above the floor, or a model-only price far above the market: rejected
    assert pl.validate_ai_price(15.05, 10.02, market_max=9.0) == (0.0, False)
    assert pl.validate_ai_price(25.0, 10.02, market_max=12.0) == (0.0, False)
    # The floor never overrides the market minimum or the 30 % margin test
    assert pl.validate_ai_price(15.04, 10.02, market_min=16.0) == (0.0, False)
    assert pl.validate_ai_price(14.0, 10.02, market_max=9.0) == (0.0, False)


def test_a_product_without_cost_is_rejected():
    # Its margin cannot be checked, and a 4 L derived from it would get a 100 % margin.
    assert pl.validate_ai_price(15.0, 0.0) == (0.0, False)
    assert pl.validate_ai_price(15.0, None) == (0.0, False)


# --- smart_spark: fix 1, the box of 12 uses its own valid price first ----------

def test_box_uses_its_own_valid_price():
    # 0.7 L PI price 79.6 x 12 = 955.2, the box's own suggestion 267
    price, rule = spark(120.0, 8.4, anchor_price=79.6, anchor_cost=10.0, own_ai=(267.0, True))
    assert (price, rule) == (267.0, 'own PI price')


def test_box_without_a_valid_own_price_is_12_times_the_07():
    price, rule = spark(60.0, 8.4, anchor_price=15.0, own_ai=(0.0, False))
    assert close(price, 180.0) and rule == 'box = 12 x 0.7 L'


def test_box_of_a_family_without_07_falls_to_cost_plus_base():
    price, rule = spark(60.0, 8.4, anchor_is_07=False, own_ai=(0.0, False))
    assert close(price, 60.0 / 0.7) and rule == 'cost + base margin'


def test_anchor_takes_the_anchor_price_even_with_an_own_price():
    assert spark(5.0, 0.7, is_anchor=True, own_ai=(99.0, True)) == (15.0, 'anchor PI price')


def test_gallon_and_drum_use_their_own_price_first():
    assert spark(10.0, 4.0, own_ai=(50.0, True)) == (50.0, 'own PI price')
    assert spark(40.0, 20.0, own_ai=(150.0, True)) == (150.0, 'own PI price')


def test_gallon_derived_from_the_anchor_margin():
    # 0.7 L margin 1 - 5/15 = 0.667, + 0.15
    price, rule = spark(10.0, 4.0)
    assert close(price, 10.0 / (1.0 - (1.0 - 5.0 / 15.0 + 0.15))) and rule == '4 L from the anchor margin'


def test_drum_derived_from_the_gallon_then_the_anchor():
    price, rule = spark(40.0, 20.0, gallon_ai=(50.0, True, 20.0))
    assert close(price, 40.0 / (1.0 - (1.0 - 20.0 / 50.0 + 0.05))) and rule == '20 L from the 4 L margin'
    price, rule = spark(40.0, 20.0, gallon_ai=(0.0, False, 20.0))
    assert close(price, 40.0 / (1.0 - (1.0 - 5.0 / 15.0 + 0.20))) and rule == '20 L from the anchor margin'


def test_other_sizes_without_a_valid_price_are_cost_plus_base():
    price, rule = spark(3.0, 0.3)
    assert close(price, 3.0 / 0.7) and rule == 'cost + base margin'


# --- fix 3: no price at cost x 100 ---------------------------------------------

def test_gallon_never_priced_at_100_times_cost():
    # The 0.7 L sibling's margin is 0.97; + 0.15 was capped at 0.99 -> 100 x the 4 L cost
    price, rule = spark(10.0, 4.0, anchor_price=100.0, anchor_cost=3.0)
    assert rule == 'cost-plus (derived margin too high)'
    assert close(price, 10.0 / (1.0 - (0.30 + 0.15 + 0.08)))


def test_drum_never_priced_at_100_times_cost():
    price, rule = spark(250.0, 20.0, anchor_price=100.0, anchor_cost=3.0)
    assert rule == 'cost-plus (derived margin too high)'
    assert close(price, 250.0 / (1.0 - (0.30 + 0.20 + 0.04)))
    price, rule = spark(250.0, 20.0, gallon_ai=(100.0, True, 4.0))
    assert rule == 'cost-plus (derived margin too high)'


def test_a_derived_margin_just_under_the_cap_is_used():
    # anchor margin 0.74 + 0.15 = 0.89 < 0.90
    price, rule = spark(10.0, 4.0, anchor_price=100.0, anchor_cost=26.0)
    assert rule == '4 L from the anchor margin' and close(price, 10.0 / (1.0 - 0.89))


def test_cost_plus_margins_are_clamped():
    bad = dict(MARGINS, base_margin_07=0.95)
    tiers, base = pl.cost_plus_tiers(10.0, 0.7, bad)
    assert base == 0.95
    assert all(close(p, 10.0 / (1.0 - pl.MAX_MARGIN)) for p in tiers.values())
    price, _ = spark(10.0, 0.3, margins=bad)
    assert close(price, 10.0 / (1.0 - pl.MAX_MARGIN))


def test_cost_plus_base_of_one_does_not_divide_by_zero():
    tiers, _ = pl.cost_plus_tiers(10.0, 0.3, dict(MARGINS, base_margin_07=1.0))
    assert all(math.isfinite(p) and p <= 10.0 / (1.0 - pl.MAX_MARGIN) + 1e-9 for p in tiers.values())


def test_no_rule_ever_reaches_100_times_cost():
    for anchor_cost in (0.01, 0.5, 1.0, 3.0, 5.0, 10.0):
        for vol in (0.02, 0.3, 0.5, 0.7, 1.0, 4.0, 5.0, 8.4, 20.0, 25.0):
            for gallon in (None, (100.0, True, 0.01), (100.0, False, 1.0)):
                price, _ = spark(10.0, vol, anchor_price=100.0, anchor_cost=anchor_cost, gallon_ai=gallon)
                if not (vol == 8.4):  # the box is 12 x the 0.7 L price, not a margin
                    assert price <= 10.0 / (1.0 - pl.MAX_MARGIN) + 1e-9, (anchor_cost, vol, gallon, price)


# --- cost-plus and tiers (unchanged behavior) -----------------------------------

def test_cost_plus_tiers_07():
    tiers, base = pl.cost_plus_tiers(4.0, 0.7, MARGINS)
    assert base == 0.30
    expected = {'spark': 0.55, 'flow': 0.45, 'cycle': 0.40, 'stream': 0.35, 'source': 0.30}
    assert all(close(tiers[t], 4.0 / (1.0 - m)) for t, m in expected.items())


def test_cost_plus_tiers_gallon_drum_small_and_no_type():
    tiers, base = pl.cost_plus_tiers(10.0, 4.0, MARGINS)
    assert close(base, 0.45) and close(tiers['spark'], 10.0 / (1.0 - (0.45 + 0.08)))
    tiers, base = pl.cost_plus_tiers(10.0, 20.0, MARGINS)
    assert close(base, 0.50) and close(tiers['spark'], 10.0 / (1.0 - (0.50 + 0.04)))
    tiers, base = pl.cost_plus_tiers(4.0, 0.3, MARGINS)
    assert close(tiers['spark'], 4.0 / (1.0 - 0.34))
    tiers, base = pl.cost_plus_tiers(4.0, 4.0, None)
    assert base == 0.30 and close(tiers['spark'], 4.0 / (1.0 - 0.38))


def test_tiers_from_spark_step_down_and_floor_at_30_pct():
    tiers = pl.tiers_from_spark(5.0, 0.7, 15.0)  # Spark margin 0.667
    top = 1.0 - 5.0 / 15.0
    assert tiers['spark'] == 15.0
    for tier, drop in zip(('flow', 'cycle', 'stream', 'source'), (0.10, 0.15, 0.20, 0.25)):
        assert close(tiers[tier], 5.0 / (1.0 - (top - drop)))
    tiers = pl.tiers_from_spark(5.0, 0.7, 7.2)  # Spark margin 0.306: lower tiers floored at 0.30
    assert all(close(tiers[t], 5.0 / 0.7) for t in ('flow', 'cycle', 'stream', 'source'))


def test_size_bands():
    assert pl.is_07(0.7) and pl.is_07(0.74) and not pl.is_07(0.5)
    assert pl.is_box(8.4) and not pl.is_box(4.0)
    assert pl.is_gallon(4.0) and pl.is_gallon(5.0) and not pl.is_gallon(8.4)
    assert pl.is_drum(20.0) and not pl.is_drum(8.4)
    assert pl.tier_drops(0.7) == pl.tier_drops(8.4) == (0.10, 0.15, 0.20, 0.25)
    assert pl.tier_drops(4.0) == (0.02, 0.04, 0.06, 0.08)
    assert pl.tier_drops(20.0) == pl.tier_drops(0.3) == (0.01, 0.02, 0.03, 0.04)


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for fn in tests:
        fn()
        print(fn.__name__, "OK")
    print("all passed (%d)" % len(tests))
