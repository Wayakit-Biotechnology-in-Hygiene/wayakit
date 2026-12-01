# -*- coding: utf-8 -*-
"""Standalone self-check for build_review_text (no Odoo needed).

Run:  python wayakit_customization/tests/test_review_links.py

Guards the one rule that is easy to break and expensive to debug: a WhatsApp
template parameter must be a SINGLE line -- Meta rejects newlines, tabs and runs
of more than 4 spaces, and truncates around 1024 chars.
"""
import os
import re
import sys

sys.path.insert(0, os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'models'))

from review_text import (  # noqa: E402
    build_review_text, build_salla_review_text, parse_template_id,
    salla_template_layout)


def test_single_line():
    text = build_review_text([
        ('Wayakit  Eco\nPet\tKit', 'https://x.com/shop/product/a#o_product_page_reviews'),
        ('Surface Disinfectant', 'https://x.com/shop/product/b#o_product_page_reviews'),
    ])
    assert '\n' not in text and '\t' not in text, text
    assert not re.search(r' {5,}', text), text
    assert text.count(' | ') == 1, text
    assert text.startswith(
        'Wayakit Eco Pet Kit: https://x.com/shop/product/a#o_product_page_reviews'), text


def test_empty():
    assert build_review_text([]) == ''


def test_url_only_when_no_name():
    assert build_review_text([('', 'https://x.com/p')]) == 'https://x.com/p'


def test_truncates_on_separator():
    items = [('Product %d' % i, 'https://x.com/shop/product/%d' % i) for i in range(60)]
    text = build_review_text(items, max_len=100)
    assert len(text) <= 100, len(text)
    assert not text.endswith(' |') and not text.endswith(' '), repr(text)
    assert text.split(' | ')[-1].startswith('Product '), text


def test_no_truncation_when_short():
    assert build_review_text([('A', 'https://x.com/a')]) == 'A: https://x.com/a'


# --- Salla orders (campaign 16 widened to Salla, v1.0.54) ---------------------
SALLA_URL = 'https://demostore.salla.sa/ar/dev-x/account/orders?tab=waiting'


def test_salla_text_single_line_with_hint():
    text = build_salla_review_text(SALLA_URL)
    assert text == ('%s (open your order and tap "Add your review" / «أضف تقييمك»)'
                    % SALLA_URL), text
    assert '\n' not in text and '\t' not in text and not re.search(r' {5,}', text), text
    # Never an Odoo product-page link for a Salla order.
    assert '#o_product_page_reviews' not in text


def test_salla_text_url_whitespace_squashed():
    assert build_salla_review_text('  %s\n' % SALLA_URL).startswith(SALLA_URL + ' (')


def test_salla_text_empty_or_bad_url_sends_nothing():
    for bad in (None, '', '   ', 'False', 'demostore.salla.sa/orders', 'ftp://x.sa/o',
                'https://', 'javascript:alert(1)'):
        assert build_salla_review_text(bad) == '', bad


def test_salla_text_overlong():
    long_url = 'https://x.sa/' + 'a' * 950
    assert build_salla_review_text(long_url) == ''
    mid_url = 'https://x.sa/' + 'a' * 860          # fits alone, not with the hint
    assert build_salla_review_text(mid_url) == mid_url


def test_parse_template_id():
    assert parse_template_id('42') == 42 and parse_template_id(' 7 ') == 7
    for bad in (None, '', 'abc', '0', '-3', '4.5', False):
        assert parse_template_id(bad) is None, bad


def test_salla_template_layout():
    name_field = ('body', 'field', '{{1}}')               # partner_id.name, Odoo fills it
    # Like template 38: {{1}} field + {{2}} free text -> ok.
    assert salla_template_layout([name_field, ('body', 'free_text', '{{2}}')]) == (True, '')
    assert salla_template_layout([('body', 'free_text', '{{ 2 }}')])[0]
    # Static button, location etc. without free text: fine.
    assert salla_template_layout([('body', 'free_text', '{{2}}'),
                                  ('button', 'field', 'Shop')])[0]
    # Free text outside the body would go out with its demo value.
    for line in ('header', 'button', 'location'):
        ok, reason = salla_template_layout([('body', 'free_text', '{{2}}'),
                                            (line, 'free_text', '{{1}}')])
        assert not ok and line in reason, (line, reason)
    # Exactly one body free text, and it is {{2}}.
    assert not salla_template_layout([name_field])[0]                       # none
    assert not salla_template_layout([('body', 'free_text', '{{1}}')])[0]   # wrong index
    assert not salla_template_layout([('body', 'free_text', '{{2}}'),
                                      ('body', 'free_text', '{{3}}')])[0]   # two
    assert not salla_template_layout([])[0]
    # The sender's own name / mobile: OdooBot's name, or a composer error.
    for ftype in ('user_name', 'user_mobile'):
        ok, reason = salla_template_layout([('body', 'free_text', '{{2}}'),
                                            ('body', ftype, '{{1}}')])
        assert not ok and 'sender' in reason, (ftype, reason)


if __name__ == '__main__':
    for name, fn in sorted(globals().items()):
        if name.startswith('test_'):
            fn()
            print('ok  %s' % name)
    print('all green')
