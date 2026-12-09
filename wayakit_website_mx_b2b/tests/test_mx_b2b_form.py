# -*- coding: utf-8 -*-
"""Odoo tests of wayakit_website_mx_b2b: the mail.mail form filter and the
/website/form/mail.mail controller path on "B2B MX".

Run (local TEST DB only, never prod):
  cd odoo-17.0 && ~/miniconda3/envs/odoo17/bin/python odoo-bin -c ../odoo.conf \
      -d wayakit_maintest2 -u wayakit_website_mx_b2b --test-enable \
      --test-tags /wayakit_website_mx_b2b --stop-after-init --max-cron-threads=0

Nothing is ever sent: mail.mail.send is patched (and Odoo skips SMTP in test mode anyway),
reCAPTCHA is patched to "human". Every address and name is an obviously fake value.
Everything runs inside the test transaction and is rolled back.
"""
from types import SimpleNamespace
from unittest.mock import patch

from odoo.tests import HttpCase, TransactionCase, tagged

from odoo.addons.wayakit_website_mx_b2b.models.mail_mail import (
    DEFAULT_SUBJECT, RECIPIENTS_PARAM,
)

QUOTE = 'B2B MX web — Cotización'
DEST_PARAM = 'b2b.mx.dest1@example.com, b2b.mx.dest2@example.com'
DEST_EMAIL_TO = 'b2b.mx.dest1@example.com,b2b.mx.dest2@example.com'
COMPANY_FAKE_EMAIL = 'fake.mx.company@example.com'


@tagged('post_install', '-at_install')
class TestMxB2bMailFilter(TransactionCase):
    """mail.mail.website_form_input_filter: what extract_data hands over, per website."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.b2b = cls.env['website']._wk_b2b_mx_get_website()
        cls.other = cls.env['website'].create({'name': 'QA Other Website (test)'})
        cls.b2b.company_id.email = COMPANY_FAKE_EMAIL
        cls.env['ir.config_parameter'].sudo().set_param(RECIPIENTS_PARAM, DEST_PARAM)
        cls.attachment = cls.env['ir.attachment'].create({'name': 'qa-fake.txt', 'raw': b'fake'})

    def _values(self):
        return {
            'email_to': 'b2b.qa.attacker@example.com',
            'email_cc': 'b2b.qa.cc@example.com',
            'email_bcc': 'b2b.qa.bcc@example.com',
            'subject': QUOTE,
            'email_from': '  QA Tester <B2B.QA+1@Example.com> ',
            'body_html': '<p>visitor body</p>',
            'attachment_ids': [(6, 0, self.attachment.ids)],
            'record_name': 'Injected record name',
        }

    def _filter(self, website):
        return self.env['mail.mail'].website_form_input_filter(
            SimpleNamespace(website=website), self._values())

    def test_b2b_mx_drops_injected_fields(self):
        out = self._filter(self.b2b)
        self.assertEqual(out['email_to'], DEST_EMAIL_TO)
        for key in ('email_cc', 'email_bcc', 'attachment_ids', 'record_name', 'body_html'):
            self.assertNotIn(key, out, key)
        self.assertEqual(out['subject'], QUOTE)
        self.assertEqual(out['email_from'], 'b2b.qa+1@example.com')

    def test_other_website_untouched(self):
        out = self._filter(self.other)
        self.assertEqual(out, self._values())


@tagged('post_install', '-at_install')
class TestMxB2bFormController(HttpCase):
    """POST /website/form/mail.mail through the real HTTP stack on B2B MX (told apart by the
    Host header = website.domain; the request itself goes to the test server on 127.0.0.1)."""
    B2B_HOST = 'b2b-mx-qa.example.com'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.b2b = cls.env['website']._wk_b2b_mx_get_website()
        cls.b2b.domain = 'https://' + cls.B2B_HOST
        cls.b2b.company_id.email = COMPANY_FAKE_EMAIL
        cls.env['ir.config_parameter'].sudo().set_param(RECIPIENTS_PARAM, DEST_PARAM)
        cls.attachment = cls.env['ir.attachment'].create(
            {'name': 'qa-secret-fake.txt', 'raw': b'fake secret'})
        cls.env.registry.clear_cache()

    def setUp(self):
        super().setUp()
        IrHttp = type(self.env['ir.http'])
        MailMail = type(self.env['mail.mail'])
        patch.object(IrHttp, '_verify_request_recaptcha_token', return_value=True).start()
        self.send = patch.object(MailMail, 'send', return_value=True).start()
        self.addCleanup(patch.stopall)

    def _post(self, **extra):
        data = {
            'email_to': '',
            'website_form_signature': 'fake-signature',
            'subject': QUOTE,
            'Empresa': 'B2B Test SA',
            'Nombre': 'Prueba QA',
            'email_from': 'b2b.mx.qa@example.com',
            'Industria': 'Hospitales',
            'Mensaje': 'Prueba',
        }
        data.update(extra)
        self.env.flush_all()
        response = self.url_open('/website/form/mail.mail', data=data,
                                 headers={'Host': self.B2B_HOST})
        self.assertEqual(response.status_code, 200, response.text[:500])
        self.env.invalidate_all()
        return response.json()

    def _mails(self):
        return self.env['mail.mail'].sudo().search([], order='id')

    def test_plain_submission(self):
        before = self._mails()
        result = self._post()
        self.assertTrue(result.get('id'), result)
        mail = self._mails() - before
        self.assertEqual(len(mail), 1)
        self.assertEqual(mail.email_to, DEST_EMAIL_TO)
        self.assertEqual(mail.subject, QUOTE)
        self.assertFalse(mail.attachment_ids)
        self.assertEqual(self.send.call_count, 1, 'send() called once (patched: nothing leaves)')

    def test_attachment_ids_as_text_not_attached(self):
        """attachment_ids=<id of an existing ir.attachment> as a plain field (not a file).

        End-to-end guard only: the local Odoo 17 core already limits mail.mail form fields to
        email_from/to/cc/bcc, body, reply_to and subject (website_form.py
        _get_form_writable_fields), so this passes even without our pop (checked 2026-12-09).
        The pop in website_form_input_filter is covered by TestMxB2bMailFilter.
        """
        before = self._mails()
        result = self._post(attachment_ids=str(self.attachment.id), record_name='Injected')
        self.assertTrue(result.get('id'), result)
        mail = self._mails() - before
        self.assertEqual(len(mail), 1)
        self.assertFalse(mail.attachment_ids, 'an existing attachment must never be mailed')
        self.assertNotIn(self.attachment, mail.attachment_ids)
        self.assertNotEqual(mail.record_name, 'Injected')
        # The attachment itself is untouched (not re-linked to the mail).
        self.assertFalse(self.attachment.res_model)
