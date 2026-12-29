"""Standalone tests (no Odoo): python3 wayakit_repurchase_label/tests/test_logic.py

The expected values are the approved rules, not what the code happens to do. Every code, name,
id and URL here is fake. Quantities are never only 1: a rule per unit passes by accident then."""
import ast
import csv
import importlib.util
import io
import os
import re
import sqlite3
import sys
import traceback
import unicodedata
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from xml.etree import ElementTree

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
ADDONS = os.path.dirname(ROOT)


def _load(name, *path):
    spec = importlib.util.spec_from_file_location(name, os.path.join(*path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


logic = _load("logic", ROOT, "models", "logic.py")
# The two pure files of the modules this one depends on (no Odoo import either).
mapping = _load("salla_mapping", ADDONS, "salla_connector", "models", "mapping.py")
latin = _load("latin_logic", ADDONS, "wayakit_name_latin", "models", "latin_logic.py")

# Approved SKU table. None = the generic category, used when no product matches.
CATEGORIES = {
    "Pets": "FP-PET",
    "Cars": "FP-AUT",
    "Sports": "FP-SPO",
    "Babies": "FP-HOM-035, FP-HOM-036, FP-HOM-04600",
    "Pilgrims": "FP-FAI, FP-HOM-04702, FP-HOM-051, FP-HOM-053, FP-HOM-054",
    "Home": "FP-HOM",
    "Generic": None,
}
PREFIXES = {p.strip(): name for name, value in CATEGORIES.items() if value
            for p in value.split(",")}

# Approved copy (Arabic by Dalal, 2026-12-29): every mark counts.
TEXTS = {
    "greeting_name_ar": "شكرًا لك، {name}",
    "greeting_name_en": "Thank you, {name}",
    "greeting_ar": "شكرًا لك",
    "greeting_en": "Thank you",
    "story_1_ar": "نحن عالِمتان",
    "story_2_ar": "آمنّا بأن العلم يستحق أن يصل إلى كل بيت.",
    "story_3_ar": "واليوم وصل إلى بيتك،",
    "story_4_ar": "فشكرًا لأنك جزء من قصتنا.",
    "story_en": "We are two scientists who believed that science deserves to reach every home. "
                "Today it reached yours. Thank you for being part of our story.",
    "signature_names_ar": "لويزا وساندرا",
    "signature_names_en": "Luisa & Sandra",
    "signature_role_ar": "مؤسِّستا واياكيت",
    "signature_role_en": "WAYAKIT founders",
    "offer_before_ar": "خصم",
    "offer_after_ar": "على طلبك القادم",
    "offer_en": "{percent}% off your next order",
    "code_label_ar": "رمز الخصم الخاص بك · يُستخدم مرة واحدة",
    "code_label_en": "Your personal code · one use",
    "expiry_ar": "صالح حتى {date}",
    "expiry_en": "Expires {date}",
    "step_1_ar": "مسح الرمز أو زيارة wayakit.sa",
    "step_1_en": "Scan or visit wayakit.sa",
    "step_2_ar": "إدخال رمز الخصم عند الدفع",
    "step_2_en": "Enter your code at checkout",
    "exclusion_ar": "لا يشمل باقات واياباس أو الأطقم",
    "exclusion_en": "Not valid on WAYAPASS or kits",
}
PHRASES = {
    "Pets": ("لك ولحيوانك الأليف", "For you and your furry friends"),
    "Home": ("لبيت نظيف ومنعش كل يوم", "For a fresh, clean home every day"),
    "Generic": ("لبيت نظيف ومنعش كل يوم", "For a fresh, clean home every day"),
    "Babies": ("عناية بصغارك في البيت", "Care for the little ones at home"),
    "Sports": ("معدّاتك منعشة وجاهزة لتمرينك القادم", "Fresh gear, ready for your next game"),
    "Pilgrims": ("رفيقك في رحلة الحج والعمرة", "Your companion on your Umrah journey"),
    "Cars": ("سيارتك منعشة في كل مشوار", "Your car, fresh for every drive"),
}


def src(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return f.read()


def no_draw(options):
    raise AssertionError("drawn at random without a tie: %s" % options)


# ------------------------------------------------------------------ text, code
def test_text():
    assert logic.text(None) == "" and logic.text(False) == ""
    assert logic.text("  a \n b\t c ") == "a b c"
    assert logic.text(12) == "12"


def test_new_code():
    drawn = iter("FAKE2")
    assert logic.new_code("ignored", choice=lambda alphabet: next(drawn)) == "WK-FAKE2"
    alphabet = mapping.COUPON_CODE_ALPHABET
    assert not set("01IO") & set(alphabet)              # easy to misread on paper
    codes = {logic.new_code(alphabet) for _i in range(300)}
    assert len(codes) > 290, "codes repeat: %s different of 300" % len(codes)
    for code in codes:
        assert re.fullmatch("WK-[%s]{5}" % alphabet, code), "bad shape"


def test_find_codes_with_text_around():
    # The title seen on the demo store is "coupon discount <code>" in Arabic.
    assert logic.find_codes(["كوبون خصم WK-FAKE2"]) == ["WK-FAKE2"]
    assert logic.find_codes(["كوبون خصمWK-FAKE2على الطلب"]) == ["WK-FAKE2"]
    assert logic.find_codes(["Discount (WK-FAKE2), 15% off"]) == ["WK-FAKE2"]
    assert logic.find_codes(["discount wk-fake2"]) == ["WK-FAKE2"]
    # Direction marks that Arabic texts carry around Latin words.
    assert logic.find_codes(["كوبون \u200eWK-FAKE2\u200f"]) == ["WK-FAKE2"]
    assert logic.find_codes(["كوبون \u2066WK-FAKE2\u2069 خصم"]) == ["WK-FAKE2"]


def test_find_codes_several_lines():
    assert logic.find_codes(["WK-FAKE2 + WK-TEST3", "offer", "wk-test3", "WK-DEMO4"]) == [
        "WK-FAKE2", "WK-TEST3", "WK-DEMO4"]
    assert logic.find_codes([]) == []
    assert logic.find_codes([False, None, "", "Opening offer 10%"]) == []


def test_review_coupons_are_never_our_codes():
    # Review coupons: WK + 8, no hyphen.
    assert logic.find_codes(["كوبون خصم WKFAKEFAKE", "WKTEST2345"]) == []
    for _i in range(200):
        assert logic.find_codes(["coupon %s" % mapping.new_coupon_code()]) == []
    # Side by side, only ours is read.
    assert logic.find_codes(["WKFAKEFAKE WK-FAKE2"]) == ["WK-FAKE2"]
    # Longer, shorter or glued to other letters: not ours.
    assert logic.find_codes(["WK-FAKEFAKE", "WK-FAKE22", "WK-FAK2", "XWK-FAKE2", "9WK-FAKE2",
                             "WK FAKE2", "WKFAKE2", "WK-FA-E2"]) == []


# ------------------------------------------------------------------ category
def test_parse_prefixes():
    assert logic.parse_prefixes(" fp-pet ,FP-AUT,, fp-pet ") == ["FP-PET", "FP-AUT"]
    assert logic.parse_prefixes(CATEGORIES["Babies"]) == ["FP-HOM-035", "FP-HOM-036",
                                                          "FP-HOM-04600"]
    for empty in (False, None, "", " , ,"):
        assert logic.parse_prefixes(empty) == []


def test_prefix_problems():
    approved = list(CATEGORIES.items())
    assert logic.prefix_problems(approved, need_generic=True) == []
    # One prefix in two categories, whatever the case it is typed in.
    problems = logic.prefix_problems([("Pets", "FP-PET, FP-CAT"), ("Home", "fp-cat")])
    assert len(problems) == 1, problems
    assert all(word in problems[0] for word in ("FP-CAT", "Pets", "Home")), problems
    # Typed twice in the same category: harmless.
    assert logic.prefix_problems([("Pets", "FP-PET, fp-pet")]) == []
    # Exactly one generic category.
    problems = logic.prefix_problems(approved + [("Other", " , ")])
    assert len(problems) == 1 and "Generic" in problems[0] and "Other" in problems[0], problems
    without = [row for row in approved if row[0] != "Generic"]
    assert logic.prefix_problems(without) == []
    assert len(logic.prefix_problems(without, need_generic=True)) == 1
    # Both kinds at once: both are said.
    assert len(logic.prefix_problems([("A", "X"), ("B", "x"), ("C", ""), ("D", "")])) == 2


def test_longest_prefix_wins():
    for sku, expected in (
            ("FP-HOM-00100", "Home"), ("FP-HOM-04601", "Home"), ("FP-HOM-04703", "Home"),
            ("FP-HOM-05200", "Home"),
            ("FP-HOM-03501", "Babies"), ("FP-HOM-03602", "Babies"), ("FP-HOM-04600", "Babies"),
            ("FP-HOM-04702", "Pilgrims"), ("FP-HOM-05101", "Pilgrims"),
            ("FP-HOM-05302", "Pilgrims"), ("FP-HOM-05403", "Pilgrims"),
            ("FP-FAI-00001", "Pilgrims"),
            ("FP-PET-00012", "Pets"), ("FP-AUT-00003", "Cars"), ("FP-SPO-00004", "Sports")):
        got = logic.category_of(sku, PREFIXES)
        assert got == expected, (sku, got, expected)
    # The order the prefixes are stored in must not matter.
    backwards = dict(reversed(list(PREFIXES.items())))
    assert logic.category_of("FP-HOM-03501", backwards) == "Babies"
    assert logic.category_of(" fp-hom-03501 ", PREFIXES) == "Babies"


def test_packs_kits_and_unknown_skus_have_no_category():
    for sku in ("FAKE-PACK-6", "FAKE-KIT-PETS", "FP-TEST-99999", "XFP-PET-00001", "FP-PE", "FP",
                "", " ", False, None):
        assert logic.category_of(sku, PREFIXES) is None, sku
    assert logic.category_of("FP-PET-00001", {}) is None


def test_units_decide_not_lines():
    # Home: 3 lines, 6 units. Pets: 1 line, 7 units.
    lines = [("FP-HOM-00100", 2), ("FP-HOM-00200", 2), ("FP-HOM-00300", 2), ("FP-PET-00001", 7)]
    assert logic.most_bought(lines, PREFIXES, choice=no_draw) == "Pets"
    # Units of one category add up over its lines (and orders): 4 + 5 beat 8.
    lines = [("FP-AUT-00001", 8), ("FP-HOM-03501", 4), ("FP-HOM-03602", 5)]
    assert logic.most_bought(lines, PREFIXES, choice=no_draw) == "Babies"
    # Baby products are not Home units: Home 3, Babies 4.
    lines = [("FP-HOM-00100", 3), ("FP-HOM-03501", 4)]
    assert logic.most_bought(lines, PREFIXES, choice=no_draw) == "Babies"


def test_lines_without_a_category_never_count():
    lines = [("FAKE-PACK-6", 50), ("FAKE-KIT-PETS", 20), (False, 9), ("FP-SPO-00001", 2)]
    assert logic.most_bought(lines, PREFIXES, choice=no_draw) == "Sports"
    # Only packs, kits, shipping...: no category, the caller takes the generic one.
    assert logic.most_bought(lines[:3], PREFIXES, choice=no_draw) is None
    assert logic.most_bought([], PREFIXES, choice=no_draw) is None


def test_zero_and_negative_quantities():
    # A negative line is ignored, not subtracted: Pets keeps its 4 units.
    lines = [("FP-PET-00001", 4), ("FP-PET-00001", -3), ("FP-HOM-00100", 3)]
    assert logic.most_bought(lines, PREFIXES, choice=no_draw) == "Pets"
    lines = [("FP-PET-00001", 0), ("FP-AUT-00001", -5), ("FP-SPO-00001", None),
             ("FP-HOM-00100", 2)]
    assert logic.most_bought(lines, PREFIXES, choice=no_draw) == "Home"
    assert logic.most_bought(lines[:3], PREFIXES, choice=no_draw) is None


def test_tie_drawn_only_among_the_tied():
    lines = [("FP-PET-00001", 3), ("FP-PET-00002", 2), ("FP-HOM-00100", 5), ("FP-AUT-00001", 4),
             ("FAKE-PACK-6", 5)]
    seen = []

    def pick(which):
        def choice(options):
            seen.append(sorted(options))
            return sorted(options)[which]
        return choice
    assert logic.most_bought(lines, PREFIXES, choice=pick(0)) == "Home"
    assert logic.most_bought(lines, PREFIXES, choice=pick(1)) == "Pets"
    assert seen == [["Home", "Pets"]] * 2, seen
    # Three tied.
    lines.append(("FP-AUT-00002", 1))
    assert logic.most_bought(lines, PREFIXES, choice=pick(0)) == "Cars"
    assert seen[-1] == ["Cars", "Home", "Pets"], seen
    # Units of measure leave decimals: 0.1 x 3 is still a tie with 0.3.
    lines = [("FP-PET-00001", 0.1)] * 3 + [("FP-HOM-00100", 0.3)]
    logic.most_bought(lines, PREFIXES, choice=pick(0))
    assert seen[-1] == ["Home", "Pets"], seen


def test_tie_is_random_by_default():
    lines = [("FP-PET-00001", 3), ("FP-HOM-00100", 3), ("FP-AUT-00001", 2)]
    got = {logic.most_bought(lines, PREFIXES) for _i in range(200)}
    assert got == {"Pets", "Home"}, got


# ------------------------------------------------------------------ dates
def test_expiry_from_the_purchase():
    # Day 0 = order date, last day = day 15. Month and year change.
    ordered = date(2026, 12, 20)
    assert logic.expiry_date(ordered, ordered, "purchase", 0, 15) == date(2027, 1, 4)
    # The delivery days count only with base "delivery".
    assert logic.expiry_date(ordered, ordered, "purchase", 18, 15) == date(2027, 1, 4)
    # Created days later (Salla was down): still counted from the order.
    assert logic.expiry_date(ordered, date(2026, 12, 29), "purchase", 0, 15) == date(2027, 1, 4)
    assert logic.expiry_date(date(2028, 2, 20), date(2028, 2, 20), "purchase", 0, 15) \
        == date(2028, 3, 6)                             # leap year


def test_expiry_from_the_estimated_delivery():
    ordered = date(2026, 12, 20)
    assert logic.expiry_date(ordered, ordered, "delivery", 18, 15) == date(2027, 1, 22)
    assert logic.expiry_date(ordered, ordered, "delivery", 0, 15) == date(2027, 1, 4)


def test_expiry_never_before_tomorrow():
    ordered = date(2026, 12, 1)                         # day 15 = Dec 16
    assert logic.expiry_date(ordered, date(2026, 12, 15), "purchase", 0, 15) == date(2026, 12, 16)
    assert logic.expiry_date(ordered, date(2026, 12, 16), "purchase", 0, 15) == date(2026, 12, 17)
    assert logic.expiry_date(ordered, date(2026, 12, 31), "purchase", 0, 15) == date(2027, 1, 1)
    assert logic.expiry_date(ordered, date(2026, 12, 31), "delivery", 3, 15) == date(2027, 1, 1)


def test_expiry_uses_the_riyadh_day():
    # 22:30 UTC of Dec 19 is already Dec 20 in Riyadh.
    ordered = mapping.riyadh_date(datetime(2026, 12, 19, 22, 30))
    assert logic.expiry_date(ordered, ordered, "purchase", 0, 15) == date(2027, 1, 4)


def test_salla_gets_the_printed_day_plus_one():
    assert logic.salla_expiry(date(2026, 12, 31)) == date(2027, 1, 1)
    assert logic.salla_expiry(date(2027, 1, 4)) == date(2027, 1, 5)


# ------------------------------------------------------------------ review
EXPIRY = date(2027, 1, 4)                               # order of 2026-12-20


def test_review_extends_to_day_18():
    # Dec 20 -> Jan 4 -> Jan 7, whatever day of the validity the review is left.
    for day in (date(2026, 12, 20), date(2026, 12, 27), date(2027, 1, 3), EXPIRY):
        assert logic.extension(EXPIRY, day, day, 3) == date(2027, 1, 7), day
    assert logic.extension(EXPIRY, date(2027, 1, 2), date(2027, 1, 2), 10) == date(2027, 1, 14)


def test_review_on_day_15_counts_and_on_day_16_does_not():
    # 23:50 of day 15 and 00:10 of day 16, Riyadh time (UTC + 3).
    last_minutes = mapping.riyadh_date(datetime(2027, 1, 4, 20, 50))
    after_midnight = mapping.riyadh_date(datetime(2027, 1, 4, 21, 10))
    assert (last_minutes, after_midnight) == (EXPIRY, date(2027, 1, 5))
    # The first one is processed the next day: the day it was written decides.
    assert logic.extension(EXPIRY, last_minutes, date(2027, 1, 5), 3) == date(2027, 1, 7)
    got = logic.extension(EXPIRY, after_midnight, date(2027, 1, 5), 3)
    assert got == "review left after the code expired", got


def test_only_one_extension():
    got = logic.extension(EXPIRY, date(2027, 1, 3), date(2027, 1, 3), 3,
                          extended=date(2027, 1, 7))
    assert isinstance(got, str) and "already extended" in got, got
    # Nor on the days the first extension added: day 16 of an extended code.
    got = logic.extension(EXPIRY, date(2027, 1, 5), date(2027, 1, 5), 3,
                          extended=date(2027, 1, 7))
    assert isinstance(got, str) and "already extended" in got, got


def test_used_code_is_not_extended():
    got = logic.extension(EXPIRY, date(2027, 1, 3), date(2027, 1, 3), 3, redeemed=True)
    assert got == "code already used, nothing to extend", got


def test_extension_window_over():
    on_time = date(2027, 1, 3)
    # Processed on the new last day: still worth giving. One day later: over.
    assert logic.extension(EXPIRY, on_time, date(2027, 1, 7), 3) == date(2027, 1, 7)
    assert logic.extension(EXPIRY, on_time, date(2027, 1, 8), 3) == "extension window is over"


def test_no_extra_days_no_extension():
    got = logic.extension(EXPIRY, date(2027, 1, 3), date(2027, 1, 3), 0)
    assert isinstance(got, str) and got, got


# ------------------------------------------------------------------ Salla
def test_parse_ids():
    assert logic.parse_ids("12, 34 ,,56") == ([12, 34, 56], [])
    assert logic.parse_ids("12, x, 3.5, -4") == ([12], ["x", "3.5", "-4"])
    for empty in (False, None, "", " , "):
        assert logic.parse_ids(empty) == ([], [])
    # Arabic keyboard: digits are read, an Arabic comma is reported (never one wrong id).
    assert logic.parse_ids("١٢") == ([12], [])
    ids, bad = logic.parse_ids("12، 34")
    assert ids == [] and len(bad) == 1


def test_coupon_extras():
    assert logic.coupon_extras(True, False, [11, 22], 0) == {
        "is_apply_with_offer": True, "exclude_sale_products": False,
        "list_exclude_categories": [11, 22]}
    assert logic.coupon_extras(False, True, [], 50) == {
        "is_apply_with_offer": False, "exclude_sale_products": True,
        "list_exclude_categories": [], "maximum_amount": 50}
    for no_cap in (0, 0.0, False, None):
        assert "maximum_amount" not in logic.coupon_extras(True, False, [11], no_cap)
    assert logic.coupon_extras(True, False, [11], 33.333)["maximum_amount"] == 33.33


def test_coupon_extras_never_sends_a_zero_cap():
    # Rule: maximum_amount goes only when > 0. A cap under half a halala is rounded away.
    extras = logic.coupon_extras(True, False, [11], 0.004)
    assert extras.get("maximum_amount", 1) > 0, "sent to Salla: %s" % extras


def test_whole_coupon_body():
    # The approved offer, as the module builds it: connector payload + our extras.
    body = mapping.coupon_payload("WK-FAKE2", 15.0, date(2026, 12, 20),
                                  logic.salla_expiry(date(2027, 1, 4)))
    body.update(logic.coupon_extras(True, False, logic.parse_ids("11, 22")[0], 0))
    assert body["code"] == "WK-FAKE2" and body["type"] == "percentage" and body["amount"] == 15
    assert (body["start_date"], body["expiry_date"]) == ("2026-12-20", "2027-01-05")
    assert body["usage_limit"] == body["usage_limit_per_user"] == 1
    assert body["is_apply_with_offer"] is True and body["exclude_sale_products"] is False
    assert body["list_exclude_categories"] == [11, 22]
    assert "maximum_amount" not in body


def test_store_trouble():
    # The store's problem (no answer, down, busy, access lost): the other codes would fail too.
    for status in (None, "", "x", 500, 502, 503, "503", 401, 403, 408, 429):
        assert logic.store_trouble(status) is True, status
    # This coupon's problem: the next order can still get its code.
    for status in (400, 404, 409, 410, 422, "422"):
        assert logic.store_trouble(status) is False, status


def test_usage_count():
    assert logic.usage_count({"data": {"num_of_usage": 3}}) == 3
    assert logic.usage_count({"data": {"num_of_usage": "2"}}) == 2
    assert logic.usage_count({"data": {"statistics": {"num_of_usage": 0}}}) == 0
    assert logic.usage_count({"data": {"num_of_usage": -1}}) == 0
    # Unreadable is None, never "0 uses".
    for junk in (None, [], "x", {}, {"data": None}, {"data": []}, {"data": {}},
                 {"data": {"other": 3}}, {"data": {"num_of_usage": None}},
                 {"data": {"num_of_usage": "many"}}):
        assert logic.usage_count(junk) is None, junk


# ------------------------------------------------------------------ settings
def config(**changes):
    values = dict(active=True, date_from=datetime(2026, 12, 29, 9, 0), percent=15.0, valid_days=15,
                  delivery_days=0, review_extra_days=3, max_amount=0.0, category_ids="11, 22",
                  shop_url="https://store.example.invalid")
    values.update(changes)
    return logic.config_problems(**values)


def test_config_ok():
    assert config() == []
    assert config(percent=100, valid_days=1, review_extra_days=0, max_amount=50,
                  delivery_days=18) == []
    assert config(percent=0.5) == []
    # Off, just installed: nothing to fill in yet.
    assert config(active=False, date_from=False, category_ids=False, shop_url=False) == []


def test_config_problems_one_by_one():
    bad_always = [
        ("Discount %", dict(percent=0)), ("Discount %", dict(percent=-5)),
        ("Discount %", dict(percent=100.5)), ("Discount %", dict(percent=float("nan"))),
        ("Valid Days", dict(valid_days=0)), ("Valid Days", dict(valid_days=-3)),
        ("Delivery Days", dict(delivery_days=-1)),
        ("Extra Days", dict(review_extra_days=-1)),
        ("Maximum Discount", dict(max_amount=-0.5)),
        ("Excluded Salla Categor", dict(category_ids="11, abc")),
        ("Excluded Salla Categor", dict(category_ids="abc")),
    ]
    for label, change in bad_always:
        for active in (True, False):
            problems = config(active=active, **change)
            assert len(problems) == 1 and label in problems[0], (change, active, problems)
    assert "abc" in config(category_ids="11, abc")[0]
    only_when_on = [
        ("Orders From", dict(date_from=False)),
        ("Excluded Salla Categor", dict(category_ids="")),
        ("Excluded Salla Categor", dict(category_ids=" , ")),
        # Not in the written rules: without it the label's QR has nothing to open.
        ("Store URL", dict(shop_url=False)),
        ("Store URL", dict(shop_url="store.example.invalid")),
    ]
    for label, change in only_when_on:
        problems = config(**change)
        assert len(problems) == 1 and label in problems[0], (change, problems)
        assert config(active=False, **change) == [], change


def test_config_problems_all_at_once():
    problems = config(date_from=False, percent=0, valid_days=0, delivery_days=-1,
                      review_extra_days=-1, max_amount=-1, category_ids="", shop_url="")
    assert len(problems) == 8, problems


def test_copy_problems():
    full = {"Phrase (Arabic)": "نص", "Phrase (English)": "text", "Drawing": True}
    assert logic.copy_problems([("Pets", full), ("Home", full)]) == []
    assert logic.copy_problems([]) == []
    problems = logic.copy_problems([
        ("Pets", dict(full, **{"Phrase (Arabic)": False})), ("Home", full),
        ("Cars", dict(full, **{"Phrase (English)": "  ", "Drawing": False}))])
    assert len(problems) == 2, problems
    assert "Pets" in problems[0] and "Phrase (Arabic)" in problems[0], problems
    assert "Phrase (English)" not in problems[0], problems
    assert all(w in problems[1] for w in ("Cars", "Phrase (English)", "Drawing")), problems


# ------------------------------------------------------------------ label
def test_fill():
    assert logic.fill(TEXTS["greeting_name_en"], name="Sara") == "Thank you, Sara"
    assert logic.fill(TEXTS["offer_en"], percent="15") == "15% off your next order"
    assert logic.fill(TEXTS["expiry_en"], date="4 Jan") == "Expires 4 Jan"
    assert logic.fill("{date} / {date}", date="4 Jan") == "4 Jan / 4 Jan"
    # A brace typed by mistake in the text must not stop the print.
    assert logic.fill("Hi {name} {oops} {", name="Sara") == "Hi Sara {oops} {"
    assert logic.fill(False, name="Sara") == "" and logic.fill("Thank you") == "Thank you"


SHADDA, KASRA = "\u0651", "\u0650"
VOWELS = "\u064b\u064c\u064d\u064e\u064f\u0650\u0652"   # tanwin, fatha, damma, kasra, sukun


def test_print_marks_moves_the_shadda_first():
    # wkhtmltopdf prints the other order with letters on top of each other.
    assert logic.print_marks("س" + KASRA + SHADDA + "ت") == "س" + SHADDA + KASRA + "ت"
    for vowel in VOWELS:
        assert logic.print_marks("س" + vowel + SHADDA + "ت") == "س" + SHADDA + vowel + "ت", \
            ascii(vowel)
    # Every letter of the text, not only the first one.
    assert logic.print_marks(("س" + KASRA + SHADDA) * 3) == ("س" + SHADDA + KASRA) * 3
    printed = logic.print_marks(TEXTS["signature_role_ar"])
    assert SHADDA + KASRA in printed and KASRA + SHADDA not in printed, ascii(printed)


def test_print_marks_leaves_the_rest_alone():
    ready = "س" + SHADDA + KASRA + "ت"
    for same in (ready, "شكر", "س" + KASRA + "ت", "س" + SHADDA + "ت",
                 # Vowel and shadda of two different letters: nothing to move.
                 "س" + KASRA + "ت" + SHADDA, "س" + SHADDA + "ت" + KASRA,
                 "Thank you, Sara", "WK-FAKE2", "15", "data:image/png;base64,AAAA+/=="):
        assert logic.print_marks(same) == same, ascii(same)
    for empty in ("", None, False):
        assert logic.print_marks(empty) == "", repr(empty)


def test_print_marks_keeps_every_character():
    copies = list(TEXTS.values()) + [p for pair in PHRASES.values() for p in pair]
    for copy in copies + ["س" + KASRA + SHADDA + "ت" + SHADDA + KASRA]:
        printed = logic.print_marks(copy)
        assert sorted(printed) == sorted(copy), ascii(copy)
        # Still the same word for Unicode, and stable if applied twice.
        assert unicodedata.normalize("NFC", printed) == unicodedata.normalize("NFC", copy), \
            ascii(copy)
        assert logic.print_marks(printed) == printed, ascii(copy)


def test_paper_name():
    # Shapes found in 200 real orders (2026-12-29); the names here are made up.
    for typed, paper in (("sara", "Sara"), ("SARA", "Sara"), ("Sara", "Sara"), ("MJ", "MJ"),
                         ("McCoy", "McCoy"), ("al-test", "Al-Test"), ("Sara.", "Sara"),
                         ("سارة", "سارة"), ("عبد الله", "عبد الله"), ("مُحمّد", "مُحمّد"),
                         ("\u200fسارة", "سارة"), ("S", ""), ("س", ""), ("Sara2", ""), ("123", ""),
                         ("Sara\U0001F338", ""), ("", ""), (False, "")):
        assert logic.paper_name(typed) == paper, (typed, logic.paper_name(typed))


def test_phrases_fit_the_label():
    # The Sports phrase (35 letters) lost its last word in the first version.
    for name, (ar, en) in PHRASES.items():
        assert logic.phrase_problems(name, ar, en) == [], name
    assert logic.phrase_problems("Pets", "ا" * 42, "a" * 42) == []
    long_ar, long_en = logic.phrase_problems("Pets", "ا" * 43, "a" * 43)
    assert "Pets" in long_ar and "Arabic" in long_ar and "English" in long_en
    assert logic.phrase_problems("Pets", False, None) == []


def test_label_names():
    # Only Arabic: the English line has no name.
    assert logic.label_names("سارة تجربة", False, True) == ("سارة تجربة", "")
    # Arabic with its Latin version: both.
    assert logic.label_names("سارة تجربة", "Sara Test", True) == ("سارة تجربة", "Sara Test")
    # Only Latin: the Arabic line has no name.
    assert logic.label_names("Sara Test", False, False) == ("", "Sara Test")
    # None.
    for empty in (False, None, "", "  "):
        assert logic.label_names(empty, empty, False) == ("", ""), empty
    # The contact many guests share: never a name, whatever it holds.
    assert logic.label_names("سارة تجربة", "Sara Test", True, shared=True) == ("", "")
    assert logic.label_names("Salla Guest Customer", False, False, shared=True) == ("", "")


def test_a_buyer_without_a_name_is_not_greeted():
    # "Salla customer <id>" is the name the connector gives to a buyer who has none.
    for name in ("Salla customer", "Salla customer 12345", " salla  customer 12345 "):
        assert logic.label_names(name, False, False) == ("", ""), name
        assert logic.label_names(name, "Salla customer 12345", False) == ("", ""), name
    # Only the start counts: these are names.
    for name in ("Salla Test", "Sara Salla customer"):
        assert logic.label_names(name, False, False) == ("", name), name


def test_greetings():
    def greetings(name, name_latin=False, shared=False):
        names = [mapping.first_name(n) for n in logic.label_names(
            name, name_latin, latin.has_arabic(name), shared=shared)]
        return tuple(logic.fill(TEXTS["greeting_name_" + lang], name=n) if n
                     else TEXTS["greeting_" + lang] for lang, n in zip(("ar", "en"), names))
    assert greetings("سارة تجربة", "Sara Test") == ("شكرًا لك، سارة", "Thank you, Sara")
    assert greetings("سارة تجربة") == ("شكرًا لك، سارة", "Thank you")
    assert greetings("Sara Test") == ("شكرًا لك", "Thank you, Sara")
    assert greetings("عبد الله تجربة", "Abdul Rahman Test") == (
        "شكرًا لك، عبد الله", "Thank you, Abdul Rahman")
    assert greetings(False) == ("شكرًا لك", "Thank you")
    assert greetings("Salla Guest Customer", shared=True) == ("شكرًا لك", "Thank you")
    assert greetings("Salla customer 12345") == ("شكرًا لك", "Thank you")


def test_print_problem():
    today = date(2027, 1, 4)
    # Through the whole printed last day, not after.
    assert logic.print_problem("created", today, False, today) == ""
    assert logic.print_problem("created", today + timedelta(days=9), False, today) == ""
    assert "expired" in logic.print_problem("created", today - timedelta(days=1), False, today)
    later = today + timedelta(days=9)
    assert "not created" in logic.print_problem("pending", later, False, today)
    assert "Salla" in logic.print_problem("failed", later, False, today)
    assert "cancelled" in logic.print_problem("cancelled", later, False, today)
    # An order without a record has no state and no date.
    for empty in (False, "", None):
        assert "no code" in logic.print_problem(empty, False, False, today)
    # A cancelled order never prints, whatever its code says.
    for state in ("created", "pending", "failed", "cancelled", False):
        assert "cancelled" in logic.print_problem(state, later, True, today), state


# ------------------------------------------------------------------ files of the module
def _records(rel):
    """[(model, {field: text or file})] of a data file."""
    return [(r.get("model"), {f.get("name"): f.get("file") or f.text for f in r.findall("field")})
            for r in ElementTree.parse(os.path.join(ROOT, rel)).iter("record")]


def test_loaded_categories_are_the_approved_ones():
    rows = {vals["name"]: vals for model, vals in _records("data/repurchase_category_data.xml")
            if model == "wk.repurchase.category"}
    assert set(rows) == set(CATEGORIES), sorted(rows)
    for name, vals in rows.items():
        assert logic.parse_prefixes(vals.get("sku_prefixes")) \
            == logic.parse_prefixes(CATEGORIES[name]), name
        assert (vals["phrase_ar"], vals["phrase_en"]) == PHRASES[name], name
        scene = "Home" if name == "Generic" else name
        assert vals["drawing"].endswith("/scene_%s.png" % scene.lower()), (name, vals["drawing"])
        with open(os.path.join(ADDONS, vals["drawing"]), "rb") as f:
            assert f.read(8) == b"\x89PNG\r\n\x1a\n", vals["drawing"]


def test_loaded_texts_are_the_approved_ones():
    rows = [vals for model, vals in _records("data/repurchase_text_data.xml")
            if model == "wk.repurchase.text"]
    assert len(rows) == 1
    assert set(rows[0]) == set(TEXTS), set(rows[0]) ^ set(TEXTS)
    for field, expected in TEXTS.items():
        assert rows[0][field] == expected, (field, ascii(rows[0][field]), ascii(expected))
    # The brand is always WAYAKIT (the domain is written in lower case).
    for copy in list(TEXTS.values()) + [p for pair in PHRASES.values() for p in pair]:
        assert not re.search(r"wayakit(?!\.sa)", copy.replace("WAYAKIT", ""), re.I), copy
        # Never a vowel mark on a final kaf ("your" for a man or a woman).
        assert not re.search("ك[\u064b-\u0652]+(?!\\w)", copy), copy


def test_label_fonts():
    # A missing file is skipped in silence: the label would print in the system font.
    names = re.findall(r'"(Cairo-\w+\.ttf)"', src("models/repurchase_coupon.py"))
    assert len(names) == 4, names
    for name in names:
        with open(os.path.join(ROOT, "static", "fonts", name), "rb") as f:
            font = f.read()
        assert font[:4] == b"\x00\x01\x00\x00", name
        # The code renames this family name inside each file, so that the weights do not mix.
        assert "Cairo".encode("utf-16-be") in font, name


def test_python_compiles_and_xml_parses():
    for folder, _dirs, files in os.walk(ROOT):
        for name in files:
            rel = os.path.relpath(os.path.join(folder, name), ROOT)
            if name.endswith(".py"):
                ast.parse(src(rel), rel)
            elif name.endswith(".xml"):
                ElementTree.parse(os.path.join(folder, name))
    manifest = ast.literal_eval(src("__manifest__.py"))
    for rel in manifest["data"]:
        assert os.path.exists(os.path.join(ROOT, rel)), rel
    assert "wayakit_shipping_labels" in manifest["depends"]


def test_installs_switched_off_and_read_only():
    backend = src("models/salla_backend.py")
    switch = backend[backend.index("rp_active = "):backend.index("rp_from = ")]
    assert "default=" not in switch and "groups=SECRET_GROUP" in switch
    for row in csv.DictReader(io.StringIO(src("security/ir.model.access.csv"))):
        rights = [row["perm_" + p] for p in ("read", "write", "create", "unlink")]
        if row["group_id:id"] != "base.group_system" or "coupon" in row["model_id:id"]:
            assert rights == ["1", "0", "0", "0"], row["id"]


def _functions(rel):
    return {node.name: node for node in ast.walk(ast.parse(src(rel)))
            if isinstance(node, ast.FunctionDef)}


def _calls(node):
    """(name of what is called, the call) for every call under `node`."""
    for call in ast.walk(node):
        if isinstance(call, ast.Call):
            func = call.func
            yield getattr(func, "attr", getattr(func, "id", "")), call


def test_the_code_never_reaches_the_log_or_the_chatter():
    told = {"debug", "info", "warning", "error", "exception", "message_post", "_ops_alert",
            "_salla_review_notify"}
    for rel in ("models/repurchase_coupon.py", "models/sale_order.py"):
        for name, call in _calls(ast.parse(src(rel))):
            if name not in told:
                continue
            for part in ast.walk(call):
                shown = getattr(part, "attr", getattr(part, "id", ""))
                assert shown not in ("code", "codes", "payload", "salla_terms"), (
                    rel, call.lineno)
                # A traceback can quote the code.
                assert not (isinstance(part, ast.keyword) and part.arg == "exc_info"), (
                    rel, call.lineno)
    # SQL that carries the code is never logged when it fails.
    queries = 0
    for name, call in _calls(ast.parse(src("models/repurchase_coupon.py"))):
        if name == "execute" and "wk_repurchase_coupon" in ast.unparse(call.args[0]):
            queries += 1
            options = {k.arg: ast.unparse(k.value) for k in call.keywords}
            assert options.get("log_exceptions") == "False", call.lineno
    assert queries >= 3, queries


def test_printing_never_calls_salla():
    functions = _functions("models/repurchase_coupon.py")
    for name in ("_action_print", "_label_data", "_label_assets"):
        called = {n for n, _call in _calls(functions[name])}
        assert not called & {"_request", "_salla_create", "_salla_update", "_salla_disable",
                             "_reserve_code", "_create_for_order", "create"}, (name, called)


def test_salla_is_called_only_when_the_store_is_allowed():
    functions = _functions("models/repurchase_coupon.py")
    for name, before in (("_cron_repurchase_codes", "_run_backend("),
                         ("_extend_for_review", "_salla_update(")):
        body = ast.unparse(functions[name])
        assert "_salla_store_allowed()" in body, name
        assert body.index("_salla_store_allowed()") < body.index(before), name


def test_numbers_searched_as_zero_are_never_empty():
    # Odoo 17 searches ("field", "=", 0) as `field = 0`: an empty (NULL) column is not found.
    # Without default=0 on `attempts` no order ever got a code, and nothing failed offline.
    model = src("models/repurchase_coupon.py")
    searched = set(re.findall(r"""\(["'](\w+)["'], ["']=["'], 0\)""",
                              model + src("views/repurchase_views.xml")))
    assert {"attempts", "salla_uses", "redeemed_amount"} <= searched, searched
    declared = {}
    for node in ast.walk(ast.parse(model)):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) \
                and ast.unparse(node.value.func).startswith("fields."):
            declared[node.targets[0].id] = {k.arg: ast.unparse(k.value)
                                            for k in node.value.keywords}
    for name in searched:
        # A stored compute always writes a number.
        assert "compute" in declared[name] or declared[name].get("default") in ("0", "0.0"), (
            "%s can be empty and is searched as 0" % name)


# ------------------------------------------------------------------ methods of the models, run
# alone with small stand-ins for Odoo. They prove the decision, not the database around it.
class Records(list):
    def filtered(self, keep):
        return Records(r for r in self if keep(r))

    def mapped(self, name):
        return [getattr(r, name) for r in self]


class Denied(Exception):
    pass


def _method(rel, name, **names):
    """The method as a plain function, without its decorators."""
    node = _functions(rel)[name]
    node.decorator_list = []
    space = dict({"logic": logic, "mapping": mapping, "_": lambda text: text}, **names)
    exec(compile(ast.Module([node], []), rel, "exec"), space)
    return space[name]


def test_a_review_extends_only_a_printed_code():
    method = _method("models/sale_order.py", "_rp_review_coupon")

    def extends(state="created", printed_at=datetime(2026, 12, 21), extra_days=3, attempted=False):
        order = SimpleNamespace(
            ensure_one=lambda: None, env={"wk.repurchase.coupon": Records()},
            salla_backend_id=SimpleNamespace(rp_review_extra_days=extra_days),
            salla_review_coupon_attempted=attempted,
            repurchase_coupon_id=Records([SimpleNamespace(state=state, printed_at=printed_at)]))
        order.sudo = lambda: order
        return bool(method(order))
    assert extends()
    # Otherwise the review earns the 10% coupon, as on an order without a code.
    assert not extends(printed_at=False)                # the customer never saw the code
    for state in ("pending", "failed", "cancelled"):
        assert not extends(state=state), state
    assert not extends(extra_days=0)
    assert not extends(attempted=True)                  # its 10% coupon is already on its way


def test_a_code_used_in_a_cancelled_order_is_free_again():
    method = _method("models/repurchase_coupon.py", "_is_redeemed")
    for sale, expected in ((None, False), (SimpleNamespace(state="sale"), True),
                           (SimpleNamespace(state="draft"), True),
                           (SimpleNamespace(state="cancel"), False)):
        assert method(SimpleNamespace(redeemed_order_id=sale)) is expected, sale


def test_only_boxes_still_here_get_a_code():
    asked = []

    def search(domain, **_options):
        asked.extend(domain)
        return SimpleNamespace(sale_id="orders")
    method = _method("models/repurchase_coupon.py", "_orders_without_code",
                     CANCEL_STATUSES=list(mapping.CANCEL_STATUSES), RUN_BATCH=30)
    env = {"stock.picking": SimpleNamespace(search=search)}
    assert method(SimpleNamespace(env=env), SimpleNamespace(id=1, rp_from=None)) == "orders"
    states = [leaf for leaf in asked if leaf[0] == "state"]
    assert len(states) == 1 and states[0][1] == "not in", states
    # WH/OUT done (the box left) or cancelled: no code. Any open one: code.
    assert {"done", "cancel"} == set(states[0][2]), states
    assert ("picking_type_code", "=", "outgoing") in asked and ("return_id", "=", False) in asked
    assert ("sale_id.salla_delivery_method", "!=", "pickup") in asked


def test_retry_is_for_administrators_and_keeps_the_code():
    method = _method("models/repurchase_coupon.py", "action_retry", SECRET_GROUP="admin",
                     AccessError=Denied, CRON_XMLID="cron")
    written, woken = [], []

    class Coupons(Records):
        env = None

        def sudo(self):
            return self

        def filtered(self, keep):
            return Coupons(Records.filtered(self, keep))

        def write(self, vals):
            written.append((self.mapped("state"), vals))

    def retry(admin):
        coupons = Coupons(SimpleNamespace(state=s) for s in ("failed", "created", "cancelled"))
        cron = SimpleNamespace(_trigger=lambda: woken.append(1))
        cron.sudo = lambda: cron
        coupons.env = SimpleNamespace(user=SimpleNamespace(has_group=lambda group: admin),
                                      ref=lambda xmlid: cron)
        method(coupons)
    try:
        retry(admin=False)
        raise AssertionError("a normal user can retry")
    except Denied:
        assert not written and not woken
    retry(admin=True)
    (states, vals), = written
    assert states == ["failed"] and woken, (states, woken)
    assert vals["state"] == "pending" and vals["attempts"] == 0 and vals["next_try"] is False
    # `attempted` and `code` stay: that is what makes the next run look the same code up.
    assert not {"code", "attempted", "salla_coupon_id", "expiry"} & set(vals), vals
    button = src("views/repurchase_views.xml")
    button = button[button.index('name="action_retry"'):]
    assert 'groups="base.group_system"' in button[:button.index("/>")]


class SallaError(Exception):
    def __init__(self, message, http_status=None):
        super().__init__(message)
        self.http_status = http_status


TAKEN = SallaError('Salla 422 {"error": {"fields": {"code": ["taken"]}}}', 422)
DOWN, REFUSED = SallaError("down", 503), SallaError('422 {"error": {"fields": {"amount": []}}}', 422)
NOW = datetime(2026, 12, 29, 9, 0)


class Coupon:
    """A repurchase code with the real creation methods and a pretend store."""
    id, state, code, attempted, attempts, next_try, last_error = 1, "pending", "", False, 0, 0, ""
    order_id = SimpleNamespace(name="S00001")

    def __init__(self):
        silent = SimpleNamespace(info=lambda *a: None, warning=lambda *a: None)
        names = dict(UserError=SallaError, _logger=silent, _error_text=lambda e, code: str(e),
                     fields=SimpleNamespace(Datetime=SimpleNamespace(now=lambda: NOW)))
        for name in ("_salla_create", "_retry_or_give_up"):
            method = _method("models/repurchase_coupon.py", name, **names)
            setattr(self, name, lambda *a, _method=method: _method(self, *a))
        self.store, self.calls, self.answers, self.alerts = {}, [], [], []
        self.drawn = iter(("WK-FAKE2", "WK-TEST3", "WK-DEMO4"))
        self.backend_id = SimpleNamespace(_request=self.request)

    def ensure_one(self):
        pass

    def write(self, vals):
        self.__dict__.update(vals)

    def _new_terms(self):
        return {"type": "percentage"}

    def _reserve_code(self):
        self.code, self.attempted = next(self.drawn), True
        return self.code

    def _ops_alert(self, summary, _body):
        self.alerts.append(summary)

    def request(self, method, _path, params=None, payload=None, idempotent=True):
        """The next of `answers`: an error to raise, ("lost", error) = created but no answer,
        nothing left = it works."""
        self.calls.append(method)
        answer = self.answers.pop(0) if self.answers else None
        if isinstance(answer, SallaError):
            raise answer
        if method == "GET":
            found = [c for c in self.store.values() if c["code"] == params["keyword"]]
            return {"data": found}
        assert idempotent is False, "a repeated POST would create two coupons"
        assert payload["code"] == self.code and self.attempted, "sent before it was saved"
        coupon = {"id": 900 + len(self.store), "code": payload["code"]}
        self.store[coupon["id"]] = coupon
        if answer:
            raise answer[1]
        return {"data": coupon}


def test_salla_create_works_the_first_time():
    coupon = Coupon()
    assert not coupon._salla_create()
    assert (coupon.state, coupon.code, coupon.calls) == ("created", "WK-FAKE2", ["POST"])
    assert str(coupon.salla_coupon_id) == "900" and not coupon.alerts


def test_salla_create_lost_answer_never_makes_a_second_coupon():
    coupon = Coupon()
    coupon.answers = [("lost", SallaError("timeout"))]
    assert coupon._salla_create() is True                       # the run stops: store trouble
    assert (coupon.state, coupon.attempts) == ("pending", 1)
    coupon._salla_create()
    assert coupon.state == "created" and coupon.code == "WK-FAKE2"
    assert coupon.calls == ["POST", "GET"] and len(coupon.store) == 1, coupon.calls


def test_salla_create_store_down_then_retry_button():
    coupon, waits = Coupon(), []
    coupon.answers = [DOWN] * 4
    for _i in range(4):
        assert coupon.state == "pending" and not coupon.alerts
        assert coupon._salla_create() is True
        waits.append(coupon.next_try and (coupon.next_try - NOW).seconds // 60)
    assert waits == [5, 30, 120, False], waits
    assert coupon.state == "failed" and len(coupon.alerts) == 1, coupon.alerts
    # The Retry button puts it back: looked up first, then created with the SAME code.
    coupon.write({"state": "pending", "attempts": 0, "next_try": False})
    coupon.calls = []
    coupon._salla_create()
    assert (coupon.state, coupon.code, coupon.calls) == ("created", "WK-FAKE2", ["GET", "POST"])
    assert len(coupon.store) == 1


def test_salla_create_refused():
    coupon = Coupon()
    coupon.answers = [REFUSED]
    assert not coupon._salla_create()                           # the other orders go on
    assert coupon.state == "failed" and not coupon.next_try and len(coupon.alerts) == 1
    # Access lost is the store's problem: tried again, not failed at once.
    coupon = Coupon()
    coupon.answers = [SallaError("no access", 401)]
    assert coupon._salla_create() is True
    assert coupon.state == "pending" and coupon.next_try and not coupon.alerts


def test_salla_create_code_taken_by_another_coupon():
    # First time: Salla created nothing, so one new code.
    coupon = Coupon()
    coupon.answers = [TAKEN]
    coupon._salla_create()
    assert (coupon.state, coupon.code, coupon.calls) == ("created", "WK-TEST3", ["POST"] * 2)
    # Twice: a human looks, no third code.
    coupon = Coupon()
    coupon.answers = [TAKEN, TAKEN]
    coupon._salla_create()
    assert coupon.state == "failed" and coupon.calls == ["POST"] * 2 and len(coupon.alerts) == 1
    # On a retry the code may be ours: never replaced.
    coupon = Coupon()
    coupon.answers = [DOWN, None, TAKEN]
    coupon._salla_create()
    coupon._salla_create()
    assert coupon.state == "failed" and coupon.code == "WK-FAKE2", (coupon.state, coupon.calls)
    assert coupon.calls == ["POST", "GET", "POST"] and len(coupon.alerts) == 1


def test_a_failing_store_stops_the_run():
    method = _method("models/repurchase_coupon.py", "_each", threading=__import__("threading"),
                     _logger=SimpleNamespace(warning=lambda *a: None))
    rolled_back, done = [], []
    model = SimpleNamespace(_commit=lambda: None, env=SimpleNamespace(
        cr=SimpleNamespace(rollback=lambda: rolled_back.append(1))))

    def step(record):
        done.append(record.id)
        if record.id == 2:
            raise ValueError("this record only")
        return record.id == 3                                   # True = the store is failing
    records = [SimpleNamespace(id=i, _name="fake") for i in range(1, 6)]
    # A record that breaks does not stop the others; a store that fails does.
    assert method(model, records, step) is False
    assert done == [1, 2, 3] and len(rolled_back) == 1, (done, rolled_back)
    assert method(model, records[:2], step) is True


def test_link_redemption():
    method = _method("models/repurchase_coupon.py", "_link_redemption")

    def linked(order_id, *lines, used_by=None, used_state=None):
        """Id of the code linked to the new order `order_id`. Code 7 is WK-FAKE2 of order 1."""
        db = sqlite3.connect(":memory:")
        db.execute("CREATE TABLE sale_order (id INTEGER, state TEXT)")
        db.execute("CREATE TABLE wk_repurchase_coupon (id INTEGER, code TEXT, order_id INTEGER, "
                   "redeemed_order_id INTEGER)")
        db.executemany("INSERT INTO sale_order VALUES (?, ?)", [(1, "sale"), (order_id, "sale")])
        if used_by:
            db.execute("INSERT INTO sale_order VALUES (?, ?)", (used_by, used_state))
        db.executemany("INSERT INTO wk_repurchase_coupon VALUES (?, ?, ?, ?)",
                       [(7, "WK-FAKE2", 1, used_by), (8, "WK-TEST3", 4, None)])
        written, rows = [], []

        def execute(query, params, log_exceptions=True):
            assert log_exceptions is False
            codes, own = params
            query = query.replace("IN %s", "IN (%s)" % ",".join("?" * len(codes)))
            rows.append(db.execute(query.replace("%s", "?"), (*codes, own)).fetchone())

        class Env(dict):
            cr = SimpleNamespace(execute=execute, fetchone=lambda: rows[-1])
        model = SimpleNamespace(
            env=Env({"sale.order": SimpleNamespace(flush_model=lambda names: None)}),
            flush_model=lambda names: None,
            browse=lambda i: SimpleNamespace(write=lambda vals: written.append((i, vals))))
        method(model, SimpleNamespace(id=order_id, order_line=Records(
            SimpleNamespace(price_unit=price, name=name) for price, name in lines)))
        assert len(written) <= 1 and all(v == {"redeemed_order_id": order_id}
                                         for _i, v in written), written
        return written[0][0] if written else None
    product, discount = (100.0, "Product x 3"), (-45.0, "كوبون خصم WK-FAKE2")
    assert linked(20, product, discount) == 7
    # Used before: the first order that stands keeps it; a cancelled one gives it back.
    assert linked(20, product, discount, used_by=15, used_state="sale") is None
    assert linked(20, product, discount, used_by=15, used_state="draft") is None
    assert linked(20, product, discount, used_by=15, used_state="cancel") == 7
    # Never the order the code was printed for.
    assert linked(1, product, discount) is None
    # Only discounts: a product with the code in its name is not a redemption.
    assert linked(20, (45.0, "WK-FAKE2")) is None
    assert linked(20, product, (-30.0, "كوبون خصم WKFAKEFAKE")) is None
    assert linked(20, product, (-30.0, "WK-DEMO4")) is None         # not one of our codes
    assert linked(20, product) is None


def test_every_public_function_is_tested():
    public = [n for n in _functions("models/logic.py") if not n.startswith("_")]
    with open(os.path.abspath(__file__), encoding="utf-8") as f:
        tested = f.read()
    missing = [n for n in public if "logic.%s(" % n not in tested]
    assert public and not missing, missing


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = []
    for fn in tests:
        # Go on after a failure: one broken rule must not hide the state of the others.
        try:
            fn()
            print(fn.__name__, "OK")
        except Exception:  # noqa: BLE001
            failed.append(fn.__name__)
            print(fn.__name__, "FAILED")
            traceback.print_exc(file=sys.stdout)
    print("%d passed, %d failed%s" % (len(tests) - len(failed), len(failed),
                                      ": " + ", ".join(failed) if failed else ""))
    sys.exit(1 if failed else 0)
