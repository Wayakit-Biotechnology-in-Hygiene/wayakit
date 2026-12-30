"""Standalone tests of the pure rules (no Odoo needed):
    python3 wayakit_stock_alert/tests/test_logic.py
"""
import importlib.util
import os
from datetime import date, datetime

_path = os.path.join(os.path.dirname(__file__), "..", "models", "logic.py")
_spec = importlib.util.spec_from_file_location("logic", _path)
logic = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(logic)


def row(sku, on_hand, minimum, sold):
    return {"sku": sku, "on_hand": on_hand, "minimum": minimum, "sold": sold}


def test_workdays():
    # 2027-01-01 is a Friday
    assert [logic.is_workday(date(2027, 1, d)) for d in range(1, 8)] == [
        False, False, True, True, True, True, True]


def test_riyadh_date():
    assert logic.riyadh_date(datetime(2026, 12, 31, 5, 0)) == date(2026, 12, 31)
    assert logic.riyadh_date(datetime(2026, 12, 31, 21, 0)) == date(2027, 1, 1)


def test_low():
    assert not logic.is_low(2, 2)
    assert not logic.is_low(3, 2)
    assert logic.is_low(1, 2) and logic.is_low(0, 2) and logic.is_low(-5, 2)
    assert not logic.is_low(-5, 0)
    assert not logic.is_low(1.9999999, 2)


def test_rows_order_and_flags():
    rows = logic.low_rows([
        row("A", 0, 2, 0), row("B", -51, 3, 485), row("C", 5, 2, 90),
        row("D", 1, 2, 4), row("E", 0, 4, 4)])
    assert [r["sku"] for r in rows] == ["B", "E", "D", "A"]
    assert [r["recent"] for r in rows] == [True, True, True, False]
    assert [r["negative"] for r in rows] == [True, False, False, False]
    assert logic.low_rows([]) == []


def test_text():
    assert [logic.fmt_qty(q) for q in (12.0, -0.0, 1.5, -51.0, 100.0, 0.001)] == [
        "12", "0", "1.5", "-51", "100", "0"]
    assert logic.summary(1) == "Low stock: 1 product"
    assert logic.summary(65) == "Low stock: 65 products"


if __name__ == "__main__":
    for name, func in sorted(globals().items()):
        if name.startswith("test_"):
            func()
            print("ok", name)
