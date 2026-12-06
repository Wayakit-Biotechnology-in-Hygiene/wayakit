"""Standalone self-check for order attribution and abandoned carts (no Odoo needed).

Run:  python3 salla_connector/tests/test_attribution_carts.py

Fixtures follow the shapes seen in the production spike of 2026-12-06 (GET only), with
every value replaced by an obviously fake one: no real customer, mobile, e-mail, IP or
checkout link appears here.
"""
import copy
import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "models"))
import mapping  # noqa: E402

ATTR_KEYS = {"source", "utm_source", "utm_medium", "utm_campaign", "utm_term",
             "utm_content", "device"}
EMPTY_ATTR = {key: "" for key in ATTR_KEYS}

FAKE_IP = "203.0.113.77"                     # TEST-NET-3, never routable
FAKE_UA = "FakeAgent/9.9 (test-only)"

# Fake PII that must never leave normalize_abandoned_cart.
PII_NAME = "Test Name"
PII_FIRST = "Testfirst"
PII_LAST = "Testlast"
PII_MOBILE = "+966500000000"
PII_MOBILE_BARE = "500000000"
PII_EMAIL = "test@example.com"
PII_AVATAR = "https://cdn.example.com/fake-avatar.png"
PII_CHECKOUT = "https://example.com/fake-checkout/abc123"
PII_VALUES = (PII_NAME, PII_FIRST, PII_LAST, PII_MOBILE, PII_MOBILE_BARE, PII_EMAIL,
              PII_AVATAR, PII_CHECKOUT, "example.com", "fake-checkout", "fake-avatar")

CART_ID = "3349936043826086954"              # 19 digits: above 2**53, a float would corrupt it
CART_ID_INT = 3349936043826086954


def _order(**over):
    """A Meta-attributed order like 28/30 of the spike."""
    order = {
        "id": 1000000042,
        "reference_id": 99000042,
        "status": {"slug": "under_review", "name": "Under review"},
        "date": {"date": "2026-12-05 22:03:23.000000", "timezone_type": 3,
                 "timezone": "Asia/Riyadh"},
        "amounts": {"total": {"amount": 230.0, "currency": "SAR"}},
        "source": "store",
        "source_details": {
            "type": "direct",
            "value": None,
            "device": "mobile",
            "ip": FAKE_IP,
            "user-agent": FAKE_UA,
            "utm_source": "meta",
            "utm_medium": "paid",
            "utm_campaign": "white friday ksa 2026",
            "utm_term": "120249791744400027",
            "utm_content": "a0007 video s48 wayakit olor",
        },
        "campaign": {
            "source": "meta",
            "medium": "paid",
            "campaign": "white friday ksa 2026",
            "platforms": ["facebook", "instagram"],
        },
    }
    order.update(over)
    return order


def _item(item_id, product_id, sku, name, qty, net, tax_percent, total, discount=None):
    amounts = {
        "price_without_tax": {"amount": net, "currency": "SAR"},
        "tax": {"percent": tax_percent, "amount": {"amount": round(net * qty * 0.15, 2),
                                                   "currency": "SAR"}},
        "total": {"amount": total, "currency": "SAR"},
    }
    if discount is not None:
        amounts["total_discount"] = {"amount": discount, "currency": "SAR"}
    return {"id": item_id, "product_id": product_id, "sku": sku, "product_name": name,
            "quantity": qty, "amounts": amounts}


def _cart(**over):
    """A registered customer's cart: 2 items (qty 2 and 1, VAT 15 % and 0 %), a discount
    that is not 0, a reminder already sent, fake PII and a fake checkout link."""
    cart = {
        "id": CART_ID,
        "status": "reminder_sent",
        "total": {"amount": 153.4, "currency": "sar"},
        "subtotal": {"amount": 153.4, "currency": "sar"},
        "total_discount": {"amount": 15.34, "currency": "sar"},
        "currency": "sar",
        "age_in_minutes": 4321,
        "checkout_url": PII_CHECKOUT,
        "created_at": {"date": "2026-12-05 22:03:23.000000", "timezone_type": 3,
                       "timezone": "Asia/Riyadh"},
        "updated_at": {"date": "2026-12-06 01:30:00.000000", "timezone_type": 3,
                       "timezone": "Asia/Riyadh"},
        "customer": {
            "id": 555000111,
            "name": PII_NAME,
            "first_name": PII_FIRST,
            "last_name": PII_LAST,
            "mobile": PII_MOBILE_BARE,
            "mobile_code": "+966",
            "phone": PII_MOBILE,
            "email": PII_EMAIL,
            "avatar": PII_AVATAR,
            "city": "Jeddah",
            "country": "Saudi Arabia",
        },
        "reminder": {"status": "sent", "channel": "email,mobile", "cart_id": CART_ID_INT,
                     "customer_id": 555000111, "id": 77001,
                     "updated_at": {"date": "2026-12-06 00:00:00.000000",
                                    "timezone": "Asia/Riyadh"}},
        "channel": None,
        "store": [],
        "scope_status": 1,
        "coupon": None,
        "coupons": [],
        "coupon_discount": None,
        "total_after_discount": None,
        "items": [
            _item(880001, 1111222201, "TEST-SKU-4L", "Fake Cleaner 4 L", 2, 50.0, 15, 115.0,
                  discount=11.5),
            _item(880002, 1111222202, "TEST-SKU-REFILL", "Fake Refill", 1, 38.4, 0, 38.4),
        ],
    }
    cart.update(over)
    return cart


def _strings(value):
    """Every string inside value (dict values and keys, lists, tuples), recursively."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, inner in value.items():
            if isinstance(key, str):
                yield key
            yield from _strings(inner)
    elif isinstance(value, (list, tuple, set)):
        for inner in value:
            yield from _strings(inner)


def _assert_no_pii(result):
    found = list(_strings(result))
    for text in found:
        for pii in PII_VALUES:
            assert pii not in text, (pii, text)
    for key in ("checkout_url", "mobile", "email", "avatar", "first_name", "last_name",
                "phone", "customer_name"):
        assert key not in found, key


# --- order_attribution(order) -----------------------------------------------

def test_attribution_meta_order():
    got = mapping.order_attribution(_order())
    assert got == {
        "source": "store",
        "utm_source": "meta",
        "utm_medium": "paid",
        "utm_campaign": "white friday ksa 2026",
        "utm_term": "120249791744400027",
        "utm_content": "a0007 video s48 wayakit olor",
        "device": "mobile",
    }, got
    assert set(got) == ATTR_KEYS
    assert all(isinstance(v, str) for v in got.values())


def test_attribution_never_ip_or_user_agent():
    got = mapping.order_attribution(_order())
    for value in got.values():
        assert FAKE_IP not in value and FAKE_UA not in value, value
    assert not ({"ip", "user-agent", "user_agent"} & set(got))
    # Even if the only filled values are ip / user-agent, they never land anywhere.
    bare = _order(source_details={"ip": FAKE_IP, "user-agent": FAKE_UA}, campaign=None)
    got = mapping.order_attribution(bare)
    assert got == dict(EMPTY_ATTR, source="store"), got


def test_attribution_empty_utm_falls_back_to_campaign():
    details = dict(_order()["source_details"], utm_source="", utm_medium="",
                   utm_campaign="", utm_term="", utm_content="")
    order = _order(source="buy_now", source_details=dict(details, type="buy_now"),
                   campaign={"source": "meta", "medium": "paid",
                             "campaign": "launch her odor ksa 2026",
                             "platforms": ["facebook"]})
    got = mapping.order_attribution(order)
    assert got == {
        "source": "buy_now",
        "utm_source": "meta",
        "utm_medium": "paid",
        "utm_campaign": "launch her odor ksa 2026",
        "utm_term": "",
        "utm_content": "",
        "device": "mobile",
    }, got


def test_attribution_utm_wins_over_campaign():
    order = _order(campaign={"source": "snapchat", "medium": "organic",
                             "campaign": "other campaign"})
    got = mapping.order_attribution(order)
    assert (got["utm_source"], got["utm_medium"], got["utm_campaign"]) == (
        "meta", "paid", "white friday ksa 2026"), got
    # Mixed: only the empty ones fall back, field by field.
    details = dict(_order()["source_details"], utm_medium="")
    got = mapping.order_attribution(_order(source_details=details, campaign={
        "source": "snapchat", "medium": "story", "campaign": "other campaign"}))
    assert (got["utm_source"], got["utm_medium"], got["utm_campaign"]) == (
        "meta", "story", "white friday ksa 2026"), got


def test_attribution_term_and_content_never_from_campaign():
    details = dict(_order()["source_details"], utm_term="", utm_content="")
    got = mapping.order_attribution(_order(source_details=details, campaign={
        "source": "meta", "medium": "paid", "campaign": "x",
        "term": "should-not-appear", "content": "should-not-appear"}))
    assert got["utm_term"] == "" and got["utm_content"] == "", got


def test_attribution_no_utm_anywhere():
    """2/30 orders of the spike: empty UTM strings and no usable campaign."""
    details = {"type": "direct", "value": None, "device": "desktop", "ip": FAKE_IP,
               "user-agent": FAKE_UA, "utm_source": "", "utm_medium": "",
               "utm_campaign": "", "utm_term": "", "utm_content": ""}
    for campaign in (None, {}, {"source": "", "medium": "", "campaign": "", "platforms": []}):
        got = mapping.order_attribution(_order(source_details=details, campaign=campaign))
        assert got == dict(EMPTY_ATTR, source="store", device="desktop"), (campaign, got)
    # Keys missing altogether
    got = mapping.order_attribution({"id": 1, "source": "store"})
    assert got == dict(EMPTY_ATTR, source="store"), got


def test_attribution_numbers_become_text():
    details = dict(_order()["source_details"], utm_term=120249791744400027, utm_content=7)
    got = mapping.order_attribution(_order(source_details=details))
    assert got["utm_term"] == "120249791744400027", got       # int beyond 2**53, exact
    assert got["utm_content"] == "7", got


def test_attribution_whitespace_collapsed_and_stripped():
    details = dict(_order()["source_details"],
                   utm_campaign="  white   friday\tksa\n2026  ",
                   utm_content="\n a0007  video ",
                   utm_source="   ")                          # blank -> falls back
    got = mapping.order_attribution(_order(source=" store ", source_details=details,
                                           campaign={"source": " meta  ads ",
                                                     "medium": "paid", "campaign": "x"}))
    assert got["utm_campaign"] == "white friday ksa 2026", got
    assert got["utm_content"] == "a0007 video", got
    assert got["source"] == "store", got
    assert got["utm_source"] == "meta ads", got


def test_attribution_cut_to_128():
    long_value = "c" * 300
    details = dict(_order()["source_details"], utm_campaign=long_value,
                   utm_content=" " + "word " * 60)
    got = mapping.order_attribution(_order(source_details=details))
    assert got["utm_campaign"] == "c" * 128, len(got["utm_campaign"])
    assert len(got["utm_content"]) <= 128, len(got["utm_content"])
    assert got["utm_content"].startswith("word word"), got["utm_content"][:20]
    assert "  " not in got["utm_content"]
    for value in got.values():
        assert len(value) <= 128
    # exactly 128 is kept whole
    details = dict(_order()["source_details"], utm_term="t" * 128)
    assert mapping.order_attribution(_order(source_details=details))["utm_term"] == "t" * 128


def test_attribution_garbage_types():
    for junk in (None, "store", 42, [], [_order()], ("a", "b"), True):
        got = mapping.order_attribution(junk)
        assert got == EMPTY_ATTR, (junk, got)
    # Inner garbage: no crash, unusable values become ""
    for details in (None, "direct", [], 5, ["utm_source", "meta"]):
        got = mapping.order_attribution(_order(source_details=details))
        # campaign is still a dict: the three fallbacks fill in
        assert got == dict(EMPTY_ATTR, source="store", utm_source="meta", utm_medium="paid",
                           utm_campaign="white friday ksa 2026"), (details, got)
    for campaign in (None, "meta", [], 3, ["meta"]):
        details = dict(_order()["source_details"], utm_source="", utm_medium="",
                       utm_campaign="")
        got = mapping.order_attribution(_order(source_details=details, campaign=campaign))
        assert (got["utm_source"], got["utm_medium"], got["utm_campaign"]) == ("", "", ""), (
            campaign, got)
    weird = dict(_order()["source_details"], utm_source={"x": 1}, utm_medium=["paid"],
                 utm_campaign=None, device={"type": "mobile"}, utm_term=None)
    got = mapping.order_attribution(_order(source=["store"], source_details=weird, campaign={}))
    assert got == dict(EMPTY_ATTR, utm_content="a0007 video s48 wayakit olor"), got
    for value in got.values():
        assert isinstance(value, str)


def test_attribution_bools_are_not_text():
    details = dict(_order()["source_details"], utm_term=True, utm_content=False, device=True)
    got = mapping.order_attribution(_order(source_details=details))
    assert got["utm_term"] == "" and got["utm_content"] == "" and got["device"] == "", got


def test_attribution_floats_and_exported_keys():
    details = dict(_order()["source_details"], utm_term=1.5, utm_content=float("nan"),
                   device=float("inf"))
    got = mapping.order_attribution(_order(source_details=details))
    assert got["utm_term"] == "1.5", got
    assert got["utm_content"] == "" and got["device"] == "", got
    assert set(mapping.ATTRIBUTION_KEYS) == ATTR_KEYS


def test_attribution_does_not_mutate_input():
    order = _order()
    before = copy.deepcopy(order)
    mapping.order_attribution(order)
    mapping.normalize_order(order)
    assert order == before


def test_normalize_order_carries_attribution():
    for order in (_order(),
                  _order(source="buy_now", source_details={"type": "buy_now", "device": "mobile",
                                                           "utm_source": ""}),
                  _order(source_details=None, campaign=None),
                  {"id": 7}):
        norm = mapping.normalize_order(order)
        assert norm is not None
        assert norm["attribution"] == mapping.order_attribution(order), (order, norm)
    norm = mapping.normalize_order(_order())
    for value in norm["attribution"].values():
        assert FAKE_IP not in value and FAKE_UA not in value
    assert mapping.normalize_order(None) is None
    assert mapping.normalize_order({"source": "store"}) is None      # no id, still None


# --- normalize_abandoned_cart(cart) ------------------------------------------

def test_cart_full_shape():
    got = mapping.normalize_abandoned_cart(_cart())
    assert got is not None
    assert got["id"] == CART_ID, got["id"]
    assert got["status"] == "reminder_sent"
    assert got["reminder_status"] == "sent"
    assert got["reminder_channel"] == "email,mobile"
    assert got["total"] == 153.4 and got["subtotal"] == 153.4, (got["total"], got["subtotal"])
    assert got["discount"] == 15.34, got["discount"]
    assert got["currency"] == "SAR", got["currency"]
    # 22:03:23 Riyadh (UTC+3) -> 19:03:23 naive UTC, same rule as salla_date
    assert got["created_at"] == datetime(2026, 12, 5, 19, 3, 23), got["created_at"]
    assert got["created_at"].tzinfo is None
    # 01:30 Riyadh on the 6th is still the 5th in UTC
    assert got["updated_at"] == datetime(2026, 12, 5, 22, 30, 0), got["updated_at"]
    assert got["customer_ref"] == "555000111", got["customer_ref"]
    assert got["city"] == "Jeddah", got["city"]
    assert got["coupon_code"] == ""
    assert isinstance(got["id"], str) and isinstance(got["customer_ref"], str)


def test_cart_lines_multi_unit_and_tax():
    """Never a per-unit rule with quantity 1 only: qty 2 and qty 1, VAT 15 and 0."""
    lines = mapping.normalize_abandoned_cart(_cart())["lines"]
    assert len(lines) == 2, lines
    first, second = lines
    assert first == {"line_id": "880001", "salla_product_id": "1111222201",
                     "sku": "TEST-SKU-4L", "name": "Fake Cleaner 4 L", "quantity": 2.0,
                     "price_unit": 50.0, "tax_percent": 15.0, "total": 115.0}, first
    assert second == {"line_id": "880002", "salla_product_id": "1111222202",
                      "sku": "TEST-SKU-REFILL", "name": "Fake Refill", "quantity": 1.0,
                      "price_unit": 38.4, "tax_percent": 0.0, "total": 38.4}, second
    for line in lines:
        assert isinstance(line["quantity"], float)
        assert isinstance(line["tax_percent"], float)
        assert isinstance(line["line_id"], str) and isinstance(line["salla_product_id"], str)
    # price_unit is per unit, not the line amount: 2 x 50 net (+15 %) = 115
    assert round(first["quantity"] * first["price_unit"] * (1 + first["tax_percent"] / 100),
                 2) == first["total"]


def test_cart_tax_percent_as_string_or_int():
    cart = _cart(items=[
        _item(1, 11, "TEST-A", "A", 3, 10.0, "15", 34.5),
        _item(2, 12, "TEST-B", "B", 2, 20.0, 0, 40.0),
        _item(3, 13, "TEST-C", "C", 4, 5.0, "15.00", 23.0),
    ])
    lines = mapping.normalize_abandoned_cart(cart)["lines"]
    assert [l["tax_percent"] for l in lines] == [15.0, 0.0, 15.0], lines
    assert [l["quantity"] for l in lines] == [3.0, 2.0, 4.0], lines


def test_cart_id_19_digits_str_or_int():
    for raw in (CART_ID, CART_ID_INT, " %s " % CART_ID):
        got = mapping.normalize_abandoned_cart(_cart(id=raw))
        assert got["id"] == CART_ID, (raw, got["id"])
    assert str(CART_ID_INT) == CART_ID                  # fixture sanity
    assert int(float(CART_ID_INT)) != CART_ID_INT        # why a float must never be involved


def test_cart_none_without_id_or_not_dict():
    for junk in (None, "cart", 42, [], [_cart()], True):
        assert mapping.normalize_abandoned_cart(junk) is None, junk
    for missing in (None, "", "   ", "None", "null"):
        assert mapping.normalize_abandoned_cart(_cart(id=missing)) is None, missing
    no_id = _cart()
    del no_id["id"]
    assert mapping.normalize_abandoned_cart(no_id) is None


def test_cart_reminder_none():
    got = mapping.normalize_abandoned_cart(_cart(reminder=None, status="new"))
    assert got["reminder_status"] == "" and got["reminder_channel"] == "", got
    assert got["status"] == "new"
    for junk in ([], "sent", 1):
        got = mapping.normalize_abandoned_cart(_cart(reminder=junk))
        assert got["reminder_status"] == "" and got["reminder_channel"] == "", (junk, got)


def test_cart_all_spike_statuses():
    for status in ("new", "reminder_sent", "not_updated", "moved_to_store", "sending_error"):
        assert mapping.normalize_abandoned_cart(_cart(status=status))["status"] == status


def test_cart_discount_missing_is_zero_and_nonzero_kept():
    no_disc = _cart()
    del no_disc["total_discount"]
    assert mapping.normalize_abandoned_cart(no_disc)["discount"] == 0.0
    assert mapping.normalize_abandoned_cart(_cart(total_discount=None))["discount"] == 0.0
    got = mapping.normalize_abandoned_cart(_cart(total_discount={"amount": "1,015.34",
                                                                 "currency": "SAR"}))
    assert got["discount"] == 1015.34, got["discount"]
    assert isinstance(got["discount"], float)


def test_cart_coupon_variants():
    assert mapping.normalize_abandoned_cart(_cart(coupon=None, coupons=[]))["coupon_code"] == ""
    assert mapping.normalize_abandoned_cart(_cart(coupon=None, coupons=None))["coupon_code"] == ""
    got = mapping.normalize_abandoned_cart(_cart(coupon={"code": "TESTCODE10", "status": "active"},
                                                 coupons=[{"code": "OTHER"}]))
    assert got["coupon_code"] == "TESTCODE10", got["coupon_code"]
    got = mapping.normalize_abandoned_cart(_cart(coupon=None,
                                                 coupons=[{"code": "FIRSTTEST"},
                                                          {"code": "SECONDTEST"}]))
    assert got["coupon_code"] == "FIRSTTEST", got["coupon_code"]
    # coupon not a dict -> falls to coupons[]
    got = mapping.normalize_abandoned_cart(_cart(coupon=[], coupons=[{"code": "LISTTEST"}]))
    assert got["coupon_code"] == "LISTTEST", got["coupon_code"]
    # coupons[]: the first entry with a non-empty code wins, garbage entries skipped
    got = mapping.normalize_abandoned_cart(_cart(coupon=None, coupons=[
        None, "x", {"code": ""}, {"code": None}, {"code": "SECONDTEST"}, {"code": "THIRD"}]))
    assert got["coupon_code"] == "SECONDTEST", got["coupon_code"]
    # coupon IS a dict: its code is used even when empty (agreed with dev, no fallback)
    got = mapping.normalize_abandoned_cart(_cart(coupon={"code": "", "status": "x"},
                                                 coupons=[{"code": "IGNORED"}]))
    assert got["coupon_code"] == "", got["coupon_code"]
    for value in mapping.normalize_abandoned_cart(_cart(coupons="TESTCODE")).values():
        assert value != "TESTCODE"                       # a bare string is not a list


def test_cart_lines_skip_garbage_items():
    items = [None, "item", 5, [], _cart()["items"][0], {"id": 9, "product_id": 19,
                                                        "sku": "TEST-X", "product_name": "X",
                                                        "quantity": 2, "amounts": {}}]
    lines = mapping.normalize_abandoned_cart(_cart(items=items))["lines"]
    assert len(lines) == 2, lines
    assert lines[0]["sku"] == "TEST-SKU-4L" and lines[0]["quantity"] == 2.0
    assert lines[1]["sku"] == "TEST-X" and lines[1]["quantity"] == 2.0
    for items in (None, [], "x"):
        assert mapping.normalize_abandoned_cart(_cart(items=items))["lines"] == [], items


def test_cart_customer_missing_or_guest_shaped():
    for customer in (None, {}, [], "x"):
        got = mapping.normalize_abandoned_cart(_cart(customer=customer))
        assert got is not None
        assert got["customer_ref"] == "" and got["city"] == "", (customer, got)


def test_cart_no_pii_leaks():
    got = mapping.normalize_abandoned_cart(_cart())
    _assert_no_pii(got)
    # PII placed in odd spots: inside items, the reminder and at top level
    cart = _cart()
    cart["items"][0]["customer_email"] = PII_EMAIL
    cart["reminder"]["mobile"] = PII_MOBILE
    cart["name"] = PII_NAME
    cart["email"] = PII_EMAIL
    cart["mobile"] = PII_MOBILE
    cart["customer_name"] = PII_NAME
    _assert_no_pii(mapping.normalize_abandoned_cart(cart))


def test_cart_does_not_mutate_input():
    cart = _cart()
    before = copy.deepcopy(cart)
    mapping.normalize_abandoned_cart(cart)
    assert cart == before


def test_cart_money_missing_and_currency_fallback():
    cart = _cart()
    for key in ("total", "subtotal", "total_discount", "currency"):
        del cart[key]
    got = mapping.normalize_abandoned_cart(cart)
    assert (got["total"], got["subtotal"], got["discount"]) == (0.0, 0.0, 0.0), got
    assert got["currency"] == "", got["currency"]
    cart = _cart(total={"amount": "1,250.50", "currency": "sar"})
    del cart["currency"]
    got = mapping.normalize_abandoned_cart(cart)
    assert got["total"] == 1250.5 and got["currency"] == "SAR", got
    cart = _cart(total=99.0, subtotal={"amount": 99.0, "currency": "sar"})
    del cart["currency"]
    got = mapping.normalize_abandoned_cart(cart)
    assert got["total"] == 99.0 and got["currency"] == "SAR", got
    # a line with no amounts at all: zeros, quantity still read
    line = mapping.normalize_abandoned_cart(_cart(items=[{"id": 1, "product_id": 2,
                                                          "sku": "TEST-Z", "quantity": "2"}]))["lines"][0]
    assert (line["quantity"], line["price_unit"], line["tax_percent"], line["total"]) == (
        2.0, 0.0, 0.0, 0.0), line


def test_cart_dates_missing():
    got = mapping.normalize_abandoned_cart(_cart(created_at=None, updated_at="garbage"))
    assert got["created_at"] is None and got["updated_at"] is None, got
    got = mapping.normalize_abandoned_cart(
        _cart(created_at={"date": "2026-12-05 19:03:23.000000", "timezone": "UTC"}))
    assert got["created_at"] == datetime(2026, 12, 5, 19, 3, 23)


# --- carts_to_close(seen_ids, open_ids, complete) ----------------------------

def test_carts_to_close_complete():
    seen = {CART_ID, "3349936043826086955"}
    open_ids = {CART_ID, "3349936043826086955", "3349936043826086956", "100"}
    assert mapping.carts_to_close(seen, open_ids, True) == {"3349936043826086956", "100"}


def test_carts_to_close_incomplete_never_closes():
    """A page that failed mid-run must not mark every unseen cart as gone."""
    for seen in (set(), {CART_ID}, []):
        assert mapping.carts_to_close(seen, {CART_ID, "100", "200"}, False) == set()
    assert mapping.carts_to_close(set(), {"1", "2"}, False) == set()


def test_carts_to_close_int_vs_str():
    seen = [CART_ID_INT, 100]                      # ints from the API
    open_ids = ["3349936043826086954", "100", "200"]  # Char ids from Odoo
    assert mapping.carts_to_close(seen, open_ids, True) == {"200"}
    assert mapping.carts_to_close({"100"}, {100, 200}, True) == {"200"}


def test_carts_to_close_edges():
    assert mapping.carts_to_close(set(), set(), True) == set()
    assert mapping.carts_to_close({"1", "2"}, set(), True) == set()
    # empty but complete list: every open cart is gone
    assert mapping.carts_to_close(set(), {"1", "2"}, True) == {"1", "2"}
    # generators / lists accepted, inputs untouched
    seen, open_ids = ["1"], ["1", "2"]
    assert mapping.carts_to_close(iter(seen), iter(open_ids), True) == {"2"}
    assert seen == ["1"] and open_ids == ["1", "2"]
    # empty / None ids never come out; `complete` must be exactly True
    assert mapping.carts_to_close(set(), {"1", None, "", "None"}, True) == {"1"}
    for truthy in (1, "yes", [1], "True"):
        assert mapping.carts_to_close(set(), {"1", "2"}, truthy) == set(), truthy


# --- recovery_match(cart_created_at, gone_at, orders, grace_minutes=60) -------

CREATED = datetime(2026, 12, 5, 19, 3, 23)
GONE = datetime(2026, 12, 6, 7, 0, 0)


def test_recovery_match_earliest_in_window():
    orders = [("SO-LATE", GONE + timedelta(minutes=30)),
              ("SO-EARLY", CREATED + timedelta(hours=2)),
              ("SO-MID", CREATED + timedelta(hours=5))]
    assert mapping.recovery_match(CREATED, GONE, orders) == "SO-EARLY"
    assert mapping.recovery_match(CREATED, GONE, list(reversed(orders))) == "SO-EARLY"


def test_recovery_match_boundaries_inclusive():
    assert mapping.recovery_match(CREATED, GONE, [("SO-1", CREATED)]) == "SO-1"
    edge = GONE + timedelta(minutes=60)
    assert mapping.recovery_match(CREATED, GONE, [("SO-2", edge)]) == "SO-2"
    assert mapping.recovery_match(CREATED, GONE,
                                  [("SO-3", edge + timedelta(seconds=1))]) is None
    assert mapping.recovery_match(CREATED, GONE,
                                  [("SO-4", CREATED - timedelta(seconds=1))]) is None


def test_recovery_match_grace_parameter():
    late = GONE + timedelta(minutes=90)
    assert mapping.recovery_match(CREATED, GONE, [("SO-1", late)]) is None
    assert mapping.recovery_match(CREATED, GONE, [("SO-1", late)], grace_minutes=90) == "SO-1"
    assert mapping.recovery_match(CREATED, GONE, [("SO-1", GONE)], grace_minutes=0) == "SO-1"
    assert mapping.recovery_match(CREATED, GONE, [("SO-1", GONE + timedelta(seconds=1))],
                                  grace_minutes=0) is None


def test_recovery_match_none_bounds_and_empty():
    orders = [("SO-1", CREATED + timedelta(hours=1))]
    assert mapping.recovery_match(None, GONE, orders) is None
    assert mapping.recovery_match(CREATED, None, orders) is None
    assert mapping.recovery_match(None, None, orders) is None
    assert mapping.recovery_match(CREATED, GONE, []) is None
    assert mapping.recovery_match(CREATED, GONE, iter([])) is None


def test_recovery_match_skips_orders_without_date():
    orders = [("SO-NODATE", None), ("SO-OK", CREATED + timedelta(hours=3))]
    assert mapping.recovery_match(CREATED, GONE, orders) == "SO-OK"
    assert mapping.recovery_match(CREATED, GONE, [("SO-NODATE", None)]) is None


def test_recovery_match_order_before_cart_is_not_recovery():
    """A previous order of the same customer must not count as the cart's recovery."""
    orders = [("SO-PREVIOUS", CREATED - timedelta(days=3)),
              ("SO-RECOVERED", GONE - timedelta(minutes=10))]
    assert mapping.recovery_match(CREATED, GONE, orders) == "SO-RECOVERED"


def test_recovery_match_tie_and_id_type():
    same = CREATED + timedelta(hours=1)
    assert mapping.recovery_match(CREATED, GONE, [(12, same), (11, same)]) == 11
    assert mapping.recovery_match(CREATED, GONE, [(11, same), (12, same)]) == 11
    got = mapping.recovery_match(CREATED, GONE, [(42, same)])
    assert got == 42 and isinstance(got, int)            # returned as given, not str


# --- recovery_window_start(cart_created_at, last_seen_at, grace_minutes=60) ----

LAST_SEEN = datetime(2026, 12, 6, 5, 0, 0)     # last run that still listed the cart


def test_recovery_window_start_bounds():
    grace = timedelta(minutes=60)
    assert mapping.recovery_window_start(CREATED, LAST_SEEN) == LAST_SEEN - grace
    # last_seen - grace before the cart existed: the cart's creation wins
    early = CREATED + timedelta(minutes=10)
    assert mapping.recovery_window_start(CREATED, early) == CREATED
    assert mapping.recovery_window_start(CREATED, None) == CREATED
    assert mapping.recovery_window_start(None, LAST_SEEN) == LAST_SEEN - grace
    assert mapping.recovery_window_start(None, None) is None
    assert mapping.recovery_window_start(CREATED, LAST_SEEN, grace_minutes=0) == LAST_SEEN
    assert mapping.recovery_window_start(CREATED, LAST_SEEN, grace_minutes=120) == (
        LAST_SEEN - timedelta(minutes=120))


def test_recovery_not_before_last_seen():
    """A buy_now order placed while the cart was still listed did not empty it."""
    start = mapping.recovery_window_start(CREATED, LAST_SEEN)
    grace_edge = LAST_SEEN - timedelta(minutes=60)
    buy_now_while_listed = ("SO-BUYNOW", grace_edge - timedelta(seconds=1))
    assert mapping.recovery_match(start, GONE, [buy_now_while_listed]) is None
    # without the new lower bound it WOULD have matched (the bug the reviewer found)
    assert mapping.recovery_match(CREATED, GONE, [buy_now_while_listed]) == "SO-BUYNOW"
    # exactly last_seen - grace is still inside (inclusive)
    assert mapping.recovery_match(start, GONE, [("SO-EDGE", grace_edge)]) == "SO-EDGE"
    # earliest valid order wins over the earlier, excluded one
    orders = [buy_now_while_listed, ("SO-AFTER", LAST_SEEN + timedelta(minutes=5)),
              ("SO-LATER", GONE)]
    assert mapping.recovery_match(start, GONE, orders) == "SO-AFTER"
    # no last_seen: same as before
    assert mapping.recovery_match(mapping.recovery_window_start(CREATED, None), GONE,
                                  orders) == "SO-BUYNOW"
    assert mapping.recovery_match(mapping.recovery_window_start(None, None), GONE,
                                  orders) is None


# --- cart_listing_step(pagination, batch_len, page, read_count) ---------------

def _pag(total, current, total_pages, per_page=60, nxt=None):
    """Real production shape of the carts listing's pagination."""
    return {"count": min(per_page, max(total - (current - 1) * per_page, 0)),
            "total": total, "perPage": per_page, "currentPage": current,
            "totalPages": total_pages, "links": {"next": nxt} if nxt else {}}


def test_listing_step_prod_69_carts():
    """69 carts, 60 per page (the spike)."""
    assert mapping.cart_listing_step(_pag(69, 1, 2, nxt="page2"), 60, 1, 60) == (2, False)
    assert mapping.cart_listing_step(_pag(69, 2, 2), 9, 2, 69) == (None, True)
    # one cart fewer than announced on the last page: not provably complete
    assert mapping.cart_listing_step(_pag(69, 2, 2), 8, 2, 68) == (None, False)
    # more than announced (a cart added mid-run): complete
    assert mapping.cart_listing_step(_pag(69, 2, 2), 10, 2, 70) == (None, True)


def test_listing_step_single_page():
    assert mapping.cart_listing_step(_pag(12, 1, 1), 12, 1, 12) == (None, True)
    assert mapping.cart_listing_step(_pag(60, 1, 1), 60, 1, 60) == (None, True)
    assert mapping.cart_listing_step(_pag(12, 1, 1), 11, 1, 11) == (None, False)


def test_listing_step_empty_pages():
    assert mapping.cart_listing_step(_pag(0, 1, 0), 0, 1, 0) == (None, True)
    assert mapping.cart_listing_step({"total": 0}, 0, 1, 0) == (None, True)
    # empty page 1 although Salla says there are carts: never "no carts"
    assert mapping.cart_listing_step(_pag(5, 1, 1), 0, 1, 0) == (None, False)
    assert mapping.cart_listing_step({"currentPage": 1}, 0, 1, 0) == (None, False)
    # empty page 2 after 60 of 60 read
    assert mapping.cart_listing_step(_pag(60, 2, 1), 0, 2, 60) == (None, True)
    assert mapping.cart_listing_step(_pag(61, 2, 2), 0, 2, 60) == (None, False)


def test_listing_step_missing_or_unknown_pagination_is_incomplete():
    """Missing/unknown pagination is always incomplete, full page or short page."""
    for junk in (None, [], "x", 5, True):
        for batch in (60, 12, 0):
            assert mapping.cart_listing_step(junk, batch, 1, batch) == (None, False), (junk, batch)
    for unknown in ({}, {"foo": 1}, {"currentPage": 1}, {"currentPage": 1, "totalPages": 1},
                    {"total": None, "currentPage": 1}, {"total": "abc", "currentPage": 1},
                    {"total": -1, "currentPage": 1}):
        for batch in (60, 12):
            got = mapping.cart_listing_step(unknown, batch, 1, batch)
            assert got == (None, False), (unknown, batch, got)


def test_listing_step_wrong_page_served():
    """Salla serving page 1 again when asked for page 2 must not look like the end."""
    assert mapping.cart_listing_step(_pag(69, 1, 2, nxt="page2"), 60, 2, 120) == (None, False)
    assert mapping.cart_listing_step(_pag(69, 1, 1), 60, 2, 120) == (None, False)


def test_listing_step_total_as_text():
    pag = dict(_pag(69, 2, 2), total="69")
    assert mapping.cart_listing_step(pag, 9, 2, 69) == (None, True)


# --- cart_line_key(line) -----------------------------------------------------

def test_cart_line_key_stable_for_7_digit_price():
    """A net of 33.9130434 (39.00 incl. VAT) read again, or stored in Odoo with
    Product Price digits, must not look changed on every run."""
    api_line = {"line_id": "880001", "salla_product_id": "1111222201", "sku": "TEST-SKU-4L",
                "name": "Fake Cleaner 4 L", "quantity": 2.0, "price_unit": 33.9130434,
                "tax_percent": 15.0, "total": 78.0}
    stored = dict(api_line, line_id=880001, salla_product_id=1111222201,
                  price_unit=round(33.9130434, 7), quantity=round(2.0, 2), total=round(78.0, 2))
    assert mapping.cart_line_key(api_line) == mapping.cart_line_key(stored)
    float_noise = dict(api_line, price_unit=33.91304340000001, total=78.00000000001)
    assert mapping.cart_line_key(float_noise) == mapping.cart_line_key(api_line)
    assert mapping.cart_line_key(dict(api_line, price_unit=33.913)) == mapping.cart_line_key(api_line)
    # the key is built from a normalized cart and stays equal on a second read
    cart = _cart(items=[_item(880001, 1111222201, "TEST-SKU-4L", "Fake Cleaner 4 L", 2,
                              33.9130434, 15, 78.0)])
    first = [mapping.cart_line_key(l) for l in mapping.normalize_abandoned_cart(cart)["lines"]]
    again = [mapping.cart_line_key(l) for l in
             mapping.normalize_abandoned_cart(copy.deepcopy(cart))["lines"]]
    assert first == again == [mapping.cart_line_key(api_line)]


def test_cart_line_key_price_digits():
    """The model passes the "Product Price" precision: 7 on prod, 2 on a test DB.
    The stored side was rounded by Odoo to that precision; both must give one key."""
    line = {"line_id": "1", "sku": "TEST-A", "quantity": 3.0, "price_unit": 33.9130434,
            "tax_percent": 15.0, "total": 117.0}
    for digits in (7, 4, 2, 0):
        stored = dict(line, price_unit=round(33.9130434, digits))
        assert mapping.cart_line_key(stored, digits) == mapping.cart_line_key(line, digits), digits
    # never finer than 4 decimals, even with 7-digit precision
    assert mapping.cart_line_key(line, 7)[5] == 33.913
    assert mapping.cart_line_key(line, 2)[5] == 33.91
    assert mapping.cart_line_key(line) == mapping.cart_line_key(line, 4)       # default 4
    # with 2 digits a real price change is still seen
    assert mapping.cart_line_key(dict(line, price_unit=34.78), 2) != mapping.cart_line_key(line, 2)


def test_cart_line_key_detects_real_changes():
    base = {"line_id": "1", "salla_product_id": "2", "sku": "TEST-A", "name": "A",
            "quantity": 2.0, "price_unit": 33.9130434, "tax_percent": 15.0, "total": 78.0}
    key = mapping.cart_line_key(base)
    for change in ({"quantity": 3.0}, {"price_unit": 34.7826087}, {"tax_percent": 0.0},
                   {"total": 117.0}, {"sku": "TEST-B"}, {"line_id": "9"},
                   {"salla_product_id": "3"}, {"name": "B"}):
        assert mapping.cart_line_key(dict(base, **change)) != key, change


def test_cart_line_key_garbage_numbers():
    key = mapping.cart_line_key({"line_id": "1", "quantity": None, "price_unit": "abc",
                                 "tax_percent": float("nan"), "total": True})
    assert key[4:] == (0.0, 0.0, 0.0, 0.0), key
    assert mapping.cart_line_key({}) == ("", "", "", "", 0.0, 0.0, 0.0, 0.0)
    # money() reads Salla's text amounts too
    assert mapping.cart_line_key({"quantity": "2", "price_unit": "1,033.9130434"})[4:6] == (
        2.0, 1033.913)


# --- store_allowed(store_id, neutralized, allowed_ids) -----------------------

DEMO_STORE = "461067869"
REAL_STORE_FAKE = "999000111"          # stands in for a copied production store


def test_store_allowed_live_database_always():
    for store in (DEMO_STORE, REAL_STORE_FAKE, 461067869, "", None):
        for allowed in (None, "", DEMO_STORE):
            assert mapping.store_allowed(store, False, allowed) is True, (store, allowed)


def test_store_allowed_neutralized_needs_listing():
    # parameter missing or empty: nothing may call Salla from a staging copy
    for allowed in (None, "", "   ", ",", "None"):
        for store in (DEMO_STORE, REAL_STORE_FAKE):
            assert mapping.store_allowed(store, True, allowed) is False, (store, allowed)
    assert mapping.store_allowed(DEMO_STORE, True, DEMO_STORE) is True
    assert mapping.store_allowed(461067869, True, " 461067869 ") is True     # int store id
    assert mapping.store_allowed(REAL_STORE_FAKE, True, DEMO_STORE) is False
    for sep_list in ("123, 461067869", "123;461067869", "123 461067869", "123\n461067869"):
        assert mapping.store_allowed(DEMO_STORE, True, sep_list) is True, sep_list
        assert mapping.store_allowed(REAL_STORE_FAKE, True, sep_list) is False, sep_list


def test_store_allowed_no_substring_or_empty_store():
    # a raw substring check would let these through
    assert mapping.store_allowed("46106786", True, DEMO_STORE) is False
    assert mapping.store_allowed(DEMO_STORE, True, "4610678690") is False
    assert mapping.store_allowed("1", True, "461067869") is False
    for empty in ("", None, "   ", "None", "null"):
        assert mapping.store_allowed(empty, True, DEMO_STORE + ", ") is False, empty
        assert mapping.store_allowed(empty, True, "None") is False, empty


if __name__ == "__main__":
    for fn in [# order_attribution
               test_attribution_meta_order,
               test_attribution_never_ip_or_user_agent,
               test_attribution_empty_utm_falls_back_to_campaign,
               test_attribution_utm_wins_over_campaign,
               test_attribution_term_and_content_never_from_campaign,
               test_attribution_no_utm_anywhere,
               test_attribution_numbers_become_text,
               test_attribution_whitespace_collapsed_and_stripped,
               test_attribution_cut_to_128,
               test_attribution_garbage_types,
               test_attribution_bools_are_not_text,
               test_attribution_floats_and_exported_keys,
               test_attribution_does_not_mutate_input,
               test_normalize_order_carries_attribution,
               # normalize_abandoned_cart
               test_cart_full_shape,
               test_cart_lines_multi_unit_and_tax,
               test_cart_tax_percent_as_string_or_int,
               test_cart_id_19_digits_str_or_int,
               test_cart_none_without_id_or_not_dict,
               test_cart_reminder_none,
               test_cart_all_spike_statuses,
               test_cart_discount_missing_is_zero_and_nonzero_kept,
               test_cart_coupon_variants,
               test_cart_lines_skip_garbage_items,
               test_cart_customer_missing_or_guest_shaped,
               test_cart_no_pii_leaks,
               test_cart_does_not_mutate_input,
               test_cart_money_missing_and_currency_fallback,
               test_cart_dates_missing,
               # carts_to_close
               test_carts_to_close_complete,
               test_carts_to_close_incomplete_never_closes,
               test_carts_to_close_int_vs_str,
               test_carts_to_close_edges,
               # recovery_match
               test_recovery_match_earliest_in_window,
               test_recovery_match_boundaries_inclusive,
               test_recovery_match_grace_parameter,
               test_recovery_match_none_bounds_and_empty,
               test_recovery_match_skips_orders_without_date,
               test_recovery_match_order_before_cart_is_not_recovery,
               test_recovery_match_tie_and_id_type,
               # recovery_window_start (round 1: not before last_seen_at)
               test_recovery_window_start_bounds,
               test_recovery_not_before_last_seen,
               # cart_listing_step (round 1: completeness)
               test_listing_step_prod_69_carts,
               test_listing_step_single_page,
               test_listing_step_empty_pages,
               test_listing_step_missing_or_unknown_pagination_is_incomplete,
               test_listing_step_wrong_page_served,
               test_listing_step_total_as_text,
               # cart_line_key (round 1: stable price key)
               test_cart_line_key_stable_for_7_digit_price,
               test_cart_line_key_price_digits,
               test_cart_line_key_detects_real_changes,
               test_cart_line_key_garbage_numbers,
               # store_allowed (round 1: neutralized staging guard)
               test_store_allowed_live_database_always,
               test_store_allowed_neutralized_needs_listing,
               test_store_allowed_no_substring_or_empty_store]:
        fn()
        print(fn.__name__, "OK")
    print("all passed")
