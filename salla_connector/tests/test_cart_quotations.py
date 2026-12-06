"""Standalone self-check for the abandoned-cart quotation rules (no Odoo needed).

Run:  python3 salla_connector/tests/test_cart_quotations.py

v17.0.5.5.0: every open Salla abandoned cart owns a draft sale.order. The pure rules
live in models/mapping.py (section "cart quotations"); this file pins them.
Every customer value below is obviously fake.
"""
import copy
import os
import re
import sys
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "models"))
import mapping  # noqa: E402

BUYER_KEYS = {"ref", "name", "phone", "phone_state", "email", "city", "address",
              "address_missing", "receiver_phone", "receiver_email"}
FAKE_CHECKOUT = "https://example.com/fake-checkout/abc123"
FAKE_AVATAR = "https://cdn.example.com/fake-avatar.png"
NET_39 = 33.91304347826087      # 39.00 incl. 15 % VAT, as Salla computes the net
NET_19 = 16.52173913043478      # 19.00 incl. 15 % VAT


def _customer(**over):
    customer = {"id": 555, "name": "Test Name", "first_name": "Test", "last_name": "Name",
                "mobile": "500000000", "mobile_code": "+966",
                "email": " Test@Example.com ", "avatar": FAKE_AVATAR, "city": "Jeddah",
                "country": "Saudi Arabia"}
    customer.update(over)
    return customer


def _raw_cart(**over):
    cart = {"id": "3349936043826086954", "status": "new", "checkout_url": FAKE_CHECKOUT,
            "customer": _customer(), "items": []}
    cart.update(over)
    return cart


def _line(sku, qty, net, name=None, line_id=None):
    """A line in normalize_abandoned_cart()["lines"] shape."""
    return {"line_id": line_id or "l-" + sku, "salla_product_id": "p-" + sku, "sku": sku,
            "name": name or "Fake " + sku, "quantity": qty, "price_unit": net,
            "tax_percent": 15.0, "total": round(qty * net * 1.15, 2)}


LINES = [_line("TEST-SKU-4L", 2.0, NET_39), _line("TEST-SKU-REFILL", 3.0, NET_19),
         _line("TEST-UNKNOWN-9", 2.0, 10.0, name="Fake Unknown")]
KNOWN = {"TEST-SKU-4L": 101, "TEST-SKU-REFILL": 102}


# --- cart_buyer(cart) --------------------------------------------------------

def test_cart_buyer_registered_customer():
    got = mapping.cart_buyer(_raw_cart())
    assert got == {"ref": "555", "name": "Test Name", "phone": "+966500000000",
                   "phone_state": "ok", "email": "test@example.com", "city": "Jeddah",
                   "address": {}, "address_missing": False, "receiver_phone": "",
                   "receiver_email": ""}, got


def test_cart_buyer_same_shape_as_order_buyer():
    """The order import's _salla_partner reads exactly these keys."""
    got = mapping.cart_buyer(_raw_cart())
    assert set(got) == BUYER_KEYS, set(got) ^ BUYER_KEYS
    assert got == mapping.buyer({"customer": _customer()})


def test_cart_buyer_never_avatar_or_checkout():
    got = mapping.cart_buyer(_raw_cart())
    flat = repr(got)
    assert FAKE_CHECKOUT not in flat and FAKE_AVATAR not in flat and "fake-" not in flat
    # a cart has no address: never one built from the cart's own fields
    assert got["address"] == {} and got["address_missing"] is False


def test_cart_buyer_not_a_dict_or_no_customer():
    for junk in (None, "cart", 42, [], [_raw_cart()], True):
        assert mapping.cart_buyer(junk) is None, junk
    for customer in (None, [], "Test Name", 7, {}):
        got = mapping.cart_buyer(_raw_cart(customer=customer))
        assert got is not None and set(got) == BUYER_KEYS, (customer, got)
        assert (got["ref"], got["name"], got["phone"], got["email"], got["city"]) == (
            "", "", "", "", ""), (customer, got)
        assert got["address"] == {}
    no_key = _raw_cart()
    del no_key["customer"]
    assert mapping.cart_buyer(no_key)["ref"] == ""


def test_cart_buyer_phone_rules_like_orders():
    # int mobile, local 05 form, Arabic digits: all E.164 KSA
    for mobile, code in ((500000001, "+966"), ("0500000001", "+966"),
                         ("٥٠٠٠٠٠٠٠١", "+966"), ("500000001", "966")):
        got = mapping.cart_buyer(_raw_cart(customer=_customer(mobile=mobile, mobile_code=code)))
        assert got["phone"] == "+966500000001", (mobile, code, got["phone"])
        assert got["phone_state"] == "ok"
    # a non-KSA mobile is never written (same rule as the order import)
    got = mapping.cart_buyer(_raw_cart(customer=_customer(mobile="5512345678",
                                                          mobile_code="+52")))
    assert got["phone"] == "" and got["phone_state"] != "ok", got
    got = mapping.cart_buyer(_raw_cart(customer=_customer(mobile=None, mobile_code=None)))
    assert got["phone"] == "" and got["phone_state"] != "ok", got


def test_cart_buyer_email_cleaned_or_dropped():
    assert mapping.cart_buyer(_raw_cart(customer=_customer(email="  TEST@EXAMPLE.COM")))[
        "email"] == "test@example.com"
    for bad in ("", "not-an-email", None, 5):
        assert mapping.cart_buyer(_raw_cart(customer=_customer(email=bad)))["email"] == "", bad


def test_cart_buyer_keeps_guest_id():
    """The guest id is dropped by the Odoo layer (buyer_ref), not here."""
    got = mapping.cart_buyer(_raw_cart(customer=_customer(id=187661634)))
    assert got["ref"] == "187661634"
    assert mapping.buyer_ref(got["ref"], "187661634") == ""


def test_cart_buyer_does_not_mutate_input():
    cart = _raw_cart()
    before = copy.deepcopy(cart)
    mapping.cart_buyer(cart)
    assert cart == before


def test_normalize_abandoned_cart_still_pii_free():
    """cart_buyer reads PII; the stored cart still must not."""
    raw = _raw_cart(items=[{"id": 1, "product_id": 2, "sku": "TEST-A", "product_name": "A",
                            "quantity": 2, "amounts": {}}])
    flat = repr(mapping.normalize_abandoned_cart(raw))
    for pii in ("Test Name", "500000000", "test@example.com", "Test@Example.com",
                FAKE_CHECKOUT, FAKE_AVATAR):
        assert pii not in flat, pii


# --- cart_quotation_plan(lines, product_ids, price_digits=7) ---------------------

def test_plan_known_and_missing_multi_unit():
    """Never a per-unit rule with quantity 1: quantities 2 and 3, non-round nets."""
    plan = mapping.cart_quotation_plan(LINES, KNOWN)
    assert plan["products"] == [
        {"product_id": 101, "sku": "TEST-SKU-4L", "quantity": 2.0, "price_unit": 33.9130435},
        {"product_id": 102, "sku": "TEST-SKU-REFILL", "quantity": 3.0,
         "price_unit": 16.5217391},
    ], plan["products"]
    assert plan["missing"] == [{"sku": "TEST-UNKNOWN-9", "name": "Fake Unknown",
                                "quantity": 2.0, "price_unit": 10.0}], plan["missing"]
    assert re.fullmatch(r"[0-9a-f]{40}", plan["fingerprint"]), plan["fingerprint"]


def test_plan_price_is_per_unit_and_matches_salla_total():
    """price_unit x quantity x 1.15 gives back Salla's line total (39.00 x 2 = 78.00)."""
    plan = mapping.cart_quotation_plan(LINES, KNOWN)
    for line, expected in zip(plan["products"], (78.0, 57.0)):
        assert round(line["price_unit"] * line["quantity"] * 1.15, 2) == expected, line


def test_plan_price_digits():
    assert mapping.cart_quotation_plan([_line("TEST-A", 2.0, 33.91304347)],
                                       {"TEST-A": 1})["products"][0]["price_unit"] == 33.9130435
    assert mapping.cart_quotation_plan([_line("TEST-A", 2.0, 33.91304347)], {"TEST-A": 1},
                                       price_digits=2)["products"][0]["price_unit"] == 33.91
    assert mapping.cart_quotation_plan([_line("TEST-A", 2.0, 33.91304347)], {"TEST-A": 1},
                                       price_digits=4)["products"][0]["price_unit"] == 33.913
    assert mapping.PRICE_DIGITS == 7


def test_plan_quantity_rounded_and_zero_dropped():
    lines = [_line("TEST-A", 2.004, 10.0), _line("TEST-B", 0, 10.0), _line("TEST-C", -1, 10.0),
             dict(_line("TEST-D", 2, 10.0), quantity="2"),
             dict(_line("TEST-E", 2, 10.0), quantity=None)]
    plan = mapping.cart_quotation_plan(lines, {"TEST-A": 1, "TEST-B": 2, "TEST-C": 3,
                                               "TEST-D": 4, "TEST-E": 5})
    assert [(p["sku"], p["quantity"]) for p in plan["products"]] == [
        ("TEST-A", 2.0), ("TEST-D", 2.0)], plan
    assert plan["missing"] == []


def test_plan_empty_sku_and_unknown_sku_are_missing():
    lines = [dict(_line("x", 2.0, 5.0, name="No SKU item"), sku=""),
             dict(_line("x", 2.0, 5.0, name="Null SKU item"), sku=None),
             _line("TEST-NOT-IN-ODOO", 4.0, 7.5)]
    plan = mapping.cart_quotation_plan(lines, {"": 99, "TEST-OTHER": 1})
    assert plan["products"] == [], plan["products"]   # "" in product_ids never matches
    assert [(m["sku"], m["name"], m["quantity"]) for m in plan["missing"]] == [
        ("", "No SKU item", 2.0), ("", "Null SKU item", 2.0),
        ("TEST-NOT-IN-ODOO", "Fake TEST-NOT-IN-ODOO", 4.0)], plan["missing"]


def test_plan_garbage_lines_and_inputs():
    lines = [None, "line", 5, [], LINES[0]]
    plan = mapping.cart_quotation_plan(lines, KNOWN)
    assert [p["sku"] for p in plan["products"]] == ["TEST-SKU-4L"] and plan["missing"] == []
    for empty in (None, [], ()):
        got = mapping.cart_quotation_plan(empty, KNOWN)
        assert got["products"] == [] and got["missing"] == [], empty
    assert mapping.cart_quotation_plan(None, KNOWN)["fingerprint"] == \
        mapping.cart_quotation_plan([], None)["fingerprint"]
    # product_ids None: everything is missing, nothing crashes
    assert len(mapping.cart_quotation_plan(LINES, None)["missing"]) == 3


def test_plan_fingerprint_order_independent():
    a = mapping.cart_quotation_plan(LINES, KNOWN)
    b = mapping.cart_quotation_plan(list(reversed(LINES)), KNOWN)
    assert a["fingerprint"] == b["fingerprint"]
    # products/missing keep the cart order, though
    assert [p["sku"] for p in b["products"]] == ["TEST-SKU-REFILL", "TEST-SKU-4L"]


def test_plan_fingerprint_stable_across_reads():
    """Same cart read twice (float noise, ids as int) must not rewrite the quotation."""
    again = [dict(l, price_unit=l["price_unit"] + 1e-12, line_id=None) for l in LINES]
    assert mapping.cart_quotation_plan(again, KNOWN)["fingerprint"] == \
        mapping.cart_quotation_plan(LINES, KNOWN)["fingerprint"]
    # Salla's line/product ids and the VAT % are not part of what is quoted
    other_ids = [dict(l, line_id="zz", salla_product_id="yy", tax_percent=0.0) for l in LINES]
    assert mapping.cart_quotation_plan(other_ids, KNOWN)["fingerprint"] == \
        mapping.cart_quotation_plan(LINES, KNOWN)["fingerprint"]


def test_plan_fingerprint_changes_with_the_cart():
    base = mapping.cart_quotation_plan(LINES, KNOWN)["fingerprint"]
    changes = [
        [dict(LINES[0], quantity=3.0)] + LINES[1:],                       # qty 2 -> 3
        [dict(LINES[0], price_unit=NET_19)] + LINES[1:],                  # price
        LINES[:2] + [dict(LINES[2], quantity=4.0)],                       # missing qty
        LINES[:2] + [dict(LINES[2], name="Fake Renamed")],                # missing name
        LINES[:2] + [dict(LINES[2], sku="TEST-UNKNOWN-8")],               # missing sku
        LINES[:2],                                                        # line removed
        LINES + [_line("TEST-SKU-4L", 2.0, NET_39, line_id="dup")],       # line added
    ]
    for i, lines in enumerate(changes):
        assert mapping.cart_quotation_plan(lines, KNOWN)["fingerprint"] != base, i


def test_plan_fingerprint_changes_when_sku_becomes_known():
    before = mapping.cart_quotation_plan(LINES, KNOWN)
    after = mapping.cart_quotation_plan(LINES, dict(KNOWN, **{"TEST-UNKNOWN-9": 103}))
    assert after["fingerprint"] != before["fingerprint"]
    assert [p["sku"] for p in after["products"]][-1] == "TEST-UNKNOWN-9" and not after["missing"]
    # and when the same SKU maps to another Odoo product
    remapped = mapping.cart_quotation_plan(LINES, dict(KNOWN, **{"TEST-SKU-4L": 999}))
    assert remapped["fingerprint"] != before["fingerprint"]


def test_plan_does_not_mutate_inputs():
    lines, known = copy.deepcopy(LINES), dict(KNOWN)
    mapping.cart_quotation_plan(lines, known)
    assert lines == LINES and known == KNOWN


# --- cart_quotation_header(...) ---------------------------------------------------

WHEN = datetime(2026, 12, 5, 19, 3, 23)


def _header(**over):
    args = dict(cart_ref="3349936043826086954", company_id=1, warehouse_id=2, pricelist_id=3,
                user_id=4, date_order=WHEN)
    args.update(over)
    return mapping.cart_quotation_header(**args)


def test_header_values():
    assert _header() == {"company_id": 1, "warehouse_id": 2, "pricelist_id": 3, "user_id": 4,
                         "date_order": WHEN, "origin": "Salla cart 3349936043826086954",
                         "website_id": False, "cart_recovery_email_sent": True,
                         "salla_cart_quotation": True}


def test_header_website_always_present_and_false():
    """Website 2's abandoned-cart e-mail/WhatsApp campaigns pick draft orders of
    website 2: the key must be there (a default would otherwise fill it) and False."""
    for over in ({}, {"warehouse_id": None, "pricelist_id": None, "user_id": None}):
        got = _header(**over)
        assert "website_id" in got and got["website_id"] is False, got
        assert got["cart_recovery_email_sent"] is True and got["salla_cart_quotation"] is True


def test_header_never_salla_order_keys():
    assert set(mapping.CART_QUOTATION_FORBIDDEN_KEYS) >= {
        "salla_order_id", "salla_reference", "salla_backend_id", "client_order_ref",
        "salla_status"}
    for over in ({}, {"user_id": None}, {"cart_ref": None}):
        got = _header(**over)
        assert not set(got) & set(mapping.CART_QUOTATION_FORBIDDEN_KEYS), got


def test_header_empty_ids_become_false():
    got = _header(warehouse_id=None, pricelist_id=0, user_id=None)
    assert (got["warehouse_id"], got["pricelist_id"], got["user_id"]) == (False, False, False)


def test_header_origin_uses_clean_id():
    assert _header(cart_ref=3349936043826086954)["origin"] == "Salla cart 3349936043826086954"
    assert _header(cart_ref=" 77 ")["origin"] == "Salla cart 77"
    assert _header(cart_ref=None)["origin"] == "Salla cart "


# --- cart_quotation_step(sellable, quotation_state, made, reopened, parked=False) ---
# sellable = bool(cart_quotation_plan(...)["products"]): note lines for unknown SKUs
# alone do not make a cart sellable.

def test_step_no_quotation():
    assert mapping.cart_quotation_step(True, "", False, False) == "create"
    assert mapping.cart_quotation_step(True, "", False, True) == "create"
    assert mapping.cart_quotation_step(True, None, False, False) == "create"
    # nothing sellable (empty cart, or only SKUs unknown to Odoo): no quotation
    for made in (True, False):
        for reopened in (True, False):
            for parked in (True, False):
                assert mapping.cart_quotation_step(False, "", made, reopened, parked) == \
                    "none", (made, reopened, parked)
    # deleted by hand while the cart stayed listed: never recreated
    assert mapping.cart_quotation_step(True, "", True, False) == "none"
    assert mapping.cart_quotation_step(True, "", True, False, parked=True) == "none"


def test_step_all_unknown_skus_cart_gets_no_quotation():
    """End to end with the plan: a cart whose every SKU is unknown is not sellable."""
    unknown_only = [_line("TEST-UNKNOWN-1", 2.0, NET_39), _line("TEST-UNKNOWN-2", 3.0, NET_19)]
    plan = mapping.cart_quotation_plan(unknown_only, KNOWN)
    assert plan["products"] == [] and len(plan["missing"]) == 2
    assert mapping.cart_quotation_step(bool(plan["products"]), "", False, False) == "none"
    mixed = mapping.cart_quotation_plan(LINES, KNOWN)        # 2 known + 1 unknown
    assert mapping.cart_quotation_step(bool(mixed["products"]), "", False, False) == "create"


def test_step_draft():
    for made in (True, False):
        for reopened in (True, False):
            for parked in (True, False):
                assert mapping.cart_quotation_step(True, "draft", made, reopened, parked) == \
                    "update", (made, reopened, parked)
                # nothing sellable left: cancelled (parked), never deleted
                assert mapping.cart_quotation_step(False, "draft", made, reopened, parked) == \
                    "cancel", (made, reopened, parked)


def test_step_cancelled():
    # the cart came back (reopened) or the sync parked it: restored once sellable
    assert mapping.cart_quotation_step(True, "cancel", True, True) == "restore"
    assert mapping.cart_quotation_step(True, "cancel", False, True) == "restore"
    assert mapping.cart_quotation_step(True, "cancel", True, False, parked=True) == "restore"
    assert mapping.cart_quotation_step(True, "cancel", True, True, parked=True) == "restore"
    # still nothing sellable: stays cancelled
    for reopened, parked in ((True, False), (False, True), (True, True), (False, False)):
        assert mapping.cart_quotation_step(False, "cancel", True, reopened, parked) == \
            "none", (reopened, parked)
    # cancelled by hand while the cart stayed listed (not parked by the sync): left alone
    assert mapping.cart_quotation_step(True, "cancel", True, False) == "none"
    assert mapping.cart_quotation_step(True, "cancel", True, False, parked=False) == "none"


def test_step_park_and_restore_sequence():
    """Last known SKU swapped for an unknown one, then a known SKU comes back."""
    known_cart = [_line("TEST-SKU-4L", 2.0, NET_39)]
    swapped = [_line("TEST-UNKNOWN-9", 2.0, NET_39)]
    back = [_line("TEST-SKU-REFILL", 3.0, NET_19)]
    state, made, parked = "", False, False
    steps = []
    for lines in (known_cart, swapped, swapped, back, back):
        plan = mapping.cart_quotation_plan(lines, KNOWN)
        step = mapping.cart_quotation_step(bool(plan["products"]), state, made, False, parked)
        steps.append(step)
        # what the caller does with each step
        if step == "create":
            state, made, parked = "draft", True, False
        elif step == "cancel":
            state, parked = "cancel", True
        elif step == "restore":
            state, parked = "draft", False
    assert steps == ["create", "cancel", "none", "restore", "update"], steps


def test_step_sent_or_confirmed_never_touched():
    for state in ("sent", "sale", "done", "whatever"):
        for sellable in (True, False):
            for reopened in (True, False):
                for parked in (True, False):
                    for made in (True, False):
                        assert mapping.cart_quotation_step(
                            sellable, state, made, reopened, parked) == "none", (
                            state, sellable, reopened, parked, made)


# --- cart_gone_quotation_action(quotation_state, recovered) ----------------------

def test_gone_action_table():
    table = {("draft", True): "unlink", ("cancel", True): "unlink",
             ("draft", False): "cancel", ("cancel", False): "none",
             ("", True): "none", ("", False): "none", (None, True): "none",
             ("sent", True): "none", ("sent", False): "none",
             ("sale", True): "none", ("sale", False): "none", ("done", True): "none"}
    for (state, recovered), want in table.items():
        assert mapping.cart_gone_quotation_action(state, recovered) == want, (state, recovered)
    assert mapping.QUOTATION_OWNED_STATES == ("draft", "cancel")


def test_owned_states_consistent_between_rules():
    """Neither rule may ever touch a quotation outside the owned states."""
    for state in ("sent", "sale", "done"):
        assert state not in mapping.QUOTATION_OWNED_STATES
        assert mapping.cart_gone_quotation_action(state, True) == "none"
        assert mapping.cart_quotation_step(True, state, False, True) == "none"
        assert mapping.cart_quotation_step(False, state, False, True, parked=True) == "none"


if __name__ == "__main__":
    for fn in [# cart_buyer
               test_cart_buyer_registered_customer,
               test_cart_buyer_same_shape_as_order_buyer,
               test_cart_buyer_never_avatar_or_checkout,
               test_cart_buyer_not_a_dict_or_no_customer,
               test_cart_buyer_phone_rules_like_orders,
               test_cart_buyer_email_cleaned_or_dropped,
               test_cart_buyer_keeps_guest_id,
               test_cart_buyer_does_not_mutate_input,
               test_normalize_abandoned_cart_still_pii_free,
               # cart_quotation_plan
               test_plan_known_and_missing_multi_unit,
               test_plan_price_is_per_unit_and_matches_salla_total,
               test_plan_price_digits,
               test_plan_quantity_rounded_and_zero_dropped,
               test_plan_empty_sku_and_unknown_sku_are_missing,
               test_plan_garbage_lines_and_inputs,
               test_plan_fingerprint_order_independent,
               test_plan_fingerprint_stable_across_reads,
               test_plan_fingerprint_changes_with_the_cart,
               test_plan_fingerprint_changes_when_sku_becomes_known,
               test_plan_does_not_mutate_inputs,
               # cart_quotation_header
               test_header_values,
               test_header_website_always_present_and_false,
               test_header_never_salla_order_keys,
               test_header_empty_ids_become_false,
               test_header_origin_uses_clean_id,
               # cart_quotation_step
               test_step_no_quotation,
               test_step_all_unknown_skus_cart_gets_no_quotation,
               test_step_draft,
               test_step_cancelled,
               test_step_park_and_restore_sequence,
               test_step_sent_or_confirmed_never_touched,
               # cart_gone_quotation_action
               test_gone_action_table,
               test_owned_states_consistent_between_rules]:
        fn()
        print(fn.__name__, "OK")
    print("all passed")
