# -*- coding: utf-8 -*-
"""Standalone self-check for latin_logic (no Odoo, no network).

Run:  python3 wayakit_name_latin/tests/test_mapping.py
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "models"))

import latin_logic as L  # noqa: E402

MOHAMMED = "محمد"            # محمد
ABDULLAH = "عبدالله"  # عبدالله


def test_has_arabic():
    assert L.has_arabic(MOHAMMED)
    assert L.has_arabic("Sara " + MOHAMMED)          # mixed script still needs a Latin name
    assert L.has_arabic("ﻷ")                     # presentation form
    assert not L.has_arabic("Mohammed Alotaibi")
    assert not L.has_arabic("")
    assert not L.has_arabic(None)
    assert not L.has_arabic("0551234567")


def test_pg_class_matches_python_regex():
    # The SQL filter and the Python test must agree on what "Arabic" is.
    assert re.compile(L.ARABIC_PG_CLASS).pattern == L.ARABIC_RE.pattern


def test_build_batch_dedups_and_cleans():
    payload, index = L.build_batch([MOHAMMED, "  " + MOHAMMED + "  ", ABDULLAH, "", None])
    assert payload == [{"id": 0, "name": MOHAMMED}, {"id": 1, "name": ABDULLAH}]
    assert index == {0: MOHAMMED, 1: ABDULLAH}


def test_user_message_keeps_arabic_unescaped():
    payload, _ = L.build_batch([MOHAMMED])
    msg = L.user_message(payload)
    assert MOHAMMED in msg and "\\u" not in msg


def test_valid_latin():
    assert L.valid_latin("  Mohammed   Alotaibi ") == "Mohammed Alotaibi"
    assert L.valid_latin("O'Neil-Smith") == "O'Neil-Smith"
    assert L.valid_latin(MOHAMMED) == ""                # still Arabic
    assert L.valid_latin("Mohammed " + MOHAMMED) == ""  # partly Arabic
    assert L.valid_latin("") == ""
    assert L.valid_latin(None) == ""
    assert L.valid_latin("1234") == ""                  # no letter
    assert L.valid_latin("A" * (L.MAX_LATIN_LEN + 1)) == ""


def test_parse_response_happy_path():
    _, index = L.build_batch([MOHAMMED, ABDULLAH])
    text = json.dumps({"items": [{"id": 0, "latin": "Mohammed"},
                                 {"id": 1, "latin": "Abdullah"}]})
    assert L.parse_response(text, index) == {MOHAMMED: "Mohammed", ABDULLAH: "Abdullah"}


def test_parse_response_drops_bad_items():
    _, index = L.build_batch([MOHAMMED, ABDULLAH])
    text = json.dumps({"items": [
        {"id": 0, "latin": "Mohammed"},
        {"id": 0, "latin": "Muhammad"},      # duplicate id: first wins
        {"id": 1, "latin": ABDULLAH},        # still Arabic: rejected
        {"id": 7, "latin": "Ghost"},         # unknown id
        {"id": True, "latin": "Bool"},       # bool is not an id
        {"id": "1", "latin": "String id"},   # string id
        "junk",
    ]})
    assert L.parse_response(text, index) == {MOHAMMED: "Mohammed"}


def test_parse_response_garbage():
    _, index = L.build_batch([MOHAMMED])
    for text in ("", None, "not json", "[]", '{"items": "x"}', '{"other": []}'):
        assert L.parse_response(text, index) == {}


def test_schema_is_strict():
    item = L.OUTPUT_SCHEMA["properties"]["items"]["items"]
    assert L.OUTPUT_SCHEMA["additionalProperties"] is False
    assert item["additionalProperties"] is False
    assert set(item["required"]) == {"id", "latin"}


def test_param_parsing():
    assert L.to_int("25", 10) == 25
    assert L.to_int(" 7 ", 10) == 7
    assert L.to_int("abc", 10) == 10
    assert L.to_int(None, 10) == 10
    assert L.to_int("0", 10) == 10          # below minimum -> default
    assert L.to_int("500", 10, 1, 100) == 100
    assert L.to_bool(None, True) is True
    assert L.to_bool("", True) is True
    assert L.to_bool("0", True) is False
    assert L.to_bool("False", True) is False
    assert L.to_bool("1", False) is True


def test_defaults():
    assert L.DEFAULTS["model"] == "claude-opus-5-5"


if __name__ == "__main__":
    failures = 0
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_")]
    for name, fn in tests:
        try:
            fn()
            print("ok   ", name)
        except AssertionError as e:
            failures += 1
            print("FAIL ", name, e)
    print("%s tests, %s failures" % (len(tests), failures))
    sys.exit(1 if failures else 0)
