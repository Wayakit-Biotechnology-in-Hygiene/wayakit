"""Standalone self-check for the pure logic of the B2B KSA website (no Odoo needed).

Run:  python3 -I wayakit_website_ksa_b2b/tests/test_mapping.py

Plain unittest. It is NOT imported by tests/__init__.py (Odoo never loads it): it puts
models/ on sys.path and imports mapping.py alone, so it runs without Odoo installed.
Every name, company, e-mail and phone below is an obviously fake test value.

Since 1.0.1 it also checks the static side of the pages (views/*.xml, CSS, static/src/img and the
migration files) with the standard library only: every referenced image exists, no design
placeholder is left, logos / press photos / founders / seals are the agreed files (press photos and
founders byte-identical to the B2B MX ones of the same article / person).
1.0.2: the seals are seal-circle-<tier>.png (renamed, same bytes, so browsers drop the cached design
seals), "CERTIFIED COMPANIES" is gone from /certifications, and the 1.0.2 migration resets only
page_home and page_certifications.
1.0.3: the /science section is called "Science & proof" (was "Science & certifications", next to
"Certifications" in the menu): header/footer labels, eyebrow, view name and meta title; the 1.0.3
migration resets only page_science; the /science URL and the /certifications page are unchanged.
1.0.4: every page picture is a .webp (same stem; favicon-wayakit.png is the only PNG left), sized ~2x
its largest rendered width; only the image paths and 7 width/height attributes changed in the views
and CSS (checked against git a1fc7ea, the last 1.0.3 commit); the 1.0.4 migration resets the 22
page views. WebP headers (VP8 / VP8L / VP8X) are read with the standard library; the optional
quality check (PSNR against the 1.0.3 original) needs Pillow and is skipped without it.
1.0.5: the 3 "privacy policy" links (footer + consent checkbox label of the /home and /contact forms) open
the WAYAKIT Saudi Arabia store policy on wayakit.sa in a new tab (target _blank, rel noopener); "Terms of
service" and "Work with us" stay "#"; only those 3 lines (and the version) changed against git 35da5be
(the 1.0.4 commit); the 1.0.5 migration resets page_home and page_contact with the 1.0.2 logic.
1.0.6 (photos slow to appear on sa.wayakit.com): first-viewport pictures get loading="eager" (Odoo renders
every <img> without the attribute as lazy), /science's hero gets fetchpriority="high", /about, /press and
/products preload their CSS hero background from the <head>; pictures of hidden tab panels stay lazy and are
warmed by ksa_b2b.js (_warmHiddenImages) after the load event. Only those attributes, 5 comments, 3 preload
blocks and the JS warm-up changed against git 41df44b (the 1.0.5 commit); the 1.0.6 migration resets the
19 changed page views (not the 3 industry pages) with the 1.0.2 logic. Earlier release checks chain
_to_106() after _to_105().
"""
import ast
import hashlib
import io
import math
import os
import re
import struct
import sys
import unittest
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "models"))
import mapping  # noqa: E402

DEMO = 'B2B KSA web — DEMO'
QUOTE = 'B2B KSA web — Quotation'
QUESTION = 'B2B KSA web — Question'


class FakeUpload:
    """Stands in for a werkzeug FileStorage: has a filename, is not text."""
    filename = 'fake-upload.pdf'

    def read(self):
        return b'%PDF-fake'


def _form(**extra):
    form = {
        'email_to': '',
        'subject': QUOTE,
        'website_form_signature': 'fake-signature',
        'Page': 'Home',
        'Company': 'B2B Test Co',
        'Name': 'QA Tester',
        'email_from': 'b2b.qa+1@example.com',
        'Phone': '+966500000000',
        'Industry': 'Aviation',
        'Message': 'Line one\nLine two',
        'Privacy policy': 'Accepted',
    }
    form.update(extra)
    return form


class TestCleanSubject(unittest.TestCase):

    def test_allowed_subjects_kept(self):
        for subject in (DEMO, QUOTE, QUESTION):
            self.assertEqual(mapping.clean_subject(subject), subject)
        self.assertEqual(mapping.ALLOWED_SUBJECTS, {DEMO, QUOTE, QUESTION})

    def test_anything_else_is_default(self):
        for subject in (None, '', '   ', 'Hello', 'B2B KSA web — Form',
                        'B2B KSA web - DEMO',          # ASCII hyphen, not the em dash
                        'b2b ksa web — demo',          # case
                        DEMO + ' ', ' ' + DEMO,        # padding
                        DEMO + '\nBcc: x@example.com',  # header injection attempt
                        'B2B MX web — DEMO'):          # the MX twin's subject
            self.assertEqual(mapping.clean_subject(subject), mapping.DEFAULT_SUBJECT, repr(subject))
        self.assertEqual(mapping.DEFAULT_SUBJECT, 'B2B KSA web — Form')


class TestLeadKind(unittest.TestCase):

    def test_kinds(self):
        self.assertEqual(mapping.lead_kind(DEMO), 'DEMO')
        self.assertEqual(mapping.lead_kind(QUOTE), 'Quotation')
        self.assertEqual(mapping.lead_kind(QUESTION), 'Question')

    def test_unknown_is_form(self):
        for subject in (None, '', mapping.DEFAULT_SUBJECT, 'DEMO', 'B2B KSA web - DEMO', DEMO + ' '):
            self.assertEqual(mapping.lead_kind(subject), 'Form', repr(subject))


class TestCleanText(unittest.TestCase):

    def test_strip_and_default_limit(self):
        self.assertEqual(mapping.clean_text('  hi  '), 'hi')
        self.assertEqual(mapping.clean_text('x' * 5000), 'x' * mapping.MAX_VALUE_LEN)
        self.assertEqual(mapping.MAX_VALUE_LEN, 4000)

    def test_limit_applies_after_strip(self):
        # 10 spaces then 5 chars, limit 3: the spaces must not eat the limit.
        self.assertEqual(mapping.clean_text(' ' * 10 + 'abcde', 3), 'abc')
        self.assertEqual(mapping.clean_text('abcdef', 6), 'abcdef')
        self.assertEqual(mapping.clean_text('abcdefg', 6), 'abcdef')

    def test_non_text_is_empty(self):
        for value in (None, 0, 12, 1.5, True, b'bytes', ['a'], {'a': 1}, FakeUpload()):
            self.assertEqual(mapping.clean_text(value), '', repr(value))

    def test_whitespace_only_is_empty(self):
        self.assertEqual(mapping.clean_text(' \n\t '), '')

    def test_unicode_kept(self):
        self.assertEqual(mapping.clean_text(' شركة اختبار '), 'شركة اختبار')
        self.assertEqual(mapping.clean_text('Ünïcødé ✓'), 'Ünïcødé ✓')

    def test_markup_is_not_touched(self):
        # Plain text on purpose: escaping is the controller's job (plaintext2html).
        self.assertEqual(mapping.clean_text('<b>x</b>'), '<b>x</b>')


class TestCleanPhone(unittest.TestCase):
    """Odoo's form widget pre-fills an empty tel input with "+<geoip country code>"."""

    def test_prefix_only_is_empty(self):
        for value in ('+966', ' +966 ', '+', '+1', '+52', '+9665', '\t+966\n'):
            self.assertEqual(mapping.clean_phone(value), '', repr(value))

    def test_real_numbers_kept(self):
        self.assertEqual(mapping.clean_phone('+966500000000'), '+966500000000')
        self.assertEqual(mapping.clean_phone('  +966 50 000 0000 '), '+966 50 000 0000')
        self.assertEqual(mapping.clean_phone('0500000000'), '0500000000')
        # Boundary: 5 digits after "+" is no longer the bare prefix pattern.
        self.assertEqual(mapping.clean_phone('+96650'), '+96650')
        # Digits without "+" are what the visitor typed, never the pre-filled prefix.
        self.assertEqual(mapping.clean_phone('966'), '966')

    def test_non_text_and_limit(self):
        for value in (None, False, 966, FakeUpload()):
            self.assertEqual(mapping.clean_phone(value), '', repr(value))
        self.assertEqual(mapping.clean_phone('9' * 200), '9' * 64)
        self.assertEqual(mapping.clean_phone('9' * 200, 10), '9' * 10)

    def test_prefix_only_not_in_lead(self):
        for prefix in ('+966', ' +966 ', '+'):
            vals = mapping.lead_values(_form(Phone=prefix))
            self.assertIs(vals['phone'], False, repr(prefix))
            self.assertNotIn('Phone:', vals['description'], repr(prefix))
            self.assertNotIn(('Phone', prefix.strip()), mapping.form_fields(_form(Phone=prefix)))
            # The rest of the submission is unaffected.
            self.assertEqual(vals['partner_name'], 'B2B Test Co')

    def test_real_number_in_lead(self):
        vals = mapping.lead_values(_form(Phone=' +966500000000 '))
        self.assertEqual(vals['phone'], '+966500000000')
        self.assertIn('Phone: +966500000000', vals['description'].split('\n'))
        self.assertIn(('Phone', '+966500000000'), mapping.form_fields(_form()))

    def test_prefix_rule_only_on_phone_field(self):
        # "+966" typed in another field (e.g. Message) is kept as text.
        self.assertIn(('Message', '+966'), mapping.form_fields(_form(Message='+966')))
        self.assertEqual(mapping.PHONE_FIELDS, {'Phone'})


class TestFormFields(unittest.TestCase):

    def test_technical_fields_list(self):
        for name in ('email_to', 'subject', 'website_form_signature', 'csrf_token', 'context',
                     'recaptcha_token_response', 'turnstile_captcha',
                     'attachment_ids', 'record_name', 'body_html'):
            self.assertIn(name, mapping.TECHNICAL_FIELDS)
        # What the visitor typed is never "technical".
        for name in ('email_from', 'Company', 'Name', 'Phone', 'Industry', 'Message', 'City',
                     'Job title', 'Page', 'Privacy policy'):
            self.assertNotIn(name, mapping.TECHNICAL_FIELDS)

    def test_order_labels_and_exclusions(self):
        fields = mapping.form_fields(_form(
            csrf_token='fake-csrf', recaptcha_token_response='fake-token',
            attachment_ids='1', record_name='Injected', body_html='<p>injected</p>',
            context='{}', turnstile_captcha='fake',
        ))
        self.assertEqual(fields, [
            ('Page', 'Home'),
            ('Company', 'B2B Test Co'),
            ('Name', 'QA Tester'),
            ('Email', 'b2b.qa+1@example.com'),
            ('Phone', '+966500000000'),
            ('Industry', 'Aviation'),
            ('Message', 'Line one\nLine two'),
            ('Privacy policy', 'Accepted'),
        ])

    def test_files_empty_and_non_text_skipped(self):
        fields = mapping.form_fields({
            'Company': '  ', 'Name': '', 'City': None, 'Upload': FakeUpload(),
            'Raw': b'bytes', 'Count': 3, 'Job title': ' Buyer ',
        })
        self.assertEqual(fields, [('Job title', 'Buyer')])

    def test_non_string_keys_skipped(self):
        self.assertEqual(mapping.form_fields({1: 'x', None: 'y', 'City': 'Jeddah'}), [('City', 'Jeddah')])

    def test_empty_form(self):
        self.assertEqual(mapping.form_fields(None), [])
        self.assertEqual(mapping.form_fields({}), [])

    def test_values_truncated(self):
        fields = mapping.form_fields({'Message': 'm' * 9000})
        self.assertEqual(fields, [('Message', 'm' * mapping.MAX_VALUE_LEN)])


class TestLeadDescription(unittest.TestCase):

    def test_kind_first_then_fields(self):
        text = mapping.lead_description(_form(subject=DEMO))
        lines = text.split('\n')
        self.assertEqual(lines[0], 'Request: DEMO')
        self.assertIn('Company: B2B Test Co', lines)
        self.assertIn('Email: b2b.qa+1@example.com', lines)
        self.assertIn('Privacy policy: Accepted', lines)
        # Technical inputs never reach the notes.
        self.assertNotIn('fake-signature', text)
        self.assertNotIn('subject', text.lower().replace('request', ''))
        self.assertNotIn('email_to', text)

    def test_unknown_subject_is_form(self):
        self.assertTrue(mapping.lead_description(_form(subject='Spam')).startswith('Request: Form\n'))
        self.assertTrue(mapping.lead_description(_form(subject=None)).startswith('Request: Form\n'))

    def test_empty_form(self):
        self.assertEqual(mapping.lead_description(None), 'Request: Form')
        self.assertEqual(mapping.lead_description({}), 'Request: Form')

    def test_markup_left_as_text(self):
        text = mapping.lead_description(_form(Message='<script>alert(1)</script>'))
        self.assertIn('Message: <script>alert(1)</script>', text)

    def test_drops_attachment_record_body(self):
        text = mapping.lead_description(_form(attachment_ids='42', record_name='Payslip', body_html='<p>x</p>'))
        self.assertNotIn('42', text)
        self.assertNotIn('Payslip', text)
        self.assertNotIn('<p>x</p>', text)


class TestLeadValues(unittest.TestCase):

    def test_full_form(self):
        vals = mapping.lead_values(_form(subject=QUOTE))
        self.assertEqual(vals['name'], 'Quotation — B2B Test Co')
        self.assertEqual(vals['contact_name'], 'QA Tester')
        self.assertEqual(vals['partner_name'], 'B2B Test Co')
        self.assertEqual(vals['email_from'], 'b2b.qa+1@example.com')
        self.assertEqual(vals['phone'], '+966500000000')
        self.assertEqual(vals['description'], mapping.lead_description(_form(subject=QUOTE)))
        # Never Odoo ids from the pure layer.
        self.assertEqual(set(vals), {'name', 'contact_name', 'partner_name', 'email_from', 'phone', 'description'})

    def test_each_kind_in_name(self):
        self.assertTrue(mapping.lead_values(_form(subject=DEMO))['name'].startswith('DEMO — '))
        self.assertTrue(mapping.lead_values(_form(subject=QUESTION))['name'].startswith('Question — '))
        self.assertTrue(mapping.lead_values(_form(subject='Free text'))['name'].startswith('Form — '))

    def test_who_fallback_chain(self):
        self.assertEqual(mapping.lead_values(_form(Company='  '))['name'], 'Quotation — QA Tester')
        self.assertEqual(mapping.lead_values(_form(Company='', Name=''))['name'],
                         'Quotation — b2b.qa+1@example.com')
        vals = mapping.lead_values({'subject': DEMO})
        self.assertEqual(vals['name'], 'DEMO — B2B KSA web')
        for key in ('contact_name', 'partner_name', 'email_from', 'phone'):
            self.assertIs(vals[key], False, key)

    def test_empty_or_none_form(self):
        for form in (None, {}):
            vals = mapping.lead_values(form)
            self.assertEqual(vals['name'], 'Form — B2B KSA web')
            self.assertEqual(vals['description'], 'Request: Form')

    def test_truncation_limits(self):
        vals = mapping.lead_values(_form(
            Company='C' * 500, Name='N' * 500, email_from='e' * 400 + '@example.com', Phone='9' * 200,
        ))
        self.assertEqual(mapping.MAX_NAME_LEN, 120)
        self.assertEqual(vals['partner_name'], 'C' * 120)
        self.assertEqual(vals['contact_name'], 'N' * 120)
        self.assertEqual(len(vals['email_from']), 254)
        self.assertEqual(vals['phone'], '9' * 64)
        self.assertEqual(vals['name'], 'Quotation — ' + 'C' * 120)
        # The description keeps the longer per-field limit (4000), not the name limit.
        self.assertIn('Company: ' + 'C' * 500, vals['description'])

    def test_values_stripped(self):
        vals = mapping.lead_values(_form(Company='  B2B Test Co  ', Phone='  +966500000000 '))
        self.assertEqual(vals['partner_name'], 'B2B Test Co')
        self.assertEqual(vals['phone'], '+966500000000')

    def test_file_in_named_field_ignored(self):
        vals = mapping.lead_values(_form(Company=FakeUpload(), Name=FakeUpload()))
        self.assertIs(vals['partner_name'], False)
        self.assertIs(vals['contact_name'], False)
        self.assertEqual(vals['name'], 'Quotation — b2b.qa+1@example.com')


class TestParseId(unittest.TestCase):

    def test_valid(self):
        self.assertEqual(mapping.parse_id('7'), 7)
        self.assertEqual(mapping.parse_id(' 12 '), 12)
        self.assertEqual(mapping.parse_id(3), 3)

    def test_invalid(self):
        for value in (None, '', '  ', '0', 0, '-3', -3, 'abc', '7.5', '1e3', 'False', False, '3,4'):
            self.assertIsNone(mapping.parse_id(value), repr(value))


class TestActiveSection(unittest.TestCase):

    def test_home(self):
        for path in ('/', '', None, '/home', '/home/', '/ar/', '/ar', '/ar_SA/', '/ar_SA', '/en_US/',
                     '/ar/home', '/ar_SA/home'):
            self.assertEqual(mapping.active_section(path), 'home', repr(path))

    def test_each_section(self):
        for key in ('industries', 'products', 'science', 'certifications', 'about', 'contact', 'press'):
            self.assertEqual(mapping.active_section('/' + key), key)
            self.assertEqual(mapping.active_section('/%s/' % key), key)
            self.assertEqual(mapping.active_section('/ar/' + key), key)
            self.assertEqual(mapping.active_section('/ar_SA/' + key), key)

    def test_industries_subpages(self):
        for path in ('/industries/x/y', '/industries/aviation', '/industries/hajj-umrah',
                     '/industries/transportation/airports',
                     '/industries/facilities-management/spas-and-salons',
                     '/ar/industries/industrial/defense'):
            self.assertEqual(mapping.active_section(path), 'industries', path)

    def test_case_insensitive(self):
        self.assertEqual(mapping.active_section('/PRODUCTS'), 'products')
        self.assertEqual(mapping.active_section('/AR_sa/Press'), 'press')

    def test_unknown_is_empty(self):
        for path in ('/shop', '/contactus', '/web/login', '/homepage', '/products-old', '/appointment'):
            self.assertEqual(mapping.active_section(path), '', path)

    def test_lang_prefix_only_first_segment(self):
        # A language-looking segment later in the path is not stripped.
        self.assertEqual(mapping.active_section('/products/ar'), 'products')
        self.assertEqual(mapping.active_section('/ar/ar/products'), '')


# ------------------------------------------------------------------- 1.0.1 new-lead notification

class TestParseLogins(unittest.TestCase):
    """mapping.parse_logins: the lead_notify_users system parameter -> clean list of logins."""

    def test_hand_typed_value(self):
        value = ' QA.Notify.A@Example.com, qa.notify.b@example.com;qa.notify.a@example.com,,\n a@b '
        self.assertEqual(mapping.parse_logins(value),
                         ['qa.notify.a@example.com', 'qa.notify.b@example.com', 'a@b'])

    def test_single_login(self):
        self.assertEqual(mapping.parse_logins('qa.notify.a@example.com'), ['qa.notify.a@example.com'])
        self.assertEqual(mapping.parse_logins('  QA.NOTIFY.A@EXAMPLE.COM  '), ['qa.notify.a@example.com'])

    def test_separators(self):
        expected = ['qa.a@example.com', 'qa.b@example.com']
        for value in ('qa.a@example.com,qa.b@example.com', 'qa.a@example.com;qa.b@example.com',
                      'qa.a@example.com\nqa.b@example.com', 'qa.a@example.com\r\nqa.b@example.com',
                      'qa.a@example.com , ; \n qa.b@example.com', ',qa.a@example.com,qa.b@example.com,'):
            self.assertEqual(mapping.parse_logins(value), expected, repr(value))

    def test_whitespace_is_not_a_separator(self):
        # A login may in theory hold a space; splitting on it would invent two logins.
        self.assertEqual(mapping.parse_logins('qa a@example.com'), ['qa a@example.com'])
        self.assertEqual(mapping.parse_logins('\tqa.a@example.com\t'), ['qa.a@example.com'])

    def test_duplicates_and_case_keep_first_order(self):
        value = 'qa.b@example.com, QA.A@example.com, qa.a@EXAMPLE.com, Qa.B@Example.Com, qa.c@example.com'
        self.assertEqual(mapping.parse_logins(value),
                         ['qa.b@example.com', 'qa.a@example.com', 'qa.c@example.com'])

    def test_empty_values(self):
        for value in ('', '   ', ',', ' , ; ,, ', '\n\n', '\r\n ; '):
            self.assertEqual(mapping.parse_logins(value), [], repr(value))

    def test_non_text_values(self):
        # get_param returns False for a missing key; never crash on odd values.
        for value in (None, False, True, 0, 42, ['qa.a@example.com'], b'qa.a@example.com'):
            self.assertEqual(mapping.parse_logins(value), [], repr(value))

    def test_wildcards_are_literal(self):
        # "_" and "%" stay as typed: the caller compares exactly, never with =ilike.
        self.assertEqual(mapping.parse_logins('qa_%@example.com'), ['qa_%@example.com'])


class TestLeadNotification(unittest.TestCase):
    """mapping.lead_notification: title and lines of the chatter message (plain text)."""

    def test_full_form(self):
        title, lines = mapping.lead_notification(_form(subject=DEMO))
        self.assertEqual(mapping.NOTIFY_TITLE, 'New lead from the B2B KSA website')
        self.assertEqual(title, 'New lead from the B2B KSA website: DEMO — B2B Test Co')
        self.assertEqual(lines, [('Mode', 'DEMO'), ('Company', 'B2B Test Co'), ('Contact', 'QA Tester'),
                                 ('Email', 'b2b.qa+1@example.com'), ('Phone', '+966500000000')])

    def test_title_is_the_lead_name(self):
        for subject in (DEMO, QUOTE, QUESTION, 'Visitor chosen subject', None):
            form = _form(subject=subject)
            title, _lines = mapping.lead_notification(form)
            self.assertEqual(title, '%s: %s' % (mapping.NOTIFY_TITLE, mapping.lead_values(form)['name']))

    def test_mode_per_subject(self):
        for subject, kind in ((DEMO, 'DEMO'), (QUOTE, 'Quotation'), (QUESTION, 'Question'),
                              ('B2B KSA web - DEMO', 'Form'), ('', 'Form'), (None, 'Form')):
            _title, lines = mapping.lead_notification(_form(subject=subject))
            self.assertEqual(lines[0], ('Mode', kind), repr(subject))

    def test_dev_handoff_example(self):
        form = {'subject': DEMO, 'Company': 'ACME', 'Name': 'Ali', 'email_from': 'a@b.c', 'Phone': '+966'}
        self.assertEqual(mapping.lead_notification(form), (
            'New lead from the B2B KSA website: DEMO — ACME',
            [('Mode', 'DEMO'), ('Company', 'ACME'), ('Contact', 'Ali'), ('Email', 'a@b.c')],
        ))

    def test_empty_or_none_form(self):
        for form in (None, {}):
            self.assertEqual(mapping.lead_notification(form),
                             ('New lead from the B2B KSA website: Form — B2B KSA web', [('Mode', 'Form')]))

    def test_optional_lines_only_when_filled(self):
        _title, lines = mapping.lead_notification(_form(Company='  ', Name='', Phone='+966'))
        self.assertEqual([label for label, _v in lines], ['Mode', 'Email'])
        _title, lines = mapping.lead_notification({'subject': QUOTE, 'Phone': ' +966500000000 '})
        self.assertEqual(lines, [('Mode', 'Quotation'), ('Phone', '+966500000000')])

    def test_phone_prefix_only_gives_no_line(self):
        for phone in ('+', '+9', '+966', '+9665', ' +966 ', ''):
            _title, lines = mapping.lead_notification(_form(Phone=phone))
            self.assertNotIn('Phone', [label for label, _v in lines], repr(phone))

    def test_other_fields_never_in_the_message(self):
        # Industry, message, page, privacy and technical inputs stay in the lead notes only.
        form = _form(Message='qa secret message', Industry='Aviation', City='Jeddah',
                     attachment_ids='42', record_name='Payslip')
        title, lines = mapping.lead_notification(form)
        text = title + repr(lines)
        for value in ('qa secret message', 'Aviation', 'Jeddah', 'Home', 'Accepted', 'fake-signature',
                      '42', 'Payslip'):
            self.assertNotIn(value, text, value)

    def test_markup_left_as_text(self):
        # Escaping is the caller's job (Markup %): the pure layer never escapes nor strips.
        title, lines = mapping.lead_notification(_form(Company='<b>ACME</b>', Name='<script>x</script>'))
        self.assertIn('<b>ACME</b>', title)
        self.assertIn(('Contact', '<script>x</script>'), lines)

    def test_limits_and_files(self):
        title, lines = mapping.lead_notification(_form(Company='C' * 500, Name=FakeUpload(),
                                                       Phone=FakeUpload()))
        self.assertEqual(dict(lines)['Company'], 'C' * mapping.MAX_NAME_LEN)
        self.assertNotIn('Contact', dict(lines))
        self.assertNotIn('Phone', dict(lines))
        self.assertTrue(title.endswith('C' * mapping.MAX_NAME_LEN))

    def test_all_text(self):
        title, lines = mapping.lead_notification(_form())
        self.assertIsInstance(title, str)
        for label, value in lines:
            self.assertIsInstance(label, str)
            self.assertIsInstance(value, str)
            self.assertTrue(value)


# ---------------------------------------------------------------------------------- 1.0.1 assets

MODULE_DIR = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
MX_DIR = os.path.normpath(os.path.join(MODULE_DIR, '..', 'wayakit_website_mx_b2b'))
IMG_DIR = os.path.join(MODULE_DIR, 'static', 'src', 'img')
IMG_URL = '/wayakit_website_ksa_b2b/static/src/img/'
MX_IMG_URL = '/wayakit_website_mx_b2b/static/src/img/'
IMG_REF_RE = re.compile(r'wayakit_website_ksa_b2b/static/src/img/([A-Za-z0-9_.\-]+)')
CLIENTS = ('sgs', 'swissport', 'saudia', 'petco', 'kaust')
TIERS = ('green', 'blue', 'bronze', 'silver', 'gold', 'platinum')
# 1.0.2: the seals got new names (1.0.1 overwrote the design seals under the old names and browsers kept
# their cached copy for a day). The old names must never come back for any content.
SEAL_FILE = 'seal-circle-%s.webp'
SEAL_FILE_102 = 'seal-circle-%s.png'  # 1.0.2-1.0.3 name, before WebP (1.0.4)
OLD_SEAL_FILE = 'seal-%s-circle.png'
SEAL_RENAME_BASE = '79b2fb2'  # mainTest commit of 1.0.1: the seals under their old names
CHANGED_PAGES_102 = ('page_home', 'page_certifications')
INDUSTRY_PAGES = ('page_industry_transportation', 'page_industry_facilities', 'page_industry_industrial')
SECTOR_PAGES = (
    'page_sector_aviation', 'page_sector_hajj_umrah', 'page_sector_airports',
    'page_sector_ground_transportation', 'page_sector_maritime', 'page_sector_facilities_management',
    'page_sector_restaurants', 'page_sector_hotels', 'page_sector_spas', 'page_sector_sports',
    'page_sector_defense', 'page_sector_industrial_facilities',
)
# 1.0.1 resets the 4 pages with new images, plus /science and every industry/sector page (SASO number).
CHANGED_PAGES = ('page_home', 'page_press', 'page_about', 'page_certifications', 'page_science') \
    + INDUSTRY_PAGES + SECTOR_PAGES
# Product Conformity Certificate (COC) under SASO's Technical Regulation for Detergents (public, printed
# on the site): the value pages must show instead of the design's "[to confirm]".
SASO_CERT_NO = '39186-098-26-2643785'
SASO_CERT_LINE = ('<span class="wks-regs-k">Certificate No.</span> <b class="wks-regs-v">%s</b>'
                  % SASO_CERT_NO)
SCIENCE_SASO_TEXT = ('Product Conformity Certificate (COC) No. %s · Technical Regulation for Detergents.'
                     % SASO_CERT_NO)
# Every migration folder, in order (DBs still on 1.0.0 run all of them).
MIGRATION_VERSIONS = ('17.0.1.0.1', '17.0.1.0.2', '17.0.1.0.3', '17.0.1.0.4', '17.0.1.0.5', '17.0.1.0.6')
# Version in __manifest__.py now (the release checks compare the manifest against it).
CURRENT_VERSION = MIGRATION_VERSIONS[-1]
# press-*.jpg images that are NOT B2B MX article photos (design pictures used before 1.0.1).
PRESS_NOT_FROM_MX = {'press-aircraft-cabin.webp'}


def _read(path, mode='r'):
    with open(path, mode) as handle:
        return handle.read()


def _files(subdir, exts):
    out = []
    for root, _dirs, names in os.walk(os.path.join(MODULE_DIR, subdir)):
        out.extend(os.path.join(root, n) for n in names if n.endswith(exts))
    return sorted(out)


def _view(name):
    return ET.parse(os.path.join(MODULE_DIR, 'views', name + '.xml')).getroot()


def _parents(root):
    return {child: parent for parent in root.iter() for child in parent}


def _classes(el):
    return (el.get('class') or '').split()


def _md5(path):
    return hashlib.md5(_read(path, 'rb')).hexdigest()


def _bytes(path_or_data):
    return path_or_data if isinstance(path_or_data, bytes) else _read(path_or_data, 'rb')


def _png_info(path):
    """(width, height, colour type, has tRNS chunk) from the PNG header, no Pillow.
    Takes a path or the file's bytes (1.0.3 originals read from git)."""
    data = _bytes(path)
    assert data[:8] == b'\x89PNG\r\n\x1a\n', path if isinstance(path, str) else 'PNG bytes'
    width, height, _depth, ctype = struct.unpack('>IIBB', data[16:26])
    return width, height, ctype, b'tRNS' in data


def _webp_info(path):
    """(width, height, has alpha, 'lossy'|'lossless') from the WebP RIFF header, no Pillow.
    VP8 = lossy without alpha; VP8L = lossless (alpha_is_used bit); VP8X = extended (alpha flag,
    lossy + ALPH chunk or lossless inside)."""
    data = _bytes(path)
    where = path if isinstance(path, str) else 'WebP bytes'
    assert data[:4] == b'RIFF' and data[8:12] == b'WEBP', '%s is not a WebP file' % where
    (riff_size,) = struct.unpack('<I', data[4:8])
    assert riff_size + 8 == len(data), '%s: RIFF size %s != file size %s (truncated?)' % (where, riff_size + 8, len(data))
    chunk = data[12:16]
    if chunk == b'VP8 ':
        assert data[23:26] == b'\x9d\x01\x2a', '%s: bad VP8 start code' % where
        width, height = struct.unpack('<HH', data[26:30])
        return width & 0x3FFF, height & 0x3FFF, False, 'lossy'
    if chunk == b'VP8L':
        assert data[20] == 0x2F, '%s: bad VP8L signature' % where
        (bits,) = struct.unpack('<I', data[21:25])
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1, bool((bits >> 28) & 1), 'lossless'
    if chunk == b'VP8X':
        flags = data[20]
        width = int.from_bytes(data[24:27], 'little') + 1
        height = int.from_bytes(data[27:30], 'little') + 1
        assert not flags & 0x02, '%s: animated WebP' % where
        chunks, i = [], 30
        while i + 8 <= len(data):
            name, (size,) = data[i:i + 4], struct.unpack('<I', data[i + 4:i + 8])
            chunks.append(name)
            i += 8 + size + (size & 1)
        kind = 'lossless' if b'VP8L' in chunks else 'lossy'
        alpha = bool(flags & 0x10)
        if alpha and kind == 'lossy':
            assert b'ALPH' in chunks, '%s: alpha flag without ALPH chunk' % where
        return width, height, alpha, kind
    raise AssertionError('%s: unknown WebP chunk %r' % (where, chunk))


def _jpeg_size(path):
    data = _bytes(path)
    assert data[:2] == b'\xff\xd8', path if isinstance(path, str) else 'JPEG bytes'
    i = 2
    while i < len(data):
        while data[i] == 0xFF:
            i += 1
        marker = data[i]
        i += 1
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            continue
        (length,) = struct.unpack('>H', data[i:i + 2])
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            height, width = struct.unpack('>HH', data[i + 3:i + 7])
            return width, height
        i += length
    raise AssertionError('no SOF marker in %s' % path)


def _image_size(path, data=None):
    """(width, height) of a .webp / .png / .jpg file (or of `data`, its bytes, named `path`)."""
    source = path if data is None else data
    if path.endswith('.webp'):
        return _webp_info(source)[:2]
    if path.endswith('.png'):
        return _png_info(source)[:2]
    return _jpeg_size(source)


def _src_name(img, prefix=IMG_URL):
    src = img.get('src') or ''
    return src[len(prefix):] if src.startswith(prefix) else None


def _norm_url(url):
    """Article URL without scheme, www./mena. subdomain, fragment, query and trailing slash."""
    url = re.sub(r'^https?://', '', url.strip()).split('#')[0].split('?')[0].rstrip('/')
    return re.sub(r'^(www\.|mena\.)', '', url)


def _same_article(url_a, url_b):
    a, b = _norm_url(url_a), _norm_url(url_b)
    return a == b or a.startswith(b + '/') or b.startswith(a + '/')


def _card_link(img, parents):
    """External link of the smallest ancestor of img that holds exactly one external link."""
    node = img
    while node in parents:
        node = parents[node]
        links = [a.get('href') for a in node.iter('a') if (a.get('href') or '').startswith('http')]
        if len(links) == 1:
            return links[0]
        if len(links) > 1:
            return None
    return None


def _mx_articles():
    """{article url: nota-*.jpg} from the B2B MX views."""
    articles = {}
    for name in sorted(os.listdir(os.path.join(MX_DIR, 'views'))):
        if not name.endswith('.xml'):
            continue
        root = ET.parse(os.path.join(MX_DIR, 'views', name)).getroot()
        parents = _parents(root)
        for img in root.iter('img'):
            file = _src_name(img, MX_IMG_URL)
            if file and file.startswith('nota-'):
                link = _card_link(img, parents)
                if link:
                    articles.setdefault(link, file)
    return articles


def _press_cards():
    """[(view, img element, file, article url)] for every press-*.jpg card of home and /press."""
    cards = []
    for view in ('page_home', 'page_press'):
        root = _view(view)
        parents = _parents(root)
        for img in root.iter('img'):
            file = _src_name(img)
            if file and file.startswith('press-'):
                cards.append((view, img, file, _card_link(img, parents)))
    return cards


class TestPageAssets(unittest.TestCase):
    """Static checks of the 1.0.1 images (no Odoo): files, references and placeholders."""

    def test_manifest_version_and_migration_file(self):
        manifest = ast.literal_eval(_read(os.path.join(MODULE_DIR, '__manifest__.py')))
        self.assertEqual(manifest['version'], CURRENT_VERSION)
        # The earlier migrations stay (DBs still on 1.0.0 run all of them, in order).
        for version in MIGRATION_VERSIONS:
            path = os.path.join(MODULE_DIR, 'migrations', version, 'post-migrate.py')
            self.assertTrue(os.path.isfile(path), path)
        self.assertEqual(sorted(os.listdir(os.path.join(MODULE_DIR, 'migrations'))), list(MIGRATION_VERSIONS))
        script = os.path.join(MODULE_DIR, 'migrations', '17.0.1.0.1', 'post-migrate.py')
        self.assertTrue(os.path.isfile(script), script)
        tree = ast.parse(_read(script))
        pages = [node.value for node in ast.walk(tree) if isinstance(node, ast.Assign)
                 and any(getattr(t, 'id', '') == 'CHANGED_PAGES' for t in node.targets)]
        self.assertEqual(len(pages), 1)
        self.assertEqual(ast.literal_eval(pages[0]), CHANGED_PAGES)
        self.assertIn('migrate', [n.name for n in tree.body if isinstance(n, ast.FunctionDef)])
        self.assertIn("reset_arch('hard')", _read(script))
        # Every reset page is a template of this module.
        for page in CHANGED_PAGES:
            self.assertEqual(_view(page).find('.//template').get('id'), page)

    def test_every_referenced_image_exists(self):
        sources = (_files('views', ('.xml',)) + _files('data', ('.xml',)) + _files('models', ('.py',))
                   + _files('static/src', ('.css', '.scss', '.js')) + [os.path.join(MODULE_DIR, '__manifest__.py')])
        missing = set()
        seen = 0
        for path in sources:
            for name in IMG_REF_RE.findall(_read(path)):
                seen += 1
                if not os.path.isfile(os.path.join(IMG_DIR, name)):
                    missing.add('%s -> %s' % (os.path.relpath(path, MODULE_DIR), name))
        self.assertGreater(seen, 100, 'reference scan found almost nothing: regex broken?')
        self.assertFalse(missing, sorted(missing))

    def test_no_unused_image_and_deleted_files_gone(self):
        text = ''.join(_read(p) for p in _files('views', ('.xml',)) + _files('data', ('.xml',))
                       + _files('models', ('.py',)) + _files('static/src', ('.css', '.scss', '.js')))
        # models/website.py builds the favicon path as MODULE + '/static/src/img/...': match the tail.
        used = set(re.findall(r'/static/src/img/([A-Za-z0-9_.\-]+)', text))
        on_disk = set(os.listdir(IMG_DIR))
        self.assertFalse(on_disk - used, 'images never referenced: %s' % sorted(on_disk - used))
        for gone in ('press-placeholder-molecules.jpg', 'team-luisa-javier.jpg', 'team-sandra-medina.jpg'):
            self.assertNotIn(gone, on_disk)
            self.assertNotIn(gone, text)

    def test_no_placeholder_left_in_views(self):
        for path in _files('views', ('.xml',)):
            text = _read(path)
            name = os.path.basename(path)
            self.assertNotIn('[Article image pending]', text, name)
            self.assertNotIn('--refsz', text, name)
            for el in ET.parse(path).getroot().iter():
                self.assertFalse({'wks-ref', 'wks-ref-label'} & set(_classes(el)),
                                 '%s: %s still a placeholder' % (name, el.get('class')))

    def test_home_client_logos(self):
        root = _view('page_home')
        boxes = [el for el in root.iter('div') if 'wks-home-logo' in _classes(el)]
        self.assertEqual(len(boxes), 5)
        for box, client in zip(boxes, CLIENTS):
            # No "[SGS]"-style text box left: the card holds the image only.
            self.assertEqual(''.join(box.itertext()).strip(), '', client)
            imgs = box.findall('img')
            self.assertEqual(len(imgs), 1, client)
            img = imgs[0]
            file = 'client-%s.webp' % client
            self.assertEqual(_src_name(img), file)
            alt = img.get('alt') or ''
            self.assertTrue(alt.endswith('logo'), alt)
            self.assertIn(client if client != 'kaust' else 'KAUST', alt if client == 'kaust' else alt.lower())
            self.assertEqual(img.get('loading'), 'lazy', client)
            width, height, alpha, _kind = _webp_info(os.path.join(IMG_DIR, file))
            self.assertEqual((img.get('width'), img.get('height')), (str(width), str(height)), file)
            self.assertTrue(alpha, '%s has no transparency' % file)
            self.assertLessEqual(height, 120, file)
        for bracket in ('[SGS]', '[Swissport]', '[Saudia]', '[Petco]', '[KAUST]'):
            self.assertNotIn(bracket, _read(os.path.join(MODULE_DIR, 'views', 'page_home.xml')))

    def test_press_cards_match_mx_articles(self):
        mx = _mx_articles()
        self.assertEqual(len(set(mx.values())), 13, 'MX press photos found: %s' % sorted(set(mx.values())))
        cards = _press_cards()
        matched = []
        for view, _img, file, link in cards:
            if file in PRESS_NOT_FROM_MX:
                continue
            self.assertTrue(link, '%s %s: no article link next to the photo' % (view, file))
            hits = {nota for url, nota in mx.items() if _same_article(url, link)}
            self.assertEqual(len(hits), 1, '%s %s (%s): MX matches %s' % (view, file, link, hits))
            nota = hits.pop()
            # 1.0.4: the card shows the WebP of the 1.0.3 file, which was byte-identical to the MX photo.
            original = _git_blob(WEBP_BASE, 'static/src/img/' + _original_103(file))
            if original is None:
                self.skipTest('git or commit %s not available' % WEBP_BASE)
            self.assertEqual(hashlib.md5(original).hexdigest(), _md5(os.path.join(MX_DIR, 'static/src/img', nota)),
                             '%s %s is not the MX photo %s of article %s' % (view, file, nota, link))
            matched.append((view, file, nota))
        self.assertEqual(len([m for m in matched if m[0] == 'page_home']), 5)
        self.assertEqual(len([m for m in matched if m[0] == 'page_press']), 13)
        self.assertEqual({m[2] for m in matched}, set(mx.values()), 'every MX press photo used')

    def test_press_photo_attributes(self):
        for view, img, file, _link in _press_cards():
            width, height = _image_size(os.path.join(IMG_DIR, file))
            self.assertEqual((img.get('width'), img.get('height')), (str(width), str(height)), '%s %s' % (view, file))
            alt = (img.get('alt') or '').strip()
            self.assertTrue(alt, '%s %s: empty alt' % (view, file))
            self.assertNotIn('placeholder', alt.lower(), file)
            self.assertNotIn('Reference image', alt, file)

    def test_founders_are_mx_portraits(self):
        expected = {'founder-luisa-javier.webp': 'retrato-luisa.png', 'founder-sandra-medina.webp': 'retrato-sandra.png'}
        for ksa, mx in expected.items():
            # 1.0.4: WebP of the 1.0.3 PNG, which was byte-identical to the MX portrait.
            original = _git_blob(WEBP_BASE, 'static/src/img/' + _original_103(ksa))
            if original is None:
                self.skipTest('git or commit %s not available' % WEBP_BASE)
            self.assertEqual(hashlib.md5(original).hexdigest(), _md5(os.path.join(MX_DIR, 'static/src/img', mx)), ksa)
            width, height, alpha, _kind = _webp_info(os.path.join(IMG_DIR, ksa))
            self.assertEqual((width, height), (280, 280), ksa)
            self.assertTrue(alpha, '%s lost its transparency' % ksa)
        for view in ('page_about', 'page_home'):
            files = [_src_name(img) for img in _view(view).iter('img')]
            for ksa in expected:
                self.assertIn(ksa, files, view)
            for img in _view(view).iter('img'):
                if _src_name(img) in expected:
                    self.assertTrue((img.get('alt') or '').startswith('Portrait of '), view)

    def test_seal_files(self):
        hashes = set()
        for tier in TIERS:
            path = os.path.join(IMG_DIR, SEAL_FILE % tier)
            width, height, alpha, _kind = _webp_info(path)
            # 1.0.4: 240 px = 2x the largest rendered seal (116 px on /certifications).
            self.assertEqual((width, height), (240, 240), path)
            self.assertTrue(alpha, '%s lost its transparency' % path)
            self.assertLess(os.path.getsize(path), 150 * 1024, path)
            hashes.add(_md5(path))
            # The 1.0.3 original it comes from is not a copy of the Spanish MX seal ("VERDE", "Wayakit" lowercase).
            original = _git_blob(WEBP_BASE, 'static/src/img/' + SEAL_FILE_102 % tier)
            if original is None:
                self.skipTest('git or commit %s not available' % WEBP_BASE)
            for mx in os.listdir(os.path.join(MX_DIR, 'static/src/img')):
                if mx.startswith('circulo-'):
                    self.assertNotEqual(hashlib.md5(original).hexdigest(),
                                        _md5(os.path.join(MX_DIR, 'static/src/img', mx)), (path, mx))
        self.assertEqual(len(hashes), 6, 'two tiers share the same seal file')

    def test_certifications_hero_rings_hold_their_seal(self):
        root = _view('page_certifications')
        wrapper = [el for el in root.iter('div') if 'wks-certifications-rings' in _classes(el)]
        self.assertEqual(len(wrapper), 1)
        self.assertEqual(wrapper[0].get('aria-hidden'), 'true')
        rings = [el for el in wrapper[0].iter('div') if 'wks-certifications-ring' in _classes(el)]
        self.assertEqual(len(rings), 6)
        for n, (ring, tier) in enumerate(zip(rings, TIERS), 1):
            self.assertIn('wks-certifications-tier--%s' % n, _classes(ring))
            imgs = ring.findall('img')
            self.assertEqual(len(imgs), 1, tier)
            self.assertEqual(_src_name(imgs[0]), SEAL_FILE % tier)
            self.assertEqual(imgs[0].get('alt'), '', 'decorative ring inside aria-hidden: alt=""')
            self.assertEqual(imgs[0].get('width'), imgs[0].get('height'))

    def test_seal_tier_images_and_alts(self):
        for view in ('page_certifications', 'page_home'):
            seals = [img for img in _view(view).iter('img')
                     if (_src_name(img) or '').startswith('seal-') and img.get('alt')]
            self.assertEqual([_src_name(img) for img in seals], [SEAL_FILE % t for t in TIERS], view)
            for img, tier in zip(seals, TIERS):
                self.assertEqual(img.get('alt'), 'WAYAKIT Environmental Circle seal, %s level' % tier.capitalize())

    def test_client_logo_css_not_stretched(self):
        css = _read(os.path.join(MODULE_DIR, 'static', 'src', 'css', 'pages', 'home.css'))
        rules = re.findall(r'\.wks-home-logo img(\.wks-home-logo-kaust)?\{([^}]*)\}', css)
        base = [body for kaust, body in rules if not kaust]
        kaust = [body for k, body in rules if k]
        self.assertGreaterEqual(len(base), 2, 'desktop + mobile rule expected')
        self.assertEqual(len(kaust), len(base), 'KAUST size override missing in a breakpoint')
        self.assertIn('object-fit:contain', base[0])
        self.assertIn('width:auto', base[0])
        self.assertIn('height:auto', base[0])
        for body in base + kaust:
            px = int(re.search(r'max-height:(\d+)px', body).group(1))
            self.assertTrue(30 <= px <= 48, body)
        # KAUST carries a two-line wordmark: its cap is above the base cap in each breakpoint.
        for b, k in zip(base, kaust):
            cap = lambda s: int(re.search(r'max-height:(\d+)px', s).group(1))
            self.assertGreater(cap(k), cap(b))
        imgs = {_src_name(i): i for i in _view('page_home').iter('img')}
        self.assertIn('wks-home-logo-kaust', _classes(imgs['client-kaust.webp']))
        self.assertNotIn('wks-home-logo-kaust', ''.join(
            ' '.join(_classes(i)) for f, i in imgs.items() if f != 'client-kaust.webp'))
        self.assertEqual(imgs['client-sgs.webp'].get('alt'), 'Saudi Ground Services (SGS) logo')

    def test_press_photo_crop_keeps_heads(self):
        # The MX article photos are portraits/people shots: the cover crop of the card frames
        # (home 16:8 tabs, /press cards) must anchor near the top, never the default centre.
        for page, selector in (('home', '.wks-home-press-pic img'), ('press', '.wks-press-card-img img')):
            css = _read(os.path.join(MODULE_DIR, 'static', 'src', 'css', 'pages', page + '.css'))
            bodies = re.findall(re.escape(selector) + r'\{([^}]*)\}', css)
            self.assertTrue(bodies, '%s.css: no %s rule' % (page, selector))
            body = bodies[0]
            self.assertIn('object-fit:cover', body)
            position = re.search(r'object-position:([^;]+)', body)
            self.assertTrue(position, '%s.css %s: no object-position' % (page, selector))
            self.assertIn(position.group(1).strip(), ('center 25%', 'center top'), page)

    def test_contacto_link_points_to_page_41(self):
        root = _view('page_press')
        parents = _parents(root)
        img = [i for i in root.iter('img') if _src_name(i) == 'press-revista-contacto-uniandes.webp']
        self.assertEqual(len(img), 1)
        link = _card_link(img[0], parents)
        self.assertTrue(link.endswith('.pdf#page=41'), link)
        card = img[0]
        while 'wks-press-card' not in _classes(card):
            card = parents[card]
        self.assertIn('p. 41', ''.join(card.itertext()))
        mx = [u for u in _mx_articles() if _same_article(u, link)]
        self.assertEqual([u.split('#', 1)[1] for u in mx if '#' in u], ['page=41'], mx)

    def test_alt_brand_uppercase(self):
        for path in _files('views', ('.xml',)):
            for img in ET.parse(path).getroot().iter('img'):
                for word in re.findall(r'wayakit', img.get('alt') or '', re.I):
                    self.assertEqual(word, 'WAYAKIT', '%s: alt %r' % (os.path.basename(path), img.get('alt')))


class TestSasoNumber(unittest.TestCase):
    """1.0.1: the real SASO certificate number on /home, /science and every industry/sector page,
    and the migration resets all of them."""

    def test_number_on_home_and_every_industry_sector_page(self):
        for page in ('page_home',) + INDUSTRY_PAGES + SECTOR_PAGES:
            text = _read(os.path.join(MODULE_DIR, 'views', page + '.xml'))
            self.assertEqual(text.count(SASO_CERT_LINE), 1, page)
            self.assertEqual(text.count(SASO_CERT_NO), 1, '%s: number shown more than once' % page)

    def test_every_certificate_line_is_filled(self):
        # Any "Certificate No." in any view carries the number (none left as a bracket).
        found = 0
        for path in _files('views', ('.xml',)):
            for el in ET.parse(path).getroot().iter('span'):
                if (el.text or '').strip() == 'Certificate No.':
                    found += 1
                    self.assertIn(SASO_CERT_LINE, _read(path), os.path.basename(path))
            text = _read(path)
            self.assertNotIn('Certificate No.</span> <b class="wks-regs-v">[', text, os.path.basename(path))
        self.assertEqual(found, 1 + len(INDUSTRY_PAGES) + len(SECTOR_PAGES))

    def test_science_line(self):
        root = _view('page_science')
        texts = [''.join(p.itertext()) for p in root.iter('p') if 'wks-science-reg-text' in _classes(p)]
        saso = [t for t in texts if SASO_CERT_NO in t]
        self.assertEqual(saso, [SCIENCE_SASO_TEXT])
        text = _read(os.path.join(MODULE_DIR, 'views', 'page_science.xml'))
        self.assertNotIn('Pending: SASO', text)
        self.assertNotIn('[Certificate number', text)
        self.assertNotIn('to confirm with Operations', text)
        # The SASO block keeps its title (only the line under it changed).
        self.assertIn('Saudi Standards, Metrology and Quality Organization (SASO)</h3>', text)

    def test_no_to_confirm_outside_press(self):
        # The /press "[Short summary — to confirm]" cards are known open content (CLAUDE.md "Pending").
        for path in _files('views', ('.xml',)):
            if os.path.basename(path) == 'page_press.xml':
                continue
            text = _read(path)
            self.assertNotIn('to confirm', text.lower(), os.path.basename(path))

    def test_sector_and_industry_files_stay_alike(self):
        # Generated pages: the certificate block is the same line at the same place in each file.
        for group in (INDUSTRY_PAGES, SECTOR_PAGES):
            lines = set()
            for page in group:
                for line in _read(os.path.join(MODULE_DIR, 'views', page + '.xml')).splitlines():
                    if SASO_CERT_NO in line:
                        lines.add(line)
            self.assertEqual(len(lines), 1, 'certificate line differs between %s' % (group,))

    def test_migration_resets_every_page_but_products_and_contact(self):
        pages = sorted(os.path.basename(p)[:-4] for p in _files('views', ('.xml',))
                       if os.path.basename(p).startswith('page_'))
        self.assertEqual(len(pages), 22)
        self.assertEqual(sorted(CHANGED_PAGES), sorted(set(pages) - {'page_products', 'page_contact'}))
        self.assertEqual(len(set(CHANGED_PAGES)), 20, 'duplicate in CHANGED_PAGES')
        # Every page that shows the number is reset by the migration (noupdate pages).
        for path in _files('views', ('.xml',)):
            if SASO_CERT_NO in _read(path):
                self.assertIn(os.path.basename(path)[:-4], CHANGED_PAGES, path)


def _migration(version):
    path = os.path.join(MODULE_DIR, 'migrations', version, 'post-migrate.py')
    return path, _read(path)


_GIT_BLOBS = {}


def _git_blob(rev, relpath):
    """Bytes of <rev>:<module>/<relpath> from git, or None when git / the commit is not available.
    Cached: the 1.0.4 checks read the same 1.0.3 originals many times."""
    import subprocess
    if (rev, relpath) not in _GIT_BLOBS:
        try:
            _GIT_BLOBS[rev, relpath] = subprocess.run(['git', '-C', MODULE_DIR, 'show', '%s:./%s' % (rev, relpath)],
                                                      capture_output=True, check=True, timeout=30).stdout
        except (OSError, subprocess.SubprocessError):
            _GIT_BLOBS[rev, relpath] = None
    return _GIT_BLOBS[rev, relpath]


# 1.0.4: pictures converted to WebP. a1fc7ea = mainTest commit of 1.0.3, the last one with the .jpg/.png files.
WEBP_BASE = 'a1fc7ea'
# Raster files kept as they are: used outside the page, where WebP support is not guaranteed.
# favicon-wayakit.png: models/website.py stores it as the website favicon (Odoo turns it into an .ico).
KEPT_RASTER = ('favicon-wayakit.png',)
# <img> whose width/height attributes were the file's pixel size and that 1.0.4 resized: (old, new).
RESIZED_ATTRS_104 = {
    'press-entrepreneur-taqadam-tales.webp': ((1600, 1066), (1500, 999)),
    'press-kaust-pilot-plant.webp': ((1600, 888), (1500, 832)),
    'market-automotive.webp': ((1400, 788), (1000, 563)),
    'market-household.webp': ((1400, 788), (1000, 563)),
    'market-pets.webp': ((1400, 788), (1000, 563)),
}
# Pixel width of the WebP of every picture 1.0.4 downscaled (~2x its largest rendered CSS width at
# 1440 px); every other picture keeps its 1.0.3 size (already <= 2x, never upscaled).
WIDTH_104 = {
    'logo-blue.webp': 360, 'logo-white.webp': 360,          # header/footer 178x44
    'logo-women-owned.webp': 280,                           # 60 (home) / 140 (about)
    'founder-luisa-javier.webp': 280, 'founder-sandra-medina.webp': 280,  # 80 / 140
    'market-automotive.webp': 1000, 'market-household.webp': 1000, 'market-pets.webp': 1000,
    'press-entrepreneur-taqadam-tales.webp': 1500, 'press-kaust-pilot-plant.webp': 1500,
}
WIDTH_104.update({SEAL_FILE % t: 240 for t in TIERS})       # 76 / 112 / 116
ICON_WIDTH_104 = 112                                          # ico-*: 38-53 px
OLD_IMG_RE = re.compile(r'(wayakit_website_ksa_b2b/static/src/img/)([A-Za-z0-9_\-]+)\.(jpg|png)\b')


def _original_103(webp_name):
    """Name of the 1.0.3 file a WebP comes from (same stem, .jpg or .png), from git WEBP_BASE."""
    stem = webp_name[:-len('.webp')]
    for ext in ('.jpg', '.png'):
        if _git_blob(WEBP_BASE, 'static/src/img/' + stem + ext):
            return stem + ext
    raise AssertionError('no 1.0.3 original for %s in %s' % (webp_name, WEBP_BASE))


def _to_104(text):
    """`text` (a 1.0.3 view/CSS file) with exactly the 1.0.4 changes: every module picture path
    .jpg/.png -> .webp (KEPT_RASTER untouched) and the width/height of the resized pictures."""
    def webp(match):
        name = match.group(2) + '.' + match.group(3)
        return match.group(0) if name in KEPT_RASTER else match.group(1) + match.group(2) + '.webp'
    text = OLD_IMG_RE.sub(webp, text)
    for name, ((old_w, old_h), (new_w, new_h)) in RESIZED_ATTRS_104.items():
        text = re.sub(r'(/static/src/img/%s"[^>]*? width=")%d(" height=")%d"' % (re.escape(name), old_w, old_h),
                      r'\g<1>%d\g<2>%d"' % (new_w, new_h), text)
    return text


def _git_files(rev, subdir=''):
    """Module-relative paths of the files tracked at `rev` under `subdir`, or None without git."""
    import subprocess
    try:
        # Without --full-name, ls-tree prints the paths relative to the -C directory (the module).
        out = subprocess.run(['git', '-C', MODULE_DIR, 'ls-tree', '-r', '--name-only', rev, './' + subdir],
                             capture_output=True, check=True, timeout=30, text=True).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return sorted(out.splitlines()) or None


class TestRelease102(unittest.TestCase):
    """1.0.2: seals renamed (cache bust), "CERTIFIED COMPANIES" removed, migration on 2 pages only."""

    def test_migration_102_declares_only_home_and_certifications(self):
        path, text = _migration('17.0.1.0.2')
        tree = ast.parse(text)
        pages = [node.value for node in ast.walk(tree) if isinstance(node, ast.Assign)
                 and any(getattr(t, 'id', '') == 'CHANGED_PAGES' for t in node.targets)]
        self.assertEqual(len(pages), 1, path)
        self.assertEqual(ast.literal_eval(pages[0]), CHANGED_PAGES_102)
        self.assertIn('migrate', [n.name for n in tree.body if isinstance(n, ast.FunctionDef)])
        self.assertIn("reset_arch('hard')", text)
        self.assertIn('page views reset to the 1.0.2 arch', text)
        self.assertNotIn('1.0.1 arch', text, 'log line copied from 1.0.1 without the new version')
        for page in CHANGED_PAGES_102:
            self.assertEqual(_view(page).find('.//template').get('id'), page)

    def test_migrations_flush_before_the_raw_update(self):
        # reset_arch only writes the ORM cache: without the flush BEFORE the UPDATE, the later
        # invalidate flushes reset_arch over the UPDATE and the translated copies come back.
        for version in MIGRATION_VERSIONS:
            _path, text = _migration(version)
            reset = text.index("views.reset_arch('hard')")  # the call, not the comment
            flush = text.index('views.flush_recordset()')
            update = text.index('UPDATE ir_ui_view SET arch_db')
            invalidate = text.index("invalidate_recordset(['arch_db'])")
            self.assertLess(reset, flush, version)
            self.assertLess(flush, update, version)
            self.assertLess(update, invalidate, version)
            self.assertIn("jsonb_build_object('en_US', arch_db->'en_US')", text, version)
            # Views without arch_fs are skipped (and logged) before reset_arch.
            self.assertIn('not v.arch_fs', text, version)
            self.assertLess(text.index('not v.arch_fs'), reset, version)
            self.assertIn('not found, not reset', text, version)
            self.assertIn('has no arch_fs, not reset', text, version)

    def test_every_page_with_a_seal_is_reset_by_102(self):
        # A noupdate page that shows a seal keeps the old path on upgraded DBs unless 1.0.2 resets it.
        with_seals = sorted(os.path.basename(p)[:-4] for p in _files('views', ('.xml',))
                            if 'seal-circle-' in _read(p))
        self.assertEqual(with_seals, sorted(CHANGED_PAGES_102))
        counts = {page: _read(os.path.join(MODULE_DIR, 'views', page + '.xml')).count('/static/src/img/seal-circle-')
                  for page in CHANGED_PAGES_102}
        self.assertEqual(counts, {'page_home': 6, 'page_certifications': 12}, '6 home cards, 6 rings + 6 tier cards')

    def test_old_seal_names_gone_everywhere(self):
        on_disk = set(os.listdir(IMG_DIR))
        for tier in TIERS:
            self.assertNotIn(OLD_SEAL_FILE % tier, on_disk)
            self.assertNotIn(SEAL_FILE_102 % tier, on_disk, '1.0.4: the PNG seal must be gone (WebP only)')
            self.assertIn(SEAL_FILE % tier, on_disk)
        self.assertEqual(sorted(f for f in on_disk if f.startswith('seal-')), sorted(SEAL_FILE % t for t in TIERS))
        sources = (_files('views', ('.xml',)) + _files('data', ('.xml',)) + _files('models', ('.py',))
                   + _files('controllers', ('.py',)) + _files('static/src', ('.css', '.scss', '.js', '.xml'))
                   + [os.path.join(MODULE_DIR, '__manifest__.py')])
        assets = os.path.join(MODULE_DIR, 'claude-docs', 'assets.json')
        if os.path.isfile(assets):  # out of git: only checked where it exists
            sources.append(assets)
        old = re.compile(r'seal-(?:%s)-circle' % '|'.join(TIERS))
        for path in sources:
            self.assertFalse(old.findall(_read(path)), os.path.relpath(path, MODULE_DIR))

    def test_renamed_seals_keep_the_101_bytes(self):
        # Rename only: same content as 1.0.1 (the real English seals), new name. Since 1.0.4 the module
        # holds the WebP, so the 1.0.2 rename is checked between the two commits in git.
        for tier in TIERS:
            blob = _git_blob(SEAL_RENAME_BASE, 'static/src/img/' + OLD_SEAL_FILE % tier)
            renamed = _git_blob(WEBP_BASE, 'static/src/img/' + SEAL_FILE_102 % tier)
            if blob is None or renamed is None:
                self.skipTest('git or commits %s / %s not available' % (SEAL_RENAME_BASE, WEBP_BASE))
            self.assertEqual(hashlib.md5(blob).hexdigest(), hashlib.md5(renamed).hexdigest(), tier)

    def test_certified_companies_section_removed(self):
        for path in _files('views', ('.xml',)):
            text = _read(path)
            name = os.path.basename(path)
            self.assertNotIn('CERTIFIED COMPANIES', text.upper(), name)
            self.assertNotIn('[Logo]', text, name)
            for el in ET.parse(path).getroot().iter():
                for cls in _classes(el):
                    self.assertFalse(cls.startswith(('wks-certifications-compan', 'wks-certifications-logo')),
                                     '%s: class %s left' % (name, cls))
        for path in _files('static/src', ('.css', '.scss', '.js')):
            text = _read(path)
            for gone in ('wks-certifications-compan', 'wks-certifications-logo'):
                self.assertNotIn(gone, text, '%s: dead rule %s' % (os.path.relpath(path, MODULE_DIR), gone))

    def test_certifications_value_section_then_cta(self):
        root = _view('page_certifications')
        wrap = [el for el in root.iter('div') if 'wks-p-certifications' in _classes(el)]
        self.assertEqual(len(wrap), 1)
        sections = [el for el in wrap[0] if el.tag == 'section']
        self.assertEqual(len(sections), 4, [s.get('class') for s in sections])
        self.assertIn('wks-certifications-top', _classes(sections[0]))
        value = [el for el in sections[2].iter() if 'wks-certifications-value-grid' in _classes(el)]
        self.assertEqual(len(value), 1, 'value section must be right before the CTA band')
        self.assertIn('wks-certifications-cta-band', _classes(sections[3]))
        self.assertEqual(len([d for d in value[0] if 'wks-certifications-value-item' in _classes(d)]), 4)

    def test_other_certifications_sections_untouched(self):
        # Only the companies section and the seal paths changed in page_certifications.xml.
        before = _git_blob(SEAL_RENAME_BASE, 'views/page_certifications.xml')
        if before is None:
            self.skipTest('git or commit %s not available' % SEAL_RENAME_BASE)
        before = before.decode('utf-8')
        start = before.index('<section class="wks-bg-white wks-certifications-companies">')
        end = before.index('</section>', start) + len('</section>')
        expected = before[:start].rstrip() + before[end:]
        for tier in TIERS:
            expected = expected.replace(OLD_SEAL_FILE % tier, SEAL_FILE_102 % tier)
        # + the 1.0.4 WebP paths, + the 1.0.6 loading attributes and panel comment (and nothing else).
        self.assertEqual(_to_106('views/page_certifications.xml', _to_104(expected)),
                         _read(os.path.join(MODULE_DIR, 'views', 'page_certifications.xml')))

    def test_home_only_seal_paths_changed(self):
        before = _git_blob(SEAL_RENAME_BASE, 'views/page_home.xml')
        if before is None:
            self.skipTest('git or commit %s not available' % SEAL_RENAME_BASE)
        expected = before.decode('utf-8')
        for tier in TIERS:
            expected = expected.replace(OLD_SEAL_FILE % tier, SEAL_FILE_102 % tier)
        # + the 1.0.4 WebP paths and resized press photo attributes, + the 1.0.5 privacy link, + the 1.0.6
        # loading attributes and panel comments (and nothing else).
        self.assertEqual(_to_106('views/page_home.xml', _to_105('views/page_home.xml', _to_104(expected))),
                         _read(os.path.join(MODULE_DIR, 'views', 'page_home.xml')))

# 1.0.3: the /science section label. The old one sat next to "Certifications" in the menu.
SCIENCE_LABEL = 'Science & proof'
OLD_SCIENCE_LABEL_RE = re.compile(r'science\s*(?:&|&amp;|and)\s*certifications', re.I)
SCIENCE_VIEW_NAME = 'WAYAKIT B2B KSA · Science & proof'
SCIENCE_META_TITLE = 'Science & proof · WAYAKIT Saudi Arabia'
OLD_SCIENCE_VIEW_NAME = 'WAYAKIT B2B KSA · Science & certifications'
OLD_SCIENCE_META_TITLE = 'Science & certifications · WAYAKIT Saudi Arabia'
SCIENCE_RENAME_BASE = 'b055a99'  # mainTest commit of 1.0.2: the files before the rename
# Exactly the lines 1.0.3 changes in each file, as (old, new) source text.
RENAME_103 = {
    'views/layout.xml': [
        ("is-active' if wks_active == 'science' else ''}\">Science &amp; certifications</a>",
         "is-active' if wks_active == 'science' else ''}\">Science &amp; proof</a>"),
        ('<a href="/science">Science &amp; certifications</a>', '<a href="/science">Science &amp; proof</a>'),
    ],
    'views/page_science.xml': [
        ('name="WAYAKIT B2B KSA · Science &amp; certifications"', 'name="WAYAKIT B2B KSA · Science &amp; proof"'),
        ('<div class="wks-eyebrow">SCIENCE &amp; CERTIFICATIONS</div>', '<div class="wks-eyebrow">SCIENCE &amp; PROOF</div>'),
        ('<field name="website_meta_title">Science &amp; certifications · WAYAKIT Saudi Arabia</field>',
         '<field name="website_meta_title">Science &amp; proof · WAYAKIT Saudi Arabia</field>'),
    ],
    'static/src/css/pages/science.css': [
        ('/* WAYAKIT B2B KSA · Science & certifications (/science).', '/* WAYAKIT B2B KSA · Science & proof (/science).'),
    ],
    'static/src/js/pages/science.js': [
        ('/* WAYAKIT B2B KSA · Science & certifications (/science).', '/* WAYAKIT B2B KSA · Science & proof (/science).'),
    ],
}


def _migration_constants(version):
    """{name: value} of the module-level constant assignments of a migration file."""
    _path, text = _migration(version)
    out = {}
    for node in ast.parse(text).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            try:
                out[node.targets[0].id] = ast.literal_eval(node.value)
            except ValueError:
                pass
    return out


def _layout_parts():
    """(header menu <a> list, footer "Company" column <a> list) of views/layout.xml."""
    root = _view('layout')
    menu = [el for el in root.iter('ul') if el.get('id') == 'wks-menu']
    footer = [el for el in root.iter('footer') if 'wks-footer' in _classes(el)]
    assert len(menu) == 1 and len(footer) == 1
    cols = [div for div in footer[0].iter('div') if 'wks-footer-col' in _classes(div)
            and any('wks-footer-title' in _classes(t) and t.text == 'Company' for t in div)]
    assert len(cols) == 1
    links = [a for li in menu[0] for a in li if a.tag == 'a']
    return links, [a for a in cols[0] if a.tag == 'a']


class TestRelease103(unittest.TestCase):
    """1.0.3: /science renamed "Science & proof" (labels, eyebrow, view name, meta title), migration on page_science only."""

    def test_header_menu_labels_and_links(self):
        menu, _footer = _layout_parts()
        self.assertEqual([(a.get('href'), ''.join(a.itertext())) for a in menu], [
            ('/products', 'Products'), ('/science', SCIENCE_LABEL), ('/certifications', 'Certifications'),
            ('/about', 'About us'), ('/contact', 'Contact'),
        ])
        science = menu[1]
        # The active-section logic is kept as it was.
        self.assertEqual(science.get('t-attf-class'), "wks-menu-link #{'is-active' if wks_active == 'science' else ''}")
        self.assertEqual(menu[2].get('t-attf-class'),
                         "wks-menu-link #{'is-active' if wks_active == 'certifications' else ''}")

    def test_footer_company_column(self):
        _menu, footer = _layout_parts()
        self.assertEqual([(a.get('href'), ''.join(a.itertext())) for a in footer], [
            ('/products', 'Products'), ('/science', SCIENCE_LABEL), ('/certifications', 'Certifications'),
            ('/press', 'Press'), ('/about', 'About us'), ('/jobs', 'Work with us'),  # 1.0.5: careers page
        ])

    def test_science_page_eyebrow_name_and_meta_title(self):
        root = _view('page_science')
        template = root.find('.//template')
        self.assertEqual(template.get('id'), 'page_science')
        self.assertEqual(template.get('name'), SCIENCE_VIEW_NAME)
        eyebrows = [''.join(el.itertext()) for el in root.iter('div') if 'wks-eyebrow' in _classes(el)]
        self.assertEqual(eyebrows[0], 'SCIENCE & PROOF', 'hero eyebrow')
        self.assertNotIn('SCIENCE & CERTIFICATIONS', eyebrows)
        # The sub-section "REGISTRATIONS & CERTIFICATIONS" is a different heading and stays.
        self.assertIn('REGISTRATIONS & CERTIFICATIONS', eyebrows)
        pages = [r for r in root.iter('record') if r.get('model') == 'website.page']
        self.assertEqual([r.get('id') for r in pages], ['page_science_page'])
        fields = {f.get('name'): f for f in pages[0].iter('field')}
        self.assertEqual(fields['website_meta_title'].text, SCIENCE_META_TITLE)
        self.assertEqual(fields['url'].text, '/science', 'the URL must not change')
        self.assertEqual(fields['view_id'].get('ref'), 'page_science')
        self.assertNotIn('name', fields, 'website.page takes its name from the view (_inherits)')

    def test_certifications_page_kept(self):
        root = _view('page_certifications')
        pages = [r for r in root.iter('record') if r.get('model') == 'website.page']
        self.assertEqual(len(pages), 1)
        fields = {f.get('name'): f.text for f in pages[0].iter('field')}
        self.assertEqual(fields['url'], '/certifications')
        self.assertEqual(fields['website_meta_title'], 'Certifications · WAYAKIT Saudi Arabia')

    def test_old_label_gone_everywhere(self):
        sources = (_files('views', ('.xml',)) + _files('data', ('.xml',)) + _files('models', ('.py',))
                   + _files('controllers', ('.py',)) + _files('static/src', ('.css', '.scss', '.js', '.xml'))
                   + _files('claude-docs/gen', ('.py',))  # out of git: only where it exists
                   + [os.path.join(MODULE_DIR, '__manifest__.py')])
        self.assertTrue(sources)
        for path in sources:
            self.assertFalse(OLD_SCIENCE_LABEL_RE.findall(_read(path)), os.path.relpath(path, MODULE_DIR))

    def test_only_the_label_lines_changed(self):
        # Against 1.0.2: applying exactly the listed replacements gives the current files.
        for relpath, pairs in RENAME_103.items():
            before = _git_blob(SCIENCE_RENAME_BASE, relpath)
            if before is None:
                self.skipTest('git or commit %s not available' % SCIENCE_RENAME_BASE)
            expected = before.decode('utf-8')
            for old, new in pairs:
                self.assertEqual(expected.count(old), 1, '%s: %s' % (relpath, old))
                expected = expected.replace(old, new)
            # + the 1.0.4 WebP paths (layout.xml logos and menu icons), + the 1.0.5 footer privacy link,
            # + the 1.0.6 loading attributes (layout.xml logo / e-mail icon, /science icons and hero).
            self.assertEqual(_to_106(relpath, _to_105(relpath, _to_104(expected))),
                             _read(os.path.join(MODULE_DIR, relpath)), relpath)

    def test_migration_103_declares_only_science(self):
        path, text = _migration('17.0.1.0.3')
        tree = ast.parse(text)
        constants = _migration_constants('17.0.1.0.3')
        self.assertEqual(tuple(constants['CHANGED_PAGES']), ('page_science',), path)
        self.assertIn('migrate', [n.name for n in tree.body if isinstance(n, ast.FunctionDef)])
        self.assertIn("reset_arch('hard')", text)
        self.assertIn('page views reset to the 1.0.3 arch', text)
        for old in ('1.0.1 arch', '1.0.2 arch'):
            self.assertNotIn(old, text, 'log line copied without the new version')
        # The values it writes on the noupdate records match the XML (unescaped).
        self.assertEqual(constants['SCIENCE_VIEW_NAME'], SCIENCE_VIEW_NAME)
        self.assertEqual(constants['SCIENCE_META_TITLE'], SCIENCE_META_TITLE)
        self.assertEqual(constants['OLD_SCIENCE_META_TITLE'], OLD_SCIENCE_META_TITLE)
        self.assertIn("'wayakit_website_ksa_b2b.page_science'", text)
        self.assertIn("'wayakit_website_ksa_b2b.page_science_page'", text)
        # The view name is written on the view: website.page.write({'name'}) would also rewrite the
        # view key (website_page.py: get_unique_key), breaking the xmlid's key.
        self.assertIn("view.write({'name': SCIENCE_VIEW_NAME})", text)
        self.assertNotIn("page.write({'name'", text)
        # The rename runs before the reset (both on the same view).
        self.assertLess(text.index('_rename_science(env)'), text.index("views.reset_arch('hard')"))

    def test_old_value_only_in_the_103_migration(self):
        # The old label may only survive where it is needed: the migration's OLD_* constant and docs.
        hits = []
        for path in _files('', ('.py', '.xml', '.css', '.js', '.scss')):
            rel = os.path.relpath(path, MODULE_DIR)
            if rel.startswith('tests' + os.sep) or '__pycache__' in rel:
                continue
            if OLD_SCIENCE_LABEL_RE.search(_read(path)):
                hits.append(rel)
        self.assertEqual(hits, [os.path.join('migrations', '17.0.1.0.3', 'post-migrate.py')])


# 1.0.4: pictures as WebP. Every page view changed (all 22 show at least one icon).
CHANGED_PAGES_104 = (
    'page_home', 'page_products', 'page_science', 'page_certifications', 'page_about', 'page_contact',
    'page_press',
) + INDUSTRY_PAGES + SECTOR_PAGES
# Lowest PSNR (dB, RGB composited on white and on black) of a WebP against its 1.0.3 original
# downscaled to the same size: ~40 dB = invisible, < 30 dB = visible artefacts. Measured at 1.0.4:
# photos 36.4-44.2, alpha graphics 29.8 (client-kaust, 144x47, same size) -45.4.
MIN_PSNR_PHOTO = 35.0
MIN_PSNR_ALPHA = 29.0


def _text_sources():
    """Every file that can carry an image path: views, data, models, controllers, static (no img),
    manifest, plus the out-of-git claude-docs (assets.json, generators) where they exist."""
    sources = (_files('views', ('.xml',)) + _files('data', ('.xml', '.csv')) + _files('models', ('.py',))
               + _files('controllers', ('.py',)) + _files('static/src', ('.css', '.scss', '.js', '.xml'))
               + _files('claude-docs/gen', ('.py',)) + [os.path.join(MODULE_DIR, '__manifest__.py')])
    assets = os.path.join(MODULE_DIR, 'claude-docs', 'assets.json')
    if os.path.isfile(assets):
        sources.append(assets)
    return [p for p in sources if '__pycache__' not in p]


def _page_images(text):
    """Every module picture a view/CSS text references, in order, duplicates kept."""
    return re.findall(r'/wayakit_website_ksa_b2b/static/src/img/([A-Za-z0-9_.\-]+)', text)


def _img_attrs(text):
    """[(file, width, height)] of every <img> of a view text that has both attributes."""
    out = []
    for tag in re.findall(r'<img\b[^>]*>', text):
        src = re.search(r'src="/wayakit_website_ksa_b2b/static/src/img/([^"]+)"', tag)
        width, height = re.search(r'\swidth="(\d+)"', tag), re.search(r'\sheight="(\d+)"', tag)
        if src and width and height:
            out.append((src.group(1), int(width.group(1)), int(height.group(1))))
    return out


class TestRelease104(unittest.TestCase):
    """1.0.4: every page picture is a .webp sized for where it is shown; only image paths and the
    resized pictures' width/height changed; the migration resets the 22 page views."""

    def _need_git(self, value):
        if value is None:
            self.skipTest('git or commit %s not available' % WEBP_BASE)
        return value

    def test_only_webp_and_the_kept_png_left(self):
        on_disk = sorted(os.listdir(IMG_DIR))
        others = [n for n in on_disk if not n.endswith('.webp') and n not in KEPT_RASTER]
        self.assertFalse(others, 'non-WebP pictures left in static/src/img: %s' % others)
        for kept in KEPT_RASTER:
            self.assertIn(kept, on_disk)
            blob = self._need_git(_git_blob(WEBP_BASE, 'static/src/img/' + kept))
            self.assertEqual(hashlib.md5(blob).hexdigest(), _md5(os.path.join(IMG_DIR, kept)), '%s changed' % kept)

    def test_every_103_picture_became_its_webp(self):
        before = self._need_git(_git_files(WEBP_BASE, 'static/src/img'))
        before = [os.path.basename(p) for p in before]
        self.assertEqual(len(before), 76)
        converted = [n for n in before if n not in KEPT_RASTER]
        self.assertEqual(len(converted), 75)
        on_disk = set(os.listdir(IMG_DIR))
        for name in converted:
            stem = os.path.splitext(name)[0]
            self.assertIn(stem + '.webp', on_disk, name)
            self.assertNotIn(name, on_disk, '%s still on disk (git rm missing)' % name)
        webps = sorted(n for n in on_disk if n.endswith('.webp'))
        self.assertEqual(webps, sorted(os.path.splitext(n)[0] + '.webp' for n in converted),
                         'a .webp without a 1.0.3 original (or one missing)')

    def test_webp_headers_sizes_and_alpha(self):
        total_before = total_after = 0
        for name in sorted(os.listdir(IMG_DIR)):
            if not name.endswith('.webp'):
                continue
            path = os.path.join(IMG_DIR, name)
            width, height, alpha, _kind = _webp_info(path)
            original = _original_103(name)
            blob = self._need_git(_git_blob(WEBP_BASE, 'static/src/img/' + original))
            old_w, old_h = _image_size(original, blob)
            if name in WIDTH_104:
                expected_w = WIDTH_104[name]
            elif name.startswith('ico-'):
                expected_w = ICON_WIDTH_104
            else:
                expected_w = old_w
            self.assertEqual(width, expected_w, '%s: %s px wide, expected %s' % (name, width, expected_w))
            self.assertLessEqual(width, old_w, '%s upscaled' % name)
            self.assertLessEqual(width, 1920, name)
            # Aspect ratio kept (rounding of the height only).
            self.assertLessEqual(abs(height - old_h * width / old_w), 1, '%s: %sx%s from %sx%s' % (name, width, height, old_w, old_h))
            if original.endswith('.png'):
                _w, _h, ctype, trns = _png_info(blob)
                if ctype in (4, 6) or trns:
                    self.assertTrue(alpha, '%s lost the transparency of %s' % (name, original))
            else:
                self.assertFalse(alpha, '%s: a photo got an alpha channel' % name)
            size = os.path.getsize(path)
            self.assertLess(size, len(blob), '%s (%s B) is not lighter than %s (%s B)' % (name, size, original, len(blob)))
            total_before += len(blob)
            total_after += size
        self.assertLess(total_after, 0.55 * total_before, 'whole folder: %s -> %s B' % (total_before, total_after))
        self.assertLess(total_after, 4 * 1024 * 1024)

    def test_no_jpg_or_png_reference_left(self):
        # Full module paths AND bare names (generators, assets.json): no 1.0.3 picture name may remain
        # (assets.json descriptions may still name the B2B MX source file, e.g. retrato-luisa.png).
        any_raster = re.compile(r'([A-Za-z0-9_\-]+\.(?:jpe?g|png|gif))\b', re.I)
        old_names = self._need_git(_git_files(WEBP_BASE, 'static/src/img'))
        old_names = {os.path.basename(p) for p in old_names} - set(KEPT_RASTER)
        self.assertEqual(len(old_names), 75)
        seen = 0
        for path in _text_sources():
            rel = os.path.relpath(path, MODULE_DIR)
            if rel == os.path.join('claude-docs', 'gen', 'webp_convert.py'):
                continue  # the converter lists the 1.0.3 originals it reads from git, on purpose
            text = _read(path)
            seen += len(_page_images(text))
            left = sorted(set(any_raster.findall(text)) & old_names)
            self.assertFalse(left, '%s still references %s' % (rel, left))
            # A full module path may only end in .webp or a kept file.
            for name in _page_images(text):
                self.assertTrue(name.endswith('.webp') or name in KEPT_RASTER, '%s -> %s' % (rel, name))
        self.assertGreater(seen, 300, 'reference scan found almost nothing: regex broken?')

    def test_every_reference_points_to_an_existing_webp(self):
        # Views, CSS, JS, data, models, controllers, manifest, assets.json and the generators.
        missing, seen = set(), 0
        for path in _text_sources():
            for name in _page_images(_read(path)):
                seen += 1
                if not os.path.isfile(os.path.join(IMG_DIR, name)):
                    missing.add('%s -> %s' % (os.path.relpath(path, MODULE_DIR), name))
                elif name not in KEPT_RASTER:
                    self.assertTrue(name.endswith('.webp'), name)
        self.assertGreater(seen, 300)
        self.assertFalse(missing, sorted(missing))
        # The generators' bare names too (they build the path from a prefix).
        for path in _files('claude-docs/gen', ('_gen.py',)):
            for name in set(re.findall(r'(?<![A-Za-z0-9_\-])((?:ico|sector|seal|impact|press|market|hero|lab)-[A-Za-z0-9_\-]+\.webp)', _read(path))):
                self.assertTrue(os.path.isfile(os.path.join(IMG_DIR, name)), '%s -> %s' % (os.path.basename(path), name))

    def test_only_image_paths_and_resized_attributes_changed(self):
        # Against 1.0.3 (git): applying the 1.0.4 path/size rules gives every current file; the
        # manifest only changes its version. Nothing else in the module moved.
        tracked = self._need_git(_git_files(WEBP_BASE))
        changed = []
        for rel in tracked:
            if rel.startswith(('tests/', 'static/src/img/')):
                continue
            if not rel.endswith(('.xml', '.css', '.scss', '.js', '.py', '.csv', '.json')):
                continue
            before = self._need_git(_git_blob(WEBP_BASE, rel)).decode('utf-8')
            current = _read(os.path.join(MODULE_DIR, rel))
            if rel == '__manifest__.py':
                # 1.0.3 -> 1.0.4, then the later releases (version only).
                self.assertEqual(before.replace("'17.0.1.0.3'", "'%s'" % CURRENT_VERSION), current, rel)
                continue
            self.assertEqual(_to_106(rel, _to_105(rel, _to_104(before))), current, rel)
            if before != current:
                changed.append(rel)
        self.assertEqual(sorted(changed), sorted(
            ['views/%s.xml' % p for p in CHANGED_PAGES_104] + ['views/layout.xml', 'static/src/css/pages/about.css',
                                                                'static/src/css/pages/press.css',
                                                                'static/src/css/pages/products.css']
            + ['static/src/js/ksa_b2b.js']))  # 1.0.6: _warmHiddenImages (no image path in it)
        # The size rule hit every resized <img> (2 press photos on home + /press, 3 /products photos).
        hits = sum(len(re.findall(r'/static/src/img/%s"[^>]*? width="%d" height="%d"' % (re.escape(n), w, h),
                                  _read(os.path.join(MODULE_DIR, 'views', v + '.xml'))))
                   for n, (_old, (w, h)) in RESIZED_ATTRS_104.items() for v in ('page_home', 'page_press', 'page_products'))
        self.assertEqual(hits, 7)

    def test_width_height_attributes_match_the_new_files(self):
        # No layout shift: an <img> whose width/height were the file's pixel size still are; any
        # other <img> keeps the file's aspect ratio, except the mismatches 1.0.3 already had.
        def mismatches(view_texts, size_of):
            exact, ratio_off = set(), set()
            for view, text in view_texts:
                for name, width, height in _img_attrs(text):
                    w, h = size_of(name)
                    if (width, height) == (w, h):
                        exact.add((view, name.rsplit('.', 1)[0], width == w))
                    elif abs(width / height - w / h) > 0.02 * (w / h):
                        ratio_off.add((view, name.rsplit('.', 1)[0]))
            return exact, ratio_off

        views = [os.path.basename(p)[:-4] for p in _files('views', ('.xml',))]
        now = [(v, _read(os.path.join(MODULE_DIR, 'views', v + '.xml'))) for v in views]
        before = [(v, self._need_git(_git_blob(WEBP_BASE, 'views/%s.xml' % v)).decode('utf-8')) for v in views]
        cache = {}

        def size_103(name):
            if name not in cache:
                cache[name] = _image_size(name, self._need_git(_git_blob(WEBP_BASE, 'static/src/img/' + name)))
            return cache[name]

        exact_now, off_now = mismatches(now, lambda n: _image_size(os.path.join(IMG_DIR, n)))
        exact_before, off_before = mismatches(before, size_103)
        self.assertEqual({(v, n) for v, n, _ in exact_now}, {(v, n) for v, n, _ in exact_before},
                         'intrinsic width/height attributes not kept in sync with the new file size')
        self.assertLessEqual(off_now, off_before, 'new aspect-ratio mismatch: %s' % sorted(off_now - off_before))
        # The one known before 1.0.4: /about photo 780x780 file, 780x585 attributes, CSS 4:3 cover.
        self.assertEqual(off_now, {('page_about', 'about-founders-kaust-lab')})

    def test_downscaled_pictures_still_cover_2x_their_display_size(self):
        # Where width/height are a display size (icons, seals, founders, logos), the file is at least
        # 2x that size (retina), so downscaling did not make them blurry.
        checked = 0
        for path in _files('views', ('.xml',)):
            for name, width, height in _img_attrs(_read(path)):
                if not (name in WIDTH_104 or name.startswith('ico-')):
                    continue
                w, h = _image_size(os.path.join(IMG_DIR, name))
                if (width, height) == (w, h):
                    continue  # intrinsic size (resized photos)
                checked += 1
                self.assertGreaterEqual(w, 2 * width, '%s: %s px file for a %s px slot' % (os.path.basename(path), name, width))
                self.assertGreaterEqual(h + 1, 2 * height, '%s: %s px file for a %s px slot' % (os.path.basename(path), name, height))
        self.assertGreater(checked, 200)

    def test_page_weight_dropped(self):
        # Sum of the distinct pictures each page references (CSS backgrounds of its page CSS
        # included), 1.0.3 vs 1.0.4: every page lighter, /home and /press at least 45% lighter.
        css = {os.path.basename(p)[:-4]: _read(p) for p in _files('static/src/css/pages', ('.css',))}
        layout = set(_page_images(_read(os.path.join(MODULE_DIR, 'views', 'layout.xml'))))
        layout_103 = set(_page_images(self._need_git(_git_blob(WEBP_BASE, 'views/layout.xml')).decode('utf-8')))
        for page in CHANGED_PAGES_104:
            key = page.split('_', 1)[1]
            now = set(_page_images(_read(os.path.join(MODULE_DIR, 'views', page + '.xml')))) | layout
            before = set(_page_images(self._need_git(_git_blob(WEBP_BASE, 'views/%s.xml' % page)).decode('utf-8'))) | layout_103
            if key in css:
                now |= set(_page_images(css[key]))
                before |= set(_page_images(self._need_git(_git_blob(WEBP_BASE, 'static/src/css/pages/%s.css' % key)).decode('utf-8')))
            now -= set(KEPT_RASTER)
            before -= set(KEPT_RASTER)
            self.assertEqual(sorted(n.rsplit('.', 1)[0] for n in now), sorted(n.rsplit('.', 1)[0] for n in before), page)
            weight_now = sum(os.path.getsize(os.path.join(IMG_DIR, n)) for n in now)
            weight_before = sum(len(self._need_git(_git_blob(WEBP_BASE, 'static/src/img/' + n))) for n in before)
            self.assertLess(weight_now, weight_before, page)
            if page in ('page_home', 'page_press'):
                self.assertLess(weight_now, 0.55 * weight_before, '%s: %s -> %s B' % (page, weight_before, weight_now))

    def test_webp_close_to_the_103_original(self):
        # Optional (needs Pillow): no visible quality loss, measured as PSNR against the 1.0.3
        # original downscaled to the WebP's size, composited on white and on black (alpha edges).
        try:
            from PIL import Image
        except ImportError:
            self.skipTest('Pillow not installed (run with the odoo17 python for this check)')
        worst = {}
        for name in sorted(os.listdir(IMG_DIR)):
            if not name.endswith('.webp'):
                continue
            original = _original_103(name)
            old = Image.open(io.BytesIO(self._need_git(_git_blob(WEBP_BASE, 'static/src/img/' + original)))).convert('RGBA')
            new = Image.open(os.path.join(IMG_DIR, name)).convert('RGBA')
            if old.size != new.size:
                old = old.resize(new.size, Image.LANCZOS)
            values = []
            for bg in ((255, 255, 255, 255), (0, 0, 0, 255)):
                a, b = Image.new('RGBA', new.size, bg), Image.new('RGBA', new.size, bg)
                a.alpha_composite(old)
                b.alpha_composite(new)
                diff = [x - y for x, y in zip(a.convert('RGB').tobytes(), b.convert('RGB').tobytes())]
                mse = sum(d * d for d in diff) / len(diff)
                values.append(99.0 if not mse else 10 * math.log10(255 * 255 / mse))
            worst[name] = min(values)
            floor = MIN_PSNR_ALPHA if original.endswith('.png') else MIN_PSNR_PHOTO
            self.assertGreaterEqual(worst[name], floor, '%s: PSNR %.1f dB vs %s' % (name, worst[name], original))
        self.assertEqual(len(worst), 75)

    def test_migration_104_resets_exactly_the_changed_pages(self):
        path, text = _migration('17.0.1.0.4')
        tree = ast.parse(text)
        constants = _migration_constants('17.0.1.0.4')
        pages = tuple(constants['CHANGED_PAGES'])
        self.assertEqual(len(pages), len(set(pages)), 'duplicate in CHANGED_PAGES')
        self.assertEqual(sorted(pages), sorted(CHANGED_PAGES_104), path)
        # = every page view whose file changed since 1.0.3 (noupdate: -u alone keeps the old paths).
        changed = []
        for p in _files('views', ('.xml',)):
            name = os.path.basename(p)[:-4]
            if name.startswith('page_'):
                if self._need_git(_git_blob(WEBP_BASE, 'views/%s.xml' % name)).decode('utf-8') != _read(p):
                    changed.append(name)
        self.assertEqual(sorted(changed), sorted(pages))
        self.assertEqual(len(pages), 22)
        for page in pages:
            self.assertEqual(_view(page).find('.//template').get('id'), page)
        self.assertIn('migrate', [n.name for n in tree.body if isinstance(n, ast.FunctionDef)])
        self.assertIn("views.reset_arch('hard')", text)
        self.assertIn('"wayakit_website_ksa_b2b: %s page views reset to the 1.0.4 arch", len(views)', text)
        self.assertEqual(len(re.findall(r'reset to the 1\.0\.\d arch', text)), 1, 'log line copied without the new version')
        # layout.xml is not noupdate: -u updates it, it must not be in the list.
        self.assertNotIn('layout', pages)
        self.assertNotIn('noupdate="1"', _read(os.path.join(MODULE_DIR, 'views', 'layout.xml')))
        for page in pages:
            self.assertIn('noupdate="1"', _read(os.path.join(MODULE_DIR, 'views', page + '.xml')), page)

    def test_no_og_image_favicon_or_mail_uses_webp(self):
        # Places where WebP support is not guaranteed must not point to a module .webp.
        for path in _text_sources():
            text = _read(path)
            rel = os.path.relpath(path, MODULE_DIR)
            self.assertNotRegex(text, r'og:image[^>]*\.webp', rel)
            self.assertNotRegex(text, r'website_meta_og_img[^<]*\.webp', rel)
            self.assertNotRegex(text, r'favicon[^\n]*\.webp', rel)
        website_py = _read(os.path.join(MODULE_DIR, 'models', 'website.py'))
        self.assertIn('/static/src/img/favicon-wayakit.png', website_py)
        for path in _files('data', ('.xml',)):
            self.assertNotIn('mail.template', _read(path), '%s: a mail template would need a non-WebP image' % path)


# ------------------------------------------------------------------------------ 1.0.5 privacy links

# The WAYAKIT Saudi Arabia store policy (wayakit.sa, Salla), chosen by Mafer 2026-12-10.
PRIVACY_URL = 'https://wayakit.sa/en/privacy-policy/page-1969989750'
PRIVACY_A = '<a href="%s" target="_blank" rel="noopener">' % PRIVACY_URL
# Same release, Mafer 2026-12-13: the store Terms of Use, and "Work with us" -> Odoo's /jobs on this site.
TERMS_URL = 'https://wayakit.sa/en/terms-of-use/page-1827816291'
TERMS_A = '<a href="%s" target="_blank" rel="noopener">' % TERMS_URL
JOBS_URL = '/jobs'
PRIVACY_BASE = '35da5be'  # mainTest commit of 1.0.4: the files before the privacy links
CHANGED_PAGES_105 = ('page_home', 'page_contact')
_IND_FOOTER = '\n' + ' ' * 28
_IND_FORM = '\n' + ' ' * 36
_IND_FOOTER_COL = '\n' + ' ' * 32
_HOME_LABEL = ('<label class="wks-check wks-field--full" for="wks-home-privacy"><input id="wks-home-privacy" '
               'type="checkbox" name="Privacy policy" value="Accepted" required="required"/><span>I accept the '
               '%sprivacy policy</a> *</span></label>')
_CONTACT_LABEL = ('<label class="wks-check wks-field--full" for="wks-contact-privacy"><input id="wks-contact-privacy" '
                  'type="checkbox" name="Privacy policy" value="Accepted" required="required"/><span>I accept the '
                  '%sprivacy policy</a></span></label>')
_FORM_PENDING = '<!-- Pending: privacy policy URL (design #privacy). -->'
# Exactly the source text 1.0.5 changes in each file, as (old, new): the link and its "Pending" comment.
PRIVACY_105 = {
    'views/layout.xml': [(
        '<!-- Pending: careers page (design anchor #careers). -->'
        + _IND_FOOTER_COL + '<a href="#">Work with us</a>',
        '<a href="%s">Work with us</a>' % JOBS_URL,
    ), (
        '<!-- Pending: privacy policy and terms of service URLs (design anchors #privacy, #terms). -->'
        + _IND_FOOTER + '<span class="wks-footer-legal"><a href="#">Privacy policy</a><a href="#">Terms of service</a></span>',
        '<!-- Privacy policy and terms: the WAYAKIT Saudi Arabia store pages (Mafer 2026-12-10/13). -->'
        + _IND_FOOTER + '<span class="wks-footer-legal">%sPrivacy policy</a>%sTerms of service</a></span>'
        % (PRIVACY_A, TERMS_A),
    )],
    'views/page_home.xml': [(_HOME_LABEL % '<a href="#">' + _IND_FORM + _FORM_PENDING, _HOME_LABEL % PRIVACY_A)],
    'views/page_contact.xml': [(_CONTACT_LABEL % '<a href="#">' + _IND_FORM + _FORM_PENDING, _CONTACT_LABEL % PRIVACY_A)],
}
PRIVACY_TEXT_RE = re.compile(r'privacy', re.I)


def _to_105(relpath, text):
    """`text` (a 1.0.4 file) with exactly the 1.0.5 changes of `relpath` (other files unchanged)."""
    for old, new in PRIVACY_105.get(relpath, ()):
        if text.count(old) != 1:
            raise AssertionError('%s: 1.0.5 source text found %s times: %s' % (relpath, text.count(old), old[:90]))
        text = text.replace(old, new)
    return text


def _links_of(el):
    """[(href, text, target, rel)] of the <a> under `el`, in order."""
    return [(a.get('href'), ''.join(a.itertext()).strip(), a.get('target'), a.get('rel')) for a in el.iter('a')]


def _consent_label(page):
    """(form, label, checkbox) of the single privacy consent checkbox of a page."""
    root = _view(page)
    found = []
    for form in root.iter('form'):
        for label in form.iter('label'):
            if 'wks-check' in _classes(label):
                found.append((form, label))
    assert len(found) == 1, '%s: %s consent labels' % (page, len(found))
    form, label = found[0]
    inputs = list(label.iter('input'))
    assert len(inputs) == 1, page
    return form, label, inputs[0]


class TestRelease105(unittest.TestCase):
    """1.0.5: the 3 "privacy policy" links and "Terms of service" open the wayakit.sa store pages in a new
    tab; "Work with us" goes to /jobs (website_hr_recruitment) in the same tab; no "#" left in the layout;
    nothing else changed; the migration resets page_home and page_contact (the footer is updated by -u)."""

    def test_privacy_url(self):
        from urllib.parse import urlsplit
        url = urlsplit(PRIVACY_URL)
        self.assertEqual((url.scheme, url.netloc), ('https', 'wayakit.sa'))
        self.assertTrue(url.path.startswith('/en/'), 'the B2B KSA site is English only')
        self.assertIn('privacy-policy', url.path)
        self.assertEqual((url.query, url.fragment), ('', ''))

    def test_footer_legal_links(self):
        spans = [s for s in _view('layout').iter('span') if 'wks-footer-legal' in _classes(s)]
        self.assertEqual(len(spans), 1)
        self.assertEqual(_links_of(spans[0]), [
            (PRIVACY_URL, 'Privacy policy', '_blank', 'noopener'),
            (TERMS_URL, 'Terms of service', '_blank', 'noopener'),  # Mafer 2026-12-13
        ])

    def test_terms_url(self):
        from urllib.parse import urlsplit
        url = urlsplit(TERMS_URL)
        self.assertEqual((url.scheme, url.netloc), ('https', 'wayakit.sa'))
        self.assertTrue(url.path.startswith('/en/'), 'the B2B KSA site is English only')
        self.assertIn('terms-of-use', url.path)
        self.assertEqual((url.query, url.fragment), ('', ''))
        self.assertNotEqual(TERMS_URL, PRIVACY_URL)

    def test_work_with_us_goes_to_jobs(self):
        # Internal page of the same website: same tab, no target/rel; exactly one such link.
        _menu, footer = _layout_parts()
        work = [(a.get('href'), a.get('target'), a.get('rel')) for a in footer if ''.join(a.itertext()) == 'Work with us']
        self.assertEqual(work, [(JOBS_URL, None, None)])
        hits = [a for a in _view('layout').iter('a') if ''.join(a.itertext()).strip() == 'Work with us'
                or a.get('href') == JOBS_URL]
        self.assertEqual(len(hits), 1, 'one /jobs link, in the footer Company column')
        # Relative URL (no domain): Odoo serves it on the B2B KSA website itself.
        self.assertTrue(JOBS_URL.startswith('/') and not JOBS_URL.startswith('//'))

    def test_jobs_is_not_a_header_section(self):
        # /jobs and its sub-pages highlight no header entry (website._wk_b2b_ksa_active_section -> mapping).
        for path in ('/jobs', '/jobs/', '/jobs/detail/sales-executive-3', '/jobs/apply/3', '/ar/jobs',
                     '/ar_SA/jobs', '/JOBS', '/jobs/country/saudi-arabia-192'):
            self.assertEqual(mapping.active_section(path), '', path)
        self.assertNotIn('jobs', mapping.SECTIONS)
        self.assertFalse(mapping._LANG_SEGMENT.match('jobs'), 'jobs must not be read as a language prefix')
        # The header has no entry that could be marked active for 'jobs' either.
        menu, _footer = _layout_parts()
        self.assertNotIn(JOBS_URL, [a.get('href') for a in menu])
        for a in menu:
            self.assertNotIn("'jobs'", a.get('t-attf-class') or '')

    def test_no_hash_link_left_in_the_layout(self):
        # Every design placeholder link of the header/footer is resolved in 1.0.5.
        hrefs = [a.get('href') for a in _view('layout').iter('a')]
        self.assertTrue(hrefs)
        self.assertNotIn('#', hrefs)
        layout = _read(os.path.join(MODULE_DIR, 'views', 'layout.xml'))
        self.assertNotIn('href="#"', layout)
        self.assertNotIn('Pending', layout)
        for anchor in ('#careers', '#terms', '#privacy'):
            self.assertNotIn(anchor, layout)

    def test_consent_link_inside_the_required_checkbox_label(self):
        for page, ident, text in (('page_home', 'wks-home-privacy', 'I accept the privacy policy *'),
                                  ('page_contact', 'wks-contact-privacy', 'I accept the privacy policy')):
            form, label, box = _consent_label(page)
            self.assertEqual(form.get('data-model_name'), 'mail.mail', page)
            self.assertEqual(label.get('for'), ident, page)
            self.assertEqual((box.get('id'), box.get('type'), box.get('name'), box.get('value'), box.get('required')),
                             (ident, 'checkbox', 'Privacy policy', 'Accepted', 'required'), page)
            # The id is unique on the page, so the label's "for" targets that checkbox only.
            self.assertEqual(sum(1 for el in _view(page).iter() if el.get('id') == ident), 1, page)
            self.assertEqual(_links_of(label), [(PRIVACY_URL, 'privacy policy', '_blank', 'noopener')], page)
            # The checkbox is not inside the link (a click on the link must not be a click on the box).
            self.assertFalse(list(next(label.iter('a')).iter('input')), page)
            self.assertEqual(' '.join(''.join(label.itertext()).split()), text, page)

    def test_every_privacy_link_points_to_the_policy(self):
        # Exactly 3 links mention privacy in the module's views (footer + 2 forms), all to the policy.
        hits = []
        for path in _files('views', ('.xml',)):
            for a in ET.parse(path).getroot().iter('a'):
                if PRIVACY_TEXT_RE.search(''.join(a.itertext()) + (a.get('href') or '')):
                    hits.append(os.path.basename(path))
                    self.assertEqual((a.get('href'), a.get('target'), a.get('rel')),
                                     (PRIVACY_URL, '_blank', 'noopener'), path)
        self.assertEqual(sorted(hits), ['layout.xml', 'page_contact.xml', 'page_home.xml'])

    def test_no_privacy_placeholder_left(self):
        # Views, static, models, controllers, data and the out-of-git page generators: no "#privacy"
        # anchor, no "Pending: privacy" comment, no <a> about privacy with another target.
        sources = (_files('views', ('.xml',)) + _files('data', ('.xml', '.csv')) + _files('models', ('.py',))
                   + _files('controllers', ('.py',)) + _files('static/src', ('.css', '.scss', '.js', '.xml'))
                   + _files('claude-docs/gen', ('.py',)))
        for path in sources:
            if '__pycache__' in path:
                continue
            text = _read(path)
            rel = os.path.relpath(path, MODULE_DIR)
            self.assertNotIn('#privacy', text, rel)
            self.assertNotRegex(text, r'Pending:[^\n]*privacy', rel)
            for href in re.findall(r'<a\b[^>]*href="([^"]*)"[^>]*>[^<]*privacy', text, re.I):
                self.assertEqual(href, PRIVACY_URL, rel)

    def test_every_new_tab_link_has_noopener(self):
        # Pre-existing rule kept by 1.0.5: a link opening a new tab never hands window.opener over.
        count = 0
        for path in _files('views', ('.xml',)):
            for a in ET.parse(path).getroot().iter('a'):
                if a.get('target') == '_blank':
                    count += 1
                    self.assertIn('noopener', (a.get('rel') or '').split(), '%s: %s' % (os.path.basename(path), a.get('href')))
        self.assertGreaterEqual(count, 28)

    def test_only_the_privacy_lines_changed(self):
        # Against 1.0.4 (git): applying exactly PRIVACY_105 gives every current file; the manifest only
        # changes its version; the only new file is the 1.0.5 migration.
        tracked = _git_files(PRIVACY_BASE)
        if tracked is None:
            self.skipTest('git or commit %s not available' % PRIVACY_BASE)
        changed = []
        for rel in tracked:
            if rel.startswith('tests/'):
                continue
            before = _git_blob(PRIVACY_BASE, rel)
            self.assertIsNotNone(before, rel)
            path = os.path.join(MODULE_DIR, rel)
            self.assertTrue(os.path.isfile(path), '%s deleted' % rel)
            current = _read(path, 'rb')
            if rel == '__manifest__.py':
                self.assertEqual(before.replace(b"'17.0.1.0.4'", b"'%s'" % CURRENT_VERSION.encode()), current, rel)
            elif rel in PRIVACY_105 or rel in FILES_106:
                # 1.0.5, then the 1.0.6 loading changes on top.
                self.assertEqual(_to_106(rel, _to_105(rel, before.decode('utf-8'))), current.decode('utf-8'), rel)
            else:
                self.assertEqual(before, current, rel)
            if before != current:
                changed.append(rel)
        self.assertEqual(sorted(changed), sorted({'__manifest__.py'} | set(PRIVACY_105) | set(FILES_106)))
        on_disk = set()
        for root, dirs, names in os.walk(MODULE_DIR):
            dirs[:] = [d for d in dirs if d not in ('__pycache__', 'claude-docs', 'tests')]
            on_disk |= {os.path.relpath(os.path.join(root, n), MODULE_DIR) for n in names}
        on_disk.discard('CLAUDE.md')  # out of git on purpose
        self.assertEqual(sorted(on_disk - set(tracked)),
                         ['migrations/17.0.1.0.5/post-migrate.py', 'migrations/17.0.1.0.6/post-migrate.py'])

    def test_migration_105_declares_only_home_and_contact(self):
        path, text = _migration('17.0.1.0.5')
        tree = ast.parse(text)
        constants = _migration_constants('17.0.1.0.5')
        self.assertEqual(tuple(constants['CHANGED_PAGES']), CHANGED_PAGES_105, path)
        self.assertIn('migrate', [n.name for n in tree.body if isinstance(n, ast.FunctionDef)])
        self.assertIn('"wayakit_website_ksa_b2b: %s page views reset to the 1.0.5 arch", len(views)', text)
        self.assertEqual(len(re.findall(r'reset to the 1\.0\.\d arch', text)), 1, 'log line copied without the new version')
        for page in CHANGED_PAGES_105:
            self.assertEqual(_view(page).find('.//template').get('id'), page)
            self.assertIn('noupdate="1"', _read(os.path.join(MODULE_DIR, 'views', page + '.xml')), page)
        # layout.xml is not noupdate: -u updates the footer link, it must not be in the list.
        self.assertNotIn('noupdate="1"', _read(os.path.join(MODULE_DIR, 'views', 'layout.xml')))

    def test_migration_105_resets_exactly_the_changed_pages(self):
        # 1.0.4 commit against the 1.0.5 commit (1.0.6 changed more pages since: see TestRelease106).
        before = _git_files(PRIVACY_BASE, 'views')
        if before is None or _git_files(LOADING_BASE, 'views') is None:
            self.skipTest('git or commit %s / %s not available' % (PRIVACY_BASE, LOADING_BASE))
        changed = []
        for rel in before:
            name = os.path.basename(rel)[:-4]
            if name.startswith('page_') and _git_blob(PRIVACY_BASE, rel) != _git_blob(LOADING_BASE, rel):
                changed.append(name)
        self.assertEqual(sorted(changed), sorted(_migration_constants('17.0.1.0.5')['CHANGED_PAGES']))

    def test_migration_105_has_the_102_logic(self):
        # Same code as the reviewed 1.0.2 migration: only CHANGED_PAGES, docstring, comments and the
        # version in the log line differ.
        def normalised(version):
            tree = ast.parse(_migration(version)[1])
            body = []
            for node in tree.body:
                if isinstance(node, ast.Assign) and getattr(node.targets[0], 'id', '') == 'CHANGED_PAGES':
                    continue
                if isinstance(node, ast.FunctionDef) and node.body and isinstance(node.body[0], ast.Expr) \
                        and isinstance(node.body[0].value, ast.Constant) and isinstance(node.body[0].value.value, str):
                    node.body = node.body[1:]
                body.append(ast.dump(node))
            return '\n'.join(body).replace('1.0.%s arch' % version[-1], '1.0.X arch')
        self.assertEqual(normalised('17.0.1.0.5'), normalised('17.0.1.0.2'))


# ------------------------------------------------------------------------------ 1.0.6 picture loading

LOADING_BASE = '41df44b'  # mainTest commit of 1.0.5: the files before the loading changes
CHANGED_PAGES_106 = (
    'page_home', 'page_products', 'page_science', 'page_certifications', 'page_about', 'page_contact',
    'page_press',
) + SECTOR_PAGES
# <img> attributes 1.0.6 changes, per file, in document order:
# (index of the <img> in the file, file name, loading before, loading after, fetchpriority after).
_SECTOR_FACTS_106 = [
    (1, 'ico-shield-check.webp', None, 'eager', None),
    (2, 'ico-check.webp', None, 'eager', None),
    (3, 'ico-drop.webp', None, 'eager', None),
]
IMG_106 = {
    'views/layout.xml': [(0, 'ico-email.webp', None, 'eager', None), (1, 'logo-blue.webp', None, 'eager', None)],
    'views/page_home.xml': [(1, 'ico-coins.webp', None, 'eager', None), (2, 'ico-clock.webp', None, 'eager', None),
                            (3, 'ico-leaf.webp', None, 'eager', None)],
    'views/page_products.xml': [(1, 'ico-flask.webp', None, 'eager', None)],
    'views/page_science.xml': [(0, 'lab-bench-flasks.webp', 'eager', 'eager', 'high'),
                               (1, 'ico-molecule.webp', None, 'eager', None),
                               (2, 'ico-shield-check.webp', 'lazy', 'eager', None),
                               (3, 'ico-coins.webp', 'lazy', 'eager', None),
                               (4, 'ico-leaf.webp', 'lazy', 'eager', None)],
    # The 6 tier seals (same files as the 6 hero rings above them, already eager: no extra bytes).
    'views/page_certifications.xml': [(7 + i, SEAL_FILE % tier, 'lazy', 'eager', None) for i, tier in enumerate(TIERS)],
    'views/page_contact.xml': [(0, 'ico-phone.webp', None, 'eager', None), (1, 'ico-email.webp', None, 'eager', None),
                               (2, 'ico-location.webp', None, 'eager', None)],
}
IMG_106.update({'views/%s.xml' % page: _SECTOR_FACTS_106 for page in SECTOR_PAGES})
# CSS hero backgrounds preloaded from the <head> (page -> picture; the url() of its page CSS).
PRELOAD_106 = {
    'page_about': 'hero-bg-molecules-light.webp',
    'page_press': 'hero-bg-press.webp',
    'page_products': 'hero-bg-water-molecules.webp',
}
# Pages whose LCP is an <img> with fetchpriority="high" (the others: a preload, or text).
FETCHPRIORITY_IMG_106 = {'page_home': 'hero-home-surface-cleaner.webp', 'page_science': 'lab-bench-flasks.webp'}
FETCHPRIORITY_IMG_106.update({page: None for page in INDUSTRY_PAGES + SECTOR_PAGES})  # their .wks-hero-bg photo
NO_FETCHPRIORITY_106 = ('page_certifications', 'page_contact')  # text is the largest paint
# First-section pictures that may stay lazy: the /contact form-success check (hidden until a submission).
LAZY_IN_HERO_OK = {('page_contact', 'ico-check.webp')}
_IND16 = '\n' + ' ' * 16
_IND32 = ' ' * 32
_PANEL_COMMENT_106 = ('<!-- Hidden panels: their lazy pictures are fetched once the page has loaded (ksa_b2b.js, '
                      '_warmHiddenImages). Not loading="eager": that slows the first paint (1.0.6). -->')
_JS_106 = 'static/src/js/ksa_b2b.js'


def _panel_106(start):
    """(old, new): the 1.0.6 comment put on its own line above the hidden panel tag starting with `start`."""
    return _IND32 + start, _IND32 + _PANEL_COMMENT_106 + '\n' + _IND32 + start


def _preload_106(picture):
    return ('<t t-call="website.layout">' + _IND16 + '<div id="wrap"',
            '<t t-call="website.layout">'
            + _IND16 + '<!-- 1.0.6: the hero background (the largest paint of the page) is a CSS background,'
            + '\n' + ' ' * 21 + 'found only once the CSS bundle is parsed: preload it from the <head>. -->'
            + _IND16 + '<t t-set="head">'
            + '\n' + ' ' * 20 + '<link rel="preload" as="image" type="image/webp" fetchpriority="high" href="%s%s"/>'
            % (IMG_URL, picture)
            + _IND16 + '</t>'
            + _IND16 + '<div id="wrap"')


def _warm_method_106():
    """The _warmHiddenImages method as it is in ksa_b2b.js now (checked on its own in TestRelease106)."""
    found = re.findall(r'\n(    // Pictures of tab panels.*?\n    },\n\n)    destroy\(\) \{',
                       _read(os.path.join(MODULE_DIR, _JS_106)), re.S)
    return found[0] if len(found) == 1 else '<_warmHiddenImages method not found once in ksa_b2b.js>'


_JS_FORMS_LINE = "   - forms: double-click guard. Sending is Odoo's s_website_form widget (mail.mail).\n"
# Exactly the source text 1.0.6 changes besides the <img> attributes, as (old, new).
TEXT_106 = {
    'views/page_home.xml': [
        _panel_106('<div class="wks-home-ind-panel" id="wks-home-ind-tr" '),
        _panel_106('<div class="wks-glass wks-r-lg wks-home-press-feat" id="wks-home-press-2" '),
    ],
    'views/page_press.xml': [
        _preload_106(PRELOAD_106['page_press']),
        _panel_106('<article id="wks-press-ksa-panel-1" '),
        _panel_106('<article id="wks-press-int-panel-1" '),
    ],
    'views/page_certifications.xml': [_panel_106('<div id="wks-certifications-panel-pollution" ')],
    'views/page_about.xml': [_preload_106(PRELOAD_106['page_about'])],
    'views/page_products.xml': [_preload_106(PRELOAD_106['page_products'])],
    _JS_106: [
        (_JS_FORMS_LINE, _JS_FORMS_LINE
         + '   - after the page load: the lazy pictures of the dropdown and of the tab panels are switched to\n'
         + '     eager, two at a time (a clicked tab shows its picture at once).\n'),
        ('        return this._super(...arguments);\n    },\n\n    destroy() {',
         '        this._warmHiddenImages();\n        return this._super(...arguments);\n    },\n\n'
         + _warm_method_106() + '    destroy() {'),
    ],
}
FILES_106 = sorted(set(IMG_106) | set(TEXT_106))


def _tag_attr(tag, name):
    found = re.search(r'\s%s="([^"]*)"' % name, tag)
    return found.group(1) if found else None


def _to_106(relpath, text):
    """`text` (a 1.0.5 file) with exactly the 1.0.6 changes of `relpath` (other files unchanged)."""
    changes = {change[0]: change[1:] for change in IMG_106.get(relpath, ())}
    count = [0]

    def edit(match):
        index, tag = count[0], match.group(0)
        count[0] += 1
        if index not in changes:
            return tag
        name, old, new, priority = changes[index]
        if 'src="%s%s"' % (IMG_URL, name) not in tag or _tag_attr(tag, 'loading') != old \
                or _tag_attr(tag, 'fetchpriority') or not tag.endswith('/>'):
            raise AssertionError('%s: <img> #%s is not the 1.0.5 %s (loading=%s): %s' % (relpath, index, name, old, tag))
        if old:
            tag = tag.replace(' loading="%s"' % old, ' loading="%s"' % new)
        else:
            tag = tag[:-2] + ' loading="%s"/>' % new
        if priority:
            tag = tag[:-2] + ' fetchpriority="%s"/>' % priority
        return tag
    text = re.sub(r'<img\b[^>]*>', edit, text)
    if changes and max(changes) >= count[0]:
        raise AssertionError('%s: only %s <img> in the 1.0.5 text' % (relpath, count[0]))
    for old, new in TEXT_106.get(relpath, ()):
        if text.count(old) != 1:
            raise AssertionError('%s: 1.0.6 source text found %s times: %s' % (relpath, text.count(old), old[:90]))
        text = text.replace(old, new)
    return text


def _wrap(root):
    found = [el for el in root.iter('div') if el.get('id') == 'wrap']
    assert len(found) == 1
    return found[0]


def _page_names():
    return sorted(os.path.basename(p)[:-4] for p in _files('views', ('.xml',)) if os.path.basename(p).startswith('page_'))


class TestRelease106(unittest.TestCase):
    """1.0.6: pictures that showed up late (sa.wayakit.com slower than mx.wayakit.com). First-viewport
    pictures eager, one high-priority fetch per page (LCP picture or CSS hero preload), hidden tab panel
    pictures lazy in the HTML and warmed by ksa_b2b.js after the load event; migration resets 19 pages."""

    def test_22_pages(self):
        self.assertEqual(len(_page_names()), 22)
        self.assertEqual(set(CHANGED_PAGES_106) | set(INDUSTRY_PAGES), set(_page_names()))

    def test_only_the_loading_lines_changed(self):
        # Against 1.0.5 (git 41df44b): applying exactly IMG_106 / TEXT_106 gives every current file; the
        # manifest only changes its version; the only new file is the 1.0.6 migration.
        tracked = _git_files(LOADING_BASE)
        if tracked is None:
            self.skipTest('git or commit %s not available' % LOADING_BASE)
        changed = []
        for rel in tracked:
            if rel.startswith('tests/'):
                continue
            before = _git_blob(LOADING_BASE, rel)
            path = os.path.join(MODULE_DIR, rel)
            self.assertTrue(os.path.isfile(path), '%s deleted' % rel)
            current = _read(path, 'rb')
            if rel == '__manifest__.py':
                self.assertEqual(before.replace(b"'17.0.1.0.5'", b"'17.0.1.0.6'"), current, rel)
            elif rel in FILES_106:
                self.assertEqual(_to_106(rel, before.decode('utf-8')), current.decode('utf-8'), rel)
            else:
                self.assertEqual(before, current, rel)
            if before != current:
                changed.append(rel)
        self.assertEqual(sorted(changed), sorted(['__manifest__.py'] + FILES_106))
        self.assertEqual(len(FILES_106), 21, 'layout.xml + 7 pages + 12 sector pages + ksa_b2b.js')
        on_disk = set()
        for root, dirs, names in os.walk(MODULE_DIR):
            dirs[:] = [d for d in dirs if d not in ('__pycache__', 'claude-docs', 'tests')]
            on_disk |= {os.path.relpath(os.path.join(root, n), MODULE_DIR) for n in names}
        on_disk.discard('CLAUDE.md')
        self.assertEqual(sorted(on_disk - set(tracked)), ['migrations/17.0.1.0.6/post-migrate.py'])

    def test_every_listed_change_hit(self):
        # Counts as rendered by the source: 2 layout + 3 home + 1 products + 5 science + 6 certifications
        # + 3 contact + 36 sector pictures; 5 panel comments, 3 preloads.
        self.assertEqual(sum(len(v) for v in IMG_106.values()), 56)
        self.assertEqual(sum(_read(os.path.join(MODULE_DIR, rel)).count(_PANEL_COMMENT_106) for rel in TEXT_106), 5)
        self.assertEqual(sum(_read(os.path.join(MODULE_DIR, 'views', p + '.xml')).count('rel="preload"')
                             for p in _page_names()), 3)

    def test_first_viewport_pictures_not_lazy(self):
        # Every picture of the first section of each page (the hero; /press: the featured article, its hero
        # is a CSS background) and of the header top bar / logo is eager. Lazy there means "requested after
        # layout", the 200-700 ms blank boxes measured on the live site.
        for page in _page_names():
            sections = [el for el in _wrap(_view(page)) if el.tag == 'section']
            first = sections[0] if list(sections[0].iter('img')) else sections[1]
            imgs = list(first.iter('img'))
            self.assertTrue(imgs, page)
            for img in imgs:
                if (page, _src_name(img)) in LAZY_IN_HERO_OK:
                    self.assertIsNone(img.get('loading'), page)
                    continue
                self.assertEqual(img.get('loading'), 'eager', '%s: %s' % (page, _src_name(img)))
        layout = _view('layout')
        for name in ('logo-blue.webp', 'ico-email.webp'):
            imgs = [img for img in layout.iter('img') if _src_name(img) == name]
            self.assertEqual(len(imgs), 1, name)
            self.assertEqual(imgs[0].get('loading'), 'eager', name)
        # The sector facts icons right under the hero (second section) too.
        for page in SECTOR_PAGES:
            facts = [el for el in _view(page).iter('div') if 'wks-sector-facts-grid' in _classes(el)]
            self.assertEqual(len(facts), 1, page)
            self.assertEqual([img.get('loading') for img in facts[0].iter('img')], ['eager'] * 3, page)

    def test_hidden_panel_pictures_lazy_and_warmed_by_the_js(self):
        # A picture inside a hidden element is only fetched by ksa_b2b.js (selector [data-wks-panel] img):
        # it must sit in a [data-wks-panel] and stay lazy (eager in the HTML = downloaded with the first
        # paint, +1.7 s on Fast 3G for /home, measured by the developer).
        counts = {}
        for page in _page_names():
            root = _view(page)
            parents = _parents(root)
            for img in root.iter('img'):
                node, hidden, panel = img, False, False
                while node in parents:
                    node = parents[node]
                    hidden = hidden or node.get('hidden') is not None
                    panel = panel or node.get('data-wks-panel') is not None
                if hidden:
                    self.assertTrue(panel, '%s: %s hidden outside a [data-wks-panel]' % (page, _src_name(img)))
                    self.assertEqual(img.get('loading'), 'lazy', '%s: %s' % (page, _src_name(img)))
                    counts[page] = counts.get(page, 0) + 1
        self.assertEqual(counts, {'page_home': 10, 'page_press': 11, 'page_certifications': 4})
        # Industries dropdown icons (header): no loading attribute, so Odoo renders them lazy, which the
        # JS selector .wks-dd-menu img[loading='lazy'] matches.
        menus = [el for el in _view('layout').iter('div') if 'wks-dd-menu' in _classes(el)]
        self.assertEqual(len(menus), 1)
        icons = list(menus[0].iter('img'))
        self.assertEqual(len(icons), 6)
        self.assertEqual({img.get('loading') for img in icons}, {None})

    def test_js_warms_the_hidden_pictures(self):
        js = _read(os.path.join(MODULE_DIR, _JS_106))
        start = re.search(r'\n    start\(\) \{\n(.*?)\n    \},\n', js, re.S).group(1)
        lines = [line.strip() for line in start.splitlines()]
        # Called once from start(), after _cleanups / _resets exist, before the super call.
        self.assertEqual(lines.count('this._warmHiddenImages();'), 1)
        self.assertLess(lines.index('this._resets = [];'), lines.index('this._warmHiddenImages();'))
        self.assertLess(lines.index('this._warmHiddenImages();'), lines.index('return this._super(...arguments);'))
        method = _warm_method_106()
        self.assertTrue(method.startswith('    // Pictures of tab panels'), method[:80])
        self.assertIn('''".wks-dd-menu img[loading='lazy'], [data-wks-panel] img[loading='lazy']"''', method)
        self.assertIn('const WARM_PARALLEL = 2;', method)
        self.assertIn('img.loading = "eager";', method)
        # Put back to lazy on destroy (entering the editor), so "eager" is never saved into a page.
        self.assertIn('this._resets.push(() => (img.loading = "lazy"));', method)
        self.assertIn('this._cleanups.push(() => (queue.length = 0));', method)
        # The next picture starts when one loads OR fails (a 404 must not stop the queue).
        self.assertIn('img.addEventListener("load", next, { once: true });', method)
        self.assertIn('img.addEventListener("error", next, { once: true });', method)
        # Only after the load event (never competes with the first paint).
        self.assertIn('if (document.readyState === "complete") {', method)
        self.assertIn('this._on(window, "load", warm);', method)
        self.assertIn('_on(target, type, handler) {', js)
        # destroy() runs the cleanups first, then the resets.
        destroy = re.search(r'\n    destroy\(\) \{\n(.*?)\n    \},\n', js, re.S).group(1)
        self.assertLess(destroy.index('_cleanups'), destroy.index('_resets'))

    def test_one_high_priority_fetch_per_page(self):
        for page in _page_names():
            text = _read(os.path.join(MODULE_DIR, 'views', page + '.xml'))
            root = _view(page)
            high_imgs = [img for img in root.iter('img') if img.get('fetchpriority')]
            links = [link for link in root.iter('link') if link.get('fetchpriority')]
            self.assertEqual(text.count('fetchpriority='), len(high_imgs) + len(links), page)
            for el in high_imgs + links:
                self.assertEqual(el.get('fetchpriority'), 'high', page)
            if page in NO_FETCHPRIORITY_106:
                self.assertEqual(high_imgs + links, [], page)
            elif page in PRELOAD_106:
                self.assertEqual((len(high_imgs), len(links)), (0, 1), page)
            else:
                self.assertIn(page, FETCHPRIORITY_IMG_106)
                self.assertEqual((len(high_imgs), len(links)), (1, 0), page)
                img = high_imgs[0]
                self.assertEqual(img.get('loading'), 'eager', page)
                expected = FETCHPRIORITY_IMG_106[page]
                if expected:
                    self.assertEqual(_src_name(img), expected, page)
                else:  # industry / sector: the full-bleed hero photo, the page's first picture
                    self.assertIn('wks-hero-bg', _classes(img), page)
                    self.assertIs(next(root.iter('img')), img, page)

    def test_preloads_are_the_css_hero_backgrounds(self):
        for page, picture in PRELOAD_106.items():
            root = _view(page)
            call = root.find('.//template/t')
            self.assertEqual(call.get('t-call'), 'website.layout', page)
            heads = [el for el in call if el.tag == 't' and el.get('t-set') == 'head']
            self.assertEqual(len(heads), 1, page)
            self.assertIs(list(call)[0], heads[0], '%s: the head block comes before #wrap' % page)
            links = list(heads[0])
            self.assertEqual(len(links), 1, page)
            self.assertEqual(links[0].attrib, {'rel': 'preload', 'as': 'image', 'type': 'image/webp',
                                               'fetchpriority': 'high', 'href': IMG_URL + picture}, page)
            self.assertTrue(os.path.isfile(os.path.join(IMG_DIR, picture)), picture)
            key = page.split('_', 1)[1]
            css = _read(os.path.join(MODULE_DIR, 'static', 'src', 'css', 'pages', key + '.css'))
            self.assertEqual(_page_images(css), [picture], '%s.css: its only background is the preloaded one' % key)
            self.assertNotIn(picture, ''.join(_page_images(_read(os.path.join(MODULE_DIR, 'views', page + '.xml'))
                                                           .replace(IMG_URL + picture + '"/>', ''))), page)
        # No other page preloads anything.
        for page in _page_names():
            if page not in PRELOAD_106:
                self.assertEqual(list(_view(page).iter('link')), [], page)

    def test_sector_and_industry_generators_agree(self):
        # The sector generator now emits the facts icons eager; the 12 sector bodies are exactly what it
        # renders (stubs are not in the repo: compare the generated #wrap body only). Out of git: optional.
        gen = os.path.join(MODULE_DIR, 'claude-docs', 'gen', 'sector_gen.py')
        if not os.path.isfile(gen):
            self.skipTest('claude-docs/gen/sector_gen.py not here (out of git)')
        import importlib.util
        spec = importlib.util.spec_from_file_location('wks_sector_gen', gen)
        module = importlib.util.module_from_spec(spec)
        sys.dont_write_bytecode = True
        spec.loader.exec_module(module)
        self.assertEqual(len(module.PAGES), 12)
        for key, data in module.PAGES.items():
            body = '\n'.join(' ' * 20 + line for line in module.body(data))
            self.assertIn('loading="eager"/></span><div class="wks-sector-fact-text">', body, key)
            self.assertIn(body, _read(os.path.join(MODULE_DIR, 'views', 'page_sector_%s.xml' % key)), key)

    def test_migration_106_declares_the_changed_pages(self):
        path, text = _migration('17.0.1.0.6')
        tree = ast.parse(text)
        pages = tuple(_migration_constants('17.0.1.0.6')['CHANGED_PAGES'])
        self.assertEqual(len(pages), len(set(pages)), 'duplicate in CHANGED_PAGES')
        self.assertEqual(sorted(pages), sorted(CHANGED_PAGES_106), path)
        self.assertEqual(len(pages), 19)
        for page in INDUSTRY_PAGES:
            self.assertNotIn(page, pages, 'industry pages did not change: their editor edits must stay')
        self.assertIn('migrate', [n.name for n in tree.body if isinstance(n, ast.FunctionDef)])
        self.assertIn('"wayakit_website_ksa_b2b: %s page views reset to the 1.0.6 arch", len(views)', text)
        self.assertEqual(len(re.findall(r'reset to the 1\.0\.\d arch', text)), 1, 'log line copied without the new version')
        for page in pages:
            self.assertEqual(_view(page).find('.//template').get('id'), page)
            self.assertIn('noupdate="1"', _read(os.path.join(MODULE_DIR, 'views', page + '.xml')), page)
        self.assertNotIn('layout', pages)
        self.assertNotIn('noupdate="1"', _read(os.path.join(MODULE_DIR, 'views', 'layout.xml')))

    def test_migration_106_resets_exactly_the_changed_pages(self):
        before = _git_files(LOADING_BASE, 'views')
        if before is None:
            self.skipTest('git or commit %s not available' % LOADING_BASE)
        changed = []
        for rel in before:
            name = os.path.basename(rel)[:-4]
            if name.startswith('page_') and _git_blob(LOADING_BASE, rel).decode('utf-8') != _read(os.path.join(MODULE_DIR, rel)):
                changed.append(name)
        self.assertEqual(sorted(changed), sorted(_migration_constants('17.0.1.0.6')['CHANGED_PAGES']))

    def test_migration_106_has_the_102_logic(self):
        def normalised(version):
            tree = ast.parse(_migration(version)[1])
            body = []
            for node in tree.body:
                if isinstance(node, ast.Assign) and getattr(node.targets[0], 'id', '') == 'CHANGED_PAGES':
                    continue
                if isinstance(node, ast.FunctionDef) and node.body and isinstance(node.body[0], ast.Expr) \
                        and isinstance(node.body[0].value, ast.Constant) and isinstance(node.body[0].value.value, str):
                    node.body = node.body[1:]
                body.append(ast.dump(node))
            return '\n'.join(body).replace('1.0.%s arch' % version[-1], '1.0.X arch')
        self.assertEqual(normalised('17.0.1.0.6'), normalised('17.0.1.0.2'))

    def test_to_106_rejects_a_wrong_base(self):
        # The helper must fail loudly, not pass silently, when the 1.0.5 text is not what it expects.
        home = _git_blob(LOADING_BASE, 'views/page_home.xml')
        if home is None:
            self.skipTest('git or commit %s not available' % LOADING_BASE)
        home = home.decode('utf-8')
        with self.assertRaises(AssertionError):
            _to_106('views/page_home.xml', home.replace('ico-clock.webp', 'ico-other.webp', 1))
        with self.assertRaises(AssertionError):  # already 1.0.6
            _to_106('views/page_home.xml', _to_106('views/page_home.xml', home))
        self.assertEqual(_to_106('views/page_industry_industrial.xml', 'unchanged'), 'unchanged')


class TestCrossChecks(unittest.TestCase):
    """The helpers above decide what "same article" means: pin their behaviour."""

    def test_same_article(self):
        self.assertTrue(_same_article('https://www.entrepreneur.com/article/385221',
                                      'https://mena.entrepreneur.com/article/385221'))
        self.assertTrue(_same_article('https://saudigazette.com.sa/article/635683',
                                      'https://saudigazette.com.sa/article/635683/SAUDI-ARABIA/x'))
        self.assertTrue(_same_article('https://x.example.com/doc.pdf', 'https://x.example.com/doc.pdf#page=41'))
        self.assertFalse(_same_article('https://www.arabnews.com/node/2595953/saudi-arabia',
                                       'https://www.arabnews.com/node/1596551/saudi-arabia'))
        # A shared prefix that is not a path boundary is a different article.
        self.assertFalse(_same_article('https://example.com/article/63', 'https://example.com/article/635683'))


TESTS = {
    TestCleanSubject: ['test_allowed_subjects_kept', 'test_anything_else_is_default'],
    TestLeadKind: ['test_kinds', 'test_unknown_is_form'],
    TestCleanText: ['test_strip_and_default_limit', 'test_limit_applies_after_strip',
                    'test_non_text_is_empty', 'test_whitespace_only_is_empty', 'test_unicode_kept',
                    'test_markup_is_not_touched'],
    TestCleanPhone: ['test_prefix_only_is_empty', 'test_real_numbers_kept', 'test_non_text_and_limit',
                     'test_prefix_only_not_in_lead', 'test_real_number_in_lead',
                     'test_prefix_rule_only_on_phone_field'],
    TestFormFields: ['test_technical_fields_list', 'test_order_labels_and_exclusions',
                     'test_files_empty_and_non_text_skipped', 'test_non_string_keys_skipped',
                     'test_empty_form', 'test_values_truncated'],
    TestLeadDescription: ['test_kind_first_then_fields', 'test_unknown_subject_is_form', 'test_empty_form',
                          'test_markup_left_as_text', 'test_drops_attachment_record_body'],
    TestLeadValues: ['test_full_form', 'test_each_kind_in_name', 'test_who_fallback_chain',
                     'test_empty_or_none_form', 'test_truncation_limits', 'test_values_stripped',
                     'test_file_in_named_field_ignored'],
    TestParseId: ['test_valid', 'test_invalid'],
    TestParseLogins: ['test_hand_typed_value', 'test_single_login', 'test_separators',
                      'test_whitespace_is_not_a_separator', 'test_duplicates_and_case_keep_first_order',
                      'test_empty_values', 'test_non_text_values', 'test_wildcards_are_literal'],
    TestLeadNotification: ['test_full_form', 'test_title_is_the_lead_name', 'test_mode_per_subject',
                           'test_dev_handoff_example', 'test_empty_or_none_form',
                           'test_optional_lines_only_when_filled', 'test_phone_prefix_only_gives_no_line',
                           'test_other_fields_never_in_the_message', 'test_markup_left_as_text',
                           'test_limits_and_files', 'test_all_text'],
    TestActiveSection: ['test_home', 'test_each_section', 'test_industries_subpages', 'test_case_insensitive',
                        'test_unknown_is_empty', 'test_lang_prefix_only_first_segment'],
    TestPageAssets: ['test_manifest_version_and_migration_file', 'test_every_referenced_image_exists',
                     'test_no_unused_image_and_deleted_files_gone', 'test_no_placeholder_left_in_views',
                     'test_home_client_logos', 'test_press_cards_match_mx_articles', 'test_press_photo_attributes',
                     'test_founders_are_mx_portraits', 'test_seal_files', 'test_certifications_hero_rings_hold_their_seal',
                     'test_seal_tier_images_and_alts', 'test_client_logo_css_not_stretched',
                     'test_press_photo_crop_keeps_heads', 'test_contacto_link_points_to_page_41',
                     'test_alt_brand_uppercase'],
    TestSasoNumber: ['test_number_on_home_and_every_industry_sector_page', 'test_every_certificate_line_is_filled',
                     'test_science_line', 'test_no_to_confirm_outside_press',
                     'test_sector_and_industry_files_stay_alike',
                     'test_migration_resets_every_page_but_products_and_contact'],
    TestRelease102: ['test_migration_102_declares_only_home_and_certifications',
                     'test_migrations_flush_before_the_raw_update', 'test_every_page_with_a_seal_is_reset_by_102',
                     'test_old_seal_names_gone_everywhere', 'test_renamed_seals_keep_the_101_bytes',
                     'test_certified_companies_section_removed', 'test_certifications_value_section_then_cta',
                     'test_other_certifications_sections_untouched', 'test_home_only_seal_paths_changed'],
    TestRelease103: ['test_header_menu_labels_and_links', 'test_footer_company_column',
                     'test_science_page_eyebrow_name_and_meta_title', 'test_certifications_page_kept',
                     'test_old_label_gone_everywhere', 'test_only_the_label_lines_changed',
                     'test_migration_103_declares_only_science', 'test_old_value_only_in_the_103_migration'],
    TestRelease104: ['test_only_webp_and_the_kept_png_left', 'test_every_103_picture_became_its_webp',
                     'test_webp_headers_sizes_and_alpha', 'test_no_jpg_or_png_reference_left',
                     'test_every_reference_points_to_an_existing_webp',
                     'test_only_image_paths_and_resized_attributes_changed',
                     'test_width_height_attributes_match_the_new_files',
                     'test_downscaled_pictures_still_cover_2x_their_display_size', 'test_page_weight_dropped',
                     'test_webp_close_to_the_103_original', 'test_migration_104_resets_exactly_the_changed_pages',
                     'test_no_og_image_favicon_or_mail_uses_webp'],
    TestRelease105: ['test_privacy_url', 'test_footer_legal_links', 'test_terms_url', 'test_work_with_us_goes_to_jobs',
                     'test_jobs_is_not_a_header_section', 'test_no_hash_link_left_in_the_layout',
                     'test_consent_link_inside_the_required_checkbox_label',
                     'test_every_privacy_link_points_to_the_policy', 'test_no_privacy_placeholder_left',
                     'test_every_new_tab_link_has_noopener', 'test_only_the_privacy_lines_changed',
                     'test_migration_105_declares_only_home_and_contact',
                     'test_migration_105_resets_exactly_the_changed_pages', 'test_migration_105_has_the_102_logic'],
    TestRelease106: ['test_22_pages', 'test_only_the_loading_lines_changed', 'test_every_listed_change_hit',
                     'test_first_viewport_pictures_not_lazy', 'test_hidden_panel_pictures_lazy_and_warmed_by_the_js',
                     'test_js_warms_the_hidden_pictures', 'test_one_high_priority_fetch_per_page',
                     'test_preloads_are_the_css_hero_backgrounds', 'test_sector_and_industry_generators_agree',
                     'test_migration_106_declares_the_changed_pages',
                     'test_migration_106_resets_exactly_the_changed_pages', 'test_migration_106_has_the_102_logic',
                     'test_to_106_rejects_a_wrong_base'],
    TestCrossChecks: ['test_same_article'],
}


if __name__ == "__main__":
    # Every test is listed above; fail loudly if one was written but not listed.
    loader = unittest.TestLoader()
    for cls, names in TESTS.items():
        missing = set(loader.getTestCaseNames(cls)) - set(names)
        assert not missing, "tests not listed in TESTS: %s.%s" % (cls.__name__, sorted(missing))
    suite = unittest.TestSuite(cls(name) for cls, names in TESTS.items() for name in names)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
