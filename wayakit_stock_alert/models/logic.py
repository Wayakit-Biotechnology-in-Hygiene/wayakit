"""Pure rules of the low stock alert (no Odoo import: see tests/test_logic.py)."""
from datetime import timedelta

RIYADH_OFFSET = timedelta(hours=3)  # Asia/Riyadh: UTC+3 all year, no daylight saving
WEEKEND = (4, 5)  # Friday, Saturday
SALES_DAYS = 90


def riyadh_date(utc_now):
    return (utc_now + RIYADH_OFFSET).date()


def is_workday(day):
    return day.weekday() not in WEEKEND


def is_low(on_hand, minimum, rounding=0.01):
    """Strictly below the minimum. Exactly at the minimum is not low (same as Odoo's rules)."""
    return minimum > 0 and minimum - on_hand > rounding / 2.0


def low_rows(rows):
    """rows: dicts with sku, on_hand, minimum, sold (and optionally rounding).
    -> only the low ones, with `recent` (sold in the period) and `negative`;
    best sellers first, then the largest shortage, then the SKU."""
    low = [
        dict(r, recent=r["sold"] > 0, negative=r["on_hand"] < 0)
        for r in rows if is_low(r["on_hand"], r["minimum"], r.get("rounding") or 0.01)
    ]
    return sorted(low, key=lambda r: (-r["sold"], r["on_hand"] - r["minimum"], r["sku"] or ""))


def fmt_qty(qty):
    """12.0 -> 12, -0.0 -> 0, 1.5 -> 1.5"""
    text = ("%.2f" % qty).rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def summary(count):
    return "Low stock: %d product%s" % (count, "" if count == 1 else "s")
