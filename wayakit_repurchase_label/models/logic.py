"""Pure rules of the repurchase labels (no Odoo import: tests/test_logic.py runs them
standalone)."""
import re
import secrets
import unicodedata
from datetime import timedelta

# "WK-" + 5 characters. The review coupons are "WK" + 8 without a hyphen, so the two kinds
# are never confused when a code is read back from an order.
CODE_PREFIX = "WK-"
CODE_LENGTH = 5
# Any letter or digit, not only our alphabet: the database decides if a match is ours.
CODE_RE = re.compile(r"(?<![A-Z0-9])WK-[A-Z0-9]{5}(?![A-Z0-9])")
# Salla gets the last day + 1: whether it counts the last day in full is UNVERIFIED, and
# the customer must be able to use the code through the whole printed day.
SALLA_EXTRA_DAYS = 1


def text(value):
    if value is None or value is False:
        return ""
    return " ".join(str(value).split())


# ------------------------------------------------------------------ code
def new_code(alphabet, choice=None):
    """"WK-7F3K9". `choice` injectable for tests; secrets by default so a code cannot be
    guessed from earlier ones."""
    pick = choice or secrets.choice
    return CODE_PREFIX + "".join(pick(alphabet) for _i in range(CODE_LENGTH))


def find_codes(names):
    """Codes written in these texts (the discount line's title), in order, no repeats."""
    found = []
    for name in names:
        for code in CODE_RE.findall(text(name).upper()):
            if code not in found:
                found.append(code)
    return found


# ------------------------------------------------------------------ category
def parse_prefixes(value):
    """"fp-pet, FP-AUT" -> ["FP-PET", "FP-AUT"]."""
    out = []
    for part in text(value).upper().split(","):
        part = part.strip()
        if part and part not in out:
            out.append(part)
    return out


def prefix_problems(categories, need_generic=False):
    """Why these active categories [(name, sku_prefixes)] cannot work together, [] if
    fine: a prefix in two of them, or more than one without prefixes (the generic one)."""
    problems, owner, generic = [], {}, []
    for name, value in categories:
        prefixes = parse_prefixes(value)
        if not prefixes:
            generic.append(name)
        for prefix in prefixes:
            if prefix in owner:
                problems.append("The SKU prefix %s is in two categories: %s and %s." % (
                    prefix, owner[prefix], name))
            owner.setdefault(prefix, name)
    if len(generic) > 1:
        problems.append("Only one category can have no SKU prefixes (the generic one): %s."
                        % ", ".join(generic))
    if need_generic and not generic:
        problems.append("One active category without SKU prefixes is required: it is used "
                        "when no product matches.")
    return problems


def category_of(sku, prefixes):
    """Category key of a SKU, None if no prefix matches. `prefixes` = {prefix: key}; the
    longest match wins (FP-HOM-035 is Babies although FP-HOM is Home)."""
    sku = text(sku).upper()
    found = [p for p in prefixes if sku.startswith(p)]
    return prefixes[max(found, key=len)] if found else None


def most_bought(lines, prefixes, choice=None):
    """Category key with the most units in `lines` [(sku, quantity)], None if none has a
    category. A tie is drawn at random (Mafer, 2026-12-29); `choice` injectable for tests."""
    units = {}
    for sku, qty in lines:
        key = category_of(sku, prefixes)
        if key is None or not qty or qty <= 0:
            continue
        units[key] = units.get(key, 0) + qty
    if not units:
        return None
    # Rounded: units of measure leave 2.9999999 next to 3.0.
    best = round(max(units.values()), 4)
    tied = [key for key, qty in units.items() if round(qty, 4) == best]
    return tied[0] if len(tied) == 1 else (choice or secrets.choice)(tied)


# ------------------------------------------------------------------ dates
def expiry_date(order_date, today, base, delivery_days, valid_days):
    """Last day of the code, the one printed. The order date is day 0; the delivery days
    count only when the base is "delivery". Never before tomorrow: Salla refuses it."""
    days = valid_days + (delivery_days if base == "delivery" else 0)
    return max(order_date + timedelta(days=days), today + timedelta(days=1))


def salla_expiry(last_day):
    return last_day + timedelta(days=SALLA_EXTRA_DAYS)


def extension(expiry, review_date, today, extra_days, extended=None, redeemed=False):
    """What a review does to an order's code: the new last day (a date), or why it stays as
    it is (a text). `expiry` = the printed date, `extended` = the date an earlier review
    already gave. The day the review was written decides, not the day it is processed."""
    if extended:
        return "code already extended by a review"
    if redeemed:
        return "code already used, nothing to extend"
    if extra_days < 1:
        return "no extra days for reviews"
    if review_date > expiry:
        return "review left after the code expired"
    new = expiry + timedelta(days=extra_days)
    return new if new >= today else "extension window is over"


# ------------------------------------------------------------------ Salla
def parse_ids(value):
    """"12, 34, x" -> ([12, 34], ["x"]): the ids and what is not one."""
    ids, bad = [], []
    for part in text(value).split(","):
        part = part.strip()
        if part.isdecimal():
            ids.append(int(part))
        elif part:
            bad.append(part)
    return ids, bad


def coupon_extras(with_offers, exclude_sale_products, category_ids, max_amount):
    """What our coupon adds to mapping.coupon_payload. maximum_amount goes only when set:
    Salla takes a percentage coupon without it (demo store)."""
    extras = {
        # Without it the code is refused on an order that already has an offer.
        "is_apply_with_offer": bool(with_offers),
        "exclude_sale_products": bool(exclude_sale_products),
        "list_exclude_categories": list(category_ids),
    }
    # Rounded before the check: 0.004 would reach Salla as a cap of 0.
    cap = round(max_amount or 0, 2)
    if cap > 0:
        extras["maximum_amount"] = cap
    return extras


def store_trouble(http_status):
    """True when the error is the store's (no answer, busy, down, access lost), not this
    coupon's: the other coupons would fail too, and it is worth trying again."""
    try:
        code = int(http_status)
    except (TypeError, ValueError):
        return True
    return code >= 500 or code in (401, 403, 408, 425, 429)


def usage_count(response):
    """Times used, from GET /coupons/statistics/{id}; None if unreadable. The field name
    is UNVERIFIED (no real answer seen yet): the caller logs the keys it got instead."""
    data = response.get("data") if isinstance(response, dict) else None
    if isinstance(data, dict) and isinstance(data.get("statistics"), dict):
        data = data["statistics"]
    value = data.get("num_of_usage") if isinstance(data, dict) else None
    try:
        return max(int(value), 0)
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------ settings
def config_problems(active, date_from, percent, valid_days, delivery_days,
                    review_extra_days, max_amount, category_ids, shop_url):
    """Why the backend's settings cannot be saved, [] if fine."""
    problems = []
    if not 0 < percent <= 100:
        problems.append("Discount % must be more than 0 and at most 100.")
    if valid_days < 1:
        problems.append("Valid Days must be at least 1.")
    if delivery_days < 0:
        problems.append("Delivery Days cannot be negative.")
    if review_extra_days < 0:
        problems.append("Extra Days for a Review cannot be negative (0 = no extension).")
    if max_amount < 0:
        problems.append("Maximum Discount cannot be negative (0 = no maximum).")
    ids, bad = parse_ids(category_ids)
    if bad:
        problems.append("Excluded Salla Categories must be category numbers separated by "
                        "commas: %s." % ", ".join(bad))
    if active:
        if not date_from:
            problems.append("Orders From is required while Repurchase Labels is on: older "
                            "orders get no code.")
        if not ids and not bad:
            problems.append("At least one Excluded Salla Category is required while "
                            "Repurchase Labels is on: without it the code also discounts "
                            "WAYAPASS and kits.")
        if not text(shop_url).lower().startswith(("https://", "http://")):
            problems.append("Store URL (Review Rewards page) is required while Repurchase "
                            "Labels is on: the label's QR opens it.")
    return problems


def copy_problems(records):
    """What is still empty on the label. `records` = [(name, {field label: value})]."""
    problems = []
    for name, values in records:
        empty = [label for label, value in values.items() if not text(value)]
        if empty:
            problems.append("%s: fill in %s." % (name, ", ".join(empty)))
    return problems


# ------------------------------------------------------------------ label
def fill(template, **values):
    """"Thank you, {name}" + name -> "Thank you, Sara". replace, not format: a stray brace
    typed in the text must not break the print."""
    out = template or ""
    for key, value in values.items():
        out = out.replace("{%s}" % key, value)
    return out


def print_marks(value):
    """Arabic text as wkhtmltopdf can draw it: the shadda goes before the vowel of the same
    letter. Same word and same look; the other order (the one keyboards and Unicode
    normalization give) prints the next letters on top of this one with Cairo."""
    return re.sub("([\u064b-\u0650\u0652])\u0651", "\u0651\\1", value or "")


# Letters that fit on the label at the smallest size of report/repurchase_label.xml.
PHRASE_MAX = {"Arabic": 42, "English": 42}


def phrase_problems(name, phrase_ar, phrase_en):
    """Phrases of a category the label would cut in silence. -> [message]"""
    return ["%s: the %s phrase has %s characters, the label fits %s." % (
                name, language, len(value), PHRASE_MAX[language])
            for language, value in (("Arabic", text(phrase_ar)), ("English", text(phrase_en)))
            if len(value) > PHRASE_MAX[language]]


def label_names(name, name_latin, is_arabic, shared=False):
    """(name for the Arabic greeting, name for the English one), "" where there is none.
    `shared` = the contact many guest buyers share: never its name."""
    name, name_latin = text(name), text(name_latin)
    # "Salla customer 123" is what the connector calls a buyer without a name.
    if shared or name.lower().startswith("salla customer"):
        return "", ""
    return (name if is_arabic else ""), (name_latin or ("" if is_arabic else name))


def paper_name(first):
    """A first name as buyers type it -> as it goes on paper: "sara" -> "Sara". "" for what
    is not a name (one letter, digits, emoji): "Thank you" alone reads better."""
    name = "".join(c for c in text(first) if unicodedata.category(c) != "Cf").strip(" .,-_")
    if len(name) < 2 or not all(c.isalpha() or unicodedata.combining(c) or c in " '\u2019-"
                                for c in name):
        return ""
    return name.title() if name.islower() or (name.isupper() and len(name) > 2) else name


def print_problem(state, expiry, order_cancelled, today):
    """Why an order's label cannot be printed, "" if it can. `state` empty = no code.
    `expiry` = the printed date: the paper would show a date already past."""
    if order_cancelled or state == "cancelled":
        return "order cancelled"
    if not state:
        return "no code for this order"
    if state == "pending":
        return "code not created in Salla yet"
    if state == "failed":
        return "code not confirmed by Salla"
    if expiry < today:
        return "code expired"
    return ""
