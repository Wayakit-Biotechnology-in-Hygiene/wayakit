# -*- coding: utf-8 -*-
"""Pure logic of the "previous price vs current price" block (no Odoo imports, so it can be
tested without a database).

Definition used (agreed with the requester): the previous price is the price of the most recent
history row whose price differs from the current price, rounded to the cent. A re-upload of the
same price does not count as a change.
"""


def price_change(current_price, history_rows):
    """Compares `current_price` with the history of the same product.

    `history_rows` is an iterable of `(price, date)` tuples, newest first. Returns a dict:

    - `count`: number of history rows.
    - `prev_price` / `prev_date`: price and date of the newest row whose price differs from the
      current one; `0.0` / `False` when there is none (a single run, or an unchanged price).
    - `diff`: current - previous (0.0 without a previous price).
    - `diff_pct`: diff / previous as a fraction (0.0 without a previous price or when it is 0).
    - `trend`: '▲' (price went up), '▼' (went down) or '' (no previous price).
    """
    current = round(float(current_price or 0.0), 2)
    result = {'count': 0, 'prev_price': 0.0, 'prev_date': False,
              'diff': 0.0, 'diff_pct': 0.0, 'trend': ''}
    found = False
    for price, date in history_rows:
        result['count'] += 1
        if found:
            continue
        price = round(float(price or 0.0), 2)
        if price != current:
            found = True
            result['prev_price'], result['prev_date'] = price, date
    if found:
        result['diff'] = round(current - result['prev_price'], 2)
        if result['prev_price']:
            result['diff_pct'] = (current - result['prev_price']) / result['prev_price']
        result['trend'] = '▲' if current > result['prev_price'] else '▼'
    return result
