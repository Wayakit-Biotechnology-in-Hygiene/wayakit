# -*- coding: utf-8 -*-
"""Pure rules of the product-form price tiers (`product.master._compute_pricing_list`).

No Odoo imports, so the rules run without a database: `tests/test_pricing_logic.py` is a plain
python script, and the same functions can be replayed read-only against a catalog export to see
what a recompute would change.

Tiers, top to bottom: Spark (Tier 1), Flow, Cycle, Stream, Source (Tier 5).

- Smart mode (the family's anchor has a valid PI price, see `validate_ai_price`): Spark is the
  anchor's PI price for the anchor, else the SKU's own valid PI price, else a price derived from
  the anchor (box of 12 x 0.7 L = 12 x the 0.7 L price; 4 L and 20 L = the anchor's or the 4 L's
  margin plus the type's variance), else cost plus the base margin. The lower tiers step the
  margin down from Spark, never under 30 %.
- Cost-plus mode (no valid anchor price): base margin + the size's variance, plus fixed steps.
"""

# A PI price whose margin on the price, 1 - cost / price, is under this is not used.
MIN_AI_MARGIN = 0.30
# Price Intelligence's expected cost increase (COST_INCREASE in the PI repo's
# ml_model/3_predicted_prices.py, 5 % since 2026-12-08): PI's margin floor is the smallest price, to the
# cent, with a MIN_AI_MARGIN margin on cost x (1 + PI_COST_INCREASE). Keep both values equal.
PI_COST_INCREASE = 0.05
# Base margin when the product has no Type of Product (cost-plus mode).
DEFAULT_BASE_MARGIN = 0.30
# Highest margin a price is computed from. cost / (1 - margin) explodes as the margin nears 1: the
# old cap, 0.99, priced a 4 L at 100 x its cost when its 0.7 L sibling had a 97 % margin (0.97 +
# the 4 L variance 0.15). A margin derived from another size at or above this is not used (the
# size's own cost-plus Spark instead); a configured cost-plus margin above it is clamped to it.
MAX_MARGIN = 0.90

# Margin steps above Source, [Spark, Flow, Cycle, Stream], by size band (cost-plus mode), and the
# same steps as drops below Spark, [Flow, Cycle, Stream, Source] (smart mode).
STEPS_07_AND_BOX, DROPS_07_AND_BOX = (0.25, 0.15, 0.10, 0.05), (0.10, 0.15, 0.20, 0.25)
STEPS_GALLON, DROPS_GALLON = (0.08, 0.06, 0.04, 0.02), (0.02, 0.04, 0.06, 0.08)
STEPS_OTHER, DROPS_OTHER = (0.04, 0.03, 0.02, 0.01), (0.01, 0.02, 0.03, 0.04)

TIERS = ('spark', 'flow', 'cycle', 'stream', 'source')


def is_07(vol):
    """The 0.7 L size (the family's usual anchor)."""
    return abs(vol - 0.7) < 0.05


def is_box(vol):
    """Box of 12 x 0.7 L (8.4 L)."""
    return 8.0 <= vol <= 9.0


def is_gallon(vol):
    """4 L (gallon) and 5 L."""
    return 3.5 <= vol <= 5.0


def is_drum(vol):
    """20 L and larger."""
    return vol >= 18.0


def tier_steps(vol):
    """Margin steps above Source, [Spark, Flow, Cycle, Stream], for a size."""
    if 0.6 <= vol <= 0.8 or is_box(vol):
        return STEPS_07_AND_BOX
    if is_gallon(vol):
        return STEPS_GALLON
    return STEPS_OTHER


def tier_drops(vol):
    """Margin drops below Spark, [Flow, Cycle, Stream, Source], for a size."""
    if 0.6 <= vol <= 0.8 or is_box(vol):
        return DROPS_07_AND_BOX
    if is_gallon(vol):
        return DROPS_GALLON
    return DROPS_OTHER


def price_at_margin(cost, margin):
    """The price with this margin on the price, the margin clamped to MAX_MARGIN."""
    return cost / (1.0 - min(margin, MAX_MARGIN))


def pi_margin_floor(cost):
    """PI's margin floor for this cost (`apply_margin_floor(price, floor_cost(cost))` in the PI repo):
    cost x (1 + PI_COST_INCREASE) / (1 - MIN_AI_MARGIN) rounded to the cent, a cent more at a time
    until that cost has a MIN_AI_MARGIN margin. 0.0 for a cost of 0 or less."""
    if not cost or cost <= 0:
        return 0.0
    floor_cost = round(cost * (1.0 + PI_COST_INCREASE), 6)
    price = round(floor_cost / (1.0 - MIN_AI_MARGIN), 2)
    while 1.0 - floor_cost / price < MIN_AI_MARGIN:
        price = round(price + 0.01, 2)
    return price


def validate_ai_price(price, cost, market_min=0.0, market_max=0.0):
    """`(price, True)` when a PI suggestion may set the product-form price, else `(0.0, False)`.

    Rejected: a price of 0 or less; a product without a cost (its margin cannot be checked, and a
    size derived from its margin would get a margin of 100 %); a price under a non-zero
    `market_min`; a price over a non-zero `market_max`, unless it is not above PI's margin floor
    (`pi_margin_floor`: every competitor is cheaper than our cost allows; Mafer, 2026-12-08); a
    margin under MIN_AI_MARGIN. The margin test is the same float arithmetic PI's margin floor is
    built to pass (`1 - cost / price`).
    """
    if not price or price <= 0:
        return 0.0, False
    if not cost or cost <= 0:
        return 0.0, False
    if market_min and market_min > 0 and price < market_min:
        return 0.0, False
    if market_max and market_max > 0 and price > market_max and round(price, 2) > pi_margin_floor(cost):
        return 0.0, False
    if 1.0 - (cost / price) < MIN_AI_MARGIN:
        return 0.0, False
    return price, True


def size_variance(vol, margins):
    """The type's added margin for this size (box, 4 L or 20 L), 0.0 otherwise or without a type."""
    if not margins or vol <= 0:
        return 0.0
    if is_box(vol):
        return margins['variance_box']
    if is_gallon(vol):
        return margins['variance_4l']
    if is_drum(vol):
        return margins['variance_20l']
    return 0.0


def cost_plus_tiers(cost, vol, margins):
    """`(tiers, base_margin)` in cost-plus mode.

    `margins` is the type's `{'base_margin_07', 'variance_box', 'variance_4l', 'variance_20l'}`, or
    None without a Type of Product (base margin DEFAULT_BASE_MARGIN, no variance). Source has the
    base margin plus the size's variance; the other tiers add the size band's steps.
    """
    base = margins['base_margin_07'] if margins else DEFAULT_BASE_MARGIN
    effective = base + size_variance(vol, margins)
    spark, flow, cycle, stream = tier_steps(vol)
    tiers = {
        'spark': price_at_margin(cost, effective + spark),
        'flow': price_at_margin(cost, effective + flow),
        'cycle': price_at_margin(cost, effective + cycle),
        'stream': price_at_margin(cost, effective + stream),
        'source': price_at_margin(cost, effective),
    }
    return tiers, effective


def _derived(cost, margin, vol, margins):
    """`cost / (1 - margin)` for a margin derived from another size, or this size's cost-plus Spark
    when the margin is at or above MAX_MARGIN (a guard; the old code capped it at 0.99: cost x 100)."""
    if margin < MAX_MARGIN:
        return cost / (1.0 - margin), 'derived'
    return cost_plus_tiers(cost, vol, margins)[0]['spark'], 'cost-plus (derived margin too high)'


def smart_spark(cost, vol, margins, is_anchor, anchor_is_07, anchor_price, anchor_cost,
                own_ai=(0.0, False), gallon_ai=None):
    """`(spark, rule)`: the Spark price in smart mode and the rule that set it.

    - `anchor_price` / `anchor_cost`: the family anchor's valid PI price and its cost.
    - `own_ai`: `(price, valid)` of this SKU's own suggestion (ignored for the anchor).
    - `gallon_ai`: `(price, valid, cost)` of the family's 4 L, for a 20 L without a valid price of
      its own; None when there is no 4 L sibling.

    Every size other than the anchor uses its own valid PI price first. Before, the box of 12
    always got 12 x the 0.7 L price, even with a valid price of its own.
    """
    if is_anchor:
        return anchor_price, 'anchor PI price'
    own_price, own_valid = own_ai
    if own_valid:
        return own_price, 'own PI price'
    if is_box(vol) and anchor_is_07:
        return anchor_price * 12.0, 'box = 12 x 0.7 L'
    if is_gallon(vol):
        variance = margins['variance_4l'] if margins else 0.15
        price, how = _derived(cost, 1.0 - anchor_cost / anchor_price + variance, vol, margins)
        return price, '4 L from the anchor margin' if how == 'derived' else how
    if is_drum(vol):
        if gallon_ai and gallon_ai[1]:
            gallon_price, _, gallon_cost = gallon_ai
            variance = (margins['variance_20l'] - margins['variance_4l']) if margins else 0.0
            price, how = _derived(cost, 1.0 - gallon_cost / gallon_price + variance, vol, margins)
            return price, '20 L from the 4 L margin' if how == 'derived' else how
        variance = margins['variance_20l'] if margins else 0.20
        price, how = _derived(cost, 1.0 - anchor_cost / anchor_price + variance, vol, margins)
        return price, '20 L from the anchor margin' if how == 'derived' else how
    base = (margins['base_margin_07'] if margins else 0.0) or DEFAULT_BASE_MARGIN
    return price_at_margin(cost, base), 'cost + base margin'


def tiers_from_spark(cost, vol, spark):
    """The five tiers in smart mode: Spark, then the margin stepped down by the size band's steps
    (Flow, Cycle, Stream, Source), never under MIN_AI_MARGIN."""
    top = 1.0 - (cost / spark) if spark > 0 else 0.0
    lower = [cost / (1.0 - max(top - drop, MIN_AI_MARGIN)) for drop in tier_drops(vol)]
    return dict(zip(TIERS, [spark] + lower))
