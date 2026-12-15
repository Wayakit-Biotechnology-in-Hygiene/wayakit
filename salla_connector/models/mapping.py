"""Pure Salla->Odoo mapping helpers.

No Odoo imports on purpose so the parsing / signature / token rules are testable
standalone (same pattern as trendyol_connector):
    python salla_connector/tests/test_mapping.py

Every Salla field name below is taken from docs.salla.dev and is UNVERIFIED against a
real payload. The Trendyol connector got three of those wrong (shipmentPackageId,
lineId, lineUnitPrice), so each reader is tolerant and the controller logs the
structure of the first real webhooks. Fix the names here, once, when a payload
disagrees.
"""
import csv
import hashlib
import hmac
import html
import io
import json
import math
import posixpath
import re
import secrets
import zipfile
import zlib
from urllib.parse import urlsplit
from xml.etree import ElementTree
from email.utils import parsedate_to_datetime
from datetime import date, datetime, timedelta, timezone

AUTHORIZE_EVENT = "app.store.authorize"
# Both spellings appear in Salla's docs depending on the page; either one means the
# tokens we hold are dead.
REVOKE_EVENTS = {"app.uninstalled", "app.store.revoke"}

# Keys whose VALUE must never reach a log line. Matched as a substring of the
# lowercased key so access_token / refresh_token / client_secret are all caught.
_SENSITIVE_KEY_PARTS = ("token", "secret", "password", "authorization", "api_key")
# Customer PII (confidential under Wayakit policy), masked the same way. Substrings
# catch customer_email / shipping_address / mobile_code. "name"/"city"/"location" are
# exact matches only: as substrings they would mask half the payload. That also masks
# a product's "name" — acceptable, the log is for checking field NAMES, not values.
_PII_KEY_PARTS = ("first_name", "last_name", "full_name", "email", "mobile", "phone",
                  "address", "street", "postal", "zip", "latitude", "longitude",
                  "national", "district", "block", "building",
                  # F2b: Saudi national address parts of Salla's ship_to (docs, unverified)
                  "additional_number", "geo", "coordinate", "short_code")
# ip / user agent identify the customer's device (source_details on real orders). Exact
# keys only: "ip" as a substring would mask "shipping", "description", "zip"...
# lat/lng/lon too: as substrings they would hit "translation", "template", "long_desc".
_PII_KEYS = {"name", "city", "location", "ip", "user-agent", "user_agent", "useragent",
             "lat", "lng", "lon"}
# Free text the customer types (order notes, gift messages) routinely carries a phone
# number or an address: masked as a substring so customer_note / notes are caught too.
# "content": the text of a review (review.added, GET /reviews), typed by the customer.
_FREE_TEXT_KEY_PARTS = ("note", "comment", "message", "gift", "content")
# Payment/attachment data: bank transfer receipts, IBANs, avatar and signed file URLs
# (a signed URL is a credential to the file it points at).
_PAYMENT_KEY_PARTS = ("receipt", "avatar", "iban", "account", "url")

# OAuth credentials (client_secret, refresh token, Bearer) are only ever sent to these.
# A backend pointed anywhere else would hand them to whoever runs that host.
# Exact hosts, no wildcard: a *.salla.dev rule would trust any subdomain Salla (or a
# dangling DNS record) ever exposes.
_SALLA_HOSTS = {"api.salla.dev", "accounts.salla.sa"}
# Whole netloc, after lowercasing: plain host chars and an optional :443. Anything else
# (backslash, %, @, unicode) is how URL parsers disagree on what the host is.
_NETLOC_RE = re.compile(r"[a-z0-9.-]+(:443)?")

# Below this an "expires" number cannot be an epoch timestamp (10**9 s = 2001-09-09)
# and above it cannot be a lifetime (31 years). Salla's access token lives 14 days.
_EPOCH_SECONDS_MIN = 10 ** 9
_EPOCH_MS_MIN = 10 ** 12

_HEX = set("0123456789abcdef")


def _utcnow():
    """Naive UTC, the format Odoo Datetime fields store."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def text(value):
    """str(value).strip(), but "" for None/bool/containers instead of "None"/"True"
    — the Trendyol "None" package id collapsed every order onto one dedup key."""
    if value is None or isinstance(value, (bool, dict, list, tuple, set)):
        return ""
    return str(value).strip()


# ------------------------------------------------------------------ webhook trust
def verify_signature(raw_body, secret, signature):
    """True when `signature` is the hex HMAC-SHA256 of `raw_body` keyed with `secret`.

    Salla signs the RAW request body, so this must run on the bytes as received,
    never on re-serialized JSON. Tolerant to str/bytes inputs, surrounding whitespace,
    upper-case hex and a "sha256=" prefix; constant-time compare.

    An EMPTY body (b"") is still verified — the HMAC of an empty body is as
    unforgeable as any other, and the controller answers it 200 "ok:0". A missing
    body (None), secret or signature is always False.
    """
    if raw_body is None or not secret or not signature:
        return False
    try:
        if isinstance(raw_body, str):
            raw_body = raw_body.encode("utf-8")
        if isinstance(secret, str):
            secret = secret.encode("utf-8")
        if isinstance(signature, bytes):
            signature = signature.decode("ascii")
    except (UnicodeError, AttributeError):
        return False
    if not isinstance(raw_body, bytes) or not isinstance(secret, bytes) \
            or not isinstance(signature, str):
        return False
    sig = signature.strip().lower()
    if sig.startswith("sha256="):
        sig = sig[len("sha256="):].strip()
    # compare_digest raises TypeError on non-ASCII str; a non-hex header is just wrong.
    if not sig or not set(sig) <= _HEX:
        return False
    expected = hmac.new(secret, raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, sig)


def event_name(payload):
    """Lowercased `event` of a webhook payload, "" when absent."""
    if not isinstance(payload, dict):
        return ""
    return text(payload.get("event")).lower()


def merchant_id(payload):
    """The Salla store (merchant) id a webhook belongs to, as a string, "" if absent.

    Docs show `merchant` as a bare number; accept {"id": ...} too, and fall back to
    data.merchant in case the envelope differs."""
    if not isinstance(payload, dict):
        return ""
    for holder in (payload, payload.get("data") if isinstance(payload.get("data"), dict) else {}):
        value = holder.get("merchant")
        if isinstance(value, dict):
            value = value.get("id")
        found = text(value)
        if found:
            return found
    return ""


def pick_backend(candidates, merchant, event=""):
    """Choose which backend a signed webhook belongs to, or None.

    `candidates` = [(key, store_id), ...] for every active backend whose secret
    verified the signature. Several can match: the webhook secret belongs to the Salla
    APP, so the demo store and the real store share it.

    1. The backend bound to that exact store wins, for every event.
    2. Revoke/uninstall events stop there — never a fallback, and never without a
       merchant: an uninstall on the demo store must not wipe the real store's tokens.
    3. `app.store.authorize` may bind a backend not bound to any store yet (first
       install; the first such candidate wins) — and stops there. It never lands on an
       already-bound backend without an exact match: if merchant_id() misreads the real
       payload, the demo store's authorize must not overwrite prod's tokens.
    4. Any other event with NO merchant in the payload goes to the single matching
       backend if there is exactly one.
    A store we do not know never reaches another store's backend.
    """
    merchant = text(merchant)
    event = text(event).lower()
    candidates = list(candidates or [])
    if merchant:
        for key, store in candidates:
            if text(store) == merchant:
                return key
    if event in REVOKE_EVENTS:
        return None
    if event == AUTHORIZE_EVENT:
        for key, store in candidates:
            if not text(store):
                return key
        return None
    if not merchant and len(candidates) == 1:
        return candidates[0][0]
    return None


def is_allowed_salla_url(url):
    """True only for an https URL on exactly api.salla.dev or accounts.salla.sa,
    default port, no user-info, plain host characters. Guards base_url/token_url: whatever host is there
    receives the client secret, the single-use refresh token and the Bearer token."""
    if not isinstance(url, str) or not url.strip():
        return False
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError:
        return False
    if parts.scheme.lower() != "https" or parts.username or parts.password:
        return False
    if port not in (None, 443):
        return False
    if not _NETLOC_RE.fullmatch(parts.netloc.lower()):
        return False
    host = (parts.hostname or "").lower().rstrip(".")
    return host in _SALLA_HOSTS


# ------------------------------------------------------------------ OAuth tokens
def expires_at(value, now=None):
    """Turn an OAuth "expires" number into a naive UTC datetime, or None.

    Salla's authorize webhook documents `expires` as an epoch timestamp, while the
    standard token endpoint answers `expires_in` = seconds from now. Rather than trust
    either name, decide by magnitude: >= 10**12 epoch ms, >= 10**9 epoch seconds,
    anything smaller positive = seconds from `now`. A non-numeric string is read as an
    ISO date ("2026-10-29 12:00:00", optional "T" and "Z"/offset; naive = UTC).
    """
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return _parse_iso(value)
    # float("nan") / "inf" parse fine and then blow up in datetime: junk -> None,
    # because a webhook must never 500 on an odd expiry value.
    if not math.isfinite(number) or number <= 0:
        return None
    if number >= _EPOCH_MS_MIN:
        number /= 1000.0
    try:
        if number >= _EPOCH_SECONDS_MIN:
            return datetime.fromtimestamp(number, timezone.utc).replace(tzinfo=None)
        return (now or _utcnow()) + timedelta(seconds=number)
    except (OverflowError, ValueError, OSError):
        return None


def _parse_iso(value):
    """ "2026-10-29 12:00:00" / "2026-10-29T12:00:00Z" / "...+03:00" -> naive UTC.
    A naive string is taken as UTC. Anything unparseable -> None."""
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    if raw[-1:] in ("Z", "z"):
        raw = raw[:-1] + "+00:00"   # fromisoformat only learned "Z" in Python 3.11
    try:
        when = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if when.tzinfo is not None:
        when = when.astimezone(timezone.utc).replace(tzinfo=None)
    return when


def parse_tokens(data, now=None):
    """{access_token, refresh_token, expires_at, scope} from a token-bearing dict
    (authorize webhook `data` or the token endpoint response), or None without an
    access token."""
    if not isinstance(data, dict):
        return None
    access = text(data.get("access_token"))
    if not access:
        return None
    raw_exp = data.get("expires")
    if raw_exp is None:
        raw_exp = data.get("expires_in")
    return {
        "access_token": access,
        "refresh_token": text(data.get("refresh_token")),
        "expires_at": expires_at(raw_exp, now),
        "scope": text(data.get("scope")),
    }


def parse_authorize(payload, now=None):
    """Parse an `app.store.authorize` webhook (OAuth Easy Mode).

    Documented shape (unverified):
        {"event": "app.store.authorize", "merchant": 1234, "created_at": "...",
         "data": {"access_token", "refresh_token", "expires", "scope", "token_type"}}
    Tokens are read from `data`, or from the top level if Salla ever flattens it.
    Returns parse_tokens(...) + "store_id", or None when no access token is found.
    """
    if not isinstance(payload, dict):
        return None
    data = payload.get("data")
    tokens = parse_tokens(data if isinstance(data, dict) else payload, now)
    if tokens is None and isinstance(data, dict):
        tokens = parse_tokens(payload, now)
    if tokens is None:
        return None
    tokens["store_id"] = merchant_id(payload)
    return tokens


def token_needs_refresh(expires, now, margin):
    """True when the access token expires within `margin` of `now`.
    An unknown expiry counts as "needs refresh": guessing it is still valid is how a
    refresh token silently lapses after its one month."""
    if not expires:
        return True
    return expires - margin <= now


# ------------------------------------------------------------------ HTTP helpers
def _header(headers, name):
    """Case-insensitive header lookup that also works on a plain dict."""
    if not headers:
        return None
    if name in headers:
        return headers[name]
    lname = name.lower()
    for key, value in headers.items():
        if str(key).lower() == lname:
            return value
    return None


def retry_delay(status, headers, attempt, now=None, cap=30):
    """Seconds to sleep before retrying, or None when the response must not be retried.

    - status None (network error) or >= 500 -> exponential backoff 2**attempt.
    - 429 -> Retry-After (seconds, or an HTTP-date); else X-RateLimit-Reset, which Salla
      documents as an epoch timestamp (accept a bare seconds count too, by magnitude);
      else exponential backoff. Always capped at `cap` and never negative.
    - anything else -> None.
    `now` = epoch seconds, injectable for tests.
    """
    backoff = float(min(2 ** attempt, cap))
    if status is None or status >= 500:
        return backoff
    if status != 429:
        return None
    if now is None:
        now = datetime.now(timezone.utc).timestamp()
    retry_after = text(_header(headers, "Retry-After"))
    # isascii(): str.isdigit() also accepts "²" and other Unicode digits int() rejects.
    if retry_after.isascii() and retry_after.isdigit():
        return float(min(int(retry_after), cap))
    if retry_after:
        # RFC 9110 also allows an HTTP-date here; a garbage value falls through.
        try:
            when = parsedate_to_datetime(retry_after)
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            return float(min(max(when.timestamp() - now, 0.0), cap))
        except (TypeError, ValueError, IndexError, OverflowError, AttributeError):
            pass
    reset = text(_header(headers, "X-RateLimit-Reset"))
    try:
        reset = float(reset)
    except ValueError:
        return backoff
    if not math.isfinite(reset):   # "nan"/"inf" parse, then time.sleep() chokes on them
        return backoff
    if reset >= _EPOCH_SECONDS_MIN:
        reset -= now
    return float(min(max(reset, 0.0), cap))


def current_page(pagination):
    """The page number a Salla `pagination` block says it is, or None."""
    if not isinstance(pagination, dict):
        return None
    for key in ("currentPage", "current_page"):
        try:
            return int(pagination.get(key))
        except (TypeError, ValueError):
            continue
    return None


def next_page(pagination):
    """Next page number from a Salla `pagination` block, or None on the last page.

    Documented keys are camelCase (currentPage/totalPages); snake_case accepted too.
    When totalPages is missing, a `links.next` still means there is one more page.
    Callers keep their own hard page cap: a paginator that never says "last" must not
    loop forever."""
    if not isinstance(pagination, dict):
        return None

    def _int(*keys):
        for key in keys:
            try:
                return int(pagination.get(key))
            except (TypeError, ValueError):
                continue
        return None

    current = _int("currentPage", "current_page")
    total = _int("totalPages", "total_pages")
    if current is None:
        return None
    if total is not None:
        return current + 1 if current < total else None
    links = pagination.get("links")
    if isinstance(links, dict) and links.get("next"):
        return current + 1
    return None


# ------------------------------------------------------------------ products
def product_skus(product):
    """Every SKU a Salla product carries: its own `sku` plus each variant's.

    Variants are expected under `skus` (product detail) and accepted under `variants`.
    Stripped, empties dropped, de-duplicated preserving order."""
    if not isinstance(product, dict):
        return []
    codes = [product.get("sku")]
    for key in ("skus", "variants"):
        for variant in product.get(key) or []:
            if isinstance(variant, dict):
                codes.append(variant.get("sku"))
    out = []
    for code in codes:
        code = text(code)
        if code and code not in out:
            out.append(code)
    return out


def needs_variant_fetch(product):
    """True when the product declares options but the list payload carried no variant
    list, so the variant SKUs have to be read from the product detail."""
    if not isinstance(product, dict) or not product.get("options"):
        return False
    return not any(isinstance(product.get(key), list) for key in ("skus", "variants"))


# ------------------------------------------------------------------ safe logging
def _sensitive(key):
    key = str(key).lower()
    return (key in _PII_KEYS
            # client_ip / remote_ip / ip_addr, without the "ip" substring trap (shipping)
            or key.endswith(("_ip", "-ip")) or key.startswith(("ip_", "ip-"))
            or any(part in key for part in _SENSITIVE_KEY_PARTS)
            or any(part in key for part in _PII_KEY_PARTS)
            or any(part in key for part in _FREE_TEXT_KEY_PARTS)
            or any(part in key for part in _PAYMENT_KEY_PARTS))


def redact(payload):
    """Deep copy of `payload` with every credential AND customer-PII key's value
    replaced by "***" (keys kept, so the structure stays readable). For logging only."""
    if isinstance(payload, dict):
        return {k: ("***" if _sensitive(k) else redact(v)) for k, v in payload.items()}
    if isinstance(payload, list):
        return [redact(v) for v in payload]
    return payload


def payload_keys(payload, prefix="", depth=4):
    """Sorted dotted key paths of a payload — its STRUCTURE, no values at all.
    Used to log the authorize webhook, whose values are the tokens. Lists show as
    "key[]" with the keys of their first dict element."""
    out = set()
    if depth <= 0:
        return []
    if isinstance(payload, dict):
        for key, value in payload.items():
            path = "%s%s" % (prefix, key)
            out.add(path)
            out.update(payload_keys(value, path + ".", depth - 1))
    elif isinstance(payload, list):
        first = next((v for v in payload if isinstance(v, dict)), None)
        if first is not None:
            base = prefix[:-1] + "[]." if prefix.endswith(".") else prefix
            out.update(payload_keys(first, base, depth - 1))
    return sorted(out)


# ================================================================== F2a: orders
# EVERY field name in this section comes from docs.salla.dev and is UNVERIFIED against a
# real payload: validate against the first real order (log_payloads on) and fix the
# names here, once. Each reader takes a list of candidate paths, first hit wins.

# order.cancelled / order.refunded (F3): queued like the others; the queue re-reads the
# order and _salla_apply_status acts on its status, so the event body is never trusted.
ORDER_EVENTS = {"order.created", "order.updated", "order.status.updated",
                "order.cancelled", "order.refunded"}
STATUS_EVENT = "order.status.updated"
# Events whose `data` may be something other than the order (a status change, a refund):
# their own `id` is then not the order id, so the order reference is read first.
ORDER_REF_FIRST_EVENTS = {STATUS_EVENT, "order.cancelled", "order.refunded"}

# Status slugs (status.slug). Validate against a real payload: a store can rename
# statuses ("customized"), the slug is what should stay stable.
# Not imported: nothing has been paid (payment_pending, request_quote = the customer
# asked for a price quote) or the order is dead.
NOT_IMPORTABLE_STATUSES = {"payment_pending", "request_quote", "canceled", "cancelled",
                           "restored", "restoring", "refunded", "deleted"}
# Imported AND confirmed: the order is paid and must be prepared.
# closed: Salla's final state after completed (demo store status list, 2026-10-20).
CONFIRMABLE_STATUSES = {"in_progress", "processing", "completed", "closed",
                        "shipped", "delivering", "delivered", "ready_for_pickup"}
# "Under review" (Pending review): Salla holds it for the merchant to accept. Since the
# 2026-10-18 meeting the store only takes Apple Pay, Tabby, Tamara and cards, all paid
# upfront, so an order here is already paid and is confirmed. The one exception is a bank
# transfer, whose receipt waits in this status unchecked: should one slip through (the
# method switched back on), it stays a quotation.
REVIEW_STATUSES = {"under_review"}
# Payment method slugs meaning bank transfer. VALIDATE AGAINST A REAL PAYLOAD: both the
# field (payment_method) and the slugs are taken from the docs ("bank").
BANK_TRANSFER_PAYMENT_METHODS = {"bank", "bank_transfer", "banktransfer", "بنك"}
# The guard is allow-by-default, so a label (payment_method.name, maybe Arabic: "تحويل
# بنكي", "حوالة بنكية") must also trip it: a value containing one of these is a bank
# transfer. Not a bare "bank": "bank_card" / mada is a prepaid card, not a transfer.
BANK_TRANSFER_MARKERS = ("transfer", "wire", "تحويل", "حوالة")
# Payment method slugs meaning cash on delivery (not offered since 2026-10-18; kept so a
# COD order is still recognisable). Same caveat: slugs from the docs.
COD_PAYMENT_METHODS = {"cod", "cash_on_delivery"}
# On an order we already have: handled once (F3, cancel_action): cancelled in Odoo when
# nothing shipped yet, else handed to Ops. restoring/restored = return in progress /
# returned (the items go back to Salla's stock): the same as a cancellation for Odoo.
CANCEL_STATUSES = {"canceled", "cancelled", "restored", "restoring", "refunded"}
# Unknown slug (a custom status, or the field misread): imported as a quotation, never
# confirmed, so a human looks at it. Losing it would be worse.

# payment_pending orders hold the reconcile cursor so the cron still sees them once paid
# (e.g. a Tabby/Tamara checkout finished late) even if the status webhook is lost;
# abandoned ones stop holding after:
PENDING_HOLD_DAYS = 7
# Salla's order dates are Riyadh time when they carry no zone (UTC+3, no DST).
SALLA_UTC_OFFSET = timedelta(hours=3)
DEFAULT_VAT_RATE = 15.0

# Paths for the items endpoint and list filters (unverified, see docs "List Order Items"
# and "List Orders"). The "expanded" order format was removed on 2026-09-01.
ORDER_ITEMS_PATH = "/orders/items"
ORDER_LIST_FROM_PARAM = "from_date"
ORDER_LIST_TO_PARAM = "to_date"


def clean_id(value):
    """An id as a string, "" when absent — including the literal "None"/"null" a
    str(None) somewhere upstream produces (Trendyol's "None" package id collapsed every
    order onto one dedup key)."""
    found = text(value)
    return "" if found.lower() in ("none", "null", "undefined", "nan") else found


def _canon_status(value):
    return text(value).lower().replace("-", "_").replace(" ", "_")


def _dig(obj, path):
    """obj["a"]["b"]... for a dotted path, None as soon as a step is missing."""
    for key in path.split("."):
        if not isinstance(obj, dict):
            return None
        obj = obj.get(key)
    return obj


def _first(obj, *paths):
    """Value of the first path that holds something other than None/""."""
    for path in paths:
        value = _dig(obj, path)
        if value is not None and value != "":
            return value
    return None


def money(value):
    """A Salla amount as a float, or None. Accepts 12.5, "12.50", "1,250.00" and the
    {"amount": ..., "currency": ...} object Salla uses for most money fields."""
    if isinstance(value, dict):
        value = value.get("amount")
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str):
        value = value.replace(",", "").strip()
        if not value:
            return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _currency(value):
    return text(value.get("currency")).upper() if isinstance(value, dict) else ""


def salla_date(value):
    """Salla date -> naive UTC datetime, or None.

    Shapes seen in the docs: "2026-10-18 15:30:00", ISO with offset/Z, and
    {"date": "2026-10-18 15:30:00.000000", "timezone_type": 3, "timezone": "Asia/Riyadh"}.
    A date without an offset is Riyadh time (UTC+3): Salla is a KSA platform and the
    docs show Asia/Riyadh. Reading it as UTC would shift the cursor window 3 h."""
    zone = ""
    if isinstance(value, dict):
        zone = text(value.get("timezone"))
        value = value.get("date")
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip().replace("T", " ", 1)
    if raw[-1:] in ("Z", "z"):
        raw = raw[:-1] + "+00:00"
    try:
        when = datetime.fromisoformat(raw)
    except ValueError:
        # fromisoformat before 3.11 rejects 6-digit microseconds in some layouts; the
        # seconds are all the cursor needs.
        try:
            when = datetime.strptime(raw[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None
    if when.tzinfo is not None:
        return when.astimezone(timezone.utc).replace(tzinfo=None)
    if zone.upper() in ("UTC", "Z", "GMT", "+00:00"):
        return when
    return when - SALLA_UTC_OFFSET


def to_salla_date(when):
    """Naive UTC datetime -> the Riyadh calendar date ("YYYY-MM-DD") for list filters."""
    return (when + SALLA_UTC_OFFSET).strftime("%Y-%m-%d")


# ------------------------------------------------------------------ status
def order_status(order):
    """Canonical status slug of an order (or of a status webhook's data), "" if absent.
    status may be {"slug": ...}, a bare string, or nested under order.status."""
    if not isinstance(order, dict):
        return ""
    status = order.get("status")
    if isinstance(status, dict):
        return _canon_status(status.get("slug") or _dig(status, "customized.slug"))
    if status:
        return _canon_status(status)
    return _canon_status(_first(order, "order.status.slug", "status_slug"))


def should_import(status):
    """False for unpaid / dead orders. An unknown or empty status IS imported (as a
    quotation, see should_confirm): never lose a paid order to a status we can't read."""
    return _canon_status(status) not in NOT_IMPORTABLE_STATUSES


def is_cod(payment_method):
    return _canon_status(payment_method) in COD_PAYMENT_METHODS


def is_bank_transfer(payment_method):
    method = _canon_status(payment_method)
    return method in BANK_TRANSFER_PAYMENT_METHODS \
        or any(marker in method for marker in BANK_TRANSFER_MARKERS)


def should_confirm(status, payment_method=""):
    """True only for a status known to mean "paid, prepare it".
    under_review counts too, except with a bank transfer (receipt not verified yet).
    An empty/unknown method under review is confirmed: every method on offer is prepaid."""
    status = _canon_status(status)
    if status in CONFIRMABLE_STATUSES:
        return True
    return status in REVIEW_STATUSES and not is_bank_transfer(payment_method)


def vat_rate(value):
    """(rate in %, suspicious) from Salla's tax.percent.

    15 / "15.00" -> (15.0, False). A fraction (0 < x < 1, e.g. 0.15) -> x * 100,
    flagged. Missing -> (None, False): build_lines then uses DEFAULT_VAT_RATE. Anything
    outside 0..30 % (no Saudi rate is) -> (None, True): the caller logs a WARNING."""
    rate = money(value)
    if rate is None:
        return None, value not in (None, "")
    if 0 < rate < 1:
        return rate * 100.0, True
    if 0 <= rate <= 30:
        return rate, False
    return None, True


def is_cancel_status(status):
    return _canon_status(status) in CANCEL_STATUSES


def webhook_order_id(payload):
    """Salla order id a webhook is about, as a string, "" if absent.

    order.created/updated: data IS the order (data.id). order.status.updated (and the
    cancel/refund events, shape unverified): data may be the status change or the refund
    itself, whose own `id` is NOT the order id, so the order reference (data.order.id /
    data.order_id) is tried first for those events."""
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
        return ""
    data = payload["data"]
    paths = ("order.id", "order_id", "id") if event_name(payload) in ORDER_REF_FIRST_EVENTS \
        else ("id", "order.id", "order_id")
    for path in paths:
        found = clean_id(_dig(data, path))
        if found:
            return found
    return ""


# ------------------------------------------------------------------ order
def normalize_order(order):
    """The fields the import needs from an order detail (GET /orders/{id} `data`).

    {"id", "reference", "status", "created_at" (naive UTC), "currency", "total",
     "vat_rate", "shipping", "cod", "discounts": [{"title", "amount"}],
     "customer": {"ref", "name"}, "payment_method", "delivery_method"}
    Money is as Salla sends it (VAT-inclusive or not is decided by build_lines).
    None for a non-dict or an order without id."""
    if not isinstance(order, dict):
        return None
    oid = clean_id(order.get("id"))
    if not oid:
        return None
    total_raw = _first(order, "amounts.total", "total")
    vat, vat_suspect = vat_rate(_first(order, "amounts.tax.percent", "tax.percent"))
    discounts = []
    for entry in _first(order, "amounts.discounts", "discounts") or []:
        if not isinstance(entry, dict):
            continue
        amount = money(_first(entry, "discount", "amount", "value"))
        if amount:
            discounts.append({
                "title": text(_first(entry, "title", "name", "code")) or "Discount",
                "amount": abs(amount),
            })
    return {
        "id": oid,
        "reference": text(_first(order, "reference_id", "reference")) or oid,
        "status": order_status(order),
        "created_at": salla_date(_first(order, "date", "created_at")),
        "currency": (text(order.get("currency")).upper() or _currency(total_raw)
                     or _currency(_dig(order, "amounts.sub_total"))),
        "total": money(total_raw),
        "vat_rate": vat,
        "vat_suspect": vat_suspect,
        "shipping": money(_first(order, "amounts.shipping_cost", "shipping_cost")) or 0.0,
        "cod": money(_first(order, "amounts.cash_on_delivery", "cash_on_delivery")) or 0.0,
        "discounts": discounts,
        "customer": order_customer(order),
        "payment_method": order_payment_method(order),
        # "shipping" / "pickup" / "" (not PII): the incomplete-address alert skips
        # pickup orders. Absent from the light API detail = unknown, alerted as shipping.
        "delivery_method": delivery_method(order),
        # v17.0.5.4.0: marketing attribution (UTM), not PII.
        "attribution": order_attribution(order),
    }


# ------------------------------------------------------------------ attribution
# v17.0.5.4.0. VALIDATED on production (2026-12-06, 30 orders, light detail): source =
# "store" / "buy_now"; source_details.{utm_source, utm_medium, utm_campaign, utm_term,
# utm_content, device}; campaign.{source, medium, campaign} repeats the first three.
# source_details also holds ip and user-agent: never read here.
ATTRIBUTION_KEYS = ("source", "utm_source", "utm_medium", "utm_campaign", "utm_term",
                    "utm_content", "device")
ATTRIBUTION_MAX_LEN = 128
# utm_* key -> campaign.* key read when source_details has nothing for it.
_CAMPAIGN_FALLBACK = {"utm_source": "source", "utm_medium": "medium",
                      "utm_campaign": "campaign"}


def _attr_value(value):
    """One attribution value as a short single-line string: ad platforms put free text
    (campaign and ad names) here, so whitespace is collapsed and the length capped."""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return ""
    if isinstance(value, float) and not math.isfinite(value):
        return ""
    return " ".join(str(value).split())[:ATTRIBUTION_MAX_LEN]


def order_attribution(order):
    """{source, utm_source, utm_medium, utm_campaign, utm_term, utm_content, device} of
    an order detail, every value a str ("" when missing). utm_source/medium/campaign fall
    back to campaign.source/medium/campaign when source_details has none."""
    out = dict.fromkeys(ATTRIBUTION_KEYS, "")
    if not isinstance(order, dict):
        return out
    details = order.get("source_details")
    details = details if isinstance(details, dict) else {}
    campaign = order.get("campaign")
    campaign = campaign if isinstance(campaign, dict) else {}
    out["source"] = _attr_value(order.get("source"))
    out["device"] = _attr_value(details.get("device"))
    for key in ("utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content"):
        value = _attr_value(details.get(key))
        if not value and key in _CAMPAIGN_FALLBACK:
            value = _attr_value(campaign.get(_CAMPAIGN_FALLBACK[key]))
        out[key] = value
    return out


def _method_slug(value):
    if isinstance(value, dict):
        value = value.get("slug") or value.get("name")
    return _canon_status(value) if isinstance(value, str) else ""


def order_payment_method(order):
    """Canonical payment method slug, "" if absent. VALIDATE AGAINST A REAL PAYLOAD:
    docs show a bare string ("cod", "bank", "credit_card"); an object is accepted too.
    Fallbacks: payment.method, then payment_methods[] (docs list it on the order). From
    the list a bank transfer wins over the first entry: should_confirm only needs to
    know whether one is involved, and missing it would confirm an unverified order."""
    if not isinstance(order, dict):
        return ""
    method = _method_slug(order.get("payment_method")) or _method_slug(_dig(order, "payment.method"))
    if method:
        return method
    listed = order.get("payment_methods")
    listed = [m for m in (_method_slug(v) for v in listed) if m] if isinstance(listed, list) else []
    return next((m for m in listed if is_bank_transfer(m)), listed[0] if listed else "")


def order_customer(order):
    """{"ref": Salla customer id, "name": display name} — F2a uses nothing else.
    The name is PII: never log it."""
    cust = order.get("customer") if isinstance(order, dict) else None
    if not isinstance(cust, dict):
        return {"ref": "", "name": ""}
    name = " ".join(p for p in (text(cust.get("first_name")), text(cust.get("last_name"))) if p)
    name = " ".join((name or text(cust.get("full_name")) or text(cust.get("name"))).split())
    return {"ref": clean_id(cust.get("id")), "name": name}


def normalize_items(items):
    """Order Items endpoint `data` -> (lines, problems).

    lines: [{"line_id", "sku", "name", "quantity", "unit_net", "discount"}]
      unit_net = amounts.price_without_tax, read as the PER-UNIT price before VAT (the
      Trendyol lineUnitPrice trap: validate with quantity > 1). discount = the line's
      total_discount (a line total, not per unit), 0.0 when absent.
    problems: human-readable reasons the order cannot be built (no price, bad quantity).
    An empty SKU is NOT a problem here: it is reported by missing_skus() like any SKU
    Odoo does not know."""
    lines, problems = [], []
    for idx, item in enumerate(items if isinstance(items, list) else []):
        if not isinstance(item, dict):
            continue
        ref = clean_id(item.get("id")) or "#%s" % (idx + 1)
        qty = money(item.get("quantity"))
        if qty is None or qty <= 0:
            problems.append("item %s: quantity %r" % (ref, item.get("quantity")))
            continue
        unit = money(_first(item, "amounts.price_without_tax", "price_without_tax"))
        if unit is None:
            # Never import at price 0 (Trendyol S02056): hold the order instead.
            problems.append("item %s: no price_without_tax" % ref)
            continue
        lines.append({
            "line_id": clean_id(item.get("id")),
            "sku": text(_first(item, "sku", "product.sku", "variant.sku")),
            "name": text(item.get("name")),
            "quantity": qty,
            "unit_net": unit,
            "discount": abs(money(_first(item, "amounts.total_discount", "total_discount")) or 0.0),
        })
    return lines, problems


def missing_skus(lines, known_skus):
    """SKUs of `lines` not in `known_skus` (sorted, unique; "" shown as "(empty SKU)").
    Any of them means the WHOLE order is skipped — never half an order."""
    known = set(known_skus or ())
    out = {line["sku"] or "(empty SKU)" for line in lines if not line["sku"] or line["sku"] not in known}
    return sorted(out)


# ------------------------------------------------------------------ amounts
# Decimal precision "Product Price" on the production DB (checked 2026-10-18): unit
# prices are stored with 7 decimals, the currency (SAR) rounds to 2. The backend passes
# the live value; this default is only for callers without an Odoo env.
PRICE_DIGITS = 7


def _round(value, digits):
    """Round half away from zero, like Odoo's float_round (Python's round is banker's
    rounding on binary floats: round(2.675, 2) == 2.67)."""
    factor = 10 ** digits
    sign = -1 if value < 0 else 1
    return sign * math.floor(abs(value) * factor + 0.5 + 1e-9) / factor


def _r2(value):
    return _round(value, 2)


def expected_total(lines, vat_rate, price_digits=PRICE_DIGITS):
    """VAT-inclusive total Odoo will compute for `lines` [{"price_unit", "quantity"}]:
    unit price stored with `price_digits`, line subtotal rounded to the currency, tax
    rounded per line (company 1 uses round_per_line), every line at vat_rate.
    Only a prediction for build_lines; the real check is the order's amount_total."""
    total = 0.0
    for line in lines:
        subtotal = _r2(_round(line["price_unit"], price_digits) * line["quantity"])
        total += subtotal + _r2(subtotal * vat_rate / 100.0)
    return _r2(total)


def total_tolerance(lines):
    """How far Odoo's total may drift from Salla's from rounding alone.

    With 7-digit unit prices Odoo's own error is the per-line rounding of subtotal and
    tax: under 0.01 per line. What remains is Salla handing us price_without_tax already
    rounded to 2 decimals (8.69 for 9.99 gross): up to half a halala per unit before
    VAT, 0.00575 with it, hence 0.006 per unit. Capped at 0.50 SAR: past that it is a
    real error (wrong product tax, misread field), never rounding."""
    units = sum(abs(line["quantity"]) for line in lines)
    return min(0.5, _r2(0.006 * units + 0.01 * len(lines)))


def build_lines(order, items, price_digits=PRICE_DIGITS):
    """Plan the Odoo lines for a normalized order + items. Pure: no product ids.

    Returns {"products": [{"sku", "name", "quantity", "price_unit", "line_id"}],
             "extras": [{"kind": "shipping"|"cod"|"discount", "name", "price_unit"}],
             "extras_basis": "gross" | "net" | "none" | "unreconciled",
             "expected_total", "salla_total", "tolerance", "vat_rate", "cod_not_charged"}
    price_unit is always NET (before VAT), rounded to `price_digits` like Odoo stores
    it: the KSA sales tax is price-excluded, so Odoo adds 15 % on top and the total must
    come back to Salla's (9.99 gross -> 8.6869565 net; x 3 -> 26.06 + 3.91 = 29.97).

    Product lines: price_without_tax per unit, discount 0 — item discounts become the
    discount line instead, so the coupon is visible as its own line.
    Discount: the order's amounts.discounts, or (when that list is empty) the sum of the
    items' total_discount — never both, they describe the same money.
    Shipping / COD / discount: Salla does not say whether these amounts include VAT, so
    both readings are tried against Salla's own total and the one that reconciles wins
    ("gross" = VAT-inclusive, divided by 1 + VAT). Neither -> "unreconciled", gross is
    assumed and the caller's total check flags the order.
    COD not charged: Salla can send amounts.cash_on_delivery and still leave it out of
    the total (real order 2026-10-18: sub_total 427.76 x 1.15 = total 491.92, COD 10
    nowhere), while a dashboard order did include it. So the same two readings are also
    tried WITHOUT the COD line; the closest reading wins, a reading that charges COD wins
    a tie. "cod_not_charged" = the COD amount dropped that way (0.0 otherwise), for the
    caller's chatter note. With nothing else left, extras_basis is "none"."""
    vat = order.get("vat_rate")
    vat = DEFAULT_VAT_RATE if vat is None else vat
    products = [{
        "sku": l["sku"], "name": l["name"], "quantity": l["quantity"],
        "price_unit": _round(l["unit_net"], price_digits), "line_id": l["line_id"],
    } for l in items]

    raw_extras = []
    if order.get("shipping"):
        raw_extras.append(("shipping", "Shipping", order["shipping"]))
    if order.get("cod"):
        raw_extras.append(("cod", "Cash on Delivery fee", order["cod"]))
    discounts = order.get("discounts") or []
    if not discounts:
        item_disc = _r2(sum(l["discount"] for l in items))
        if item_disc:
            discounts = [{"title": "Salla offer", "amount": item_disc}]
    for disc in discounts:
        raw_extras.append(("discount", disc["title"], -abs(disc["amount"])))

    def plan(basis, with_cod=True):
        div = (1 + vat / 100.0) if basis == "gross" else 1.0
        return [{"kind": k, "name": n, "price_unit": _round(amount / div, price_digits),
                 "quantity": 1}
                for k, n, amount in raw_extras if with_cod or k != "cod"]

    # Preference order = tie order: charging the COD the payload names is the default.
    readings = [("gross", True), ("net", True)]
    if order.get("cod"):
        readings += [("gross", False), ("net", False)]
    candidates = {r: plan(*r) for r in readings}
    salla_total = order.get("total")
    tol = total_tolerance(products + candidates[("gross", True)])
    basis, chosen = ("none" if not raw_extras else "unreconciled"), ("gross", True)
    if raw_extras and salla_total is not None:
        # _r2: float noise must not break the tie order between equal readings.
        diffs = {r: _r2(abs(expected_total(products + candidates[r], vat, price_digits)
                            - salla_total))
                 for r in readings}
        best = min(readings, key=lambda r: diffs[r])   # min keeps the first of a tie
        if diffs[best] <= tol:
            chosen = best
            basis = best[0]
    extras = candidates[chosen]
    cod_dropped = 0.0 if chosen[1] else order["cod"]
    if not extras and basis != "unreconciled":
        basis = "none"
    for extra in extras:
        extra.pop("quantity")
    return {
        "products": products,
        "extras": extras,
        "extras_basis": basis,
        "expected_total": expected_total(products + [dict(e, quantity=1) for e in extras], vat,
                                         price_digits),
        "salla_total": salla_total,
        "tolerance": tol,
        "vat_rate": vat,
        "cod_not_charged": cod_dropped,
    }


def fmt_money(value):
    """An amount for a chatter note or log line: 2 decimals ("370.09", not the float
    370.09000000000003), half away from zero like the currency; "?" when unknown."""
    if value is None or isinstance(value, bool):
        return "?"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "?"
    if not math.isfinite(number):
        return "?"
    return "%.2f" % (_r2(number) + 0.0)   # + 0.0: -0.0 prints "0.00", not "-0.00"


def total_check(odoo_total, salla_total, tolerance):
    """Compare Odoo's amount_total with Salla's total.

    -> ("ok", 0.0) exact; ("adjust", diff) within the rounding tolerance, diff =
    salla - odoo, to be absorbed by a rounding line; ("mismatch", diff) beyond it, or
    ("unknown", None) when Salla's total could not be read."""
    if salla_total is None or odoo_total is None:
        return ("unknown", None)
    diff = _r2(salla_total - odoo_total)
    if diff == 0:
        return ("ok", 0.0)
    if abs(diff) <= tolerance:
        return ("adjust", diff)
    return ("mismatch", diff)


def _line_total(net, vat_rate):
    """VAT-inclusive total of a one-unit line, Odoo per-line rounding."""
    return _r2(net + _r2(net * vat_rate / 100.0))


def adjustment_nets(diff, vat_rate):
    """Net prices of the one-unit rounding line(s) whose VAT-inclusive totals add up to
    exactly `diff` (Odoo per-line tax rounding). [] when diff is 0 or unreachable.

    e.g. Salla sends price_without_tax 8.69 for 9.99 gross: x 3 -> Odoo 29.98, Salla
    29.97, diff -0.01 -> [-0.01] (the tax on 0.01 rounds to 0). Searched around diff / (1 + VAT), not just
    divided: some totals (0.04 at 15 %) no single 2-decimal price reaches — 0.03 lands
    on 0.03 and 0.04 on 0.05 — and then two lines are used."""
    diff = _r2(diff or 0.0)
    if not diff:
        return []
    cents = int(round(diff / (1 + vat_rate / 100.0) * 100))
    span = range(cents - 3, cents + 4)
    for c in sorted(span, key=lambda c: abs(c - cents)):
        if c and _line_total(c / 100.0, vat_rate) == diff:
            return [c / 100.0]
    for a in sorted(span, key=lambda c: abs(c - cents)):
        if not a:
            continue
        rest = _r2(diff - _line_total(a / 100.0, vat_rate))
        b_cents = int(round(rest / (1 + vat_rate / 100.0) * 100))
        for b in (b_cents, b_cents - 1, b_cents + 1):
            if b and _line_total(b / 100.0, vat_rate) == rest:
                return [a / 100.0, b / 100.0]
    return []


# ------------------------------------------------------------------ cursor
def next_cursor(window_end, holds):
    """Where the reconcile cursor goes after a run.

    `holds` = creation dates (naive UTC, or None when unknown) of the orders that must be
    seen again: missing SKU, fetch/processing error, recent payment_pending. With none,
    the cursor advances to window_end; otherwise it stays at the oldest hold, so the next
    window still contains it. An unknown date returns None = do not move the cursor."""
    holds = list(holds or [])
    if not holds:
        return window_end
    if any(h is None for h in holds):
        return None
    return min(min(holds), window_end)


def holds_cursor(status, created_at, now, pending_days=PENDING_HOLD_DAYS):
    """True when a not-importable order must still hold the cursor: payment_pending and
    younger than `pending_days` (it may be paid soon). Cancelled ones never hold."""
    if _canon_status(status) != "payment_pending":
        return False
    return created_at is None or created_at >= now - timedelta(days=pending_days)


# ================================================================== F3: status Odoo -> Salla
# POST /orders/{id}/status {"slug", "send_status_sms"} VALIDATED on staging 2026-10-21
# (order 765844026 = S02378): 201 from under_review, no shipment needed.
SHIPPED_STATUS = "shipped"
# Salla is already there or past it: pushing "shipped" would move the order BACK.
# "completed" is NOT here (v17.0.6.0.0): it comes before shipped in our flow.
SHIPPED_OR_LATER_STATUSES = {"shipped", "delivering", "delivered", "closed"}
# v17.0.6.0.0 (Mafer, 2026-12-07): "completed" (تم التنفيذ) makes Salla's Aramex
# integration issue the waybill. Pushed once the tax invoice is on Salla, never before
# the backend's delay after the order date (late address changes land first), and only
# forward from these statuses.
COMPLETED_STATUS = "completed"
PRE_COMPLETED_STATUSES = {"under_review", "in_progress", "processing"}
COMPLETED_OR_LATER_STATUSES = SHIPPED_OR_LATER_STATUSES | {COMPLETED_STATUS}
# Statuses Odoo pushes, in Salla's order: what was pushed covers everything before it.
_PUSH_RANK = {COMPLETED_STATUS: 1, SHIPPED_STATUS: 2}
COMPLETED_DELAY_DEFAULT = 60
# salla.order.delivery_method of a pickup order: no waybill, so never "completed".
PICKUP_METHOD = "pickup"
# Retry delays (minutes) after the 1st, 2nd and 3rd failed push; the 4th failure gives
# up and alerts Ops once. Short first: most failures are a blip (token refresh, 5xx).
PUSH_RETRY_MINUTES = (5, 30, 120)
PUSH_MAX_ATTEMPTS = len(PUSH_RETRY_MINUTES) + 1
_PICKING_FINAL_STATES = {"done", "cancel"}


def ship_push_decision(order_state, salla_status, pushed_status, out_picking_states):
    """Whether Odoo must tell Salla the order is "shipped". -> "push" | "wait" | "skip"

    `out_picking_states` = states of the order's OUTGOING pickings, returns excluded (the
    caller filters). "wait": a delivery is still open (backorder) or none was done — the
    last validation pushes. "skip": nothing to send, ever: the order is not a confirmed
    sale, "shipped" was already sent (remembered, not compared with the previous status:
    webhooks arrive repeated and out of order), or Salla is already at/after shipped or
    cancelled (a push would move it back or revive it)."""
    states = [text(s) for s in (out_picking_states or [])]
    if text(order_state) != "sale":
        return "skip"
    if not states or any(s not in _PICKING_FINAL_STATES for s in states) \
            or "done" not in states:
        return "wait"
    if pushed_at_least(pushed_status, SHIPPED_STATUS):
        return "skip"
    status = _canon_status(salla_status)
    if status in SHIPPED_OR_LATER_STATUSES or status in CANCEL_STATUSES \
            or status in NOT_IMPORTABLE_STATUSES:
        return "skip"
    return "push"


def pushed_at_least(pushed_status, slug):
    """True when what Odoo pushed (salla_pushed_status) is `slug` or a later status:
    "shipped" pushed covers "completed" (orders shipped before v17.0.6.0.0 included)."""
    want = _PUSH_RANK.get(_canon_status(slug))
    return bool(want) and _PUSH_RANK.get(_canon_status(pushed_status), 0) >= want


# KAUST (Thuwal): Wayakit delivers these itself, free shipping in Salla. "completed" makes
# Salla's Aramex integration issue a waybill, so a KAUST order must never get it (Mafer,
# 2026-12-14: 6 KAUST orders since 2026-12-05 got a paid Aramex waybill). Salla sends the
# city as "Towal" (seen on all 10 KAUST orders in prod); the district is KAUST's Arabic
# name and the postal code 23955. Free shipping alone is NOT KAUST (67 other free orders).
KAUST_CITY_WORDS = {"towal", "thuwal", "thuwwal", "tuwal", "thowal", "thual",
                    "kaust", "\u062b\u0648\u0644", "\u0643\u0627\u0648\u0633\u062a"}
KAUST_TEXT_MARKERS = ("kaust", "\u0643\u0627\u0648\u0633\u062a",
                      "king abdullah university",
                      "\u062c\u0627\u0645\u0639\u0629 \u0627\u0644\u0645\u0644\u0643 "
                      "\u0639\u0628\u062f\u0627\u0644\u0644\u0647")
KAUST_ZIPS = {"23955"}
_ARABIC_DIACRITICS = re.compile("[\u064b-\u065f\u0670\u0640]")


def _kaust_norm(value):
    value = _ARABIC_DIACRITICS.sub("", text(value).lower())
    return " ".join(re.sub(r"[^\w]+", " ", value).split())


def is_kaust(city="", street2="", zip_code=""):
    """True for a delivery to KAUST / Thuwal: the city is a spelling of Thuwal or KAUST
    (word match; Arabic "\u0627\u0644" prefix allowed), the district / address line names
    KAUST, or the postal code is 23955."""
    for word in _kaust_norm(city).split():
        if word in KAUST_CITY_WORDS or (word.startswith("\u0627\u0644")
                                        and word[2:] in KAUST_CITY_WORDS):
            return True
    blob = " ".join((_kaust_norm(city), _kaust_norm(street2)))
    if any(_kaust_norm(m) in blob for m in KAUST_TEXT_MARKERS):
        return True
    return re.sub(r"\D", "", text(zip_code)) in KAUST_ZIPS


def completed_applies(order_date, completed_from=None, delivery_method="", kaust=False):
    """Whether "completed" is part of this order's flow at all. Not for pickup (no
    waybill; empty / unknown method = shipping), nor for KAUST (delivered by Wayakit,
    no Aramex waybill), nor for an order dated before the backend's "Completed From"
    cutoff: Ops typed those waybills by hand in Aramex, a second one from Salla would
    duplicate it. No cutoff = never (switched off)."""
    if _canon_status(delivery_method) == PICKUP_METHOD or kaust or not completed_from:
        return False
    return bool(order_date) and order_date >= completed_from


def ship_to_incomplete(addr):
    """Whether the delivery address SALLA holds (shipping_address() of its webhook) has
    no street or no valid national short code: Salla issues the waybill from that
    address, so "completed" waits for the customer to fix it there. No address at all
    (pickup, webhook lost) -> False: unknown is not incomplete."""
    if not isinstance(addr, dict) or not addr:
        return False
    return address_incomplete(addr.get("street"), addr.get("short_code"), True)


def completed_due_at(order_date, delay_minutes):
    """Earliest time "completed" may be pushed: the order date + the backend's delay
    (negative / empty = 0). None without a date (then no wait)."""
    if not order_date:
        return None
    try:
        minutes = max(0, int(delay_minutes or 0))
    except (TypeError, ValueError):
        minutes = 0
    return order_date + timedelta(minutes=minutes)


def completed_push_decision(order_state, salla_status, pushed_status, due_at=None, now=None,
                            order_date=None, completed_from=None, delivery_method="",
                            address_incomplete=False, kaust=False):
    """Whether Odoo must set the order to "completed" in Salla. -> "push" | "wait" | "skip"

    "skip": the order is not a confirmed sale, "completed" (or "shipped") was already
    pushed (remembered: webhooks arrive repeated and out of order), completed_applies
    is False (pickup, before the cutoff), or Salla is not at a pre-completed status
    (already completed or later, cancelled, unpaid, unknown): never backwards, never
    reviving. "wait" (only with `now`, the automatic path; the button and the WH/OUT
    force it): before `due_at`, or the delivery address is incomplete (the waybill is
    issued from Salla's address, so it must be fixed first)."""
    if text(order_state) != "sale" or pushed_at_least(pushed_status, COMPLETED_STATUS):
        return "skip"
    if not completed_applies(order_date, completed_from, delivery_method, kaust):
        return "skip"
    if _canon_status(salla_status) not in PRE_COMPLETED_STATUSES:
        return "skip"
    if now is not None and ((due_at and now < due_at) or address_incomplete):
        return "wait"
    return "push"


def push_steps(target, salla_status, pushed_status, order_date=None, completed_from=None,
               delivery_method="", kaust=False):
    """Statuses to POST, in order, for a push whose decision is "push". A "shipped" push
    whose "completed" was never sent (WH/OUT validated inside the delay, or the invoice
    not uploaded) sends "completed" first, so Salla always issues the waybill; not when
    Salla is already past the pre-completed statuses (set by hand), nor when
    completed_applies is False (pickup, before the cutoff: "shipped" only, as before)."""
    target = _canon_status(target)
    if target == SHIPPED_STATUS and not pushed_at_least(pushed_status, COMPLETED_STATUS) \
            and _canon_status(salla_status) in PRE_COMPLETED_STATUSES \
            and completed_applies(order_date, completed_from, delivery_method, kaust):
        return [COMPLETED_STATUS, SHIPPED_STATUS]
    return [target]


def manual_push_target(pending, ship_decision, completed_decision, invoice_uploaded):
    """What the "Push Status to Salla" button sends: "shipped" when every delivery is
    done (its push sends "completed" first if needed), else the pending status, else
    "completed" only once the tax invoice is on Salla (the button never issues a waybill
    before the invoice), else "shipped" (its decision then explains why nothing goes)."""
    if ship_decision == "push":
        return SHIPPED_STATUS
    if _canon_status(pending):
        return _canon_status(pending)
    if invoice_uploaded and completed_decision != "skip":
        return COMPLETED_STATUS
    return SHIPPED_STATUS


def status_sms(slug, send_status_sms):
    """send_status_sms for a push: the backend flag for "shipped" only; "completed" and
    in_progress are always silent. Mafer, 2026-12-07 (v17.0.6.2.1): in the real test
    (S02922) Salla sent nothing on "completed" with the SMS asked for (neither a status
    SMS nor Aramex's), and the customer is told at Shipped only (our WhatsApp with the
    tracking number), so no customer message is asked for at Completed."""
    return bool(send_status_sms) and _canon_status(slug) == SHIPPED_STATUS


def waybill_hold_alert(order_state, salla_status, pushed_status, out_picking_states,
                       alerted=False, order_date=None, completed_from=None,
                       delivery_method="", kaust=False):
    """Whether Ops must hear that an invoice problem holds the tax invoice upload, so the
    order is not set to "completed" and Salla issues no Aramex waybill. Not when told
    already, when "completed" would not be pushed anyway (completed_push_decision skip:
    pickup, before the cutoff...), or when a delivery is done (the shipped push sends
    "completed" first)."""
    if alerted or any(text(s) == "done" for s in (out_picking_states or [])):
        return False
    return completed_push_decision(order_state, salla_status, pushed_status,
                                   order_date=order_date, completed_from=completed_from,
                                   delivery_method=delivery_method, kaust=kaust) != "skip"


def waybill_cancel_alert(action, previous_status, pushed_status):
    """Whether a cancellation (cancel_action's `action`) must also tell Ops that Salla
    may already hold an Aramex waybill to cancel there: Salla was at completed or later
    before the cancel, or Odoo pushed "completed". Only when nothing left the warehouse
    in Odoo ("cancel" / "credit_note" / "alert_invoiced"): after shipping, the parcel
    travels on that waybill and the existing alert sends Ops to the courier."""
    if action not in ("cancel", "credit_note", "alert_invoiced"):
        return False
    return _canon_status(previous_status) in COMPLETED_OR_LATER_STATUSES \
        or pushed_at_least(pushed_status, COMPLETED_STATUS)


# v17.0.6.1.0 (Salla support): the status change's `note` appears in the customer's
# status SMS; the Shipped SMS template has no tracking variable, so it goes there.
ARAMEX_PUBLIC_TRACKING_URL = "https://www.aramex.com/track/shipments"
ARAMEX_SHIPPING_COMPANY = "ARAMEX"


_AWB_RE = re.compile(r"[0-9]{8,15}", re.ASCII)
# Answers to a status POST with a note that mean "the body was refused" (the note):
# anything else (401/403/404, 5xx) would fail the same way without it.
NOTE_REFUSED_STATUSES = (400, 422)


def awb_number(number):
    """An Aramex waybill number as the note carries it: digits only (Arabic digits
    converted, spaces removed), 8 to 15 of them; "" for anything else (a typo, a
    reference, another carrier's code), so no note is sent with it."""
    number = ascii_digits(_tracking_value(number)).replace(" ", "")
    return number if _AWB_RE.fullmatch(number) else ""


def customer_lang(order):
    """The Salla customer's language from an order detail: customer.lang, else
    customer.language, lower-cased; "" when absent (seen in the docs' expanded detail
    only: unverified in the light detail)."""
    cust = order.get("customer") if isinstance(order, dict) else None
    if not isinstance(cust, dict):
        return ""
    return (text(cust.get("lang")) or text(cust.get("language"))).lower()[:16]


def tracking_note(number, shipping_company="", lang=""):
    """The `note` of the "shipped" push: the Aramex tracking number and link in ONE
    language (Salla's status SMS templates exist per language and the customer gets
    one): English for an "en*" customer, Arabic for anything else or unknown. "" (no
    note) unless the number is an AWB (awb_number), or when `shipping_company` names
    another carrier than Aramex (empty = Aramex). Salla orders ship with Aramex (Mafer
    2026-12-07): since v17.0.6.2.1 the Salla push passes "" here, never the order's
    Studio company (prod orders carried a stale "UPS" default), so any 8-15 digit
    number in the tracking field is labelled as Aramex, even one Ops typed for another
    carrier (accepted by Mafer)."""
    number = awb_number(number)
    company = text(shipping_company).upper()
    if not number or (company and company != ARAMEX_SHIPPING_COMPANY):
        return ""
    if text(lang).lower().startswith("en"):
        lines = ("Aramex tracking number: %s" % number,
                 "Track your shipment: %s" % ARAMEX_PUBLIC_TRACKING_URL)
    else:
        lines = ("رقم الشحنة (أرامكس): %s" % number,
                 "تتبع الشحنة: %s" % ARAMEX_PUBLIC_TRACKING_URL)
    return "\n".join(lines)


def retry_without_note(note, http_status):
    """Whether a status POST that carried a `note` and failed may go again without it:
    only for 400 / 422 (Salla refused the body, nothing was applied, no SMS went out).
    `note` is documented but unverified (v17.0.6.1.0)."""
    try:
        code = int(http_status)
    except (TypeError, ValueError):
        return False
    return bool(text(note)) and code in NOTE_REFUSED_STATUSES


def status_reached(slug, salla_status):
    """True when Salla is already at `slug` or past it ("shipped": shipped or later;
    "completed": completed or later): a status POST would be a duplicate."""
    slug, status = _canon_status(slug), _canon_status(salla_status)
    if slug == SHIPPED_STATUS:
        return status in SHIPPED_OR_LATER_STATUSES
    if slug == COMPLETED_STATUS:
        return status in COMPLETED_OR_LATER_STATUSES
    return bool(slug) and status == slug


def status_payload(slug, send_sms, note=""):
    """Body of POST /orders/{id}/status. send_status_sms: Salla texts the customer (the
    customer messages come from Salla, not Odoo). `note` only when non-empty: without
    one the body is exactly as before v17.0.6.1.0."""
    payload = {"slug": _canon_status(slug), "send_status_sms": bool(send_sms)}
    note = text(note)
    if note:
        payload["note"] = note
    return payload


def is_permanent_error(http_status):
    """True for an answer that retrying cannot change (bad path/slug, 404, 422 invalid
    transition, 401/403 scope after _request's own refresh). None (network, 5xx/429 after
    _request's retries) is transient."""
    try:
        code = int(http_status)
    except (TypeError, ValueError):
        return False
    return 400 <= code < 500 and code not in (408, 425, 429)


def push_next_try(attempts, now, permanent=False):
    """When to retry a failed push after `attempts` failures (>= 1), or None = give up
    and alert Ops. A permanent error gives up at once: waiting hours to report a 422
    only delays the person who has to fix it by hand."""
    if permanent or attempts is None or attempts < 1 or attempts >= PUSH_MAX_ATTEMPTS:
        return None
    return now + timedelta(minutes=PUSH_RETRY_MINUTES[int(attempts) - 1])


def cancel_action(order_state, out_picking_states, has_posted_invoice, already_handled=False,
                  auto_credit_note=False):
    """What Odoo does when Salla says an order we have is cancelled/refunded/returned.
    -> "none" | "cancel" | "credit_note" | "alert_shipped" | "alert_invoiced"

    "none": handled before (repeated / reordered webhook) or already cancelled in Odoo.
    "alert_shipped": an outgoing picking is done, the goods left: nothing changes in
    Odoo, Ops handles the return. Nothing shipped and a posted invoice not yet credited
    (`has_posted_invoice`): "credit_note" (F5: full credit note, then cancel the order
    and its open deliveries) when `auto_credit_note` (the backend auto-invoices), else
    "alert_invoiced" (a human does it). "cancel": cancel the order and its open
    deliveries automatically."""
    if already_handled or text(order_state) == "cancel":
        return "none"
    if any(text(s) == "done" for s in (out_picking_states or [])):
        return "alert_shipped"
    if has_posted_invoice:
        return "credit_note" if auto_credit_note else "alert_invoiced"
    return "cancel"


# ------------------------------------------------------------------ notification
def stock_rows(lines):
    """[(name, ordered, available, storable)] -> ([{"name", "ordered", "available",
    "short"}], any_short). Only storable products can be short; a service never is."""
    rows, any_short = [], False
    for name, ordered, available, storable in lines:
        short = bool(storable) and ordered - (available or 0.0) > 1e-9
        any_short = any_short or short
        rows.append({"name": name, "ordered": ordered, "available": available or 0.0,
                     "short": short})
    return rows, any_short


# ================================================================== F2b: real customer
# customer.{id, full_name, first_name, last_name, mobile, mobile_code, email, city,
# country, country_code} are VALIDATED names (real order detail, 2026-10-18), but the
# values were masked in that log: the FORMAT of mobile / mobile_code is NOT known, hence
# every shape below.
# Shipping address: key PATHS validated on a real webhook body (staging 2026-10-18,
# values masked): data.shipments[].ship_to = the buyer's address, data.shipments[].ship_from
# = the merchant's origin (never used). GET /orders/{id} is the "light" format since
# 2026-09-01: no shipments, no shipping, receiver null, and /shipments needs a scope the
# Partners Portal does not offer. So the address only exists in the webhook body: the
# webhook keeps it on the queue row (webhook_ship_to) and the import merges it back
# (with_ship_to) before buyer() reads it.

# Arabic-Indic and Extended Arabic-Indic digits: an Arabic keyboard types these, and
# Python's \d / int() would accept them while Odoo's and WhatsApp's validators may not.
_DIGITS_TO_ASCII = {**{0x0660 + i: str(i) for i in range(10)},
                    **{0x06F0 + i: str(i) for i in range(10)}}
# Separators people type inside a phone number. Anything else (letters, "ext") = unusable.
_PHONE_SEPARATORS_RE = re.compile(r"[\s\-./()‎‏‪-‮]")
KSA_DIAL_CODE = "966"
# KSA mobile in E.164: +966 5X XXX XXXX. Only mobiles are written on a partner: the
# order confirmation sends WhatsApp to that number, and a landline or a foreign number
# Salla let through is exactly what errored inside action_confirm on Trendyol (§11).
_KSA_MOBILE_RE = re.compile(r"9665[0-9]{8}", re.ASCII)
_SHORT_CODE_RE = re.compile(r"[A-Z]{4}[0-9]{4}", re.ASCII)
_EMAIL_RE = re.compile(r"[^@\s<>,;]+@[^@\s<>,;]+\.[^@\s<>,;.]+")


def ascii_digits(value):
    """text(value) with Arabic-Indic digits turned into 0-9."""
    return text(value).translate(_DIGITS_TO_ASCII)


def e164_ksa(number, code=""):
    """A Saudi mobile as E.164 ("+9665XXXXXXXX"), or "" when it is not one.

    `number`/`code` = customer.mobile / customer.mobile_code as Salla sends them (format
    unverified: "+966" or "966" or "00966" code, number with or without it). Accepts
    "0501234567", "501234567", "+966 50 123 4567", "00966501234567", "966501234567",
    "+966 0 50...", Arabic-Indic digits. A foreign or landline number, letters, or a
    wrong length -> "" (never written: see _KSA_MOBILE_RE)."""
    raw = _PHONE_SEPARATORS_RE.sub("", ascii_digits(number))
    cc = _PHONE_SEPARATORS_RE.sub("", ascii_digits(code)).lstrip("+")
    if cc.startswith("00"):
        cc = cc[2:]
    if not raw:
        return ""
    # The code only matters for a number without its own +/00 prefix: an ISO code
    # ("SA") in mobile_code must not drop a number that is already international.
    if not cc.isdigit():
        cc = ""
    if raw.startswith("+"):
        intl = raw[1:]
    elif raw.startswith("00"):
        intl = raw[2:]
    elif cc:
        # The number may already carry the code ("966501234567" + "+966").
        if raw.startswith(cc) and len(raw) > len(cc) + 8:
            intl = raw
        else:
            intl = cc + (raw[1:] if raw.startswith("0") else raw)
    elif raw.startswith(KSA_DIAL_CODE) and len(raw) == 12:
        intl = raw
    elif raw.startswith("0") and len(raw) == 10:
        intl = KSA_DIAL_CODE + raw[1:]
    elif len(raw) == 9:
        intl = KSA_DIAL_CODE + raw
    else:
        return ""
    if not intl.isdigit():
        return ""
    # "+966 0 50..." : the national trunk 0 typed after the country code.
    if intl.startswith(KSA_DIAL_CODE + "0"):
        intl = KSA_DIAL_CODE + intl[4:]
    return "+" + intl if _KSA_MOBILE_RE.fullmatch(intl) else ""


def clean_email(value):
    """Trimmed, lowercased email, or "" when it does not look like one address."""
    email = text(value).lower()
    return email if _EMAIL_RE.fullmatch(email) else ""


def national_short_code(value):
    """(code, state) for a Saudi National Address short code ("RRRD2929").

    Uppercased, every space/dash removed, Arabic-Indic digits converted, then it must be
    exactly 4 ASCII letters + 4 ASCII digits (wayakit_customization's constraint on
    x_national_short_code raises ValidationError otherwise, which would kill the order).
    state: "ok" | "missing" (nothing sent) | "invalid" (sent, unusable: code is "")."""
    raw = text(value)
    if not raw:
        return "", "missing"
    code = re.sub(r"[\s\-]", "", ascii_digits(raw)).upper()
    if len(code) == 8 and _SHORT_CODE_RE.fullmatch(code):
        return code, "ok"
    return "", "invalid"


def _label(value):
    """A place name that may come as a string or as {"name": ...} (city, district)."""
    if isinstance(value, dict):
        value = value.get("name")
    return " ".join(text(value).split())


def _join(*parts, sep=" "):
    return sep.join(p for p in (" ".join(text(x).split()) for x in parts) if p)


# A ship_to of these types is a place of the merchant (pickup branch, warehouse), never
# the buyer's door. The real value on a shipped order is unknown (masked in the log):
# matched as substrings of the lowercased type, anything else is accepted.
_NOT_BUYER_TYPE_PARTS = ("branch", "merchant", "store", "warehouse", "pickup")
# The only ship_to keys the webhook keeps on the queue row: what shipping_address reads,
# plus the receiver's phone/email (v17.0.5.1.2: the delivery contact gets them; the API
# detail has no receiver, so the webhook is the only source). No coordinates, nothing
# else of the body. Values are flattened to strings and capped: a queue row is not an
# archive. The row is admin-only, never logged, and deleted when the order is imported.
SHIP_TO_KEYS = ("type", "name", "city", "district", "address_line", "address_line_two",
                "street_number", "building_number", "block", "subblock", "postal_code",
                "short_address", "phone", "email")
_SHIP_TO_MAX_LEN = 256
# order.status.updated carries a status change, not the order: no address in it.
ADDRESS_EVENTS = {"order.created", "order.updated"}


def delivery_method(order):
    """Canonical delivery_method: "shipping", "pickup" or whatever Salla sends; ""
    when absent."""
    return _canon_status(order.get("delivery_method")) if isinstance(order, dict) else ""


def _ship_to(order):
    """The buyer's ship_to dict from order.shipments[], or None. First entry whose
    ship_to is a non-empty dict of a non-merchant type; ship_from is never looked at."""
    shipments = order.get("shipments")
    if isinstance(shipments, dict):
        shipments = [shipments]
    if not isinstance(shipments, list):
        return None
    for shipment in shipments:
        found = shipment.get("ship_to") if isinstance(shipment, dict) else None
        if not isinstance(found, dict) or not found:
            continue
        kind = text(found.get("type")).lower()
        if any(part in kind for part in _NOT_BUYER_TYPE_PARTS):
            continue
        return found
    return None


def _contains(haystack, needle):
    """`needle` appears in `haystack` as whole words: a plain substring test would find
    block "2" inside building "1234" and drop it."""
    needle = _addr_key(needle)
    return bool(needle) and re.search(r"(?<!\w)%s(?!\w)" % re.escape(needle),
                                      _addr_key(haystack)) is not None


def shipping_address(order):
    """The delivery address of an order, {} when there is none (pickup).

    {"name", "street", "street2", "city", "zip", "short_code", "short_code_state",
     "short_code_raw"}. Real source: shipments[].ship_to (see the section header); the
    older docs-based containers stay as fallbacks. A pickup order -> {} whatever it
    carries (its ship_to, if any, is the branch). Saudi-style lines:
      street  = address_line, else "building_number street_number"; the building number
                is prefixed when address_line lacks it
      street2 = address_line_two, district, block, subblock (", "-joined, parts already
                in street skipped: address_line often repeats the district)
    additional_number is not used: the short code already pins the building.
    The country is ignored on purpose (always SA, see buyer()).
    short_code_raw is PII: for the order's chatter only, never a log line."""
    if not isinstance(order, dict) or delivery_method(order) == "pickup":
        return {}
    addr = _ship_to(order)
    if addr is None:
        for path in ("shipping.address", "shipping.ship_to", "ship_to", "shipping_address",
                     "shipping.receiver.address", "receiver.address", "receiver"):
            found = _dig(order, path)
            if isinstance(found, dict) and found:
                addr = found
                break
    if addr is None:
        return {}
    building = _join(addr.get("building_number"))
    street = _join(addr.get("address_line"))
    if street and building and not _contains(street, building):
        street = _join(building, street)
    street = street or _join(building, addr.get("street_number"), addr.get("street"))
    extra = []
    for part in (_join(addr.get("address_line_two")), _label(addr.get("district")),
                 _join(addr.get("block")), _join(addr.get("subblock"))):
        if part and not _contains(street, part) and part not in extra:
            extra.append(part)
    raw_code = _first(addr, "short_address", "short_code", "national_short_code",
                      "national_address")
    if isinstance(raw_code, dict):
        # Shape unknown: an object may hold the code; if not, it is "sent but unusable".
        raw_code = text(_first(raw_code, "code", "short_address", "short_code", "value")) \
            or ("?" if raw_code else "")
    code, state = national_short_code(text(raw_code))
    out = {
        "name": _join(addr.get("name")) or _join(addr.get("first_name"), addr.get("last_name")),
        "street": street,
        "street2": ", ".join(extra),
        "city": _label(addr.get("city")),
        "zip": ascii_digits(_first(addr, "postal_code", "zip_code", "zip")),
        "short_code": code,
        "short_code_state": state,
        "short_code_raw": raw_code,
    }
    if not (out["street"] or out["city"] or out["zip"] or code):
        return {}
    return out


def webhook_ship_to(payload):
    """The buyer's address of an order.created / order.updated webhook, reduced to
    SHIP_TO_KEYS (string values), or {} (other event, pickup, no usable address).

    Takes the WHOLE webhook body. The result is what the queue row stores (as JSON):
    nothing else of the body survives (no customer, amounts, items, coordinates)."""
    if not isinstance(payload, dict) or event_name(payload) not in ADDRESS_EVENTS:
        return {}
    data = payload.get("data")
    if not isinstance(data, dict) or delivery_method(data) == "pickup":
        return {}
    found = _ship_to(data)
    if not found:
        return {}
    kept = {}
    for key in SHIP_TO_KEYS:
        value = found.get(key)
        value = _label(value) if isinstance(value, dict) else \
            ("" if isinstance(value, (list, bool)) else " ".join(text(value).split()))
        if value:
            kept[key] = value[:_SHIP_TO_MAX_LEN]
    # Stored only if shipping_address can use it: a name alone is not an address.
    return kept if shipping_address({"shipments": [{"ship_to": kept}]}) else {}


DELIVERY_METHOD_MAX_LEN = 32
# v17.0.6.0.0: the Aramex waybill Salla issues after "completed" shows up in the order
# webhooks' data.shipments[]. Keys from Salla's docs (type, courier_name,
# tracking_number, shipping_number), NOT yet seen in a real payload: read tolerantly,
# keys logged (webhook_shipment_keys) until confirmed.
ARAMEX_COURIER = "aramex"
_ARAMEX_MARKERS = ("aramex", "أرامكس", "ارامكس")
_NO_TRACKING = {"", "0", "none", "null", "false"}
TRACKING_MAX_LEN = 64


def _tracking_value(value):
    """A tracking / shipping number as text, "" for None, 0, "0", "null" and the like."""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    value = " ".join(text(value).split())
    return "" if value.lower() in _NO_TRACKING else value[:TRACKING_MAX_LEN]


def _shipment_list(order):
    shipments = order.get("shipments") if isinstance(order, dict) else None
    if isinstance(shipments, dict):
        shipments = [shipments]
    return [s for s in shipments if isinstance(s, dict)] if isinstance(shipments, list) \
        else []


def shipment_tracking(order):
    """{"tracking_number", "courier"} of the order's current outbound waybill, or None.

    The LAST shipments[] entry (a re-issued waybill comes after the old one) that is not
    a return (no type = a shipment), not cancelled, and carries a real tracking_number.
    shipping_number is not read until a real payload shows what it holds. courier =
    "aramex" when courier_name names Aramex (English or Arabic), else the name
    lower-cased ("" when absent)."""
    found = None
    for shipment in _shipment_list(order):
        if _canon_status(shipment.get("type")) == "return":
            continue
        status = shipment.get("status")
        status = _canon_status(status.get("slug") if isinstance(status, dict) else status)
        if status in ("cancelled", "canceled"):
            continue
        number = _tracking_value(shipment.get("tracking_number"))
        if not number:
            continue
        name = _label(shipment.get("courier_name")).lower()
        courier = ARAMEX_COURIER if any(m in name for m in _ARAMEX_MARKERS) else name
        found = {"tracking_number": number, "courier": courier[:DELIVERY_METHOD_MAX_LEN]}
        label_url = shipment_label_url(shipment)
        if label_url:
            found["label_url"] = label_url
    return found


# v17.0.6.3.0: the waybill PDF. shipments[].label is in the real webhook body (prod log
# 2026-12-15, keys only); its shape is not seen yet: Salla's docs show `label: []` before
# the waybill exists and a PDF link once it does. The PDF itself was seen on
# cdn.salla.sa/shipping-policy/. Only links on these hosts are kept: wayakit_shipping_labels
# downloads them, so the host list is what Odoo may fetch from.
LABEL_URL_HOSTS = {"cdn.salla.sa"}
LABEL_URL_MAX_LEN = 500


def is_allowed_label_url(url):
    """True only for an https link on exactly a LABEL_URL_HOSTS host, default port, no
    user-info, plain host characters, at most LABEL_URL_MAX_LEN long."""
    if not isinstance(url, str) or not url.strip() or len(url.strip()) > LABEL_URL_MAX_LEN:
        return False
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError:
        return False
    if parts.scheme.lower() != "https" or parts.username or parts.password:
        return False
    if port not in (None, 443) or not _NETLOC_RE.fullmatch(parts.netloc.lower()):
        return False
    if any(c.isspace() for c in url.strip()):
        return False
    return (parts.hostname or "").lower().rstrip(".") in LABEL_URL_HOSTS


def shipment_label_url(shipment):
    """The waybill PDF link of one shipments[] entry, "" when absent or not allowed.
    Read tolerantly: `label` as a link, as {"url"/"link"/"pdf": link}, or as a list of
    those (the first allowed one wins); then `pdf_label` (the name the shipment update
    endpoint uses)."""
    if not isinstance(shipment, dict):
        return ""

    def _from(value, depth=0):
        if isinstance(value, str):
            return value.strip() if is_allowed_label_url(value) else ""
        if isinstance(value, dict) and depth < 2:
            for key in ("url", "link", "pdf", "pdf_label", "file"):
                got = _from(value.get(key), depth + 1)
                if got:
                    return got
        if isinstance(value, list) and depth < 2:
            for item in value:
                got = _from(item, depth + 1)
                if got:
                    return got
        return ""

    return _from(shipment.get("label")) or _from(shipment.get("pdf_label"))


def webhook_label_shapes(payload):
    """Shape (never values) of shipments[].label in an order webhook, for the log until
    the real shape is confirmed: e.g. ["list:0"], ["dict:format,url"], ["str"]."""
    shapes = []
    for order in _webhook_order(payload):
        for shipment in _shipment_list(order):
            if "label" not in shipment:
                continue
            value = shipment.get("label")
            if isinstance(value, dict):
                keys = sorted(str(k)[:30] for k in value)
                shapes.append("dict:" + ",".join(keys[:10]) + (",..." if len(keys) > 10 else ""))
            elif isinstance(value, list):
                inner = sorted({type(v).__name__ for v in value})
                shapes.append("list:%d%s" % (len(value), (":" + ",".join(inner)) if inner else ""))
            else:
                shapes.append(type(value).__name__)
    return shapes


def waybill_possible(salla_status, pushed_status):
    """A waybill can exist once Odoo pushed "completed" (or shipped), or Salla is at
    completed or later: before that a shipments[] entry is not Aramex's waybill."""
    return pushed_at_least(pushed_status, COMPLETED_STATUS) \
        or _canon_status(salla_status) in COMPLETED_OR_LATER_STATUSES


def tracking_action(incoming, current, last_written, last_noted, salla_status,
                    pushed_status):
    """What to do with Salla's tracking number. -> "write" | "conflict" | "none"

    `current` = the order's tracking field, `last_written` = what Odoo itself wrote
    there last, `last_noted` = the Salla number last reported as a conflict.
    "none": no number, no waybill possible yet (waybill_possible), Odoo already shows
    it, or this same conflict was reported already. "write": the field is empty or still
    holds Odoo's own last value (a new waybill replaces the old one). "conflict": Ops
    typed another number: never overwritten, reported once per Salla value."""
    incoming, current = text(incoming), text(current)
    if not incoming or not waybill_possible(salla_status, pushed_status) \
            or current == incoming:
        return "none"
    if not current or current == text(last_written):
        return "write"
    return "none" if incoming == text(last_noted) else "conflict"


def _webhook_order(payload):
    """The order dicts an order webhook may carry: data itself, then data.order (a
    status change / refund body may nest it; shape unverified)."""
    if not isinstance(payload, dict) or event_name(payload) not in ORDER_EVENTS:
        return []
    data = payload.get("data")
    if not isinstance(data, dict):
        return []
    nested = data.get("order")
    return [data] + ([nested] if isinstance(nested, dict) else [])


def webhook_shipment_tracking(payload):
    """shipment_tracking() of an order webhook body (any ORDER_EVENTS), or None."""
    for order in _webhook_order(payload):
        found = shipment_tracking(order)
        if found:
            return found
    return None


def webhook_shipment_keys(payload):
    """Sorted keys (never values) of the shipments[] entries of an order webhook: logged
    until the real names are confirmed."""
    keys = set()
    for order in _webhook_order(payload):
        for shipment in _shipment_list(order):
            keys.update(str(k) for k in shipment)
    return sorted(keys)


def webhook_delivery_method(payload):
    """data.delivery_method of an order.created / order.updated webhook ("shipping",
    "pickup", ...), "" for other events or when absent. The light API detail lacks it
    (prod 2026-12-03), so the queue row carries it to the order. Not PII."""
    if not isinstance(payload, dict) or event_name(payload) not in ADDRESS_EVENTS:
        return ""
    return delivery_method(payload.get("data"))[:DELIVERY_METHOD_MAX_LEN]


def dump_ship_to(ship_to):
    """JSON text for the queue row, or None (stored as NULL) when there is nothing."""
    return json.dumps(ship_to, ensure_ascii=False, sort_keys=True) if ship_to else None


def load_ship_to(value):
    """Queue row JSON -> SHIP_TO_KEYS dict; {} for empty, corrupt or non-dict JSON.
    Never raises: a bad row must cost the address, not the order."""
    if not value or not isinstance(value, (str, bytes)):
        return {}
    try:
        data = json.loads(value)
    except (ValueError, TypeError, RecursionError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: text(data[k])[:_SHIP_TO_MAX_LEN] for k in SHIP_TO_KEYS
            if k in data and not isinstance(data[k], (dict, list)) and text(data[k])}


def with_ship_to(order, ship_to):
    """`order` (API detail) with the webhook's address merged in, as a NEW dict.

    Only when the detail itself has no shipments[].ship_to (the light API format never
    has one; if Salla brings it back, the API's wins). A pickup order is left alone."""
    if not isinstance(order, dict):
        return order
    if not ship_to or delivery_method(order) == "pickup" or _ship_to(order) is not None:
        return order
    merged = dict(order)
    merged["shipments"] = [{"ship_to": dict(ship_to)}]
    return merged


def buyer(order):
    """Everything F2b writes on the customer, from an order detail.

    {"ref", "name", "phone" (E.164 KSA mobile or ""), "phone_state" ("ok" | "missing" |
     "invalid"), "email" ("" if unusable), "city" (customer.city, a fallback when there
    is no shipping address), "address" (shipping_address(order), {} for pickup),
    "address_missing" (True: delivery_method "shipping" and no address at all)}.
    Pass the detail through with_ship_to() first: the API detail has no address.
    The country is NOT read: the partner is always SA (fiscal position, VAT must keep
    matching Salla), and a real test customer carried country_code "MX".
    All values are PII: never log them."""
    customer = order.get("customer") if isinstance(order, dict) else None
    cust = customer if isinstance(customer, dict) else {}
    base = order_customer(order)
    raw_phones = [(cust.get("mobile"), cust.get("mobile_code")), (cust.get("phone"), "")]
    phone, given = "", False
    for number, code in raw_phones:
        if text(number):
            given = True
            phone = e164_ksa(number, code)
            if phone:
                break
    address = shipping_address(order)
    # The receiver (shipments[].ship_to.phone / .email, validated paths): only for the
    # delivery contact, never for the customer. Pickup -> none (its ship_to is a branch).
    receiver = (_ship_to(order) if isinstance(order, dict)
                and delivery_method(order) != "pickup" else None) or {}
    return {
        "ref": base["ref"],
        "name": base["name"],
        "phone": phone,
        "phone_state": "ok" if phone else ("invalid" if given else "missing"),
        "email": clean_email(cust.get("email")),
        "city": _label(cust.get("city")),
        "address": address,
        # Shipped order but no address anywhere (webhook lost or without it): the
        # caller alerts so Ops adds it by hand. Pickup / unknown method: nothing to say.
        "address_missing": not address and delivery_method(order) == "shipping",
        "receiver_phone": e164_ksa(receiver.get("phone")),
        "receiver_email": clean_email(receiver.get("email")),
    }


def first_email(*values):
    """The first value that clean_email() accepts, cleaned; "" when none."""
    return next((e for e in map(clean_email, values) if e), "")


def contact_fill(current, contact):
    """phone/email of `contact` ({"phone", "email"}, already clean) to write on a
    delivery contact whose values are `current` ({"phone", "mobile", "email"}).
    Only empty fields: email when the contact has none; phone when it has neither
    phone nor mobile (a hand-typed number always wins, and two numbers on one contact
    would disagree), the same condition _salla_partner uses for the customer. Only
    `phone` is written here (the customer gets phone AND mobile: WhatsApp templates read
    the customer, never the delivery contact)."""
    cur, new = current or {}, contact or {}
    vals = {}
    if new.get("phone") and not cur.get("phone") and not cur.get("mobile"):
        vals["phone"] = new["phone"]
    if new.get("email") and not cur.get("email"):
        vals["email"] = new["email"]
    return vals


def fill_empty(current, incoming):
    """The subset of `incoming` to write on an existing record: only keys whose current
    value is empty/False and whose incoming value is not. Ops data always wins."""
    return {k: v for k, v in (incoming or {}).items()
            if v not in (None, "", False) and not (current or {}).get(k)}


def _addr_key(value):
    return " ".join(text(value).casefold().split())


def same_address(current, incoming):
    """True when `current` (a partner's street/city) already is `incoming`'s address:
    same street and same city, case- and space-insensitive. An empty street is never
    "the same" (nothing to compare)."""
    a, b = current or {}, incoming or {}
    if not _addr_key(a.get("street")) or not _addr_key(b.get("street")):
        return False
    return (_addr_key(a.get("street")) == _addr_key(b.get("street"))
            and _addr_key(a.get("city")) == _addr_key(b.get("city")))


def address_fillable(current, incoming):
    """True when `incoming` (a shipping address) may be written on the contact itself:
    the contact has no street, street2 or zip, and its city is empty or the same one
    (a pickup order fills only the city; the first shipped order must still land on
    the contact, not on a delivery child), or it already is that address."""
    a = current or {}
    if same_address(a, incoming):
        return True
    if any(_addr_key(a.get(k)) for k in ("street", "street2", "zip")):
        return False
    city = _addr_key(a.get("city"))
    return not city or city == _addr_key((incoming or {}).get("city"))


# Partner types that are an ADDRESS of someone, not a customer: never matched as buyer.
_ADDRESS_TYPES = {"delivery", "invoice", "other", "private"}


def pick_partner(candidates, ref="", guest_ids=()):
    """Choose the contact a phone/email match resolves to. -> (id or None, eligible)

    `candidates` = [{"id", "salla_customer_id", "active", "type", "parent_id",
    "internal"}]. Not eligible: a contact already linked to ANOTHER Salla customer id
    (it is somebody else who shares the phone/email; the buyer gets their own contact
    instead), address-type rows (delivery/invoice/other children), and "internal" ones
    (an employee's user partner or a company's own partner: an employee buying on Salla,
    or a buyer sharing the office phone, must not turn Wayakit's own contacts into
    customers and receive their WhatsApp). A contact holding one of `guest_ids` counts
    as NOT linked: that id is shared by every guest buyer, so it says nothing about who
    the contact is (one saved before the fix must still be found by its own phone).
    Among the rest, deterministic: linked to this same ref first, then not yet linked,
    active first, top-level contact (no parent) first, lowest id. `eligible` > 1 means
    ambiguous: the caller notes it."""
    ref = buyer_ref(ref, guest_ids)

    def linked(c):
        return buyer_ref(c.get("salla_customer_id"), guest_ids)

    pool = []
    for c in candidates or []:
        if linked(c) and linked(c) != ref:
            continue
        if text(c.get("type")) in _ADDRESS_TYPES or c.get("internal"):
            continue
        pool.append(c)
    if not pool:
        return None, 0
    pool.sort(key=lambda c: (not (ref and linked(c) == ref),
                             not c.get("active", True), bool(c.get("parent_id")), c["id"]))
    return pool[0]["id"], len(pool)


# Salla's customer id on orders from guest (unregistered) buyers: the SAME id for every
# one of them (GET /customers/<id> answers 403 "Customer Not Registered In Your Store"),
# while name/mobile/email are each buyer's own. Default of salla.backend's Guest
# Customer IDs; more can be added there without a release.
GUEST_CUSTOMER_IDS_DEFAULT = "187661634"
_ID_LIST_SEP_RE = re.compile(r"[,;\s]+")


def parse_id_list(value):
    """A typed list of ids -> frozenset of ids, e.g. "1, 2;3 4" -> {"1", "2", "3", "4"}.
    Commas, semicolons and any whitespace (newlines too) separate; each token goes
    through clean_id ("None"/"null" dropped). None / "" -> empty frozenset."""
    return frozenset(t for t in map(clean_id, _ID_LIST_SEP_RE.split(text(value))) if t)


def buyer_ref(ref, guest_ids):
    """The Salla customer id to dedup on and save: clean_id(ref), or "" when it is a
    shared guest id (it must never pick a contact, nor be written on one)."""
    if isinstance(guest_ids, str):
        # A raw string would match by substring ("1876" in "187661634").
        guest_ids = parse_id_list(guest_ids)
    ref = clean_id(ref)
    return "" if ref in (guest_ids or ()) else ref


def same_buyer(contact, buyer):
    """May the contact found by Salla customer id be this order's buyer? -> bool

    Safety net for a shared id Salla starts using that is not yet in Guest Customer IDs.
    `contact` = {"phone", "mobile", "email"} as Odoo holds them (False/None allowed),
    `buyer` = {"phone" (E.164 KSA or ""), "email" (clean or "")}. Only a positive
    mismatch says no: a buyer without phone and email, or a contact without any of the
    three, has nothing to compare and stays True (the id alone decides, as before)."""
    c, b = contact or {}, buyer or {}
    phone, email = text(b.get("phone")), text(b.get("email"))
    if not phone and not email:
        return True
    if not any(text(c.get(k)) for k in ("phone", "mobile", "email")):
        return True
    if phone and phone in (e164_ksa(c.get("phone")), e164_ksa(c.get("mobile"))):
        return True
    return bool(email) and email == clean_email(c.get("email"))


# ------------------------------------------------------------------ address updates
# v17.0.5.3.0. Ops type the Aramex waybill by hand from Odoo's delivery address
# (2026-12-03): Salla cannot print it (v17.0.6.0.0: Salla issues it at "completed").
# The customer often finishes the address ~35 s after order.created, in an
# order.updated that reaches Odoo after the import, so a known order must take it too.
# These keys of shipping_address() decide "the customer changed the address": the
# building number and the district already live inside street / street2,
# additional_number is never read, and the country is always SA.
ADDRESS_KEYS = ("street", "street2", "city", "zip", "short_code")
# A change this soon after the import cannot have reached an Aramex waybill yet.
ADDRESS_CHANGE_QUIET_MINUTES = 15
# Stored at import when Salla sent no usable address. Not "": that marks a legacy order
# (imported before v17.0.5.3.0), which is only filled, and then the first real address
# of an order that ships to a repeat customer's old street would be ignored.
NO_ADDRESS_FINGERPRINT = "none"


def _fp_key(value):
    return " ".join(ascii_digits(value).casefold().split())


def address_fingerprint(addr):
    """SHA-1 hex of an address under ADDRESS_KEYS: a shipping_address() dict, or a
    partner's address with its x_national_short_code as "short_code". Each value is
    stripped, casefolded, inner spaces collapsed and Arabic-Indic digits made ASCII, so
    a re-typed but identical address hashes the same. "" when every key is empty.
    Only this hash is stored on the order: no second copy of the customer's address."""
    a = addr if isinstance(addr, dict) else {}
    parts = [_fp_key(a.get(k)) for k in ADDRESS_KEYS]
    if not any(parts):
        return ""
    return hashlib.sha1("\x1f".join(parts + ["sa"]).encode("utf-8")).hexdigest()


def import_fingerprint(addr):
    """What an import stores in salla_ship_to_fingerprint: address_fingerprint(addr), or
    NO_ADDRESS_FINGERPRINT when there is no address (never "": that means legacy)."""
    return address_fingerprint(addr) or NO_ADDRESS_FINGERPRINT


def address_conflicts(incoming, current, has_code_field=True):
    """[(key, odoo, salla)] for the ADDRESS_KEYS where Salla's address and the delivery
    contact Odoo picked at import both hold a value and they differ: the import only
    fills EMPTY fields of a reused contact, so Odoo kept its own value (e.g. an older
    short code next to the same street). Empty on either side is not a conflict."""
    new, cur = incoming if isinstance(incoming, dict) else {}, current or {}
    out = []
    for key in ADDRESS_KEYS:
        if key == "short_code" and not has_code_field:
            continue
        salla, odoo = _fp_key(new.get(key)), _fp_key(cur.get(key))
        if salla and odoo and salla != odoo:
            out.append((key, text(cur.get(key)), text(new.get(key))))
    return out


def address_update_plan(incoming, current, stored_fingerprint, has_code_field=True,
                        shipped=False, protected=False):
    """What to do with an address Salla sent for an order Odoo already has.

    `incoming` = shipping_address() of the new ship_to; `current` = the order's delivery
    contact under ADDRESS_KEYS (short_code = its x_national_short_code); stored = the
    order's salla_ship_to_fingerprint. -> dict:
      action: "none" (no address: pickup / nothing usable) | "unchanged" (same address
        Salla sent last time: most order.updated are status changes) | "incomplete"
        (no street or no city: never replace with an emptier address) | "baseline"
        (legacy order already `shipped`, or whose contact already has street + short
        code matching Salla's where both have a value: only remember the fingerprint) |
        "differs" (legacy order whose contact has a street and Salla's street, city or
        short code is another one: nothing written, only the fingerprint, a note and an
        Ops activity on a confirmed order) | "same" (Odoo already
        holds that address) | "apply"
      fingerprint: what to store afterwards ("" for none / incomplete: not handled)
      address: the address to write (street/city from Salla; street2, zip and short
        code from Salla, or Odoo's when Salla sent none: a field is never blanked)
      changes: [(key, old, new)] between `current` and `address` ("differs": Salla's
        non-empty values that differ from Odoo's)
      kept: keys Salla left empty while the place changed (street or city differ):
        Odoo's old value stays and the note asks to check it (in-place edit only; see
        address_without_kept for a new delivery address)
      missing: always [] here; address_without_kept fills it
      code_invalid: Salla sent a short code that is not 4 letters + 4 digits (it was
        not used; shipping_address already dropped it, so nothing can raise)

    Only a change of what SALLA sent triggers an update: a hand fix in Odoo differs
    from Salla but keeps its fingerprint, so it is never overwritten. Legacy orders
    (no fingerprint: imported before v17.0.5.3.0; an import without an address stores
    NO_ADDRESS_FINGERPRINT, so its first real address is applied normally) are only
    filled, never "changed": nothing once shipped (there is no way to tell a change
    from the address it was imported with); a contact without a street takes the whole
    address (there is no hand-typed address to protect); one with a street but no
    short code only gets its EMPTY fields filled, and only when Salla's street and city
    are the same: filling Salla's code or postal code next to ANOTHER street would pair
    two buildings on the waybill ("differs" instead). `protected` (the caller's call: an
    order imported without an address whose delivery contact was edited after the
    import, i.e. by hand) gets the same legacy rules, so Salla echoing an address back
    after one of our own status pushes never overwrites what Ops typed."""
    new, cur = incoming if isinstance(incoming, dict) else {}, current or {}
    out = {"action": "none", "fingerprint": "", "address": {}, "changes": [],
           "kept": [], "missing": [], "code_invalid": False}
    if not new:
        return out
    out["code_invalid"] = new.get("short_code_state") == "invalid"
    fingerprint = address_fingerprint(new)
    if not fingerprint:
        return out
    if fingerprint == text(stored_fingerprint):
        out["action"] = "unchanged"
        return out
    if not _fp_key(new.get("street")) or not _fp_key(new.get("city")):
        out["action"] = "incomplete"
        return out
    out["fingerprint"] = fingerprint
    legacy = not text(stored_fingerprint) or bool(protected)
    fill_only = False
    if legacy:
        has_street = bool(_fp_key(cur.get("street")))
        if shipped:
            out["action"] = "baseline"
            return out
        # Odoo's street/city (and short code, when both have one) is another place than
        # Salla's: never silent. Nothing is written (it may be a hand fix), but Ops are
        # told: a silent "baseline" here would let Ops type the old address on the
        # waybill while the customer corrected it in Salla.
        conflict_keys = ("street", "city") + (("short_code",) if has_code_field else ())
        conflict = has_street and any(
            _fp_key(new.get(k)) and _fp_key(cur.get(k))
            and _fp_key(new.get(k)) != _fp_key(cur.get(k))
            for k in conflict_keys)
        # Odoo's city empty is not "the same place" for a silent baseline: Salla's
        # city would never reach the waybill (-> differs below, Ops told).
        if not conflict and has_street and _fp_key(cur.get("city")) and (
                _fp_key(cur.get("short_code")) or not has_code_field):
            out["action"] = "baseline"
            return out
        if conflict or (has_street and any(_fp_key(new.get(k)) != _fp_key(cur.get(k))
                                           for k in ("street", "city"))):
            out["action"] = "differs"
            out["changes"] = [(k, text(cur.get(k)), text(new.get(k))) for k in ADDRESS_KEYS
                              if (k != "short_code" or has_code_field)
                              and _fp_key(new.get(k))
                              and _fp_key(new.get(k)) != _fp_key(cur.get(k))]
            return out
        fill_only = has_street
    moved = not fill_only and any(_fp_key(new.get(k)) != _fp_key(cur.get(k))
                                  for k in ("street", "city"))
    address = {}
    for key in ADDRESS_KEYS:
        value, old = text(new.get(key)), text(cur.get(key))
        if fill_only:
            address[key] = old or value
        elif key in ("street", "city") or value:
            address[key] = value
        else:
            address[key] = old
            if moved and old:
                out["kept"].append(key)
    if not has_code_field:
        address["short_code"] = ""
    out["address"] = address
    out["changes"] = [(k, text(cur.get(k)), address[k]) for k in ADDRESS_KEYS
                      if _fp_key(cur.get(k)) != _fp_key(address[k])]
    out["action"] = "apply" if out["changes"] else "same"
    return out


def address_without_kept(plan, current):
    """`plan` (address_update_plan, action "apply") for a delivery address that is NOT
    the one Odoo had: a new or reused delivery child ("moved"), or the address saved for
    the next order ("shipped"). The values `kept` from the old contact are blanked, so
    the new address only holds what Salla sent: an old short code next to a new street
    would send the package to the old building, and an empty code is what the
    incomplete-address cron alerts on. -> a new dict: address without those values,
    kept = [], missing = the blanked keys, changes recomputed against `current`. The
    fingerprint (Salla's address) is unchanged."""
    out = dict(plan)
    cur = current or {}
    missing = list(plan.get("kept") or [])
    address = dict(plan.get("address") or {})
    for key in missing:
        address[key] = ""
    out["address"] = address
    out["kept"] = []
    out["missing"] = missing
    out["changes"] = [(k, text(cur.get(k)), text(address.get(k))) for k in ADDRESS_KEYS
                      if _fp_key(cur.get(k)) != _fp_key(address.get(k))]
    return out


def address_change_alerts_ops(order_state, shipped, created, now,
                              quiet_minutes=ADDRESS_CHANGE_QUIET_MINUTES):
    """Does an applied address change need an Ops activity? Always once a delivery is
    validated (the package may be on its way to the old address). Otherwise only for a
    confirmed order changed more than `quiet_minutes` after its import (`created`,
    naive UTC): before that nobody can have typed the Aramex waybill. A quotation is
    not packed, nothing to correct."""
    if shipped:
        return True
    if text(order_state) != "sale" or not created or not now:
        return False
    return now - created > timedelta(minutes=quiet_minutes)


def address_incomplete(street, short_code, has_code_field=True):
    """True when a delivery contact cannot be shipped to as is: no street, or no
    national short code (when the field exists)."""
    if not _fp_key(street):
        return True
    return bool(has_code_field) and not _fp_key(short_code)


# ================================================================== F5: invoices, payments
# Proposal C (team meeting 2026-10-22): Odoo is the only ZATCA issuer. It invoices the
# confirmed Salla order, registers the payment in the journal of the provider that
# collected it, and uploads the ZATCA-accepted PDF to Salla (POST /orders/invoices,
# validated on the demo store 2026-10-22). Payment method slugs are from the docs and
# NOT yet seen on a real paid order: unknown -> no payment + alert, never a guess.
PAYMENT_JOURNAL_KEYS = ("salla_payments", "tabby", "tamara")
# Salla Payments (mada, Visa/Mastercard, Apple Pay): settled by Salla every 48 h.
SALLA_PAYMENTS_METHODS = {"mada", "credit_card", "creditcard", "card", "bank_card",
                          "debit_card", "visa", "mastercard", "master_card", "apple_pay",
                          "applepay"}
# Tabby/Tamara settle on their own accounts. Matched as a substring: the docs show
# tabby_installment / tamara_installment, and a pay-later variant must not fall
# through to "unknown".
_BNPL_MARKERS = (("tabby", "tabby"), ("tamara", "tamara"))
TAX_INVOICE = "tax_invoice"
CREDIT_NOTE = "credit_note"
# GET /orders/invoices `slug`: 1 = tax invoice, 2 = credit note (demo store).
_INVOICE_SLUGS = {"1": TAX_INVOICE, "2": CREDIT_NOTE}
# Salla refuses an invoice while the order waits for review (422 "the order status does
# not allow creating an invoice now", demo 2026-10-22): moved to in_progress first.
# Only these: every other status is either already past it (never moved back) or not
# paid (payment_pending must never be marked as being prepared).
PRE_UPLOAD_STATUSES = {"under_review"}
IN_PROGRESS_STATUS = "in_progress"
INVOICE_PDF_ROUTE = "/sl/invoice"
_FILENAME_UNSAFE_RE = re.compile(r"[^A-Za-z0-9_-]+")


def parse_method_overrides(value):
    """Backend "Payment Method Mapping" text -> ({slug: journal key}, [bad entries]).

    One "slug = key" per line (commas work too), key in PAYMENT_JOURNAL_KEYS, e.g.
    "stc_pay = salla_payments". Lets Accounting map a slug seen on a real order without a
    code change. Bad entries are returned, not raised: the caller reports them."""
    mapping_, bad = {}, []
    for raw in re.split(r"[\n,;]+", text(value)):
        entry = raw.strip()
        if not entry:
            continue
        slug, sep, key = entry.partition("=")
        if not sep:
            slug, sep, key = entry.partition(":")
        slug, key = _canon_status(slug.strip()), _canon_status(key.strip())
        if not sep or not slug or key not in PAYMENT_JOURNAL_KEYS:
            bad.append(entry[:60])
            continue
        mapping_[slug] = key
    return mapping_, bad


def payment_journal_key(method, overrides=None):
    """Salla payment method slug -> "salla_payments" | "tabby" | "tamara" | "".

    "" = unknown, empty, cash on delivery or a bank transfer: no payment is registered,
    Accounting is alerted. COD and transfers stay "" even if the backend mapping names
    them: their money is not collected by a provider when the order is confirmed. Then
    the backend override, then the known slugs."""
    slug = _canon_status(method)
    if not slug or is_cod(slug) or is_bank_transfer(slug):
        return ""
    override = (overrides or {}).get(slug)
    if override in PAYMENT_JOURNAL_KEYS:
        return override
    if slug in SALLA_PAYMENTS_METHODS:
        return "salla_payments"
    for marker, key in _BNPL_MARKERS:
        if marker in slug:
            return key
    return ""


def should_auto_invoice(order_state, total_mismatch, invoice_status, has_invoice,
                        auto_invoice=True, failed_before=False):
    """Whether Odoo invoices a Salla order by itself: a confirmed sale ("sale"), its
    total equal to Salla's, something to invoice, no invoice yet (draft included: a
    draft left for Accounting is theirs), and no earlier automatic attempt that
    failed (Accounting got the alert; retrying every 30 min would only repeat it)."""
    return bool(auto_invoice) and text(order_state) == "sale" and not total_mismatch \
        and text(invoice_status) == "to invoice" and not has_invoice and not failed_before


def upload_kind(move_type):
    """account.move type -> Salla invoice type, "" for anything Salla does not take."""
    return {"out_invoice": TAX_INVOICE, "out_refund": CREDIT_NOTE}.get(text(move_type), "")


def upload_decision(move_type, move_state, edi_state, require_zatca, salla_invoice_id="",
                    edi_error=False, origin_state="done", cancelled_before_upload=False):
    """Whether a Salla order's invoice / credit note goes to Salla now.
    -> "upload" | "wait" | "skip" | "no_zatca" | "zatca_error" | "origin_failed"

    "skip": never (not a customer invoice/credit note, not posted, or ALREADY uploaded:
    Salla accepts the same order's tax invoice twice, so the stored id is the guard).
    A tax invoice never uploaded whose order Salla cancelled and that a credit note
    already reverses (`cancelled_before_upload`) is skipped too: the customer never got
    it, and Salla may refuse a cancelled order's invoice; its credit note then skips as
    well (origin "skipped"). ZATCA has both either way.
    With `require_zatca`: edi_state "sent" (account_edi: every web-service document
    accepted) is required; "to_send" waits, or "zatca_error" when a document is
    blocked in error (`edi_error`); no EDI at all (edi_state empty: a journal without
    ZATCA) is "no_zatca", it would wait forever otherwise. Credit notes follow their
    invoice: `origin_state` = upload state of the invoice it credits ("done" uploads,
    "pending" waits, "failed" -> "origin_failed": waits too but the caller alerts once,
    anything else = no uploaded invoice -> "skip")."""
    kind = upload_kind(move_type)
    if not kind or text(move_state) != "posted" or clean_id(salla_invoice_id):
        return "skip"
    if kind == TAX_INVOICE and cancelled_before_upload:
        return "skip"
    if require_zatca:
        edi = text(edi_state)
        if edi in ("cancelled", "to_cancel"):
            return "skip"
        if edi == "to_send":
            return "zatca_error" if edi_error else "wait"
        if edi != "sent":
            return "no_zatca"
    if kind == CREDIT_NOTE:
        origin = text(origin_state)
        if origin == "pending":
            return "wait"
        if origin == "failed":
            return "origin_failed"
        if origin != "done":
            return "skip"
    return "upload"


def cron_next_run(nextcall, interval, now):
    """When ir.cron will run a job next, seen from inside that job's run. -> datetime
    or None (no nextcall, or an interval that does not move time forward).

    Odoo 17 rewrites `nextcall` only AFTER the run (ir_cron._process_job): a run that
    was due still reads its past nextcall, which Odoo then rolls forward by whole
    intervals past now. Same roll forward here (in UTC; Odoo does it in the cron
    user's timezone, which only matters for month/day intervals across DST). A run
    woken by a trigger reads a future nextcall, kept as is."""
    if not nextcall or not interval:
        return None
    if nextcall > now:
        return nextcall
    if isinstance(interval, timedelta):
        if interval <= timedelta(0):
            return None
        missed = (now - nextcall) // interval + 1
        return nextcall + missed * interval
    # relativedelta (months, days...): Odoo's own loop, bounded by its rare use.
    nxt = nextcall
    while nxt <= now:
        later = nxt + interval
        if later <= nxt:
            return None
        nxt = later
    return nxt


def upload_wake_at(earliest_next_try, cron_nextcall, now):
    """When the upload cron must be woken for the earliest pending move's next try
    (ZATCA recheck, retry after a failure), or None when its own schedule already
    covers it. -> naive datetime, never earlier than `now`, or None.

    None: nothing pending, or the try is not earlier than `cron_nextcall` (equal is
    covered: the scheduled run takes it). A try already past is clamped to now. A
    missing nextcall wakes at the try. Pass `cron_next_run(...)`, not the raw
    nextcall read inside a due run (that one is in the past)."""
    if not earliest_next_try:
        return None
    if cron_nextcall and earliest_next_try >= cron_nextcall:
        return None
    return max(earliest_next_try, now)


def status_before_upload(kind, salla_status):
    """The status Salla must be set to before a tax invoice upload, "" for none. Only
    forward from a pre-processing status; credit notes never move the order."""
    if kind == TAX_INVOICE and _canon_status(salla_status) in PRE_UPLOAD_STATUSES:
        return IN_PROGRESS_STATUS
    return ""


def pdf_filename(name):
    """Move name -> a URL-safe file name ending in .pdf ("INV/2026/00012" ->
    "INV_2026_00012.pdf"). Salla checks the URL looks like a PDF."""
    base = _FILENAME_UNSAFE_RE.sub("_", text(name)).strip("_")[:80]
    return "%s.pdf" % (base or "invoice")


def public_base_url(webhook_url, fallback=""):
    """https://host[:port] Salla can reach: the webhook URL's origin (on odoo.sh
    web.base.url often names another build, webhook_url is kept right by hand), else
    `fallback` (web.base.url). "" when neither is an https URL with a host."""
    for candidate in (webhook_url, fallback):
        try:
            parts = urlsplit(text(candidate))
        except ValueError:
            continue
        if parts.scheme == "https" and parts.hostname and not parts.username \
                and not parts.password:
            return "https://%s" % parts.netloc.lower()
    return ""


def invoice_pdf_url(base_url, move_id, token, name):
    """Public PDF URL of a move (controller route INVOICE_PDF_ROUTE). "" without a base,
    an id or a token."""
    if not base_url or not move_id or not text(token):
        return ""
    return "%s%s/%s/%s/%s" % (base_url.rstrip("/"), INVOICE_PDF_ROUTE, int(move_id),
                              text(token), pdf_filename(name))


def invoice_upload_payload(order_id, kind, url):
    """Body of POST /orders/invoices. order_id as an int (the docs type it so)."""
    oid = clean_id(order_id)
    return {"order_id": int(oid) if oid.isdigit() else oid, "type": kind,
            "data_type": "url", "url": url}


def uploaded_invoice_id(response):
    """Salla invoice id from the POST answer {"data": {"id": ...}}, "" if absent."""
    data = response.get("data") if isinstance(response, dict) else None
    return clean_id(data.get("id")) if isinstance(data, dict) else ""


def salla_invoice_kind(entry):
    """TAX_INVOICE / CREDIT_NOTE of a GET /orders/invoices entry, "" if unreadable."""
    if not isinstance(entry, dict):
        return ""
    kind = _INVOICE_SLUGS.get(text(entry.get("slug")))
    if kind:
        return kind
    label = _canon_status(entry.get("type"))
    if "credit" in label:
        return CREDIT_NOTE
    if "tax" in label or label == "invoice":
        return TAX_INVOICE
    return ""


def adopt_uploaded_invoice(salla_invoices, kind, known_ids):
    """Before a POST: an invoice of `kind` Salla already holds that came from an upload
    Odoo never recorded (the POST succeeded, the commit did not). Returns its id, or ""
    = upload. The caller only asks for a move that already attempted a POST (marker
    committed before it): a move that never posted cannot have been lost, and must not
    take another move's (or a hand-uploaded) document. Uploaded documents carry no invoice_number (demo 2026-10-22); Salla's own
    invoices (store in "Salla" invoicing mode) do, and are never adopted. Ids already on
    another Odoo move (`known_ids`) are skipped. Highest id = newest."""
    known = {clean_id(k) for k in (known_ids or []) if clean_id(k)}
    found = []
    for entry in salla_invoices or []:
        if salla_invoice_kind(entry) != kind or clean_id(entry.get("invoice_number")):
            continue
        sid = clean_id(entry.get("id"))
        if sid and sid not in known:
            found.append(sid)
    if not found:
        return ""
    return max(found, key=lambda s: (s.isdigit(), int(s) if s.isdigit() else 0, s))


# ================================================================== F8: product upload
# Master sheet (.xlsx / .csv) -> Salla products, spec claude-docs/14-product-upload.md.
# Salla field names marked (U) in the spec are settled by the demo-store spike before the
# real run; fix them here, once.

UPLOAD_COLUMNS = [
    "handle", "sku",
    "name_ar", "name_en", "subtitle_ar", "subtitle_en",
    "promotion_title_ar", "promotion_title_en", "description_ar", "description_en",
    "seo_title_ar", "seo_title_en", "seo_description_ar", "seo_description_en",
    "category_ids", "product_type",
    "option1_name_ar", "option1_name_en", "option2_name_ar", "option2_name_en",
    "option1_value_ar", "option1_value_en", "option2_value_ar", "option2_value_en",
    "price", "sale_price", "stock", "weight", "weight_unit", "barcode",
] + ["image_%d" % i for i in range(1, 11)] + ["image_alt", "variant_image", "salla_product_id"]
UPLOAD_HANDLE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,60}$")
UPLOAD_PRODUCT_TYPES = ("product", "group_products")
UPLOAD_WEIGHT_UNITS = ("kg", "g")
UPLOAD_MAX_IMAGES = 10
# Product-level text columns, each with an _ar and an _en column.
_UPLOAD_TEXTS = ("name", "subtitle", "promotion_title", "description", "seo_title",
                 "seo_description")
_UPLOAD_LANGS = ("ar", "en")
# Matched on any column so option3_* / image_11 are reported as "too many" (an error),
# not as an unknown column (a warning nobody reads).
_OPTION_COL_RE = re.compile(r"^option(\d+)_(name|value)_(ar|en)$")
_IMAGE_COL_RE = re.compile(r"^image_(\d+)$")
# 1,250.50 is a thousands separator; 12,5 is a decimal comma and is refused: reading it
# as 125 would put a price ten times too high on the store.
_THOUSANDS_RE = re.compile(r"^[+-]?\d{1,3}(,\d{3})+(\.\d+)?$")
_XLSX_MAGIC = b"PK\x03\x04"
_OLE_MAGIC = b"\xd0\xcf\x11\xe0"          # legacy .xls
# Zip-bomb guard: the master sheet is a few hundred rows, never tens of MB of XML.
_XLSX_MAX_PART = 50 * 1024 * 1024
_DOCTYPE_RE = re.compile(rb"<!doctype", re.IGNORECASE)
_SPACES_RE = re.compile(r"\s+")
_APOSTROPHES = {0x2019: "'", 0x2018: "'", 0x02BC: "'", 0x00B4: "'", 0x0060: "'"}


def _norm_header(value):
    """"Name AR " -> "name_ar"; BOM and surrounding spaces dropped."""
    return _SPACES_RE.sub("_", text(value).replace("﻿", "").strip().lower())


def _rows_from_table(table):
    """[(row_number, [cells])] with the header first -> list of row dicts.

    Values stripped, missing cells "", unnamed or repeated header columns dropped (the
    first wins), completely empty rows skipped. "_row" = the row number."""
    if not table:
        return []
    header = table[0][1]
    columns = []
    seen = set()
    for idx, name in enumerate(header):
        key = _norm_header(name)
        if key and key != "_row" and key not in seen:
            seen.add(key)
            columns.append((idx, key))
    out = []
    for number, cells in table[1:]:
        row = {}
        for idx, key in columns:
            row[key] = text(cells[idx]) if idx < len(cells) else ""
        if any(row.values()):
            row["_row"] = number
            out.append(row)
    return out


def read_csv_rows(data):
    """CSV bytes -> list of row dicts (see _rows_from_table). UTF-8 with or without BOM,
    else cp1256 (Arabic Windows / Excel "CSV" on an Arabic machine), else latin-1. The
    delimiter is the one of , ; TAB that the header line uses most."""
    if isinstance(data, str):
        content = data
    else:
        data = data or b""
        if data.startswith(b"\xef\xbb\xbf"):
            data = data[3:]
        for encoding in ("utf-8", "cp1256", "latin-1"):
            try:
                content = data.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
    content = content.lstrip("﻿")
    first = content.split("\n", 1)[0]
    delimiter = max((",", ";", "\t"), key=first.count)
    reader = csv.reader(io.StringIO(content, newline=""), delimiter=delimiter)
    try:
        table = [(number, cells) for number, cells in enumerate(reader, start=1)]
    except csv.Error as e:
        # A cell over the csv module's field limit (131072 characters), usually an
        # unclosed quote that swallowed the rest of the file.
        raise ValueError("The CSV file cannot be read near line %s (%s): check for a "
                         "quote that is never closed, or save the sheet as .xlsx."
                         % (reader.line_num, e))
    return _rows_from_table(table)


def _xml_local(tag):
    return tag.rsplit("}", 1)[-1]


def _xml_children(node, name):
    return [c for c in node if _xml_local(c.tag) == name]


def _xml_text(node):
    """Concatenated <t> text under `node` (rich-text runs), phonetic runs (<rPh>) left out."""
    parts = []
    for child in node:
        local = _xml_local(child.tag)
        if local == "t":
            parts.append(child.text or "")
        elif local == "r":
            parts.extend(t.text or "" for t in child if _xml_local(t.tag) == "t")
    return "".join(parts)


def _xlsx_number(raw):
    """Excel's stored number as the text a person sees: 12.0 -> "12", 12.300000000000001
    -> "12.3" (15 significant digits, Excel's own precision)."""
    try:
        number = float(raw)
    except (TypeError, ValueError):
        return text(raw)
    if not math.isfinite(number):
        return text(raw)
    if number.is_integer() and abs(number) < 1e15:
        return str(int(number))
    return "%.15g" % number


def _col_index(ref):
    """"AB12" -> 27 (0-based column), None when there is no column part."""
    letters = re.match(r"[A-Za-z]+", ref or "")
    if not letters:
        return None
    index = 0
    for ch in letters.group(0).upper():
        index = index * 26 + (ord(ch) - 64)
    return index - 1


def read_xlsx_rows(data):
    """.xlsx bytes -> list of row dicts (see _rows_from_table), stdlib only.

    Sheet "Products" (case-insensitive) else the first sheet; shared strings (rich text
    included), inline strings, numbers (_xlsx_number), booleans ("TRUE"/"FALSE"),
    formula results. The header is the first row of the sheet. ValueError with a
    readable message when this is not an .xlsx."""
    try:
        book = zipfile.ZipFile(io.BytesIO(data or b""))
    except (zipfile.BadZipFile, ValueError):
        raise ValueError("The file is not an .xlsx workbook. Save it as .xlsx or .csv.")

    def part(name, required=True):
        try:
            info = book.getinfo(name)
        except KeyError:
            if required:
                raise ValueError("The .xlsx file is incomplete (%s missing)." % name)
            return None
        # The declared size is the archive's word: the capped read is what holds.
        if info.file_size > _XLSX_MAX_PART:
            raise ValueError("The .xlsx file is too large (%s)." % name)
        try:
            with book.open(info) as stream:
                raw = stream.read(_XLSX_MAX_PART + 1)
        except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError):
            raise ValueError("The .xlsx file is damaged (%s)." % name)
        except RuntimeError:
            # zipfile's answer to an encrypted entry. After the clause above:
            # NotImplementedError (unsupported compression) is a RuntimeError too.
            raise ValueError("The .xlsx file is encrypted (%s): save it without a "
                             "password." % name)
        if len(raw) > _XLSX_MAX_PART:
            raise ValueError("The .xlsx file is too large (%s)." % name)
        # No DTD in a real workbook: refusing it closes the entity-expansion door. The
        # whole part is scanned (padding could push it past any prefix); a literal
        # "<!DOCTYPE" in cell text is stored escaped, so it never matches.
        if _DOCTYPE_RE.search(raw):
            raise ValueError("The .xlsx file is not a valid workbook.")
        try:
            return ElementTree.fromstring(raw)
        except ElementTree.ParseError:
            raise ValueError("The .xlsx file is damaged (%s)." % name)

    workbook = part("xl/workbook.xml")
    rels = part("xl/_rels/workbook.xml.rels", required=False)
    targets, shared_path = {}, "xl/sharedStrings.xml"
    for rel in (rels if rels is not None else []):
        target = rel.get("Target") or ""
        path = target.lstrip("/") if target.startswith("/") \
            else posixpath.normpath(posixpath.join("xl", target))
        targets[rel.get("Id")] = path
        if (rel.get("Type") or "").endswith("/sharedStrings"):
            shared_path = path
    sheets = []
    for sheets_node in _xml_children(workbook, "sheets"):
        for sheet in _xml_children(sheets_node, "sheet"):
            rid = next((v for k, v in sheet.attrib.items() if _xml_local(k) == "id"), None)
            sheets.append((text(sheet.get("name")), targets.get(rid)))
    if not sheets:
        raise ValueError("The .xlsx file has no sheet.")
    name, path = next((s for s in sheets if s[0].lower() == "products"), sheets[0])
    if not path:
        # No relationship part: Excel's default naming.
        path = "xl/worksheets/sheet%d.xml" % (sheets.index((name, path)) + 1)

    shared = []
    sst = part(shared_path, required=False)
    if sst is not None:
        shared = [_xml_text(si) for si in _xml_children(sst, "si")]

    sheet_xml = part(path)
    table = []
    last_row = 0
    for data_node in _xml_children(sheet_xml, "sheetData"):
        for row in _xml_children(data_node, "row"):
            try:
                number = int(row.get("r"))
            except (TypeError, ValueError):
                number = last_row + 1
            last_row = number
            cells, position = {}, 0
            for cell in _xml_children(row, "c"):
                index = _col_index(cell.get("r"))
                index = position if index is None else index
                position = index + 1
                kind = cell.get("t") or "n"
                value_node = next(iter(_xml_children(cell, "v")), None)
                raw = value_node.text if value_node is not None else None
                if kind == "s":
                    try:
                        value = shared[int(raw)]
                    except (TypeError, ValueError, IndexError):
                        value = ""
                elif kind == "inlineStr":
                    value = "".join(_xml_text(i) for i in _xml_children(cell, "is"))
                elif kind == "b":
                    value = "" if raw is None else ("TRUE" if text(raw) == "1" else "FALSE")
                elif kind == "n":
                    value = "" if raw is None or not text(raw) else _xlsx_number(raw)
                else:       # str (formula result), e (error), d (ISO date): as stored
                    value = raw or ""
                cells[index] = text(value)
            width = max(cells) + 1 if cells else 0
            table.append((number, [cells.get(i, "") for i in range(width)]))
    return _rows_from_table(table)


def read_upload_rows(data, file_name):
    """Master sheet bytes -> row dicts: .xlsx by its ZIP magic (whatever the name says),
    else CSV. A legacy .xls / an .xlsx name on a non-ZIP file -> ValueError."""
    data = data or b""
    name = text(file_name).lower()
    if not data.strip():
        raise ValueError("The file is empty.")
    if data[:4] == _XLSX_MAGIC:
        return read_xlsx_rows(data)
    if data[:4] == _OLE_MAGIC or name.endswith(".xls"):
        # A password-protected .xlsx is an OLE container too.
        raise ValueError("Old .xls files and password-protected workbooks are not "
                         "supported: save it as an .xlsx without a password, or as .csv.")
    if name.endswith((".xlsx", ".xlsm")):
        raise ValueError("The file is not an .xlsx workbook. Save it as .xlsx or .csv.")
    return read_csv_rows(data)


def _sheet_number(value):
    """A number typed in the sheet as float, None when unreadable. Arabic-Indic digits
    and separators accepted; a comma only as a thousands separator (see _THOUSANDS_RE)."""
    raw = ascii_digits(value).replace("٫", ".").replace("٬", ",").replace(" ", "")
    if not raw:
        return None
    if "," in raw:
        if not _THOUSANDS_RE.match(raw):
            return None
        raw = raw.replace(",", "")
    try:
        number = float(raw)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def text_to_html(value):
    """Plain sheet text -> Salla description HTML. Escaped; blank line = new <p>; single
    newline = <br>; consecutive lines starting with "- " or "• " = one <ul> of <li>.
    No whitespace between blocks: "<p>a<br>b</p><ul><li>c</li></ul><p>d</p>".
    A value starting with "<" is HTML already and comes back as is (stripped)."""
    value = text(value)
    if not value:
        return ""
    if value.startswith("<"):
        return value
    out = []
    paragraph, bullets = [], []

    def flush_paragraph():
        if paragraph:
            out.append("<p>%s</p>" % "<br>".join(paragraph))
            del paragraph[:]

    def flush_bullets():
        if bullets:
            out.append("<ul>%s</ul>" % "".join("<li>%s</li>" % b for b in bullets))
            del bullets[:]

    for line in value.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = line.strip()
        if not line:
            flush_paragraph()
            flush_bullets()
        elif line.startswith(("- ", "• ")):
            flush_paragraph()
            bullets.append(html.escape(line[2:].strip(), quote=False))
        else:
            flush_bullets()
            paragraph.append(html.escape(line, quote=False))
    flush_paragraph()
    flush_bullets()
    return "".join(out)


def norm_label(value):
    """Comparable label: Arabic-Indic digits -> ASCII, NBSP -> space, spaces collapsed,
    trimmed, casefolded. "  ٥٠٠ مل" == "500 مل"; "Size" == "size"."""
    raw = ascii_digits(value).replace(" ", " ").replace(" ", " ")
    return " ".join(raw.split()).casefold()


_CLAIM_TAG_RE = re.compile(r"<[^<>]*>")


def _claim_text(value):
    return " ".join(text(value).translate(_APOSTROPHES).split()).casefold()


def _claim_texts(value):
    """`value` as the shopper reads it: entities unescaped ("won&#39;t"), HTML tags
    removed both as nothing ("baby-<b>safe</b>") and as a space ("won't<br>scratch"),
    plus the raw text (a plain "pH < 7 > 5" is no tag)."""
    raw = text(value)
    if not raw:
        return []
    out = []
    for variant in (raw, _CLAIM_TAG_RE.sub("", raw), _CLAIM_TAG_RE.sub(" ", raw)):
        variant = _claim_text(html.unescape(variant))
        if variant and variant not in out:
            out.append(variant)
    return out


def flagged_claims(product, phrases):
    """Blocked phrases found in any text of `product` (parse_upload_rows output): names,
    subtitles, promotion titles, descriptions, SEO fields, option names and values, image
    alt, AR and EN. Case-insensitive, curly apostrophes read as straight ones, HTML
    read without its tags and entities (_claim_texts). A phrase
    in Latin letters must start a word ("lick" flags "licked", not "click"); an Arabic
    phrase matches anywhere (Arabic glues prefixes such as و / ال onto words).
    Returns the phrases found, in the order given, each once."""
    if not isinstance(product, dict):
        return []
    texts = []
    for key in _UPLOAD_TEXTS:
        side = product.get(key) or {}
        if isinstance(side, dict):
            texts += [side.get(lang) for lang in _UPLOAD_LANGS]
    for option in product.get("options") or []:
        if isinstance(option, dict):
            texts += [option.get(lang) for lang in _UPLOAD_LANGS]
    for variant in product.get("variants") or []:
        for value in (variant or {}).get("values") or []:
            if isinstance(value, dict):
                texts += [value.get(lang) for lang in _UPLOAD_LANGS]
    texts.append(product.get("image_alt"))
    haystack = "\n".join(v for t in texts for v in _claim_texts(t))
    found = []
    for phrase in phrases or []:
        needle = _claim_text(phrase)
        if not needle or phrase in found:
            continue
        if needle[0].isascii() and needle[0].isalnum():
            hit = re.search(r"(?<![^\W_])" + re.escape(needle), haystack)
        else:
            hit = needle in haystack
        if hit:
            found.append(phrase)
    return found


def _pair(row, base):
    return {lang: text(row.get("%s_%s" % (base, lang))) for lang in _UPLOAD_LANGS}


def parse_upload_rows(rows, max_options=2, max_images=UPLOAD_MAX_IMAGES):
    """Row dicts (read_upload_rows) -> (products, errors, warnings). Rules: spec §3.

    `products`: one dict per handle, in sheet order (shape in the spec §4); products
    with problems are included and carry them in `errors` (they are also in the global
    `errors`, which additionally holds row problems that belong to no product). Every
    message starts with "Row N: " or "<handle>: "."""
    errors, warnings = [], []
    rows = [r for r in rows or [] if isinstance(r, dict)]
    columns = []
    for row in rows:
        columns += [k for k in row if k != "_row" and k not in columns]
    unknown = [c for c in columns if c not in UPLOAD_COLUMNS
               and not _OPTION_COL_RE.match(c) and not _IMAGE_COL_RE.match(c)]
    if unknown:
        warnings.append("Row 1: unknown columns ignored: %s" % ", ".join(unknown))
    option_slots = sorted({int(m.group(1)) for m in map(_OPTION_COL_RE.match, columns) if m})
    image_slots = sorted({int(m.group(1)) for m in map(_IMAGE_COL_RE.match, columns) if m})
    product_cols = (["%s_%s" % (t, l) for t in _UPLOAD_TEXTS for l in _UPLOAD_LANGS]
                    + ["category_ids", "product_type", "image_alt", "salla_product_id"]
                    + ["option%d_name_%s" % (k, l) for k in option_slots for l in _UPLOAD_LANGS]
                    + ["image_%d" % k for k in image_slots])

    products, by_handle, sku_rows = [], {}, {}
    for row in rows:
        number = row.get("_row")
        handle, sku = text(row.get("handle")), text(row.get("sku"))
        if not handle and not sku:
            continue
        if not handle:
            errors.append("Row %s: handle is required (SKU %s)" % (number, sku))
            continue
        product = by_handle.get(handle)
        if product is None:
            product = by_handle[handle] = _new_upload_product(
                row, handle, option_slots, image_slots, max_options, max_images)
            products.append(product)
        else:
            for col in product_cols:
                value = text(row.get(col))
                if value and value != product["_first"].get(col, ""):
                    product["errors"].append(
                        "Row %s: %s differs from row %s, the first row of %s (leave it "
                        "empty on later rows)" % (number, col, product["row"], handle))
        variant = _upload_variant(row, product, option_slots, max_options)
        if sku:
            # Case-insensitive, like _check_parent_skus: Salla's SKU lookup may ignore
            # case, so "abc-1" and "ABC-1" could resolve to the same Salla product.
            if sku.upper() in sku_rows:
                product["errors"].append("Row %s: duplicate SKU %s (also row %s)" % (
                    number, sku, sku_rows[sku.upper()]))
            else:
                sku_rows[sku.upper()] = number
        product["variants"].append(variant)

    for product in products:
        _check_upload_product(product, warnings)
        del product["_first"], product["_slots"]
        variants = product["variants"]
        product["parent_sku"] = (variants[0]["sku"] if not product["options"] and variants
                                 else product["handle"].upper())
    _check_parent_skus(products)
    for product in products:
        errors += product["errors"]
    return products, errors, warnings


def _check_parent_skus(products):
    """The parent SKU of a product with options is its handle in capitals: when it is
    also a SKU of the file, the lookups of both products resolve to the same Salla
    product. Case-insensitive (a Salla SKU search may be). Error on both products."""
    owners = {}
    for product in products:
        for variant in product["variants"]:
            if variant["sku"]:
                owners.setdefault(variant["sku"].upper(), (product, variant["row"]))
    for product in products:
        if not product["options"]:
            continue
        owner = owners.get(product["parent_sku"].upper())
        if not owner:
            continue
        other, row = owner
        product["errors"].append(
            "Row %s: the Salla parent SKU of %s is its handle in capitals (%s), which is "
            "also the SKU of row %s: rename the handle or that SKU" % (
                product["row"], product["handle"], product["parent_sku"], row))
        if other is not product:
            other["errors"].append(
                "Row %s: SKU equals the parent SKU of handle %s (its handle in capitals): "
                "rename the handle or this SKU" % (row, product["handle"]))


def _new_upload_product(row, handle, option_slots, image_slots, max_options, max_images):
    number = row.get("_row")
    product = {"handle": handle, "row": number, "parent_sku": "", "errors": [],
               "variants": [], "options": [], "images": [], "categories": [],
               "option_images": [],
               "_first": {k: text(v) for k, v in row.items() if k != "_row"}}
    for key in _UPLOAD_TEXTS:
        product[key] = _pair(row, key)
    product["description"] = {lang: text_to_html(v)
                              for lang, v in product["description"].items()}
    product["image_alt"] = text(row.get("image_alt"))
    product["salla_product_id"] = clean_id(row.get("salla_product_id"))
    if product["salla_product_id"] and not product["salla_product_id"].isdigit():
        product["errors"].append("Row %s: salla_product_id %r is not a number" % (
            number, product["salla_product_id"]))
    if not UPLOAD_HANDLE_RE.match(handle):
        product["errors"].append(
            "Row %s: handle %r must be 2-61 lowercase letters, digits or dashes, starting "
            "with a letter or digit" % (number, handle))
    ptype = text(row.get("product_type")).lower() or "product"
    if ptype not in UPLOAD_PRODUCT_TYPES:
        product["errors"].append("Row %s: product_type %r must be one of %s" % (
            number, row.get("product_type"), ", ".join(UPLOAD_PRODUCT_TYPES)))
    product["product_type"] = ptype
    for part in re.split(r"[;,]", ascii_digits(row.get("category_ids"))):
        part = part.strip()
        if not part:
            continue
        if part.isdigit():
            product["categories"].append(int(part))
        else:
            product["errors"].append("Row %s: category_ids must be Salla category ids "
                                     "separated by ';' (got %r)" % (number, part))
    # Option slots actually used by this product (name AR or EN set). A slot past
    # max_options is an error, never silently dropped.
    slots = []
    for k in option_slots:
        names = _pair(row, "option%d_name" % k)
        if not any(names.values()):
            continue
        if k > max_options:
            product["errors"].append("Row %s: more than %s options (option%d)" % (
                number, max_options, k))
            continue
        if not names["ar"]:
            product["errors"].append("Row %s: option%d_name_en without option%d_name_ar"
                                     % (number, k, k))
            continue
        slots.append(k)
        product["options"].append(names)
    product["_slots"] = slots
    images, seen_images = [], {}
    for k in image_slots:
        name = text(row.get("image_%d" % k))
        if not name:
            continue
        # Same key as the ZIP lookup (lower-case basename): Apply would upload the file
        # twice.
        key = _basename(name)
        if key in seen_images:
            product["errors"].append("Row %s: image_%d repeats image_%d (%s)" % (
                number, k, seen_images[key], name))
        else:
            seen_images[key] = k
        images.append(name)
    if len(images) > max_images:
        product["errors"].append("Row %s: more than %s images (%s)" % (
            number, max_images, len(images)))
    product["images"] = images[:max_images]
    return product


def _upload_variant(row, product, option_slots, max_options):
    number = row.get("_row")
    problems = product["errors"]
    sku = text(row.get("sku"))
    if not sku:
        problems.append("Row %s: sku is required" % number)
    values = []
    for k in option_slots:
        value = _pair(row, "option%d_value" % k)
        if k in product["_slots"]:
            if not value["ar"]:
                problems.append("Row %s: option%d_value_ar is required (option%d_name_ar "
                                "is set)" % (number, k, k))
            values.append(value)
        elif any(value.values()) and k <= max_options:
            problems.append("Row %s: option%d_value set but option%d_name_ar is empty "
                            "(on the first row of %s)" % (number, k, k, product["handle"]))
        elif any(value.values()):
            problems.append("Row %s: more than %s options (option%d)" % (
                number, max_options, k))
    price = _sheet_number(row.get("price"))
    if not text(row.get("price")):
        problems.append("Row %s: price is required" % number)
    elif price is None or price <= 0:
        problems.append("Row %s: price %r must be a number above 0" % (number, row.get("price")))
        price = None
    sale_price = None
    if text(row.get("sale_price")):
        sale_price = _sheet_number(row.get("sale_price"))
        if sale_price is None or sale_price <= 0:
            problems.append("Row %s: sale_price %r must be a number above 0" % (
                number, row.get("sale_price")))
            sale_price = None
        elif price is not None and sale_price >= price:
            problems.append("Row %s: sale_price %s must be below price %s" % (
                number, fmt_upload_number(sale_price), fmt_upload_number(price)))
    stock = None
    if text(row.get("stock")):
        number_stock = _sheet_number(row.get("stock"))
        if number_stock is None or number_stock < 0 or not number_stock.is_integer():
            problems.append("Row %s: stock %r must be a whole number, 0 or more" % (
                number, row.get("stock")))
        else:
            stock = int(number_stock)
    weight = None
    if text(row.get("weight")):
        weight = _sheet_number(row.get("weight"))
        if weight is None or weight <= 0:
            problems.append("Row %s: weight %r must be a number above 0" % (
                number, row.get("weight")))
            weight = None
    unit = text(row.get("weight_unit")).lower() or "kg"
    if unit not in UPLOAD_WEIGHT_UNITS:
        problems.append("Row %s: weight_unit %r must be kg or g" % (number, row.get("weight_unit")))
        unit = "kg"
    return {"row": number, "sku": sku, "price": price, "sale_price": sale_price,
            "stock": stock, "weight": weight, "weight_unit": unit,
            "barcode": text(row.get("barcode")), "values": values,
            "image": text(row.get("variant_image"))}


def _check_upload_product(product, warnings):
    """Product-wide rules, once every row of the handle is read."""
    handle, number = product["handle"], product["row"]
    problems = product["errors"]
    if not product["name"]["ar"]:
        problems.append("Row %s: name_ar is required" % number)
    if not product["description"]["ar"]:
        problems.append("Row %s: description_ar is required" % number)
    if not product["name"]["en"] or not product["description"]["en"]:
        warnings.append("%s: English name or description empty (Arabic only on Salla)"
                        % handle)
    variants = product["variants"]
    _check_option_images(product, warnings)
    if not product["options"]:
        if variants and variants[0]["barcode"]:
            # Salla keeps barcodes on variants; a product without options has none.
            warnings.append("Row %s: barcode of a product without options is not uploaded"
                            % variants[0]["row"])
        if len(variants) > 1:
            problems.append("%s: %s rows but no options: a product without options has "
                            "exactly one row (set option1_name_ar for variants)" % (
                                handle, len(variants)))
        return
    seen = {}
    for variant in variants:
        combo = tuple(norm_label(v["ar"]) for v in variant["values"])
        if combo in seen:
            problems.append("Row %s: same option values as row %s" % (
                variant["row"], seen[combo]))
        else:
            seen[combo] = variant["row"]


def _check_option_images(product, warnings):
    """variant_image = the photo of the row's option1 value (Size in Wave 1): Salla
    links ONE gallery image per value of one option (spike 2026-11-13), so every row
    of a value names the same file, and an option shown as image swatches needs a
    photo for every value (no partial). The file must be one of image_1 ... image_10:
    Salla links gallery images only, and the 10-image limit stays visible in the
    sheet. Sets product["option_images"] = [(option1 Arabic value, file)] in sheet
    order when the handle has photos and none of these errors."""
    variants = product["variants"]
    named = [v for v in variants if v["image"]]
    if not named:
        return
    problems, handle = product["errors"], product["handle"]
    if not product["options"]:
        for variant in named:
            problems.append("Row %s: variant_image needs option1 (it is the photo of an "
                            "option1 value); a product without options shows image_1"
                            % variant["row"])
        return
    if product["_slots"][:1] != [1]:
        # Only option2 set: values[0] would be option2's, and every message says option1.
        problems.append("Row %s: variant_image needs option1_name_ar (it is the photo of an "
                        "option1 value)" % product["row"])
        return
    gallery = {_basename(name) for name in product["images"]}
    first, order, ok = {}, [], True
    for variant in variants:
        ar = text(variant["values"][0].get("ar")) if variant["values"] else ""
        key = norm_label(ar)
        if not key:
            continue                    # option1_value_ar missing: already an error
        image = variant["image"]
        if not image:
            problems.append(
                "Row %s: variant_image is empty: once a row of %s has one, every row "
                "needs the photo of its option1 value (an image option cannot have a "
                "value without a photo)" % (variant["row"], handle))
            ok = False
            continue
        if _basename(image) not in gallery:
            problems.append(
                "Row %s: variant_image %s is not one of image_1 ... image_%s of %s: add "
                "it to the gallery columns (Salla links a value to a gallery photo)" % (
                    variant["row"], image, UPLOAD_MAX_IMAGES, handle))
            ok = False
        if key not in first:
            first[key] = (variant["row"], image, ar)
            order.append(key)
        elif _basename(first[key][1]) != _basename(image):
            problems.append(
                "Row %s: variant_image %s differs from row %s (%s) for option1 value %s: "
                "one photo per option1 value, the same on each of its rows" % (
                    variant["row"], image, first[key][0], first[key][1], ar))
            ok = False
    if ok:
        product["option_images"] = [(first[k][2], first[k][1]) for k in order]
        # Allowed (two sizes may share a pack shot) but most likely a copy slip.
        owner = {}
        for key in order:
            row, image, ar = first[key]
            other = owner.setdefault(_basename(image), (row, ar))
            if other[0] != row:
                warnings.append("Row %s: option1 values %s and %s (row %s) have the same "
                                "variant_image %s: both show that photo; check the sheet" % (
                                    row, ar, other[1], other[0], image))


def fmt_upload_number(value):
    """12.0 -> "12", 12.5 -> "12.5" (messages and payload strings)."""
    if value is None:
        return ""
    if float(value).is_integer():
        return str(int(value))
    return ("%.6f" % value).rstrip("0").rstrip(".")


def _put(body, key, value):
    """Optional values are omitted, never sent as "" / None / []."""
    if value is None or value == "" or value == []:
        return
    body[key] = value


# Salla body key -> sheet column base (the parsed product's key).
TEXT_FIELDS = (("name", "name"), ("description", "description"), ("subtitle", "subtitle"),
               ("promotion_title", "promotion_title"), ("metadata_title", "seo_title"),
               ("metadata_description", "seo_description"))


def _text_fields(product, lang):
    return {key: text(((product or {}).get(column) or {}).get(lang))
            for key, column in TEXT_FIELDS}


def create_weight(product):
    """(weight, unit) for the POST /products of `product`, None when no row has a weight.

    Salla refuses a create without a weight (422 "weight is required", demo store
    2026-11-10), even for a product with options whose variants get their own weight
    right after. Product without options: its only row. With options: the first row
    in sheet order that has a weight (the variant PUTs then set each one's own).
    A weight of 0 or less counts as none: the parser already refuses it, but a raw
    dict must not slip past the wizard's "no weight, no POST" guard."""
    for variant in product.get("variants") or []:
        weight = variant.get("weight")
        if isinstance(weight, (int, float)) and not isinstance(weight, bool) and weight > 0:
            return weight, text(variant.get("weight_unit") or "kg").lower()
    return None


def product_payload(product, create):
    """Arabic body of POST /products (create=True) or PUT /products/{id} (False).

    Create: name, price (lowest variant price), product_type, status "hidden", sku =
    parent_sku, texts, categories, require_shipping, weight + weight_type from
    create_weight (Salla requires them; omitted only when no row has a weight, which
    the wizard refuses before posting); a product without options also quantity /
    sale_price (barcode is a variant-only field); with options also `options` (names
    and values only: a value price/quantity risks a 422). Update: texts and categories
    only, plus price / sale_price / quantity / weight for a product without options
    (its only variant has no PUT of its own); never status, options, images, sku or
    product_type."""
    variants = product.get("variants") or []
    simple = not product.get("options")
    body = {}
    texts = _text_fields(product, "ar")
    if create:
        prices = [v["price"] for v in variants if v.get("price") is not None]
        _put(body, "name", texts["name"])
        _put(body, "price", min(prices) if prices else None)
        body["product_type"] = product.get("product_type") or "product"
        body["status"] = "hidden"
        _put(body, "sku", product.get("parent_sku"))
    else:
        _put(body, "name", texts["name"])
    for key in ("description", "subtitle", "promotion_title", "metadata_title",
                "metadata_description"):
        _put(body, key, texts[key])
    _put(body, "categories", list(product.get("categories") or []))
    if create:
        body["require_shipping"] = True
    if simple and variants:
        only = variants[0]
        if not create:
            _put(body, "price", only.get("price"))
        _put(body, "quantity", only.get("stock"))
        _put(body, "sale_price", only.get("sale_price"))
        if not create and only.get("weight") is not None:
            body["weight"] = only["weight"]
            body["weight_type"] = only.get("weight_unit") or "kg"
    elif create:
        body["options"] = []
        for index, option in enumerate(product.get("options") or []):
            names = []
            for variant in variants:
                values = variant.get("values") or []
                name = text(values[index].get("ar")) if index < len(values) else ""
                if name and norm_label(name) not in {norm_label(n) for n in names}:
                    names.append(name)
            body["options"].append({"name": text(option.get("ar")), "display_type": "text",
                                    "values": [{"name": n} for n in names]})
    weight = create_weight(product) if create else None
    if weight is not None:
        body["weight"], body["weight_type"] = weight
    return body


def translation_payload(product, lang="en"):
    """Body of the `lang` PUT /products/{id}: the texts of that side, non-empty only.

    Other than "ar": only the texts whose Arabic side is non-empty too
    (translation_dropped lists the others). If Salla writes the EN body over the
    Arabic (as it did with options), the Arabic re-write / restore sends
    translation_payload(product, "ar"), so every key the EN PUT carried must be in that
    body, or an English subtitle would stay in the Arabic store."""
    body = {}
    ar = _text_fields(product, "ar") if lang != "ar" else None
    for key, value in _text_fields(product, lang).items():
        if ar is None or ar[key]:
            _put(body, key, value)
    return body


def translation_dropped(product, lang="en"):
    """Sheet columns ("subtitle_en"...) with a `lang` text left out of
    translation_payload because their Arabic side is empty; [] for "ar"."""
    if lang == "ar":
        return []
    ar, other = _text_fields(product, "ar"), _text_fields(product, lang)
    return ["%s_%s" % (column, lang) for key, column in TEXT_FIELDS
            if other[key] and not ar[key]]


def translation_skip_reason(product, lang="en"):
    """Why the `lang` texts of `product` must not be sent, "" when they can (or when
    there is nothing to send).

    After the `lang` PUT the wizard reads the Arabic NAME back to catch Salla writing
    the English over the Arabic. That check only works when the body carries a name
    that differs from the Arabic one: with name_en empty (the description alone would
    be overwritten unseen) or equal to name_ar (a Latin brand name in both columns), an
    overwrite cannot be told apart from a kept Arabic name."""
    if not translation_payload(product, lang):
        return ""
    names = product.get("name") or {}
    other = text(names.get(lang))
    if not other:
        return "name_%s is empty" % lang
    if norm_label(other) == norm_label(names.get("ar")):
        return "name_%s is the same as name_ar" % lang
    return ""


def _detail_options(detail):
    options = (detail or {}).get("options") if isinstance(detail, dict) else None
    return [o for o in options or [] if isinstance(o, dict)]


def _option_values(option):
    return [v for v in option.get("values") or [] if isinstance(v, dict)]


def _find_option(detail, name_ar):
    key = norm_label(name_ar)
    return next((o for o in _detail_options(detail) if norm_label(o.get("name")) == key), None)


def detail_skus(detail):
    """Salla variants (skus[]) of a product detail."""
    skus = (detail or {}).get("skus") if isinstance(detail, dict) else None
    return [s for s in skus or [] if isinstance(s, dict)]


def match_variants(product, detail):
    """Sheet variants <-> Salla variants -> (pairs, missing_rows, extra_variant_ids).

    pairs = [(sheet_variant, salla_variant)]; a sheet variant matches the Salla variant
    whose related_option_values equal (as a set) the ids of its Arabic values, each found
    by norm_label in the Salla option of the same Arabic name. missing_rows = sheet rows
    with no Salla variant (a value or option the store lacks); extra_variant_ids = Salla
    variants no sheet row matched. A product without options -> ([], [], [])."""
    options = product.get("options") or []
    if not options:
        return [], [], []
    value_ids = []
    for option in options:
        salla = _find_option(detail, option.get("ar"))
        value_ids.append({norm_label(v.get("name")): clean_id(v.get("id"))
                          for v in _option_values(salla)} if salla else {})
    by_combo = {}
    for sku in detail_skus(detail):
        combo = frozenset(clean_id(v) for v in sku.get("related_option_values") or []
                          if clean_id(v))
        if combo:
            by_combo.setdefault(combo, sku)
    pairs, missing, used = [], [], set()
    for variant in product.get("variants") or []:
        ids = []
        for index, value in enumerate(variant.get("values") or []):
            if index < len(value_ids):
                ids.append(value_ids[index].get(norm_label(value.get("ar")), ""))
        salla = by_combo.get(frozenset(ids)) if ids and all(ids) else None
        if salla is None:
            missing.append(variant.get("row"))
            continue
        pairs.append((variant, salla))
        used.add(clean_id(salla.get("id")))
    extra = [clean_id(s.get("id")) for s in detail_skus(detail)
             if clean_id(s.get("id")) and clean_id(s.get("id")) not in used]
    return pairs, missing, extra


def _has_options(detail):
    """True when a Salla product detail has options: an option list, or a variant tied
    to option values."""
    return bool(_detail_options(detail)) or any(
        any(clean_id(v) for v in s.get("related_option_values") or [])
        for s in detail_skus(detail))


def structure_problem(product, detail):
    """Why the existing Salla product `detail` cannot take this sheet product's writes,
    "" when it can.

    A SKU lookup can land on an old listing with another shape (a simple product whose
    sku is now one size of a product with options, or the reverse): writing this
    handle's copy, prices or images there would damage it. Sheet product with options:
    the Salla product needs options, variants (skus) and a variant for every sheet row.
    Simple sheet product: the Salla product must have no options."""
    if not product.get("options"):
        if _has_options(detail):
            return "the Salla product has options/variants and this handle has none"
        return ""
    if not _detail_options(detail) or not detail_skus(detail):
        return "the Salla product has no options/variants and this handle has %s option(s)" \
            % len(product["options"])
    missing = match_variants(product, detail)[1]
    if missing:
        return ("rows %s have no matching Salla variant: add the option value in Salla by "
                "hand, the uploader never edits options") % ", ".join(map(str, missing))
    return ""


def sku_answer_product_id(data):
    """Salla product id of a GET /products/sku/{sku} answer (`data`), "" if none.

    For a variant SKU the answer may be the variant itself (unverified, spike finding
    3): its parent id (`product_id` / `product.id`) wins. A variant without a readable
    parent id gives "", not its own id: taken as a product id, every re-run of a
    product with options would see two Salla ids. The keyword search finds the parent
    instead."""
    if not isinstance(data, dict):
        return ""
    parent = data.get("product")
    for value in (data.get("product_id"),
                  parent.get("id") if isinstance(parent, dict) else None):
        if clean_id(value):
            return clean_id(value)
    if any(clean_id(v) for v in data.get("related_option_values") or []):
        return ""
    return detail_id(data)


def keyword_match_ids(items, sku, complete, skus_of=None):
    """Salla ids of the GET /products?keyword=<sku> items whose SKUs (own or variants')
    really contain `sku`: the search is fuzzy. `items` = every page read, `complete` =
    the listing reached its last page (salla.backend._list_pages), `skus_of(item)` =
    SKU reader (default product_skus).

    No match on an incomplete listing -> ValueError: the product may sit on a page that
    was not read, and the caller would create a second copy of it in Salla."""
    skus_of = skus_of or product_skus
    sku = text(sku)
    ids = []
    for item in items or []:
        if isinstance(item, dict) and sku and sku in skus_of(item):
            pid = detail_id(item)
            if pid and pid not in ids:
                ids.append(pid)
    if not ids and not complete:
        raise ValueError("lookup inconclusive for SKU %s: the Salla search returned more "
                         "results than were read; set salla_product_id in the sheet" % sku)
    return ids


def unlisted_combinations(product):
    """How many option-value combinations Salla creates for this handle that have no
    row in the sheet. Salla builds the full cross product of the option values on
    create (Size x Scent); a missing combination becomes a variant with the product's
    lowest price and default stock, sellable once the product is published. 0 for a
    simple product or a full grid."""
    options = product.get("options") or []
    variants = product.get("variants") or []
    if not options or not variants:
        return 0
    per_option = [set() for _o in options]
    combos = set()
    for variant in variants:
        values = variant.get("values") or []
        labels = tuple(norm_label((values[i] or {}).get("ar")) if i < len(values) else ""
                       for i in range(len(options)))
        for i, label in enumerate(labels):
            if label:
                per_option[i].add(label)
        combos.add(labels)
    total = 1
    for labels in per_option:
        total *= max(len(labels), 1)
    return max(total - len(combos), 0)


def simple_changes(product, detail):
    """Product-level values Apply would change on an existing Salla product without
    options -> [(label, sheet value, Salla value)]: price, sale_price, stock (Salla
    `quantity`), weight (+ unit). Same rules as the update body: an unset sheet value
    is not sent, so it is not a change. Products with options -> [] (their values live
    on the variants)."""
    variants = product.get("variants") or []
    if product.get("options") or not variants or not isinstance(detail, dict):
        return []
    only = variants[0]
    out = []
    for label, sheet_key, salla_key in (("price", "price", "price"),
                                        ("sale_price", "sale_price", "sale_price"),
                                        ("stock", "stock", "quantity")):
        value = only.get(sheet_key)
        if value is None or value == "":
            continue
        current = detail.get(salla_key)
        if not _same_number(value, current):
            out.append((label, value, _shown(current)))
    weight, unit = only.get("weight"), text(only.get("weight_unit") or "kg").lower()
    if weight is not None and not same_weight(weight, unit, detail.get("weight"),
                                              detail.get("weight_type")):
        salla_unit = text(detail.get("weight_type"))
        current = _shown(detail.get("weight"))
        out.append(("weight", "%s %s" % (fmt_upload_number(weight), unit),
                    "%s %s" % (current, salla_unit) if current != "" and salla_unit
                    else current))
    return out


def _shown(value):
    """A Salla number as a message shows it: 12.0 -> 12, unreadable -> ""."""
    shown = money(value)
    if shown is not None and shown.is_integer():
        shown = int(shown)
    return "" if shown is None else shown


def _same_number(a, b):
    a, b = money(a), money(b)
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) < 0.005


WEIGHT_TO_KG = {"kg": 1.0, "g": 0.001}


def weight_kg(value, unit):
    """`value` in `unit` (kg / g, any case) as kg; None when the value is unreadable or
    the unit is another one."""
    number = money(value)
    factor = WEIGHT_TO_KG.get(text(unit).lower() or "kg")
    if number is None or factor is None:
        return None
    return number * factor


def same_weight(sheet_value, sheet_unit, salla_value, salla_unit):
    """True when the sheet weight is already Salla's. Salla may keep or echo the weight
    in another unit than the sheet (600 g read back as 0.6 kg, unverified): when it
    returns a unit (`salla_unit` non-empty), both sides are compared in kg, to half a
    gram; a unit other than kg / g is never the same. Without a unit the numbers are
    compared as they are."""
    if not text(salla_unit):
        return _same_number(sheet_value, salla_value)
    a, b = weight_kg(sheet_value, sheet_unit), weight_kg(salla_value, salla_unit)
    if a is None or b is None:
        return False
    return abs(a - b) < 0.0005


def variant_payload(variant, current=None):
    """Body of PUT /products/variants/{id}: sku, price, sale_price, stock_quantity,
    weight (+ weight_type, the unit of the sheet), barcode. Never cost_price. Unset
    sheet values are not sent (a blank stock never zeroes Salla's). With `current` (the
    Salla variant) only what differs; {} = nothing to do."""
    full = {}
    _put(full, "sku", text(variant.get("sku")))
    _put(full, "price", variant.get("price"))
    _put(full, "sale_price", variant.get("sale_price"))
    _put(full, "stock_quantity", variant.get("stock"))
    if variant.get("weight") is not None:
        full["weight"] = variant["weight"]
        full["weight_type"] = variant.get("weight_unit") or "kg"
    _put(full, "barcode", text(variant.get("barcode")))
    if current is None:
        return full
    if not isinstance(current, dict):
        current = {}
    body = {}
    for key, value in full.items():
        if key in ("price", "sale_price", "stock_quantity"):
            same = _same_number(value, current.get(key))
        elif key == "weight":
            same = same_weight(value, full["weight_type"], current.get("weight"),
                               current.get("weight_type"))
        elif key == "weight_type":
            # Part of the weight comparison: 600 g and 0.6 kg are the same weight, and
            # resending it on every run would never end.
            same = True
        else:
            same = text(value) == text(current.get(key))
        if not same:
            body[key] = value
    if "weight" in body or "weight_type" in body:
        # The weight means nothing without its unit: always sent together.
        body["weight"], body["weight_type"] = full["weight"], full["weight_type"]
    return body


def detail_images(detail):
    """Images (dicts) of a Salla product detail."""
    images = (detail or {}).get("images") if isinstance(detail, dict) else None
    return [i for i in images or [] if isinstance(i, dict)]


def detail_status(detail):
    """Status slug of a Salla product ("hidden", "sale", "out"), "" if unreadable."""
    status = (detail or {}).get("status") if isinstance(detail, dict) else None
    if isinstance(status, dict):
        status = status.get("slug") or status.get("name")
    return _canon_status(status)


def hide_marker_ref(product_id="", sku=""):
    """Key of a "must stay hidden" marker (wizard table salla.product.hide):
    "product:<Salla id>", else "sku:<parent SKU, upper case>" (written before a create,
    when the id is not known yet; Salla's SKU lookup ignores case), "" when neither."""
    pid = clean_id(product_id)
    if pid:
        return "product:%s" % pid
    sku = text(sku).upper()
    return "sku:%s" % sku if sku else ""


def hide_marker_left(markers, product_id, sku):
    """True when `markers` (refs read at the start of a run) hold the Salla product
    `product_id` or the parent `sku`: a previous run wrote to that product (created
    here, or hidden before) and did not confirm it hidden again (worker killed, or both
    hide calls failed). It must be treated as hidden before this run."""
    refs = {hide_marker_ref(product_id=product_id), hide_marker_ref(sku=sku)} - {""}
    return bool(refs & set(markers or ()))


# A marker exists for the NEXT run. Past this age the product may have been reviewed
# and published on purpose by Ops (the uploader never publishes), so its status is no
# longer put back to hidden: the run only reports the marker.
HIDE_MARKER_MAX_AGE = timedelta(hours=24)


def hide_marker_stale(marked, product_id, sku, now, max_age=HIDE_MARKER_MAX_AGE):
    """True when `marked` ({ref: when it was last marked, naive UTC}) holds a marker
    of the Salla product `product_id` or the parent `sku` and NONE of its markers is
    younger than `max_age` (an undated one counts as old). False when it has no
    marker, or one recent enough to act on."""
    refs = {hide_marker_ref(product_id=product_id), hide_marker_ref(sku=sku)} - {""}
    found = [(marked or {})[ref] for ref in refs if ref in (marked or {})]
    if not found:
        return False
    return not any(when and now - when < max_age for when in found)


def writes_stock(product, detail):
    """True when an update of the existing Salla product `detail` would write stock
    (product quantity, or a variant's stock_quantity): Salla then publishes it by
    itself (spike 2026-11-10: a variant PUT with stock turned a product "sale")."""
    if not product.get("options"):
        return any(label == "stock" for label, new, current in simple_changes(product, detail))
    pairs, missing, extra = match_variants(product, detail)
    return any("stock_quantity" in variant_payload(variant, current)
               for variant, current in pairs)


def detail_id(detail):
    """Id of a Salla product detail, "" if absent."""
    return clean_id(detail.get("id")) if isinstance(detail, dict) else ""


def detail_name(detail, lang="ar"):
    """Name of a Salla product: a string, or {ar, en} on a multilingual answer."""
    name = (detail or {}).get("name") if isinstance(detail, dict) else None
    if isinstance(name, dict):
        name = name.get(lang)
    return text(name)


def _basename(name):
    return text(name).replace("\\", "/").rsplit("/", 1)[-1].lower()


def images_to_attach(images, existing_count, available):
    """Images still to upload -> (todo, stop_reason).

    Salla already holds `existing_count` images, taken to be the first ones of the
    sheet. todo = [(sort, name)] for sheet images existing_count+1 ... n (n <= 10), in
    order, stopping at the first one not in `available` (ZIP names, compared by
    lower-case basename): later images would land at the wrong position. stop_reason =
    "<name> not in the ZIP", else None."""
    images = [text(i) for i in images or [] if text(i)][:UPLOAD_MAX_IMAGES]
    existing = max(0, int(existing_count or 0))
    if existing >= len(images):
        return [], None
    have = {_basename(a) for a in available or []}
    todo = []
    for sort in range(existing + 1, len(images) + 1):
        name = images[sort - 1]
        if _basename(name) not in have:
            return todo, "%s not in the ZIP" % name
        todo.append((sort, name))
    return todo, None


def translation_kept(before_ar, after_ar):
    """True when the Arabic name read back after an English write is still the one
    written (norm_label): False = the EN write overwrote the Arabic text."""
    if isinstance(after_ar, dict):
        after_ar = after_ar.get("ar")
    if isinstance(before_ar, dict):
        before_ar = before_ar.get("ar")
    return norm_label(before_ar) == norm_label(after_ar)


def english_kept(name_en, detail_en):
    """True when the product read back with lang "en" shows `name_en` (norm_label).
    Spike 2026-11-10: the EN PUT answered 200 and kept the Arabic, but the EN read
    still showed the Arabic name, so a 200 alone does not prove English is stored."""
    return bool(norm_label(name_en)) and \
        norm_label(name_en) == norm_label(detail_name(detail_en, "en"))


# Key of the English name inside `translations.en` of a Salla option / option value
# (spike run 4, 2026-11-10, English enabled): PUT .../options/{id} with lang ar and
# {"name": <Arabic>, "translations": {"en": {"option_name": EN}}} keeps the Arabic and
# shows EN with lang en; same for values with "option_details_name". The key "name"
# inside translations.en is silently ignored, and a lang en {"name": EN} PUT writes
# OVER the Arabic: never send that.
OPTION_EN_KEYS = {"option": "option_name", "value": "option_details_name"}


def _lang_label(value, lang="ar"):
    """A Salla name: a string, or {ar, en} on a multilingual answer."""
    if isinstance(value, dict):
        value = value.get(lang)
    return text(value)


def _current_english(item, kind):
    """English name of a Salla option / value from its `translations` (a detail read
    with ?with=translations), "" when unknown."""
    entries = item.get("translations") if isinstance(item, dict) else None
    entry = entries.get("en") if isinstance(entries, dict) else None
    return text(entry.get(OPTION_EN_KEYS[kind])) if isinstance(entry, dict) else ""


def option_english_names(product):
    """Sheet side of the English option / value names -> (names, skipped).

    names = [(kind, slot, ar, en)] in sheet order, each option followed by its values:
    kind "option" (option `slot`, 0-based, named `ar`) or "value" (value `ar` of
    option `slot`, each Arabic value once, by norm_label). Option names are product
    level (first row of the handle, like the Arabic). A value's English is taken from
    any row that has it: rows left empty inherit it, rows that disagree skip it.
    skipped = reasons for the names left out: English empty, the same as the Arabic
    (the read-back could not tell a kept Arabic from an overwrite), or different
    English for one Arabic value."""
    names, skipped = [], []
    for slot, option in enumerate((product or {}).get("options") or []):
        label = "option%d %s" % (slot + 1, text(option.get("ar")))
        en = text(option.get("en"))
        if not en:
            skipped.append("%s: option%d_name_en is empty" % (label, slot + 1))
        elif norm_label(en) == norm_label(option.get("ar")):
            skipped.append("%s: the English name is the same as the Arabic" % label)
        else:
            names.append(("option", slot, text(option.get("ar")), en))
        values, order = {}, []
        for variant in product.get("variants") or []:
            pairs = variant.get("values") or []
            if slot >= len(pairs):
                continue
            ar = text(pairs[slot].get("ar"))
            key = norm_label(ar)
            if not key:
                continue
            if key not in values:
                values[key] = {"ar": ar, "en": {}, "rows": []}
                order.append(key)
            value_en = text(pairs[slot].get("en"))
            if value_en:
                values[key]["en"].setdefault(norm_label(value_en), value_en)
                values[key]["rows"].append(variant.get("row"))
        for key in order:
            value = values[key]
            where = "option%d value %s" % (slot + 1, value["ar"])
            if not value["en"]:
                skipped.append("%s: option%d_value_en is empty on every row" % (
                    where, slot + 1))
            elif len(value["en"]) > 1:
                skipped.append("%s: different English on rows %s (%s)" % (
                    where, ", ".join(map(str, value["rows"])),
                    ", ".join(value["en"].values())))
            else:
                en = next(iter(value["en"].values()))
                if norm_label(en) == key:
                    skipped.append("%s: the English name is the same as the Arabic" % where)
                else:
                    names.append(("value", slot, value["ar"], en))
    return names, skipped


def option_translation_payloads(product, detail):
    """English option / value names to write -> (writes, skipped, unchanged).

    `detail` = the Salla product read with lang "ar" (ideally ?with=translations, which
    gives the current English). writes = [(kind, salla_id, body)] in sheet order:
    kind "option" -> PUT /products/options/{id}, "value" -> PUT
    /products/options/values/{id}, both sent with lang "ar". body = {"name": <Salla's
    CURRENT Arabic name>, "translations": {"en": {<OPTION_EN_KEYS[kind]>: EN}}}: the
    Arabic comes from Salla, never from the sheet, so the write can never change it.
    Never values / price / quantity (an option PUT with "values" may rebuild the
    variants). Matching by Arabic name (norm_label), like match_variants; a Salla
    option or value that is missing or matches twice is skipped. unchanged = names
    whose current Salla English already equals the sheet's (nothing to do).
    skipped = option_english_names reasons + the matching ones."""
    names, skipped = option_english_names(product)
    options = _detail_options(detail)
    sheet_options = (product or {}).get("options") or []
    found, problem = {}, {}
    for slot, option in enumerate(sheet_options):
        key = norm_label(option.get("ar"))
        hits = [o for o in options if norm_label(_lang_label(o.get("name"))) == key]
        label = "option%d %s" % (slot + 1, text(option.get("ar")))
        if not hits:
            problem[slot] = "%s: not in the Salla product" % label
        elif len(hits) > 1:
            problem[slot] = "%s: matches %s Salla options" % (label, len(hits))
        else:
            found[slot] = hits[0]
    for slot in sorted(problem):
        if any(s == slot for kind, s, ar, en in names):
            skipped.append(problem[slot] + " (its English names are not sent)")
    writes, unchanged = [], 0
    for kind, slot, ar, en in names:
        option = found.get(slot)
        if option is None:
            continue
        if kind == "option":
            item, where = option, "option%d %s" % (slot + 1, ar)
        else:
            where = "option%d value %s" % (slot + 1, ar)
            hits = [v for v in _option_values(option)
                    if norm_label(_lang_label(v.get("name"))) == norm_label(ar)]
            if len(hits) != 1:
                skipped.append("%s: %s" % (where, "not in the Salla option" if not hits
                                           else "matches %s Salla values" % len(hits)))
                continue
            item = hits[0]
        item_id, salla_ar = clean_id(item.get("id")), _lang_label(item.get("name"))
        if not item_id or not salla_ar:
            skipped.append("%s: the Salla %s has no id or Arabic name" % (where, kind))
            continue
        current = _current_english(item, kind)
        if current and norm_label(current) == norm_label(en):
            unchanged += 1
            continue
        writes.append((kind, item_id, {
            "name": salla_ar, "translations": {"en": {OPTION_EN_KEYS[kind]: en}}}))
    return writes, skipped, unchanged


def _detail_item(detail, kind, item_id):
    """The option (kind "option") or option value ("value") `item_id` of a Salla
    product detail, None when absent."""
    item_id = clean_id(item_id)
    if not item_id:
        return None
    for option in _detail_options(detail):
        if kind == "option":
            if clean_id(option.get("id")) == item_id:
                return option
            continue
        for value in _option_values(option):
            if clean_id(value.get("id")) == item_id:
                return value
    return None


def detail_option_name(detail, kind, item_id, lang="ar"):
    """Name of the option (kind "option") or option value ("value") `item_id` in a
    Salla product read with `lang`; None when it is not in the detail."""
    item = _detail_item(detail, kind, item_id)
    return None if item is None else _lang_label(item.get("name"), lang)


def _image_sort(value):
    """Gallery position of a Salla image (`sort`), None when not a whole number."""
    found = ascii_digits(text(value))
    # isdecimal, not isdigit: "²" is a digit that int() refuses.
    return int(found) if found.isdecimal() else None


def gallery_image_ids(images, existing, attached=None):
    """Salla image id of each sheet gallery image -> ({basename: id}, reason).

    existing = Salla's gallery (detail_images) BEFORE this run's attaches. As in
    images_to_attach, those are the first images of the sheet, and the uploader POSTs
    sheet image k with sort=k: sheet image k <-> the Salla image whose sort is k.
    attached = {sort: id} of this run's POST /products/{id}/images answers (spike
    2026-11-13: the same ids as the detail's images[]). The existing ones are never
    guessed: more Salla images than sheet images, a missing id, or sorts that are not
    exactly 1..N (an image deleted, added or moved by hand: ranking them would link the
    wrong photo) leave them out and reason says why ("" otherwise). If Salla renumbers
    the sorts after a delete, a delete cannot be seen here (doc §8)."""
    names = [text(i) for i in images or [] if text(i)][:UPLOAD_MAX_IMAGES]
    ids, reason = {}, ""
    gallery = [i for i in existing or [] if isinstance(i, dict)]
    if gallery:
        sorts = [_image_sort(i.get("sort")) for i in gallery]
        gids = [clean_id(i.get("id")) for i in gallery]
        if len(gallery) > len(names):
            reason = ("Salla has %s images and the sheet %s: which photo is which cannot "
                      "be told; make the gallery in Salla match image_1..image_N" % (
                          len(gallery), len(names)))
        elif not all(gids) or len(set(gids)) < len(gids):
            reason = ("Salla's images have no readable id: check that the gallery in Salla "
                      "matches image_1..image_N")
        elif sorted(s for s in sorts if s is not None) != list(range(1, len(gallery) + 1)) \
                or None in sorts:
            reason = ("Salla's images are not in the uploader's 1..%s order (deleted, added "
                      "or moved by hand): which photo is which cannot be told; make the "
                      "gallery in Salla match image_1..image_N" % len(gallery))
        else:
            for sort, gid in zip(sorts, gids):
                ids[_basename(names[sort - 1])] = gid
    for sort, gid in (attached or {}).items():
        sort = _image_sort(sort)
        if sort and sort <= len(names) and clean_id(gid):
            ids[_basename(names[sort - 1])] = clean_id(gid)
    return ids, reason


def option_image_plan(product, detail, image_ids, pending=()):
    """Photo per option1 value (variant_image) -> (option_write, value_writes,
    linked, problems).

    detail = the Salla product read with lang "ar" after the gallery attach (options
    with display_type / display_value, images). image_ids = gallery_image_ids. pending
    = files a dry run would attach first (no id yet): planned with body None, never
    sent. option_write = (option id, {"name": <Salla's Arabic>, "display_type":
    "image"}), None when Salla already shows it as images. value_writes = [(value id,
    Arabic value, file, body)], body = {"name": <Salla's Arabic>, "display_value":
    "<image id>"} (a string; spike 2026-11-13); a value whose display_value or
    hashed_display_value already is that id is in linked [(Arabic value, file)].
    Never "values" in the option body (Salla rebuilds the variants), never price /
    quantity in a value body. Matching by Arabic name (norm_label), like
    match_variants. Any problem (option1 or a value missing or matching twice in
    Salla, a Salla value with no photo in the sheet, an image id unknown or not in
    the gallery) -> (None, [], linked, problems): nothing is written for the product,
    an image option must not end up with a value lacking its photo."""
    links = (product or {}).get("option_images") or []
    options = (product or {}).get("options") or []
    if not links or not options:
        return None, [], [], []
    option_ar = text(options[0].get("ar"))
    label = "option1 %s" % option_ar
    hits = [o for o in _detail_options(detail)
            if norm_label(_lang_label(o.get("name"))) == norm_label(option_ar)]
    if len(hits) != 1:
        return None, [], [], ["%s: %s" % (label, "not in the Salla product" if not hits
                                         else "matches %s Salla options" % len(hits))]
    option = hits[0]
    option_id, option_name = clean_id(option.get("id")), _lang_label(option.get("name"))
    if not option_id or not option_name:
        return None, [], [], ["%s: the Salla option has no id or Arabic name" % label]
    gallery = {clean_id(i.get("id")) for i in detail_images(detail)} - {""}
    pending = {_basename(name) for name in pending or ()}
    values = _option_values(option)
    writes, linked, problems, covered = [], [], [], set()
    for ar, name in links:
        where = "option1 value %s" % ar
        found = [v for v in values if norm_label(_lang_label(v.get("name"))) == norm_label(ar)]
        # Every match has this row: an ambiguous pair is not also "without a row".
        covered.update(id(v) for v in found)
        if len(found) != 1:
            problems.append("%s: %s" % (where, "not in the Salla option" if not found
                                        else "matches %s Salla values" % len(found)))
            continue
        value = found[0]
        value_id, value_name = clean_id(value.get("id")), _lang_label(value.get("name"))
        if not value_id or not value_name:
            problems.append("%s: the Salla value has no id or Arabic name" % where)
            continue
        image_id = clean_id((image_ids or {}).get(_basename(name)))
        if not image_id:
            if _basename(name) in pending:
                writes.append((value_id, ar, name, None))
            else:
                problems.append("%s: no Salla image id for %s (not attached, or Salla's "
                                "answer had no id: see the image messages, then re-upload "
                                "the images with Images Only)" % (where, name))
            continue
        if image_id not in gallery:
            problems.append("%s: image #%s (%s) is not in the Salla gallery (check that "
                            "the gallery in Salla matches image_1..image_N, then run "
                            "Images Only again)" % (where, image_id, name))
            continue
        if image_id in (clean_id(value.get("display_value")),
                        clean_id(value.get("hashed_display_value"))):
            linked.append((ar, name))
            continue
        writes.append((value_id, ar, name, {"name": value_name, "display_value": image_id}))
    for value in values:
        if id(value) not in covered:
            problems.append("%s: Salla value %s has no variant_image row (an image option "
                            "needs a photo for every value)" % (
                                label, _lang_label(value.get("name"))
                                or "#%s" % clean_id(value.get("id"))))
    if problems:
        return None, [], linked, problems
    option_write = None
    if text(option.get("display_type")).lower() != "image":
        option_write = (option_id, {"name": option_name, "display_type": "image"})
    return option_write, writes, linked, problems


def option_english_lost(before, after, written):
    """What the photo-link PUTs changed in the names -> (restores, unknown, arabic).

    Not tested on the demo (2026-11-13): whether PUT {name, display_type} /
    {name, display_value} keeps the English of the option / value. before / after =
    the product read with lang "ar" and ?with=translations right before and after
    those PUTs; written = [(kind, id)] that were (or may have been) PUT. Over-including
    is harmless: only a real change acts.
    - restores = [(kind, id, {"name": <the Arabic BEFORE>, "translations": {"en":
      {OPTION_EN_KEYS[kind]: <the English before>}}})] for an English that existed
      before and is gone or different after (the v17.0.5.0.2 path, lang ar). The
      Arabic comes from `before`: a moved Arabic is never written back as if right.
    - unknown = [(kind, id, English before)]: missing from `after` or without an
      Arabic name there; checked by hand.
    - arabic = [(kind, id, Arabic before, Arabic after)] whose Arabic moved and that
      are NOT in restores (a restore already puts the Arabic back): the caller puts
      {"name": <Arabic before>} back, as _option_english_kept does.
    No English before -> no restore (Salla's own English, not the sheet's, is what
    gets put back)."""
    restores, unknown, arabic = [], [], []
    for kind, item_id in written or []:
        if kind not in OPTION_EN_KEYS:
            continue
        old = _detail_item(before, kind, item_id)
        old_name = _lang_label(old.get("name")) if old else ""
        if not old_name:
            continue                        # nothing known to compare or put back
        english = _current_english(old, kind)
        new = _detail_item(after, kind, item_id)
        name = _lang_label(new.get("name")) if new else ""
        if not name:
            if english:
                unknown.append((kind, clean_id(item_id), english))
            continue
        if english and norm_label(_current_english(new, kind)) != norm_label(english):
            restores.append((kind, clean_id(item_id), {
                "name": old_name, "translations": {"en": {OPTION_EN_KEYS[kind]: english}}}))
        elif norm_label(name) != norm_label(old_name):
            arabic.append((kind, clean_id(item_id), old_name, name))
    return restores, unknown, arabic


def option_image_lost(detail, option_id, links):
    """Photo links missing in `detail` (a lang "ar" read) -> [str].

    option_id = option1's id, which must show display_type "image" ("" = not checked:
    the option was put back to text); links = [(value id, image id, label)] that must
    still carry the image id (display_value or hashed_display_value). Used after the
    names are put back: those PUTs carry neither field, and might drop them as the
    link PUT might drop the English."""
    lost = []
    option = _detail_item(detail, "option", option_id) if clean_id(option_id) else None
    if clean_id(option_id) and option is None:
        lost.append("option #%s not in Salla's answer" % clean_id(option_id))
    elif option is not None and text(option.get("display_type")).lower() != "image":
        lost.append("option %s is no longer image swatches (%s)" % (
            _lang_label(option.get("name")) or "#%s" % clean_id(option_id),
            text(option.get("display_type")) or "?"))
    for value_id, image_id, label in links or []:
        value = _detail_item(detail, "value", value_id)
        if value is None:
            lost.append("value %s not in Salla's answer" % label)
        elif clean_id(image_id) not in (clean_id(value.get("display_value")),
                                        clean_id(value.get("hashed_display_value"))):
            lost.append("value %s lost its photo" % label)
    return lost


def option_display_type(detail, option_id):
    """display_type of an option in a Salla product detail, "" when unknown."""
    option = _detail_item(detail, "option", option_id)
    return text(option.get("display_type")).lower() if option else ""


# JPEG start-of-frame markers (baseline, progressive, lossless...): they carry the size.
# C4 / C8 / CC are DHT / JPG / DAC, not frames.
_JPEG_SOF = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}


def image_size(data):
    """(width, height) from the header of a PNG, JPEG or WebP image, None when the
    format is not one of those or the bytes end before the size.

    Without Pillow on purpose: Pillow on odoo.sh has no WebP support (spike
    2026-11-10), so it cannot even open a WebP to read its size. Only header bytes
    are needed: PNG and WebP sizes sit in the first 30 bytes; a JPEG's SOF follows
    its EXIF / ICC segments and can be tens of KB in, so a None on a truncated JPEG
    means "read more", not "unreadable"."""
    if not isinstance(data, (bytes, bytearray)):
        return None
    data = bytes(data)
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        if len(data) < 24 or data[12:16] != b"IHDR":
            return None
        return _positive_size(int.from_bytes(data[16:20], "big"),
                              int.from_bytes(data[20:24], "big"))
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return _webp_size(data)
    if data[:2] == b"\xff\xd8":
        return _jpeg_size(data)
    return None


def _positive_size(width, height):
    return (width, height) if width > 0 and height > 0 else None


def _webp_size(data):
    chunk, body = data[12:16], data[20:]
    if chunk == b"VP8 ":
        # Lossy: 3-byte frame tag, start code 9d 01 2a, then 14-bit width / height
        # (the top 2 bits are the scaling factor).
        if len(body) < 10 or body[3:6] != b"\x9d\x01\x2a":
            return None
        return _positive_size(int.from_bytes(body[6:8], "little") & 0x3FFF,
                              int.from_bytes(body[8:10], "little") & 0x3FFF)
    if chunk == b"VP8L":
        # Lossless: signature 0x2f, then width-1 and height-1 in 14 bits each.
        if len(body) < 5 or body[0] != 0x2F:
            return None
        bits = int.from_bytes(body[1:5], "little")
        return _positive_size((bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1)
    if chunk == b"VP8X":
        # Extended (alpha, animation, EXIF): canvas width-1 / height-1 in 24 bits each.
        if len(body) < 10:
            return None
        return _positive_size(int.from_bytes(body[4:7], "little") + 1,
                              int.from_bytes(body[7:10], "little") + 1)
    return None


def _jpeg_size(data):
    i, n = 2, len(data)
    while i < n:
        if data[i] != 0xFF:
            return None
        while i < n and data[i] == 0xFF:
            # Fill bytes before a marker are allowed.
            i += 1
        if i >= n:
            return None
        marker = data[i]
        i += 1
        if marker == 0x01 or 0xD0 <= marker <= 0xD8:
            continue                       # no length field
        if marker in (0xD9, 0xDA):
            return None                    # end of image / scan data before any SOF
        if i + 2 > n:
            return None
        length = int.from_bytes(data[i:i + 2], "big")
        if length < 2:
            return None
        if marker in _JPEG_SOF:
            if i + 7 > n:
                return None
            return _positive_size(int.from_bytes(data[i + 5:i + 7], "big"),
                                  int.from_bytes(data[i + 3:i + 5], "big"))
        i += length
    return None


# ================================================================== review rewards
# A star review of a Salla order earns the customer ONE coupon per order, created in
# Salla by API and sent from Odoo (salla_review.py). Verified on the demo store
# (CLAUDE.md §14): the GET /reviews/{id} shape and the POST /coupons body. NOT
# verified: the review.added webhook body (never seen) -> read only through the
# tolerant review_id_from_webhook / review_webhook_order_hint, and the review is
# always re-read from the API before acting.
REVIEW_EVENT = "review.added"
# Only this type earns a coupon: the product-page box creates type "ask" questions
# with order_id null (demo store, 2026-11-30).
REVIEW_RATING_TYPE = "rating"
# Unambiguous when a customer types it: no 0/O, no 1/I.
COUPON_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
COUPON_CODE_PREFIX = "WK"
COUPON_CODE_LENGTH = 8
# Salla statuses whose order never earns a reward (cancelled, refunded, returned).
REVIEW_BLOCKED_STATUSES = CANCEL_STATUSES | {"deleted"}
# A review whose order is not in Odoo yet (or still a quotation) is retried this long
# after it was first queued, then the queue row gives up.
REVIEW_ORDER_WAIT_DAYS = 7
_ARABIC_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")
_WA_INDEX_RE = re.compile(r"\{\{\s*(\d+)\s*\}\}")
# First words that are not a first name on their own: "Abdul Rahman", "عبد الله".
_NAME_PREFIXES = {"عبد", "abd", "abdul", "abdel", "abdu", "al", "el", "bin", "ibn"}


def _as_int(value):
    """An int from 5, 5.0, "5", "5.0"; None for bools, junk or non-integral numbers."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(text(value)) if isinstance(value, str) else float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number != int(number):
        return None
    return int(number)


def riyadh_date(when_utc):
    """Naive UTC datetime -> its calendar date in Riyadh."""
    return (when_utc + SALLA_UTC_OFFSET).date()


def plain_date(value):
    """A date from "YYYY-MM-DD", "YYYY-MM-DD HH:MM:SS" or {"date": ...} (the coupon
    expiry), taken as written, no zone shift. None if unreadable."""
    if isinstance(value, dict):
        value = value.get("date")
    try:
        return datetime.strptime(text(value)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _first_id(payload, *paths):
    """clean_id of the first path holding a usable id. Unlike _first, a stringified null
    ("null", "None", any case), an empty value or a dict/list at an earlier path falls
    through to the next path instead of ending the search."""
    for path in paths:
        value = _dig(payload, path)
        if isinstance(value, (dict, list)):
            continue
        found = clean_id(value)
        if found:
            return found
    return ""


def review_id_from_webhook(payload):
    """Review id of a review.added body, "" when none is readable. Shape unknown: the
    review may be `data` itself, or nested under data.review."""
    return _first_id(payload, "data.review.id", "data.review_id", "data.id")


def review_webhook_order_hint(payload):
    """Salla order id the webhook names, "" if none: shown on the queue row only, the
    API answer decides."""
    return _first_id(payload, "data.review.order_id", "data.order_id", "data.order.id")


def parse_review(data):
    """GET /reviews/{id} answer (or one listing item) -> PII-free dict, or None:
    {id, type, rating, order_id, created_at (naive UTC), customer_id}.

    The customer's name / mobile / email are never read: nothing here may carry PII to
    a log or a queue row. order_id is Salla's internal id (= salla_order_id), not the
    visible reference."""
    if isinstance(data, dict) and isinstance(data.get("data"), dict):
        data = data["data"]
    if not isinstance(data, dict):
        return None
    review_id = clean_id(data.get("id"))
    if not review_id:
        return None
    order = data.get("order_id")
    if isinstance(order, dict):
        order = order.get("id")
    order = clean_id(order)
    customer = data.get("customer")
    return {
        "id": review_id,
        "type": text(data.get("type")).lower(),
        "rating": _as_int(data.get("rating")),
        "order_id": "" if order == "0" else order,
        "created_at": salla_date(data.get("created_at")),
        "customer_id": clean_id(customer.get("id")) if isinstance(customer, dict) else "",
    }


def review_decision(review):
    """(eligible, reason). Any star counts (rating >= 1); only a "rating" review tied to
    an order. Rewarding only good ratings would bias the public score (#2)."""
    if not review:
        return False, "review not readable"
    if review["type"] != REVIEW_RATING_TYPE:
        return False, "type %s, not a rating" % (review["type"] or "?")
    if not review["order_id"]:
        return False, "no order on the review"
    if review["rating"] is None or review["rating"] < 1:
        return False, "no star rating"
    return True, ""


def review_order_decision(state, salla_status):
    """What a review does with the Odoo order it names: "ok" (reward), "never"
    (cancelled in Odoo or Salla: done for good), "wait" (still a quotation: retried
    until the REVIEW_ORDER_WAIT_DAYS give-up)."""
    if state == "cancel" or _canon_status(salla_status) in REVIEW_BLOCKED_STATUSES:
        return "never"
    return "ok" if state == "sale" else "wait"


def review_wait_expired(first_seen, now, days=REVIEW_ORDER_WAIT_DAYS):
    """True once a queue row has waited `days` for its order since first queued."""
    return bool(first_seen) and now - first_seen >= timedelta(days=days)


def new_coupon_code(choice=None):
    """"WK" + 8 chars of COUPON_CODE_ALPHABET. `choice` injectable for tests; secrets by
    default so a code cannot be guessed from earlier ones."""
    pick = choice or secrets.choice
    return COUPON_CODE_PREFIX + "".join(pick(COUPON_CODE_ALPHABET)
                                        for _i in range(COUPON_CODE_LENGTH))


def coupon_dates(today, review_date, days):
    """(start_date, expiry_date). Starts today (Riyadh): whether Salla takes a start in
    the past is unverified and a late run (backup poll, retries) must not risk a 422.
    Expires `days` after the review date, and never before tomorrow."""
    days = max(int(days or 0), 1)
    expiry = (review_date or today) + timedelta(days=days)
    if expiry <= today:
        expiry = today + timedelta(days=1)
    return today, expiry


def coupon_payload(code, percent, start, expiry):
    """Body of POST /coupons exactly as verified on the demo store (coupon 1274737822).
    No include_customer_ids (silently ignored) and no maximum_amount (not required)."""
    amount = float(percent or 0)
    return {
        "code": code,
        "type": "percentage",
        "amount": int(amount) if amount == int(amount) else round(amount, 2),
        "free_shipping": False,
        "exclude_sale_products": False,
        "start_date": start.isoformat(),
        "expiry_date": expiry.isoformat(),
        "usage_limit": 1,
        "usage_limit_per_user": 1,
    }


def coupon_result(response):
    """{id, code, expiry} of a POST /coupons answer; id "" when Salla did not say."""
    data = response.get("data") if isinstance(response, dict) else None
    if not isinstance(data, dict):
        return {"id": "", "code": "", "expiry": None}
    return {"id": clean_id(data.get("id")), "code": text(data.get("code")),
            "expiry": plain_date(data.get("expiry_date"))}


def coupon_amount(response):
    """The percentage Salla stored on a coupon (POST answer or listing item, bare or
    under "data"), None if unreadable: the e-mail shows what the coupon really gives."""
    data = response.get("data") if isinstance(response, dict) \
        and isinstance(response.get("data"), dict) else response
    if not isinstance(data, dict):
        return None
    amount = money(data.get("amount"))
    return amount if amount is not None and 0 < amount <= 100 else None


def find_coupon(response, code):
    """The coupon of GET /coupons?keyword=<code> whose code is exactly `code` (case
    insensitive), as coupon_result() gives it, or None. keyword is a search: other
    coupons may come back, only the exact code is ours."""
    items = response.get("data") if isinstance(response, dict) else response
    if isinstance(items, dict):
        items = [items]
    if not isinstance(items, list) or not code:
        return None
    for item in items:
        if isinstance(item, dict) and text(item.get("code")).upper() == code.upper() \
                and clean_id(item.get("id")):
            return coupon_result({"data": item})
    return None


def review_reward_window(created_at, rewards_from):
    """(ok, reason): a review is rewarded only if written at or after the backend's
    "Rewards From" (both naive UTC). Empty Rewards From = nothing is rewarded; an
    unreadable review date is not rewarded either (the backup poll reaches 3 days back:
    switching the feature on must never reward older reviews)."""
    if not rewards_from:
        return False, "Rewards From not set"
    if not created_at:
        return False, "review date unreadable"
    if created_at < rewards_from:
        return False, "before rewards start"
    return True, ""


def review_config_problems(active, percent, days, shop_url, rewards_from):
    """Why a backend's review reward settings cannot be saved, [] if fine. Percent and
    days are bounded always (the defaults are valid); the store URL (the e-mail's
    buttons) and Rewards From are required once the feature is on."""
    problems = []
    try:
        pct = float(percent)
    except (TypeError, ValueError):
        pct = None
    if pct is None or not math.isfinite(pct) or not 0 < pct <= 100:
        problems.append("Coupon % must be more than 0 and at most 100.")
    if _as_int(days) is None or _as_int(days) < 1:
        problems.append("Coupon Valid (days) must be at least 1.")
    if active:
        url = text(shop_url)
        if not url.lower().startswith(("https://", "http://")) or len(url) < 12:
            problems.append("Store URL is required (an http(s) link) while Review Rewards "
                            "is on: the coupon e-mail's buttons open it.")
        if not rewards_from:
            problems.append("Rewards From is required while Review Rewards is on: only "
                            "reviews written from then on earn a coupon.")
    return problems


def coupon_days(start, expiry):
    """Days between the coupon's start and its expiry, as the customer sees it; None if
    either is missing or the span is not positive."""
    if not isinstance(start, date) or not isinstance(expiry, date):
        return None
    days = (expiry - start).days
    return days if days > 0 else None


def is_coupon_code_conflict(http_status, message):
    """True for a 422 whose error names the `code` field (taken / invalid). Salla lists
    the bad fields of a 422 under error.fields: {"code": ["..."]}. `message` is the
    SallaApiError text, which ends with Salla's body."""
    try:
        if int(http_status) != 422:
            return False
    except (TypeError, ValueError):
        return False
    body = text(message)
    start = body.find("{")
    if start >= 0:
        try:
            parsed = json.loads(body[start:])
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            fields = _first(parsed, "error.fields", "fields", "errors")
            if isinstance(fields, dict):
                return "code" in fields
    return bool(re.search(r"""["']code["']\s*:\s*\[""", body))


def first_name(name):
    """First name for a greeting: "Abdul Rahman Ali" -> "Abdul Rahman",
    "عبد الله محمد" -> "عبد الله", "" for no name."""
    words = text(name).split()
    if not words:
        return ""
    if len(words) > 1 and words[0].lower() in _NAME_PREFIXES:
        return " ".join(words[:2])
    return words[0]


def arabic_digits(value):
    """Western digits -> Eastern Arabic (٠-٩), for the Arabic block of the e-mail."""
    return text(value).translate(_ARABIC_DIGITS)


def fmt_number(value):
    """10.0 -> "10", 12.5 -> "12.5", "" for junk."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return ""
    if not math.isfinite(number):
        return ""
    return "%d" % number if number == int(number) else ("%.2f" % number).rstrip("0")


def fmt_date(value, arabic=False):
    """date -> "DD/MM/YYYY" (Eastern Arabic digits when `arabic`), "" if none."""
    if not isinstance(value, date):
        return ""
    out = value.strftime("%d/%m/%Y")
    return arabic_digits(out) if arabic else out


def wa_index(placeholder):
    """2 for "{{2}}", None otherwise."""
    found = _WA_INDEX_RE.fullmatch(text(placeholder))
    return int(found.group(1)) if found else None


def wa_free_texts(placeholders, values):
    """Values for a WhatsApp template's BODY free-text variables, positionally.

    Odoo's composer maps free_text_1..n over the body free-text variables sorted by
    their {{n}} index (whatsapp_composer._compute_free_text), so free_text_1 is the
    LOWEST index, not necessarily {{1}}. `placeholders`: names of those variables
    ("{{1}}"); `values`: {index: text}. -> (texts, missing indexes). A variable Odoo
    cannot fill would go out with its demo value: the caller skips the message."""
    indexes = sorted(i for i in (wa_index(p) for p in placeholders) if i is not None)
    texts, missing = [], []
    for index in indexes:
        value = text(values.get(index))
        if value:
            texts.append(value)
        else:
            missing.append(index)
    return texts, missing


def review_page_is_old(items, since):
    """True when every review of a listing page with a readable date is older than
    `since` (naive UTC): the backup poll stops there (start_date is unverified, Salla
    may ignore it). A page without readable dates never stops it (the page cap does)."""
    dates = [salla_date(i.get("created_at")) for i in items if isinstance(i, dict)]
    dates = [d for d in dates if d]
    return bool(dates) and all(d < since for d in dates)


# ================================================================== abandoned carts
# v17.0.5.4.0, read-only reporting copy of Salla's abandoned carts (GET /carts/abandoned,
# scope carts.read). Field names VALIDATED on production (2026-12-06, 69 carts): id is
# 19 digits (kept as str), customer.id int, items[].{id, product_id (the product, not the
# variant), sku, product_name, quantity, amounts.{price_without_tax, tax.{percent,
# amount}, total}}, reminder None or {status, channel, ...}. customer.{name, mobile,
# email, avatar} and checkout_url are personal data / a payment link: never read here.

def _cart_line(item):
    amounts = item.get("amounts")
    amounts = amounts if isinstance(amounts, dict) else {}
    return {
        "line_id": clean_id(item.get("id")),
        "salla_product_id": clean_id(item.get("product_id")),
        "sku": text(item.get("sku")),
        "name": text(item.get("product_name")),
        "quantity": money(item.get("quantity")) or 0.0,
        "price_unit": money(amounts.get("price_without_tax")) or 0.0,
        "tax_percent": money(_dig(amounts, "tax.percent")) or 0.0,
        "total": money(amounts.get("total")) or 0.0,
    }


def _cart_coupon(cart):
    coupon = cart.get("coupon")
    if isinstance(coupon, dict):
        return text(coupon.get("code"))
    coupons = cart.get("coupons")
    for entry in coupons if isinstance(coupons, list) else []:
        if isinstance(entry, dict) and text(entry.get("code")):
            return text(entry.get("code"))
    return ""


def normalize_abandoned_cart(cart):
    """One abandoned cart of the listing -> dict without personal data, or None (not a
    dict, no id). Money as floats (0.0 when absent), dates naive UTC (or None)."""
    if not isinstance(cart, dict):
        return None
    cid = clean_id(cart.get("id"))
    if not cid:
        return None
    customer = cart.get("customer")
    customer = customer if isinstance(customer, dict) else {}
    reminder = cart.get("reminder")
    reminder = reminder if isinstance(reminder, dict) else {}
    total_raw = cart.get("total")
    items = cart.get("items")
    return {
        "id": cid,
        "status": text(cart.get("status")),
        "reminder_status": text(reminder.get("status")),
        "reminder_channel": text(reminder.get("channel")),
        "total": money(total_raw) or 0.0,
        "subtotal": money(cart.get("subtotal")) or 0.0,
        # Semantics unclear (≈10 % of the total while total == subtotal on prod): stored
        # as Salla sends it, labelled "Salla Discount".
        "discount": money(cart.get("total_discount")) or 0.0,
        "currency": text(cart.get("currency")).upper() or _currency(total_raw)
                    or _currency(cart.get("subtotal")),
        "created_at": salla_date(cart.get("created_at")),
        "updated_at": salla_date(cart.get("updated_at")),
        "customer_ref": clean_id(customer.get("id")),
        "city": text(customer.get("city")),
        "coupon_code": _cart_coupon(cart),
        "lines": [_cart_line(i) for i in (items if isinstance(items, list) else [])
                  if isinstance(i, dict)],
    }


def carts_to_close(seen_ids, open_ids, complete):
    """Ids of `open_ids` (carts open in Odoo) missing from `seen_ids` (this run's
    listing), as str. Only after a COMPLETE listing: a cart on a page never read is not
    gone, and closing it would also guess a wrong recovery."""
    if complete is not True:
        return set()
    seen = {clean_id(i) for i in seen_ids or ()}
    return {i for i in (clean_id(i) for i in open_ids or ()) if i and i not in seen}


def recovery_match(cart_created_at, gone_at, orders, grace_minutes=60):
    """Order id that most likely recovered a cart, or None: the EARLIEST of `orders`
    ((order_id, created) pairs, naive UTC) inside [cart_created_at, gone_at + grace],
    both ends inclusive; None if a bound is None.
    The caller passes as `cart_created_at` the LOWER bound of the window: the cart's
    last sighting minus the grace (an order placed while the cart was still listed did
    not empty it: a buy_now purchase skips the cart), never before the cart existed.
    `created` = the order's import time (create_date), not date_order, which Odoo
    rewrites on confirmation. The grace covers the 2 h cron gap and the import lag.
    A heuristic for reporting, never used to change an order."""
    if cart_created_at is None or gone_at is None:
        return None
    until = gone_at + timedelta(minutes=grace_minutes)
    hits = [(when, str(oid), oid) for oid, when in orders or ()
            if when is not None and cart_created_at <= when <= until]
    return min(hits)[2] if hits else None


def recovery_window_start(cart_created_at, last_seen_at, grace_minutes=60):
    """Lower bound for recovery_match: last_seen_at - grace, but never before the cart
    was created; the one that exists when the other is None; None if both are."""
    if last_seen_at is None:
        return cart_created_at
    start = last_seen_at - timedelta(minutes=grace_minutes)
    return max(start, cart_created_at) if cart_created_at is not None else start


def cart_listing_step(pagination, batch_len, page, read_count):
    """After reading page `page` of the cart listing -> (next page or None, complete).
    `batch_len` = items on this page, `read_count` = items read so far INCLUDING it.
    Real shape (prod 2026-12-06): {"count", "total", "perPage", "currentPage",
    "totalPages", "links": {"next"}}.
    complete=True only when the listing provably ended: a dict pagination with a usable
    `total`, no further page, and read_count >= total (>=: a cart abandoned mid-run
    shifts items across pages). Missing/unknown pagination, a page other than the one
    asked for, or fewer items than `total` -> incomplete: open carts missing from an
    incomplete listing must never be closed. An empty page ends the listing; it is
    complete only under the same count rule (empty page 1 with total 0 = no carts)."""
    if not isinstance(pagination, dict):
        return None, False
    total = money(pagination.get("total"))
    complete = total is not None and total >= 0 and read_count >= total
    if not batch_len:
        return None, complete
    served = current_page(pagination)
    if served is not None and served != page:
        return None, False
    nxt = next_page(pagination)
    if nxt:
        return nxt, False
    return None, complete


def cart_line_key(line, price_digits=4):
    """Comparable key of a cart line (normalize_abandoned_cart line shape), rounded the
    way Odoo stores it (quantity and total to 2 decimals, VAT % to 4, unit price to
    min(price_digits, 4): the caller passes the "Product Price" precision, 7 on prod but
    possibly 2 elsewhere) so a stored line and the same line read again compare equal:
    no rewrite every run."""
    return (text(line.get("line_id")), text(line.get("salla_product_id")),
            text(line.get("sku")), text(line.get("name")),
            round(money(line.get("quantity")) or 0.0, 2),
            round(money(line.get("price_unit")) or 0.0, min(int(price_digits), 4)),
            round(money(line.get("tax_percent")) or 0.0, 4),
            round(money(line.get("total")) or 0.0, 2))


def store_allowed(store_id, neutralized, allowed_ids):
    """May this backend call Salla? Always on a live database. On a NEUTRALIZED one (a
    staging copy of prod: database.is_neutralized) only stores listed in `allowed_ids`
    (the salla_connector.neutralized_store_ids parameter, ids separated by commas or
    spaces): a copied prod backend would otherwise spend prod's single-use refresh
    token. Missing or empty parameter -> nothing allowed."""
    if not neutralized:
        return True
    return bool(clean_id(store_id)) and clean_id(store_id) in parse_id_list(allowed_ids)
