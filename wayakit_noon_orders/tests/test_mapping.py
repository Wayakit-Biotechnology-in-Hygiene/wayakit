"""Standalone test of the pure Noon identification rule (no Odoo needed):
    python3 wayakit_noon_orders/tests/test_mapping.py
"""
import importlib.util
import os

_path = os.path.join(os.path.dirname(__file__), "..", "models", "noon_rules.py")
_spec = importlib.util.spec_from_file_location("noon_rules", _path)
rules = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rules)
status = rules.noon_order_status

NOON_REF = "P39938-GSJK000003"


def test_real_noon_order_ok():
    assert status(True, "sale", 48.83, NOON_REF, "SA") == rules.OK
    assert status(True, "sale", 48.83, "SA4AKV4RQ-GSJL000013", "sa") == rules.OK


def test_no_tag_never_touched():
    # e.g. the zero-value transfers to "Noon Marketplace", or any other order
    assert status(False, "sale", 0, False, "SA") == rules.NOT_NOON
    assert status(False, "sale", 100, NOON_REF, "SA") == rules.NOT_NOON


def test_tagged_but_zero_total():
    assert "zero" in status(True, "sale", 0, NOON_REF, "SA")
    assert "zero" in status(True, "sale", -5, NOON_REF, "SA")


def test_tagged_without_noon_number():
    assert "Customer Reference" in status(True, "sale", 48.83, False, "SA")
    assert "Customer Reference" in status(True, "sale", 48.83, "   ", "SA")


def test_tagged_other_company():
    assert "Saudi" in status(True, "sale", 48.83, NOON_REF, "MX")
    assert "Saudi" in status(True, "sale", 48.83, NOON_REF, False)


def test_tagged_quotation():
    assert "confirmed" in status(True, "draft", 48.83, NOON_REF, "SA")
    assert "confirmed" in status(True, "cancel", 48.83, NOON_REF, "SA")


if __name__ == "__main__":
    n = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            n += 1
    print("OK: %s tests" % n)
