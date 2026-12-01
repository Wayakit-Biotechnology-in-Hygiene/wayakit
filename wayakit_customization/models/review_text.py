# -*- coding: utf-8 -*-
"""Pure text helpers for the WhatsApp review flow. No Odoo imports on purpose:
same trick as trendyol_connector/models/mapping.py, so tests/test_review_links.py
runs with plain python.
"""

REVIEW_ANCHOR = '#o_product_page_reviews'
DEFAULT_BASE_URL = 'https://ksasystem.wayakit.com'


def build_review_text(items, max_len=900):
    """Join ``(name, url)`` pairs into ONE single line for a WhatsApp free text.

    Meta rejects newlines, tabs and runs of more than 4 spaces inside a template
    parameter value, and truncates it around 1024 chars -- hence the ' | ' join,
    the whitespace squashing and the cap.
    """
    parts = []
    for name, url in items:
        label = ' '.join((name or '').split())  # kills newlines, tabs, space runs
        parts.append('%s: %s' % (label, url) if label else url)
    text = ' | '.join(parts)
    if len(text) > max_len:
        # ponytail: cut on a separator so no half-URL survives; raise max_len only
        # if Meta ever raises the parameter limit.
        text = text[:max_len].rsplit(' | ', 1)[0]
    return text


# Salla orders (campaign 16 widened to them): a Salla customer can only leave a review
# that counts FROM THEIR ORDER in Salla (My orders > «بانتظار تقييمك» > «أضف تقييمك»);
# the Odoo product page link would create nothing in Salla. «أضف تقييمك» is the exact
# label of Salla's Arabic button; "Add your review" is our English rendering.
SALLA_REVIEW_HINT = 'open your order and tap "Add your review" / «أضف تقييمك»'


def build_salla_review_text(orders_url, max_len=900, hint=True):
    """The {{2}} free text for a Salla order: ONE line with the store's "My orders"
    link and how to review from there. '' when the URL is missing or not http(s): the
    caller then sends nothing (never the Odoo website links for a Salla order).

    hint=False -> the cleaned URL alone, for an override template whose body already
    says how to review (it would otherwise show twice, in mixed languages). Same ''
    cases either way: the hint is dropped before the URL is."""
    url = ''.join((orders_url or '').split())  # a URL never contains whitespace
    if not url.lower().startswith(('https://', 'http://')) or len(url) <= len('https://'):
        return ''
    if not hint:
        return url if len(url) <= max_len else ''
    text = '%s (%s)' % (url, SALLA_REVIEW_HINT)
    # Same single-line rule as build_review_text; an over-long URL loses the hint, never
    # its own tail.
    return text if len(text) <= max_len else (url if len(url) <= max_len else '')


def parse_template_id(value):
    """A whatsapp.template id from an ir.config_parameter string: a positive int, else
    None (empty, junk, 0, negative)."""
    try:
        found = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return found if found > 0 else None


def salla_template_layout(variables):
    """(ok, reason) for an override template for Salla orders. `variables`: (line_type,
    field_type, name) of each whatsapp.template.variable. The only text Odoo fills is
    {{2}} (the "My orders" line, sent as free_text_1), so: no free text outside the body
    (header / button free texts would go out with their demo value), and EXACTLY one
    body free text, {{2}}. Field variables ({{1}} partner_id.name) are Odoo's business,
    but not the sender's own user_name / user_mobile: run by the campaign they would show
    OdooBot's name, or make the composer raise when that user has no mobile."""
    sender = sorted({name or '?' for _line, ftype, name in variables
                     if ftype in ('user_name', 'user_mobile')})
    if sender:
        return False, "sender's user name / mobile variable (%s)" % ', '.join(sender)
    free = [(line, (name or '').replace(' ', '')) for line, ftype, name in variables
            if ftype == 'free_text']
    outside = sorted({line or '?' for line, _name in free if line != 'body'})
    if outside:
        return False, 'free text outside the body (%s)' % ', '.join(outside)
    body = sorted(name for _line, name in free)
    if body != ['{{2}}']:
        return False, 'body free text must be exactly {{2}} (found %s)' % (
            ', '.join(body) or 'none')
    return True, ''
