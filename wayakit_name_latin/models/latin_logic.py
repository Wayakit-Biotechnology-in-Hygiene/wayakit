# -*- coding: utf-8 -*-
"""Pure logic of wayakit_name_latin (no Odoo import, so tests/test_mapping.py runs alone).

Everything that talks to Odoo or to the Anthropic API lives in res_partner.py; this file
only decides WHAT to send and whether what came back is usable.
"""
import json
import re

# Arabic, Arabic Supplement, Arabic Extended-A, Presentation Forms A and B.
ARABIC_RE = re.compile("[؀-ۿݐ-ݿࢠ-ࣿﭐ-﷿ﹰ-﻿]")
# Same ranges as a PostgreSQL ARE character class (passed as a query parameter).
ARABIC_PG_CLASS = "[؀-ۿݐ-ݿࢠ-ࣿﭐ-﷿ﹰ-﻿]"

MAX_LATIN_LEN = 128

DEFAULTS = {
    "model": "claude-opus-5-5",
    "effort": "low",
    "batch_size": 25,
    "max_batches": 10,
    "max_attempts": 3,
    "scope": "salla",
    "fallbacks": True,
}

SYSTEM_PROMPT = (
    "You transliterate customer names written in Arabic script into Latin letters for a "
    "Saudi e-commerce packing team. The packer reads the result to match a parcel to a "
    "customer, so use the spelling a Saudi would use for their own name in English "
    "(the usual passport/English spelling: محمد -> Mohammed, "
    "عبدالله -> Abdullah, "
    "العتيبي -> Alotaibi), not an academic "
    "transliteration with diacritics.\n"
    "Rules:\n"
    "- Output only Latin letters, spaces, hyphens and apostrophes. No Arabic script, no "
    "diacritics, no explanations.\n"
    "- Keep the order of the name parts. Capitalize each part.\n"
    "- Parts already written in Latin letters or digits stay as they are.\n"
    "- If the text is not a person's name (a company, a word, a nickname), transliterate "
    "it the same way; never translate it.\n"
    "- Return exactly one item per input id."
)

OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "latin": {"type": "string"},
                },
                "required": ["id", "latin"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["items"],
    "additionalProperties": False,
}


def has_arabic(text):
    """True when `text` holds at least one Arabic-script character."""
    return bool(text) and bool(ARABIC_RE.search(text))


def clean_name(text):
    """`text` stripped, inner whitespace collapsed ("" for None)."""
    return re.sub(r"\s+", " ", text or "").strip()


def build_batch(names):
    """[name, ...] -> (payload list for the prompt, {index: name}).

    Identical names (after clean_name) are sent once: the API answer is reused for every
    contact carrying that name. Indexes, not partner ids, go to the API."""
    unique = []
    seen = set()
    for name in names:
        name = clean_name(name)
        if name and name not in seen:
            seen.add(name)
            unique.append(name)
    payload = [{"id": i, "name": n} for i, n in enumerate(unique)]
    return payload, dict(enumerate(unique))


def user_message(payload):
    """The user turn for one batch."""
    return ("Transliterate the `name` of each item. Return the same `id` with the Latin "
            "spelling in `latin`.\n\n" + json.dumps(payload, ensure_ascii=False))


def valid_latin(value):
    """The usable Latin name in `value`, or "" when it must be rejected (empty, still
    Arabic, too long, or no letter at all)."""
    value = clean_name(value)
    if not value or has_arabic(value) or len(value) > MAX_LATIN_LEN:
        return ""
    if not re.search(r"[A-Za-z]", value):
        return ""
    return value


def parse_response(text, index):
    """JSON text from the API + {index: name} -> {name: latin} for the usable answers.

    Unknown ids, duplicates (first wins) and rejected values are dropped; the caller
    counts an attempt for the names left without an answer."""
    try:
        data = json.loads(text or "")
    except ValueError:
        return {}
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return {}
    out = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        idx = item.get("id")
        if not isinstance(idx, int) or isinstance(idx, bool) or idx not in index:
            continue
        name = index[idx]
        latin = valid_latin(item.get("latin"))
        if latin and name not in out:
            out[name] = latin
    return out


def to_int(value, default, minimum=1, maximum=None):
    """System-parameter string -> int within [minimum, maximum], `default` when unusable."""
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return default
    if number < minimum:
        return default
    if maximum is not None and number > maximum:
        return maximum
    return number


def to_bool(value, default):
    """System-parameter string -> bool ("0", "false", "no", "off" are False)."""
    if value in (None, False, ""):
        return default
    return str(value).strip().lower() not in ("0", "false", "no", "off")
