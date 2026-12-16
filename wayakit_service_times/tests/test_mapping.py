# -*- coding: utf-8 -*-
"""Standalone self-check for service_times_logic (no Odoo).

Run:  python3 wayakit_service_times/tests/test_mapping.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "models"))

import service_times_logic as L  # noqa: E402


def test_time_types_are_english_and_fixed():
    assert L.TIME_TYPES == [("travel", "Travel"), ("work", "Work"), ("waiting", "Waiting")]
    assert L.TIME_TYPE_KEYS == ("travel", "work", "waiting")


def test_totals_by_type_sums_each_type():
    lines = [("travel", 0.25), ("work", 1.0), ("waiting", 1 / 6), ("work", 0.5), ("travel", 0.25)]
    totals = L.totals_by_type(lines)
    assert totals["travel"] == 0.5
    assert totals["work"] == 1.5
    assert abs(totals["waiting"] - 1 / 6) < 1e-9


def test_totals_ignore_missing_or_unknown_type():
    totals = L.totals_by_type([(False, 2.0), (None, 1.0), ("lunch", 3.0), ("work", 1.0)])
    assert totals == {"travel": 0.0, "work": 1.0, "waiting": 0.0}


def test_totals_empty_and_none_hours():
    assert L.totals_by_type([]) == {"travel": 0.0, "work": 0.0, "waiting": 0.0}
    assert L.totals_by_type([("travel", None)]) == {"travel": 0.0, "work": 0.0, "waiting": 0.0}


def test_pick_service_employee():
    # explicit context employee always wins
    assert L.pick_service_employee(5, True, 22, 3) == 5
    # tracked project with a Service Employee: shared login gets Fahim, not its own employee
    assert L.pick_service_employee(False, True, 22, 3) == 22
    # tracked project without Service Employee: the user's employee
    assert L.pick_service_employee(False, True, False, 3) == 3
    # project not tracked: the Service Employee is ignored
    assert L.pick_service_employee(False, False, 22, 3) == 3
    # nothing known
    assert L.pick_service_employee(False, False, False, False) is False


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
    print("%d tests OK" % len(tests))
