"""Standalone self-check for the pure logic of the B2B KSA website (no Odoo needed).

Run:  python3 -I wayakit_website_ksa_b2b/tests/test_mapping.py

Plain unittest. It is NOT imported by tests/__init__.py (Odoo never loads it): it puts
models/ on sys.path and imports mapping.py alone, so it runs without Odoo installed.
Every name, company, e-mail and phone below is an obviously fake test value.
"""
import os
import sys
import unittest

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
    TestActiveSection: ['test_home', 'test_each_section', 'test_industries_subpages', 'test_case_insensitive',
                        'test_unknown_is_empty', 'test_lang_prefix_only_first_segment'],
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
