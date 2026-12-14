# -*- coding: utf-8 -*-
"""Odoo tests of wayakit_website_ksa_b2b: binding to "B2B KSA", the mail.mail form filter, the
/website/form/mail.mail controller path (e-mail + CRM lead + 1.0.1 new-lead notification to the
users of lead_notify_users), the 1.0.1 migration (20 page views reset to the arch with the
real images and the SASO certificate number), the 1.0.2 migration (/home and /certifications reset:
seals renamed seal-circle-<tier>.png, "CERTIFIED COMPANIES" removed), the 1.0.3 migration (/science
renamed "Science & proof": view name, meta title and eyebrow), the 1.0.4 migration (the 22 page views
reset: every picture a .webp) and the rendered pages they produce (1.0.4: every picture URL answers
image/webp, the old .jpg/.png URLs 404, the favicon PNG is kept), the 1.0.5 migration (/home and
/contact reset: the consent "privacy policy" link opens the wayakit.sa store policy) and the 1.0.5 links as
served (footer of every page + the two form consent labels; Terms of service -> wayakit.sa Terms of Use in a
new tab; Work with us -> /jobs, which renders with the B2B KSA header/footer and no active menu entry),
and the 1.0.6 migration (19 page views reset: first-viewport pictures eager, /science hero fetchpriority,
CSS hero preloads on /about, /press, /products; the 3 industry pages keep their edits) with the pages as served
(loading attribute of each picture = its file, header logo eager, preloads in <head>, one high-priority fetch).

Run (local TEST DB only, never prod):
  cd odoo-17.0 && ~/miniconda3/envs/odoo17/bin/python odoo-bin -c ../odoo.conf \
      -d wayakit_maintest2 -u wayakit_website_ksa_b2b --test-enable \
      --test-tags /wayakit_website_ksa_b2b --stop-after-init --max-cron-threads=0

Nothing is ever sent: mail.mail.send is patched or the mail gateway is mocked (MailCase), and
Odoo skips SMTP in test mode anyway; reCAPTCHA is patched to "human". The notification tests
create their throwaway users inside the test transaction. Every address, name and phone is an obviously fake value.
Everything runs inside the test transaction and is rolled back.
"""
import html as html_lib
import importlib.util
import json
import os
import re
from types import SimpleNamespace
from unittest.mock import patch

from odoo import SUPERUSER_ID
from odoo.exceptions import UserError
from odoo.tests import HttpCase, TransactionCase, tagged
from odoo.tests.common import new_test_user
from odoo.tools.misc import hmac

from odoo.addons.mail.tests.common import MailCase
from odoo.addons.website.tools import MockRequest
from odoo.addons.wayakit_website_ksa_b2b import uninstall_hook
from odoo.addons.wayakit_website_ksa_b2b.controllers.form import (
    LEAD_NOTIFY_PARAM, LEAD_TAG_XMLID, LEAD_TEAM_PARAM, WkB2bKsaWebsiteForm,
)
from odoo.addons.wayakit_website_ksa_b2b.models.mail_mail import RECIPIENTS_PARAM
from odoo.addons.wayakit_website_ksa_b2b.models.website import (
    HOME_URL, LAYOUT_XMLID, MODULE, WEBSITE_NAME,
)

MAIL_LOGGER = 'odoo.addons.wayakit_website_ksa_b2b.models.mail_mail'
FORM_LOGGER = 'odoo.addons.wayakit_website_ksa_b2b.controllers.form'

DEMO = 'B2B KSA web — DEMO'
QUOTE = 'B2B KSA web — Quotation'
QUESTION = 'B2B KSA web — Question'
DEFAULT_SUBJECT = 'B2B KSA web — Form'

DEST_PARAM = 'b2b.ksa.dest1@example.com, b2b.ksa.dest2@example.com'
DEST_EMAIL_TO = 'b2b.ksa.dest1@example.com,b2b.ksa.dest2@example.com'
COMPANY_FAKE_EMAIL = 'fake.ksa.company@example.com'

# 1.0.1: real SASO Product Conformity Certificate (COC) number, public on the site.
SASO_CERT_NO = '39186-098-26-2643785'
# 1.0.2: seals renamed (cache bust); the 1.0.1 names must be gone from pages and from disk.
SEAL_TIERS = ('green', 'blue', 'bronze', 'silver', 'gold', 'platinum')
# 1.0.4: the seals are WebP (seal-circle-<tier>.png in 1.0.2-1.0.3).
SEAL_FILES = tuple('seal-circle-%s.webp' % t for t in SEAL_TIERS)
SEAL_FILES_103 = tuple('seal-circle-%s.png' % t for t in SEAL_TIERS)
OLD_SEAL_FILES = tuple('seal-%s-circle.png' % t for t in SEAL_TIERS)
COMPANIES_GONE = ('CERTIFIED COMPANIES', '[Logo]', 'wks-certifications-companies', 'wks-certifications-logo')
# 1.0.3: the /science section label (the old one sat next to "Certifications" in the menu).
SCIENCE_LABEL = 'Science & proof'
# QWeb writes the static "&amp;" of layout.xml as a bare "&" (valid HTML5): match both spellings.
SCIENCE_LABEL_RE = re.compile(r'Science (?:&|&amp;) proof')
OLD_SCIENCE_LABEL_RE = re.compile(r'science\s*(?:&|&amp;|and)\s*certifications', re.I)
NOTIFY_TITLE = 'New lead from the B2B KSA website'
NOTIFY_USER_CTX = {'no_reset_password': True, 'mail_create_nosubscribe': True, 'mail_create_nolog': True}
CRM_USER_GROUPS = 'base.group_user,sales_team.group_sale_salesman'

EXPECTED_URLS = {
    '/home', '/products', '/science', '/certifications', '/about', '/contact', '/press',
    '/industries/transportation', '/industries/facilities-management', '/industries/industrial',
    '/industries/aviation', '/industries/hajj-umrah',
    '/industries/transportation/airports', '/industries/transportation/ground-transportation',
    '/industries/transportation/maritime',
    '/industries/facilities-management/facilities-management',
    '/industries/facilities-management/restaurants', '/industries/facilities-management/hotels',
    '/industries/facilities-management/spas-and-salons', '/industries/facilities-management/sports',
    '/industries/industrial/defense', '/industries/industrial/industrial-facilities',
}


def _module_records(env, model):
    data = env['ir.model.data'].sudo().search([('module', '=', MODULE), ('model', '=', model)])
    return env[model].sudo().with_context(active_test=False).browse(data.mapped('res_id')).exists()


def _notify_user(env, login, company, companies=None, **values):
    """Throwaway user created INSIDE the test transaction (rolled back), fake login/e-mail."""
    values.setdefault('name', 'QA notify %s (test)' % login.split('@')[0])
    return new_test_user(
        env, login=login, groups=values.pop('groups', CRM_USER_GROUPS), context=NOTIFY_USER_CTX,
        company_id=company.id, company_ids=[(6, 0, (companies or company).ids)], **values)


def _fail_notification(env, method='message_post'):
    """Patch crm.lead.<method> to raise for the notification. message_post only raises for the
    notification body: the lead's own creation also posts and must keep working. Patch
    message_subscribe only around _wk_b2b_ksa_notify_lead (after the lead exists)."""
    CrmLead = type(env['crm.lead'])
    original = getattr(CrmLead, method)

    def failing(self, *args, **kwargs):
        if method == 'message_post' and NOTIFY_TITLE not in str(kwargs.get('body', '')):
            return original(self, *args, **kwargs)
        raise RuntimeError('forced notification failure (test)')
    return patch.object(CrmLead, method, failing)


def _comments(env, lead):
    """Chatter messages of type comment on the lead (the creation log is a 'notification')."""
    return env['mail.message'].sudo().search([
        ('model', '=', 'crm.lead'), ('res_id', '=', lead.id), ('message_type', '=', 'comment'),
    ])


@tagged('post_install', '-at_install')
class TestKsaB2bBind(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Website = cls.env['website']
        cls.b2b = cls.Website._wk_b2b_ksa_get_website()
        cls.other = cls.Website.create({'name': 'QA Other Website (test)'})
        cls.Views = cls.env['ir.ui.view'].sudo().with_context(active_test=False)

    def _module_qweb_views(self):
        return _module_records(self.env, 'ir.ui.view').filtered(lambda v: v.type == 'qweb')

    def _assert_bound(self):
        pages = _module_records(self.env, 'website.page')
        self.assertEqual(len(pages), 22)
        self.assertEqual(set(pages.mapped('url')), EXPECTED_URLS)
        self.assertEqual(pages.mapped('website_id'), self.b2b, 'every page bound to B2B KSA only')
        views = self._module_qweb_views()
        self.assertEqual(len(views), 23, '22 page views + the header/footer layout')
        self.assertEqual(views.mapped('website_id'), self.b2b, 'every view bound to B2B KSA only')
        # One view per key (no COW copy left that would render the header twice), all on B2B KSA.
        for view in views:
            same_key = self.Views.search([('key', '=', view.key)])
            self.assertEqual(same_key, view, 'duplicated view for key %s' % view.key)
        # One page per URL on B2B KSA among the module's pages.
        for url in EXPECTED_URLS:
            self.assertEqual(len(pages.filtered(lambda p: p.url == url)), 1, url)
        return pages, views

    def test_bind_is_idempotent_and_binds_all_pages(self):
        pages, views = self._assert_bound()
        homepage = self.b2b.homepage_url
        layout = self.env.ref(LAYOUT_XMLID)
        layout_active = layout.active
        for _i in range(2):
            self.assertTrue(self.Website._wk_b2b_ksa_bind())
            pages2, views2 = self._assert_bound()
            self.assertEqual(pages2, pages)
            self.assertEqual(views2, views)
            self.assertEqual(self.b2b.homepage_url, homepage)
            self.assertEqual(self.env.ref(LAYOUT_XMLID).active, layout_active)

    def test_layout_active_only_on_b2b_ksa(self):
        layouts = self.Views.search([('key', '=', LAYOUT_XMLID)])
        self.assertEqual(len(layouts), 1)
        self.assertEqual(layouts.website_id, self.b2b)
        self.assertTrue(layouts.active, 'header/footer view must be active on B2B KSA')

        def inheriting_keys(website):
            root = self.Website.with_context(website_id=website.id).viewref('website.layout')
            return root.with_context(website_id=website.id)._get_inheriting_views().mapped('key')

        self.assertIn(LAYOUT_XMLID, inheriting_keys(self.b2b))
        self.assertNotIn(LAYOUT_XMLID, inheriting_keys(self.other))
        # Generic rendering (no website in context) does not get it either.
        root = self.env.ref('website.layout')
        self.assertNotIn(LAYOUT_XMLID, root._get_inheriting_views().mapped('key'))

    def test_upgrade_keeps_a_homepage_chosen_by_hand(self):
        self.b2b.homepage_url = '/products'
        self.Website._wk_b2b_ksa_bind()
        self.assertEqual(self.b2b.homepage_url, '/products')

    def test_first_bind_activates_layout_and_sets_homepage(self):
        # Simulate the state right after the XML created the view (generic, inactive).
        layout = self.env.ref(LAYOUT_XMLID).sudo().with_context(active_test=False, no_cow=True)
        layout.write({'active': False})
        layout.write({'website_id': False})
        self.b2b.homepage_url = False
        self.Website._wk_b2b_ksa_bind()
        self.assertEqual(layout.website_id, self.b2b)
        self.assertTrue(layout.active)
        self.assertEqual(self.b2b.homepage_url, HOME_URL)
        self.assertFalse(self.other.homepage_url == HOME_URL)

    def test_plain_upgrade_keeps_layout_archived_by_hand(self):
        layout = self.env.ref(LAYOUT_XMLID).sudo().with_context(active_test=False, no_cow=True)
        layout.write({'active': False})
        self.Website._wk_b2b_ksa_bind()
        self.assertFalse(layout.active, 'a deliberate archive survives an upgrade')

    # ------------------------------------------------------------------ COW (copy on write)
    # When the editor modifies website.layout on B2B KSA, Odoo copies website.layout for that
    # website and moves our layout under it by COPYING it (no xmlid, same key, same active
    # flag) and deleting the xmlid one. The next upgrade re-creates the xmlid view, generic and
    # inactive (active="False" in layout.xml). These tests rebuild those states by hand.

    def _layout(self):
        return self.env.ref(LAYOUT_XMLID).sudo().with_context(active_test=False, no_cow=True)

    def _b2b_website_layout(self):
        """B2B KSA's own copy of website.layout (the one an editor COW creates), made if missing."""
        generic = self.env.ref('website.layout')
        specific = self.Views.search([('key', '=', generic.key), ('website_id', '=', self.b2b.id)])
        if not specific:
            specific = generic.with_context(no_cow=True).copy({'website_id': self.b2b.id, 'key': generic.key})
        self.assertEqual(len(specific), 1)
        return specific

    def _simulate_cow_then_upgrade(self, stale_active, parent=None):
        """Leave an xmlid-less copy of our layout on B2B KSA and a generic inactive xmlid one."""
        layout = self._layout()
        stale = layout.copy({
            'key': layout.key, 'website_id': self.b2b.id, 'active': stale_active,
            'inherit_id': (parent or layout.inherit_id).id,
        })
        self.assertFalse(stale.get_external_id()[stale.id], 'the COW copy has no xmlid')
        self.assertEqual(stale.key, LAYOUT_XMLID)
        # The re-created xmlid view: generic and inactive (active first: never active while generic).
        layout.write({'active': False})
        layout.write({'website_id': False})
        self.assertEqual(len(self.Views.search([('key', '=', LAYOUT_XMLID)])), 2)
        return layout, stale

    def _assert_one_layout(self, layout, active):
        same_key = self.Views.search([('key', '=', LAYOUT_XMLID)])
        self.assertEqual(same_key, layout, 'exactly one view with our key, the xmlid one')
        self.assertEqual(layout.get_external_id()[layout.id], LAYOUT_XMLID)
        self.assertEqual(layout.website_id, self.b2b)
        self.assertEqual(layout.active, active)

    def test_bind_after_cow_keeps_copy_state_not_first_install(self):
        layout, stale = self._simulate_cow_then_upgrade(stale_active=False)
        self.b2b.homepage_url = '/products'
        # Default favicon on purpose: a bind wrongly treated as a first install would replace it.
        default_favicon = self.b2b._default_favicon()
        self.b2b.favicon = default_favicon
        with self.assertLogs('odoo.addons.wayakit_website_ksa_b2b.models.website', 'INFO') as logs:
            self.Website._wk_b2b_ksa_bind()
        self.assertIn('(first bind: True, recreated: True)', '\n'.join(logs.output))
        self.assertFalse(stale.exists(), 'the xmlid-less copy is dropped (header rendered once)')
        self._assert_one_layout(layout, active=False)
        self.assertEqual(self.b2b.homepage_url, '/products')
        self.assertEqual(self.b2b.with_context(bin_size=False).favicon, default_favicon, 'favicon unchanged')

    def test_bind_after_cow_empty_homepage_left_empty(self):
        # The copy's state wins and homepage_url is left alone, even when it is empty.
        layout, stale = self._simulate_cow_then_upgrade(stale_active=True)
        self.b2b.homepage_url = False
        self.Website._wk_b2b_ksa_bind()
        self.assertFalse(stale.exists())
        self._assert_one_layout(layout, active=True)
        self.assertFalse(self.b2b.homepage_url)

    def test_bind_reparents_layout_to_b2b_copy_of_website_layout(self):
        specific = self._b2b_website_layout()
        generic = self.env.ref('website.layout')
        layout = self._layout()
        # What a module upgrade does: inherit_id back on the generic parent.
        layout.write({'inherit_id': generic.id})
        for _i in range(2):
            self.Website._wk_b2b_ksa_bind()
            self.assertEqual(layout.inherit_id, specific, 'must hang from B2B KSA copy of website.layout')
        self._assert_one_layout(layout, active=True)
        # Rendering B2B KSA uses its copy, and our header is applied there; other websites are untouched.
        root = self.Website.with_context(website_id=self.b2b.id).viewref('website.layout')
        self.assertEqual(root, specific)
        self.assertIn(LAYOUT_XMLID, root.with_context(website_id=self.b2b.id)._get_inheriting_views().mapped('key'))
        other_root = self.Website.with_context(website_id=self.other.id).viewref('website.layout')
        self.assertEqual(other_root, generic)
        self.assertNotIn(LAYOUT_XMLID, other_root.with_context(
            website_id=self.other.id)._get_inheriting_views().mapped('key'))

    def test_bind_after_full_cow_under_b2b_copy(self):
        # Realistic state after editor COW + upgrade: B2B KSA copy of website.layout, our stale
        # (active) copy under it, and the re-created generic xmlid view under the generic parent.
        specific = self._b2b_website_layout()
        layout, stale = self._simulate_cow_then_upgrade(stale_active=True, parent=specific)
        layout.write({'inherit_id': self.env.ref('website.layout').id})
        self.Website._wk_b2b_ksa_bind()
        self.assertFalse(stale.exists())
        self._assert_one_layout(layout, active=True)
        self.assertEqual(layout.inherit_id, specific)

    def test_is_this_website_with_only_the_cow_copy(self):
        # Between an editor COW and the next upgrade only the xmlid-less copy exists: forms must
        # still be recognised as B2B KSA ones (lookup by key, not by xmlid).
        layout = self._layout()
        layout.copy({'key': layout.key, 'website_id': self.b2b.id, 'active': layout.active})
        layout.unlink()
        self.assertTrue(self.b2b._wk_b2b_ksa_is_this_website())
        self.assertFalse(self.other._wk_b2b_ksa_is_this_website())

    def test_duplicate_name_stops_the_bind(self):
        self.Website.create({'name': WEBSITE_NAME})
        with self.assertRaises(UserError):
            self.Website._wk_b2b_ksa_get_website()
        with self.assertRaises(UserError):
            self.Website._wk_b2b_ksa_bind()

    def test_is_this_website(self):
        self.assertTrue(self.b2b._wk_b2b_ksa_is_this_website())
        self.assertFalse(self.other._wk_b2b_ksa_is_this_website())
        mx = self.Website.search([('name', '=', 'B2B MX')])
        for website in mx:
            self.assertFalse(website._wk_b2b_ksa_is_this_website())

    def test_favicon_only_replaces_the_default(self):
        default = self.b2b._default_favicon()
        self.b2b.favicon = default
        self.assertTrue(self.b2b._wk_b2b_ksa_set_favicon(), 'default favicon must be replaced')
        ours = self.b2b.with_context(bin_size=False).favicon
        self.assertNotEqual(ours, default)
        # Now it is not the default any more (as if chosen by hand): never replaced again.
        self.assertFalse(self.b2b._wk_b2b_ksa_set_favicon())
        self.assertEqual(self.b2b.with_context(bin_size=False).favicon, ours)

    def test_uninstall_hook_clears_homepage_only_if_ours(self):
        self.b2b.homepage_url = HOME_URL
        uninstall_hook(self.env)
        self.assertFalse(self.b2b.homepage_url)
        self.b2b.homepage_url = '/products'
        uninstall_hook(self.env)
        self.assertEqual(self.b2b.homepage_url, '/products')

    def test_crm_tag_exists(self):
        tag = self.env.ref(LEAD_TAG_XMLID)
        self.assertEqual(tag.name, 'B2B KSA web')


@tagged('post_install', '-at_install')
class TestKsaB2bMailFilter(TransactionCase):
    """mail.mail.website_form_input_filter: what extract_data hands over, per website."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.b2b = cls.env['website']._wk_b2b_ksa_get_website()
        cls.other = cls.env['website'].create({'name': 'QA Other Website (test)'})
        cls.b2b.company_id.email = COMPANY_FAKE_EMAIL
        cls.ICP = cls.env['ir.config_parameter'].sudo()
        cls.ICP.set_param(RECIPIENTS_PARAM, DEST_PARAM)
        cls.attachment = cls.env['ir.attachment'].create({'name': 'qa-fake.txt', 'raw': b'fake'})

    def _values(self, **extra):
        values = {
            'email_to': 'b2b.qa.attacker@example.com',
            'email_cc': 'b2b.qa.cc@example.com',
            'email_bcc': 'b2b.qa.bcc@example.com',
            'subject': QUOTE,
            'email_from': '  QA Tester <B2B.QA+1@Example.com> ',
            'body_html': '<p>visitor body</p>',
            'attachment_ids': [(6, 0, self.attachment.ids)],
            'record_name': 'Injected record name',
        }
        values.update(extra)
        return values

    def _filter(self, website, values, user=None):
        Mail = self.env['mail.mail']
        if user:
            Mail = Mail.with_user(user)
            website = website.with_user(user)
        return Mail.website_form_input_filter(SimpleNamespace(website=website), values)

    def test_b2b_ksa_values(self):
        out = self._filter(self.b2b, self._values())
        self.assertEqual(out['email_to'], DEST_EMAIL_TO)
        for key in ('email_cc', 'email_bcc', 'attachment_ids', 'record_name', 'body_html'):
            self.assertNotIn(key, out, key)
        self.assertEqual(out['subject'], QUOTE)
        self.assertEqual(out['email_from'], 'b2b.qa+1@example.com')

    def test_as_public_user(self):
        public = self.b2b.user_id or self.env.ref('base.public_user')
        out = self._filter(self.b2b, self._values(), user=public)
        self.assertEqual(out['email_to'], DEST_EMAIL_TO)
        self.assertNotIn('attachment_ids', out)

    def test_subject_allow_list(self):
        for subject in (DEMO, QUOTE, QUESTION):
            self.assertEqual(self._filter(self.b2b, self._values(subject=subject))['subject'], subject)
        for subject in ('Spam', '', 'B2B KSA web - DEMO', DEMO + ' ', 'B2B MX web — DEMO', False):
            self.assertEqual(self._filter(self.b2b, self._values(subject=subject))['subject'],
                             DEFAULT_SUBJECT, repr(subject))
        values = self._values()
        values.pop('subject')
        self.assertEqual(self._filter(self.b2b, values)['subject'], DEFAULT_SUBJECT)

    def test_email_from_normalized(self):
        self.assertEqual(self._filter(self.b2b, self._values(email_from='not-an-email'))['email_from'], False)
        self.assertEqual(self._filter(self.b2b, self._values(email_from=''))['email_from'], False)
        self.assertEqual(self._filter(self.b2b, self._values(email_from=False))['email_from'], False)
        values = self._values()
        values.pop('email_from')
        self.assertNotIn('email_from', self._filter(self.b2b, values))

    def test_recipients_param_keeps_only_valid(self):
        self.ICP.set_param(RECIPIENTS_PARAM, 'not-an-address, b2b.ksa.dest1@example.com')
        self.assertEqual(self._filter(self.b2b, self._values())['email_to'], 'b2b.ksa.dest1@example.com')

    def test_recipients_fallback_to_company_email(self):
        for param, state in ((False, 'empty'), ('   ', 'empty'), ('solo-texto', 'invalid')):
            self.ICP.set_param(RECIPIENTS_PARAM, param)
            with self.assertLogs(MAIL_LOGGER, 'WARNING') as logs:
                out = self._filter(self.b2b, self._values())
            self.assertEqual(out['email_to'], COMPANY_FAKE_EMAIL, repr(param))
            self.assertIn('is %s' % state, '\n'.join(logs.output))
            # The parameter value itself is never logged.
            if param and param.strip():
                self.assertNotIn(param, '\n'.join(logs.output))
            self.assertNotIn('b2b.qa.attacker', out['email_to'])

    def test_no_recipient_at_all_is_logged_as_error(self):
        self.ICP.set_param(RECIPIENTS_PARAM, False)
        self.b2b.company_id.email = False
        with self.assertLogs(MAIL_LOGGER, 'WARNING') as logs:
            out = self._filter(self.b2b, self._values())
        self.assertEqual(out['email_to'], '')
        self.assertTrue(any(line.startswith('ERROR') for line in logs.output), logs.output)
        self.assertNotIn('email_cc', out)

    def test_other_website_untouched(self):
        values = self._values()
        out = self._filter(self.other, dict(values))
        self.assertEqual(out, values)

    def test_b2b_mx_not_given_ksa_rules(self):
        mx = self.env['website'].search([('name', '=', 'B2B MX')], limit=1)
        if not mx:
            self.skipTest('no B2B MX website in this DB')
        out = self._filter(mx, self._values())
        self.assertNotIn('b2b.ksa.dest', out.get('email_to') or '')
        self.assertNotEqual(out.get('subject'), DEFAULT_SUBJECT)

    def test_no_website(self):
        values = self._values()
        out = self._filter(self.env['website'], dict(values))
        self.assertEqual(out, values)


@tagged('post_install', '-at_install')
class TestKsaB2bLeadTeam(TransactionCase):
    """Sales team helper of the controller (no request needed)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.b2b = cls.env['website']._wk_b2b_ksa_get_website()
        cls.company = cls.b2b.company_id
        cls.other_company = cls.env['res.company'].create({'name': 'QA Other Company (test)'})
        cls.team = cls.env['crm.team'].create({'name': 'QA KSA team (test)', 'company_id': cls.company.id})
        cls.foreign_team = cls.env['crm.team'].create({
            'name': 'QA foreign team (test)', 'company_id': cls.other_company.id,
        })
        cls.shared_team = cls.env['crm.team'].create({'name': 'QA shared team (test)', 'company_id': False})
        cls.ICP = cls.env['ir.config_parameter'].sudo()
        cls.ctrl = WkB2bKsaWebsiteForm()

    def _team(self, param):
        self.ICP.set_param(LEAD_TEAM_PARAM, param)
        return self.ctrl._wk_b2b_ksa_lead_team(self.env(su=True), self.company)

    def test_team_of_company(self):
        self.assertEqual(self._team(str(self.team.id)), self.team)
        self.assertEqual(self._team(' %s ' % self.team.id), self.team)

    def test_team_without_company_accepted(self):
        self.assertFalse(self.shared_team.company_id)
        with self.assertNoLogs(FORM_LOGGER, 'WARNING'):
            self.assertEqual(self._team(str(self.shared_team.id)), self.shared_team)

    def test_lead_type_follows_team_use_leads(self):
        env = self.env(su=True)
        for use_leads, expected in ((True, 'lead'), (False, 'opportunity')):
            self.team.use_leads = use_leads
            self.assertEqual(self.ctrl._wk_b2b_ksa_lead_type(env, self.team), expected, use_leads)

    def test_lead_type_without_team_follows_crm_setting(self):
        env = self.env(su=True)
        Users = type(self.env['res.users'])
        for has_group, expected in ((True, 'lead'), (False, 'opportunity')):
            with patch.object(Users, 'has_group', autospec=True, return_value=has_group) as mocked:
                self.assertEqual(self.ctrl._wk_b2b_ksa_lead_type(env, env['crm.team']), expected)
            user, group = mocked.call_args.args
            self.assertEqual(group, 'crm.group_use_lead')
            self.assertEqual(user.id, SUPERUSER_ID, 'the setting is read on the superuser, never the public user')

    def test_team_of_other_company_ignored(self):
        with self.assertLogs(FORM_LOGGER, 'WARNING'):
            self.assertFalse(self._team(str(self.foreign_team.id)))

    def test_bad_or_missing_param(self):
        missing = self.env['crm.team'].search([], order='id desc', limit=1).id + 1000
        for param in (False, '', 'abc', '0', '-1', str(missing)):
            self.assertFalse(self._team(param), repr(param))


@tagged('post_install', '-at_install')
class TestKsaB2bLeadNotify(TransactionCase, MailCase):
    """1.0.1 new-lead notification (controllers/form.py::_wk_b2b_ksa_notify_lead), with the
    controller helpers called under a mocked request on B2B KSA and the mail gateway mocked
    (nothing leaves). Every user is created here, inside the test transaction."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.b2b = cls.env['website']._wk_b2b_ksa_get_website()
        cls.company = cls.b2b.company_id
        cls.other_company = cls.env['res.company'].create({'name': 'QA Other Company (test)'})
        cls.ICP = cls.env['ir.config_parameter'].sudo()
        cls.ICP.set_param(LEAD_TEAM_PARAM, False)
        cls.ICP.set_param(LEAD_NOTIFY_PARAM, False)
        # A: e-mail notifications; B: Odoo inbox, login stored in mixed case.
        cls.user_a = _notify_user(cls.env, 'qa.ksa.notify.a@example.com', cls.company,
                                  notification_type='email')
        cls.user_b = _notify_user(cls.env, 'QA.KSA.Notify.B@Example.com', cls.company,
                                  notification_type='inbox', email='qa.ksa.notify.b@example.com')
        cls.portal = _notify_user(cls.env, 'qa.ksa.notify.portal@example.com', cls.company,
                                  groups='base.group_portal')
        cls.foreign = _notify_user(cls.env, 'qa.ksa.notify.foreign@example.com', cls.other_company)
        cls.multi = _notify_user(cls.env, 'qa.ksa.notify.multi@example.com', cls.other_company,
                                 companies=cls.other_company | cls.company)
        cls.inactive = _notify_user(cls.env, 'qa.ksa.notify.inactive@example.com', cls.company)
        cls.inactive.active = False
        cls.ctrl = WkB2bKsaWebsiteForm()
        cls.public = cls.b2b.user_id or cls.env.ref('base.public_user')
        cls.mt_comment = cls.env.ref('mail.mt_comment')

    def _form(self, **extra):
        form = {
            'email_to': '', 'website_form_signature': 'fake-signature', 'subject': QUOTE, 'Page': 'Home',
            'Company': 'B2B Test Co', 'Name': 'QA Tester', 'email_from': 'b2b.ksa.visitor@example.com',
            'Phone': '+966500000000', 'Industry': 'Aviation', 'Message': 'qa visitor message',
            'Privacy policy': 'Accepted',
        }
        form.update(extra)
        return form

    def _submit(self, form, param=None):
        """What _handle_website_form does after Odoo accepted the form: lead, then notification."""
        if param is not None:
            self.ICP.set_param(LEAD_NOTIFY_PARAM, param)
        with MockRequest(self.env(user=self.public), website=self.b2b):
            lead = self.ctrl._wk_b2b_ksa_create_lead(form)
            self.assertTrue(lead, 'lead not created')
            self.ctrl._wk_b2b_ksa_notify_lead(lead, form)
        self.env.invalidate_all()
        return lead.with_env(self.env)

    def _notified(self, message):
        notifs = self.env['mail.notification'].sudo().search([('mail_message_id', '=', message.id)])
        return {n.res_partner_id: n.notification_type for n in notifs}

    def test_two_users_notified_others_ignored(self):
        param = ('QA.KSA.Notify.A@example.com, qa.ksa.notify.b@example.com ; b2b.ksa.unknown@example.com,'
                 'qa.ksa.notify.portal@example.com\nqa.ksa.notify.foreign@example.com,'
                 'qa.ksa.notify.inactive@example.com, qa.ksa.notify._@example.com, qa.ksa.notify.%')
        form = self._form()
        with self.mock_mail_gateway(), self.assertLogs(FORM_LOGGER, 'INFO') as logs:
            lead = self._submit(form, param)
        partners = self.user_a.partner_id | self.user_b.partner_id
        self.assertEqual(lead.message_partner_ids, partners, 'exactly the 2 valid users follow the lead')
        comments = _comments(self.env, lead)
        self.assertEqual(len(comments), 1, 'exactly one notification message')
        message = comments
        self.assertEqual(message.subtype_id, self.mt_comment)
        self.assertEqual(message.partner_ids, partners)
        self.assertEqual(message.author_id, self.company.partner_id, 'author = website company, never public')
        self.assertNotEqual(message.author_id, self.public.partner_id)
        self.assertIn(NOTIFY_TITLE + ': Quotation — B2B Test Co', message.body)
        self.assertEqual(message.subject, NOTIFY_TITLE + ': Quotation — B2B Test Co',
                         'subject = the title, not the bare lead name (not confused with the form e-mail)')
        for line in ('Mode: Quotation', 'Company: B2B Test Co', 'Contact: QA Tester',
                     'Email: b2b.ksa.visitor@example.com', 'Phone: +966500000000'):
            self.assertIn('<li>%s</li>' % line, message.body)
        self.assertNotIn('qa visitor message', message.body, 'only the summary lines are posted')
        # Each user notified per their own preference; nobody else.
        self.assertEqual(self._notified(message), {self.user_a.partner_id: 'email', self.user_b.partner_id: 'inbox'})
        mails_a = self._new_mails.filtered(lambda m: m.mail_message_id == message)
        self.assertEqual(mails_a.recipient_ids, self.user_a.partner_id, 'only A gets an e-mail (B: inbox)')
        for mail in self._new_mails:
            self.assertNotIn('b2b.ksa.visitor', (mail.email_to or '') + ','.join(mail.recipient_ids.mapped('email')),
                             'the visitor must never receive the internal notification')
        self.assertFalse(lead.partner_id, 'the lead gets no customer from the notification')
        # One WARNING per ignored entry, by login only, no form data.
        output = '\n'.join(logs.output)
        warnings = [line for line in logs.output if line.startswith('WARNING')]
        for login in ('b2b.ksa.unknown@example.com', 'qa.ksa.notify.portal@example.com',
                      'qa.ksa.notify.foreign@example.com', 'qa.ksa.notify.inactive@example.com',
                      'qa.ksa.notify._@example.com', 'qa.ksa.notify.%'):
            self.assertEqual(len([w for w in warnings if login in w]), 1, login)
        self.assertEqual(len(warnings), 6, warnings)
        self.assertIn('lead %s notified to 2 user(s)' % lead.id, output)
        for value in ('b2b.ksa.visitor', 'B2B Test Co', 'QA Tester', '+966500000000', 'qa visitor message'):
            self.assertNotIn(value, output)

    def test_wildcards_never_match(self):
        # '=ilike' would read "_" / "%" as wildcards and notify A here.
        for param in ('qa.ksa.notify._@example.com', 'qa.ksa.notify.%', '%', '_%'):
            with self.assertLogs(FORM_LOGGER, 'WARNING'):
                lead = self._submit(self._form(), param)
            self.assertFalse(lead.message_partner_ids, param)
            self.assertFalse(_comments(self.env, lead), param)

    def test_user_with_ksa_among_other_companies_is_notified(self):
        with self.assertNoLogs(FORM_LOGGER, 'WARNING'):
            lead = self._submit(self._form(), 'qa.ksa.notify.multi@example.com')
        self.assertEqual(lead.message_partner_ids, self.multi.partner_id)
        self.assertEqual(_comments(self.env, lead).partner_ids, self.multi.partner_id)

    def test_duplicates_notified_once(self):
        param = 'qa.ksa.notify.a@example.com,QA.KSA.NOTIFY.A@EXAMPLE.COM; qa.ksa.notify.a@example.com '
        with self.mock_mail_gateway(), self.assertNoLogs(FORM_LOGGER, 'WARNING'):
            lead = self._submit(self._form(), param)
        message = _comments(self.env, lead)
        self.assertEqual(len(message), 1)
        self.assertEqual(message.partner_ids, self.user_a.partner_id)
        self.assertEqual(self._notified(message), {self.user_a.partner_id: 'email'})
        self.assertEqual(len(self._new_mails.filtered(lambda m: m.mail_message_id == message)), 1)

    def test_visitor_text_is_escaped(self):
        form = self._form(Company='<b>QA Co</b>', Name='<script>alert(1)</script>',
                          email_from='b2b.ksa.visitor+x@example.com', Phone='<i>+966500000001</i>')
        lead = self._submit(form, 'qa.ksa.notify.a@example.com')
        body = str(_comments(self.env, lead).body)
        self.assertNotIn('<b>QA Co</b>', body)
        self.assertNotIn('<script>', body)
        self.assertNotIn('<i>', body)
        self.assertIn('<li>Company: &lt;b&gt;QA Co&lt;/b&gt;</li>', body)
        self.assertIn('<li>Contact: &lt;script&gt;alert(1)&lt;/script&gt;</li>', body)
        self.assertIn(NOTIFY_TITLE + ': Quotation — &lt;b&gt;QA Co&lt;/b&gt;', body)
        # Exactly one paragraph and one list: nothing the visitor typed opened a tag.
        self.assertEqual(re.findall(r'<(/?[a-z]+)', body), ['p', '/p', 'ul'] + ['li', '/li'] * 5 + ['/ul'])

    def test_empty_param_no_message_no_error(self):
        for param in (False, '', '   ', ' , ; ,\n'):
            with self.mock_mail_gateway(), self.assertNoLogs(FORM_LOGGER, 'WARNING'):
                lead = self._submit(self._form(), param)
            self.assertTrue(lead.exists(), repr(param))
            self.assertFalse(lead.message_partner_ids, repr(param))
            self.assertFalse(_comments(self.env, lead), repr(param))
            self.assertFalse(self._new_mails, repr(param))

    def test_only_ignored_entries_no_message(self):
        with self.assertLogs(FORM_LOGGER, 'WARNING') as logs:
            lead = self._submit(self._form(), 'b2b.ksa.unknown@example.com, qa.ksa.notify.portal@example.com')
        self.assertEqual(len(logs.output), 2)
        self.assertFalse(lead.message_partner_ids)
        self.assertFalse(_comments(self.env, lead))

    def test_notification_failure_keeps_lead(self):
        form = self._form()
        with _fail_notification(self.env), self.assertLogs(FORM_LOGGER, 'ERROR') as logs:
            lead = self._submit(form, 'qa.ksa.notify.a@example.com, qa.ksa.notify.b@example.com')
        self.assertTrue(lead.exists(), 'the lead survives a notification failure')
        self.assertEqual(lead.name, 'Quotation — B2B Test Co')
        self.assertEqual(lead.tag_ids, self.env.ref(LEAD_TAG_XMLID))
        self.assertFalse(lead.message_partner_ids, 'the subscription is rolled back with its savepoint')
        self.assertFalse(_comments(self.env, lead))
        output = '\n'.join(logs.output)
        self.assertIn('could not notify lead %s' % lead.id, output)
        for value in ('b2b.ksa.visitor', 'B2B Test Co', 'QA Tester', '+966500000000', 'qa visitor message'):
            self.assertNotIn(value, output)
        # The cursor is still usable after the rolled-back savepoint.
        self.assertEqual(self.env['crm.lead'].search_count([('id', '=', lead.id)]), 1)

    def test_subscribe_failure_keeps_lead(self):
        # Lead creation must not hit the patch: create it first, then notify under the patch.
        self.ICP.set_param(LEAD_NOTIFY_PARAM, 'qa.ksa.notify.a@example.com')
        form = self._form()
        with MockRequest(self.env(user=self.public), website=self.b2b):
            lead = self.ctrl._wk_b2b_ksa_create_lead(form)
            with _fail_notification(self.env, 'message_subscribe'), self.assertLogs(FORM_LOGGER, 'ERROR'):
                self.ctrl._wk_b2b_ksa_notify_lead(lead, form)
        self.env.invalidate_all()
        self.assertTrue(lead.exists())
        self.assertFalse(_comments(self.env, lead))

    def test_visitor_email_of_a_notified_user(self):
        # An internal test with A's own address: A must not become the customer of the lead
        # (crm _message_post_after_hook), but A still follows it and is still notified.
        other = self.env['crm.lead'].create({
            'name': 'QA older open lead (test)', 'email_from': 'qa.ksa.notify.a@example.com',
            'company_id': self.company.id, 'user_id': False,
        })
        form = self._form(email_from='QA.KSA.Notify.A@Example.com')
        with self.mock_mail_gateway():
            lead = self._submit(form, 'qa.ksa.notify.a@example.com, qa.ksa.notify.b@example.com')
        self.assertFalse(lead.partner_id, 'notified user set as customer of the lead')
        self.assertFalse(other.partner_id, 'notified user set as customer of another open lead')
        self.assertEqual(lead.message_partner_ids, self.user_a.partner_id | self.user_b.partner_id)
        message = _comments(self.env, lead)
        self.assertEqual(len(message), 1)
        self.assertEqual(message.partner_ids, self.user_b.partner_id)
        self.assertEqual(self._notified(message), {self.user_a.partner_id: 'email', self.user_b.partner_id: 'inbox'},
                         'A is still notified as a follower')

    def test_company_partner_not_made_follower(self):
        # message_post subscribes the "real author": the request user is the public user (inactive),
        # so Odoo falls back to author_id = the website company's partner. That partner has the
        # company e-mail and no user: as a follower it would be e-mailed every later public message
        # on the lead (e.g. a salesperson's reply to the customer).
        lead = self._submit(self._form(), 'qa.ksa.notify.a@example.com')
        company_partner = self.company.partner_id
        followed = company_partner in lead.message_partner_ids
        with self.mock_mail_gateway():
            reply = lead.with_user(self.user_a).message_post(
                body='QA later reply (test)', message_type='comment', subtype_xmlid='mail.mt_comment')
        notifs = self.env['mail.notification'].sudo().search([('mail_message_id', '=', reply.id)])
        emailed = company_partner in notifs.filtered(lambda n: n.notification_type == 'email').res_partner_id
        self.assertEqual(
            {'company partner follows the lead': followed, 'later reply e-mailed to the company partner': emailed},
            {'company partner follows the lead': False, 'later reply e-mailed to the company partner': False})

    def test_each_lead_gets_its_own_message(self):
        param = 'qa.ksa.notify.a@example.com'
        first = self._submit(self._form(subject=DEMO, Company='QA Co One'), param)
        second = self._submit(self._form(subject=QUESTION, Company='QA Co Two'), param)
        self.assertNotEqual(first, second)
        self.assertIn('DEMO — QA Co One', _comments(self.env, first).body)
        self.assertIn('Question — QA Co Two', _comments(self.env, second).body)
        self.assertEqual(len(_comments(self.env, first)), 1)
        self.assertEqual(len(_comments(self.env, second)), 1)

    def test_no_notification_without_lead(self):
        # _handle_website_form only notifies when _wk_b2b_ksa_create_lead returned a lead.
        CrmLead = type(self.env['crm.lead'])
        self.ICP.set_param(LEAD_NOTIFY_PARAM, 'qa.ksa.notify.a@example.com')
        with patch.object(CrmLead, 'create', side_effect=RuntimeError('forced lead failure (test)')), \
                self.assertLogs(FORM_LOGGER, 'ERROR'), \
                MockRequest(self.env(user=self.public), website=self.b2b):
            self.assertIsNone(self.ctrl._wk_b2b_ksa_create_lead(self._form()))


@tagged('post_install', '-at_install')
class TestKsaB2bFormController(HttpCase):
    """POST /website/form/mail.mail through the real HTTP stack, on B2B KSA and on another website.

    Websites are told apart by the Host header (website.domain), the request itself goes to the
    test server on 127.0.0.1.
    """
    B2B_HOST = 'b2b-ksa-qa.example.com'
    OTHER_HOST = 'other-website-qa.example.com'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.b2b = cls.env['website']._wk_b2b_ksa_get_website()
        cls.b2b.domain = 'https://' + cls.B2B_HOST
        cls.other = cls.env['website'].create({
            'name': 'QA Other Website (test)', 'domain': 'https://' + cls.OTHER_HOST,
        })
        cls.company = cls.b2b.company_id
        cls.company.email = COMPANY_FAKE_EMAIL
        cls.ICP = cls.env['ir.config_parameter'].sudo()
        cls.ICP.set_param(RECIPIENTS_PARAM, DEST_PARAM)
        cls.ICP.set_param(LEAD_TEAM_PARAM, False)
        cls.ICP.set_param(LEAD_NOTIFY_PARAM, False)
        cls.tag = cls.env.ref(LEAD_TAG_XMLID)
        cls.team = cls.env['crm.team'].create({'name': 'QA KSA team (test)', 'company_id': cls.company.id})
        cls.attachment = cls.env['ir.attachment'].create({'name': 'qa-secret-fake.txt', 'raw': b'fake'})
        cls.notify_a = _notify_user(cls.env, 'qa.ksa.http.notify.a@example.com', cls.company,
                                    notification_type='email')
        cls.notify_b = _notify_user(cls.env, 'qa.ksa.http.notify.b@example.com', cls.company,
                                    notification_type='inbox')
        cls.env.registry.clear_cache()

    def setUp(self):
        super().setUp()
        IrHttp = type(self.env['ir.http'])
        MailMail = type(self.env['mail.mail'])
        recaptcha = patch.object(IrHttp, '_verify_request_recaptcha_token', return_value=True)
        self.send = patch.object(MailMail, 'send', return_value=True).start()
        recaptcha.start()
        self.addCleanup(patch.stopall)
        self._n = getattr(type(self), '_n', 0) + 1
        type(self)._n = self._n

    # ------------------------------------------------------------------ helpers

    def _email(self):
        return 'b2b.ksa.qa+%s@example.com' % self._n

    def _data(self, **extra):
        data = {
            'email_to': '',
            'website_form_signature': 'fake-signature',
            'subject': QUOTE,
            'Page': 'Home',
            'Company': 'B2B Test Co',
            'Name': 'QA Tester',
            'email_from': self._email(),
            'Phone': '+966500000000',
            'Industry': 'Aviation',
            'Message': 'Line one\n<b>not bold</b>',
            'Privacy policy': 'Accepted',
        }
        data.update(extra)
        return data

    def _post(self, data, host=None, files=None):
        self.env.flush_all()
        response = self.url_open(
            '/website/form/mail.mail', data=data, files=files,
            headers={'Host': host or self.B2B_HOST},
        )
        self.assertEqual(response.status_code, 200, response.text[:500])
        self.env.invalidate_all()
        return response.json()

    def _mails(self):
        return self.env['mail.mail'].sudo().search([], order='id')

    def _leads(self, email=None):
        return self.env['crm.lead'].sudo().with_context(active_test=False).search(
            [('email_from', 'ilike', email or self._email())])

    def _expected_type(self, team=None):
        """Lead type as website_crm decides it: team "Leads" box, else the CRM "Leads" setting."""
        if team:
            use_leads = team.use_leads
        else:
            use_leads = self.env['res.users'].browse(SUPERUSER_ID).has_group('crm.group_use_lead')
        return 'lead' if use_leads else 'opportunity'

    # ------------------------------------------------------------------ tests

    def test_submission_creates_one_mail_and_one_lead(self):
        before = self._mails()
        result = self._post(self._data(email_from=' QA Tester <B2B.KSA.QA+%s@Example.com> ' % self._n))
        self.assertTrue(result.get('id'), result)
        new = self._mails() - before
        self.assertEqual(len(new), 1)
        mail = new
        self.assertEqual(mail.id, result['id'])
        self.assertEqual(self.send.call_count, 1, 'send() called once (patched: nothing leaves)')
        self.assertEqual(mail.email_to, DEST_EMAIL_TO)
        self.assertFalse(mail.email_cc)
        self.assertEqual(mail.subject, QUOTE)
        self.assertEqual(mail.reply_to, self._email())
        self.assertFalse(mail.attachment_ids)
        self.assertIn('B2B Test Co', mail.body_html)
        self.assertNotIn('<b>not bold</b>', mail.body_html, 'visitor markup must be escaped in the e-mail')

        lead = self._leads()
        self.assertEqual(len(lead), 1)
        self.assertEqual(lead.name, 'Quotation — B2B Test Co')
        self.assertEqual(lead.company_id, self.company)
        self.assertEqual(lead.tag_ids, self.tag)
        self.assertFalse(lead.user_id, 'never a salesperson')
        self.assertFalse(lead.team_id, 'no team unless the parameter names one')
        self.assertEqual(lead.type, self._expected_type(), 'type per the CRM "Leads" setting')
        self.assertEqual(lead.contact_name, 'QA Tester')
        self.assertEqual(lead.partner_name, 'B2B Test Co')
        self.assertEqual(lead.email_from, self._email())
        self.assertEqual(lead.phone, '+966500000000')
        medium = self.env.ref('utm.utm_medium_website', raise_if_not_found=False)
        if medium:
            self.assertEqual(lead.medium_id, medium)
        description = str(lead.description)
        self.assertIn('Request: Quotation', description)
        self.assertIn('Industry: Aviation', description)
        self.assertNotIn('<b>not bold</b>', description, 'visitor markup must be escaped in the lead')
        self.assertIn('&lt;b&gt;', description)
        self.assertNotIn('fake-signature', description)

    def test_each_mode_subject_and_lead_name(self):
        for subject, kind in ((DEMO, 'DEMO'), (QUOTE, 'Quotation'), (QUESTION, 'Question'),
                              ('Visitor chosen subject', 'Form')):
            self._n += 1
            before = self._mails()
            result = self._post(self._data(subject=subject, Page='Contact'))
            self.assertTrue(result.get('id'), result)
            mail = self._mails() - before
            self.assertEqual(len(mail), 1)
            self.assertEqual(mail.subject, subject if kind != 'Form' else DEFAULT_SUBJECT)
            lead = self._leads()
            self.assertEqual(len(lead), 1, subject)
            self.assertEqual(lead.name, '%s — B2B Test Co' % kind)

    def test_team_from_param(self):
        self.ICP.set_param(LEAD_TEAM_PARAM, str(self.team.id))
        for use_leads in (True, False):
            self._n += 1
            self.team.use_leads = use_leads
            self.assertTrue(self._post(self._data()).get('id'))
            lead = self._leads()
            self.assertEqual(len(lead), 1)
            self.assertEqual(lead.team_id, self.team)
            self.assertFalse(lead.user_id)
            self.assertEqual(lead.type, self._expected_type(self.team), use_leads)
            self.assertEqual(lead.type, 'lead' if use_leads else 'opportunity')

    def test_team_of_other_company_not_used(self):
        other_company = self.env['res.company'].create({'name': 'QA Other Company (test)'})
        foreign = self.env['crm.team'].create({'name': 'QA foreign team (test)', 'company_id': other_company.id})
        self.ICP.set_param(LEAD_TEAM_PARAM, str(foreign.id))
        with self.assertLogs(FORM_LOGGER, 'WARNING'):
            self._post(self._data())
        lead = self._leads()
        self.assertEqual(len(lead), 1)
        self.assertFalse(lead.team_id)
        self.assertEqual(lead.company_id, self.company)
        self.assertEqual(lead.type, self._expected_type(), 'no team: type per the CRM setting')

    def test_lead_failure_keeps_mail_and_success(self):
        before = self._mails()
        CrmLead = type(self.env['crm.lead'])
        with patch.object(CrmLead, 'create', side_effect=RuntimeError('forced lead failure (test)')), \
                self.assertLogs(FORM_LOGGER, 'ERROR') as logs:
            result = self._post(self._data())
        self.assertTrue(result.get('id'), 'visitor still gets success: %s' % result)
        self.assertNotIn('error', result)
        mail = self._mails() - before
        self.assertEqual(len(mail), 1, 'the e-mail survives a lead failure')
        self.assertEqual(mail.email_to, DEST_EMAIL_TO)
        self.assertEqual(self.send.call_count, 1)
        self.assertFalse(self._leads())
        output = '\n'.join(logs.output)
        self.assertIn('could not create the CRM lead', output)
        # Submitted values are never logged.
        self.assertNotIn(self._email(), output)
        self.assertNotIn('B2B Test Co', output)

    # ------------------------------------------------------------------ 1.0.1 lead notification

    NOTIFY_PARAM_VALUE = 'qa.ksa.http.notify.a@example.com, QA.KSA.HTTP.NOTIFY.B@example.com, b2b.ksa.unknown@example.com'

    def test_notification_end_to_end(self):
        self.ICP.set_param(LEAD_NOTIFY_PARAM, self.NOTIFY_PARAM_VALUE)
        before = self._mails()
        with self.assertLogs(FORM_LOGGER, 'WARNING') as logs:
            result = self._post(self._data(subject=DEMO))
        self.assertTrue(result.get('id'), result)
        # The form e-mail is unchanged: one, to the parameter recipients.
        form_mail = self.env['mail.mail'].sudo().browse(result['id'])
        self.assertEqual(form_mail.email_to, DEST_EMAIL_TO)
        self.assertEqual(form_mail.subject, DEMO)
        new = self._mails() - before
        self.assertEqual(new - form_mail, new.filtered(lambda m: m.model == 'crm.lead'),
                         'only the notification e-mail besides the form e-mail')
        lead = self._leads()
        self.assertEqual(len(lead), 1)
        self.assertEqual(lead.name, 'DEMO — B2B Test Co')
        self.assertEqual(lead.tag_ids, self.tag)
        partners = self.notify_a.partner_id | self.notify_b.partner_id
        self.assertEqual(lead.message_partner_ids, partners)
        message = _comments(self.env, lead)
        self.assertEqual(len(message), 1)
        self.assertEqual(message.subtype_id, self.env.ref('mail.mt_comment'))
        self.assertEqual(message.partner_ids, partners)
        self.assertEqual(message.author_id, self.company.partner_id)
        self.assertIn(NOTIFY_TITLE + ': DEMO — B2B Test Co', message.body)
        self.assertEqual(message.subject, NOTIFY_TITLE + ': DEMO — B2B Test Co')
        self.assertNotEqual(message.subject, form_mail.subject)
        self.assertIn('<li>Email: %s</li>' % self._email(), message.body)
        # A (e-mail preference) gets one notification e-mail, B (inbox) none, the visitor none.
        notif_mails = new.filtered(lambda m: m.mail_message_id == message)
        self.assertEqual(notif_mails.recipient_ids, self.notify_a.partner_id)
        self.assertEqual(notif_mails.subject, NOTIFY_TITLE + ': DEMO — B2B Test Co')
        self.assertFalse((new - form_mail).filtered(lambda m: self._email() in (m.email_to or '')))
        self.assertFalse(lead.partner_id)
        output = '\n'.join(logs.output)
        self.assertIn('b2b.ksa.unknown@example.com', output)
        self.assertNotIn(self._email(), output)

    def test_notification_failure_keeps_mail_and_lead(self):
        self.ICP.set_param(LEAD_NOTIFY_PARAM, self.NOTIFY_PARAM_VALUE)
        before = self._mails()
        with _fail_notification(self.env), self.assertLogs(FORM_LOGGER, 'ERROR') as logs:
            result = self._post(self._data())
        self.assertTrue(result.get('id'), 'visitor still gets success: %s' % result)
        self.assertNotIn('error', result)
        mail = self._mails() - before
        self.assertEqual(len(mail), 1, 'the form e-mail survives a notification failure')
        self.assertEqual(mail.email_to, DEST_EMAIL_TO)
        lead = self._leads()
        self.assertEqual(len(lead), 1, 'the lead survives a notification failure')
        self.assertEqual(lead.tag_ids, self.tag)
        self.assertFalse(_comments(self.env, lead))
        self.assertFalse(lead.message_partner_ids)
        output = '\n'.join(logs.output)
        self.assertIn('could not notify lead %s' % lead.id, output)
        self.assertNotIn(self._email(), output)
        self.assertNotIn('B2B Test Co', output)

    def test_lead_failure_sends_no_notification(self):
        self.ICP.set_param(LEAD_NOTIFY_PARAM, self.NOTIFY_PARAM_VALUE)
        CrmLead = type(self.env['crm.lead'])
        messages_before = self.env['mail.message'].sudo().search([('body', 'ilike', NOTIFY_TITLE)])
        with patch.object(CrmLead, 'create', side_effect=RuntimeError('forced lead failure (test)')), \
                self.assertLogs(FORM_LOGGER, 'ERROR'):
            result = self._post(self._data())
        self.assertTrue(result.get('id'), result)
        self.assertFalse(self._leads())
        messages_after = self.env['mail.message'].sudo().search([('body', 'ilike', NOTIFY_TITLE)])
        self.assertEqual(messages_after, messages_before, 'no notification without a lead')

    def test_rejected_submission_sends_no_notification(self):
        self.ICP.set_param(LEAD_NOTIFY_PARAM, self.NOTIFY_PARAM_VALUE)
        messages_before = self.env['mail.message'].sudo().search([('body', 'ilike', NOTIFY_TITLE)])
        result = self._post(self._data(email_cc='b2b.qa.cc@example.com'))
        self.assertIn('error', result)
        self.assertFalse(self._leads())
        messages_after = self.env['mail.message'].sudo().search([('body', 'ilike', NOTIFY_TITLE)])
        self.assertEqual(messages_after, messages_before)

    def test_posted_files_and_attachment_ids_not_attached(self):
        before = self._mails()
        attachments_before = self.env['ir.attachment'].sudo().search([('res_model', '=', 'mail.mail')])
        with self.assertLogs(FORM_LOGGER, 'WARNING'):
            result = self._post(
                self._data(attachment_ids=str(self.attachment.id), record_name='Injected'),
                files={'Upload': ('qa-fake-upload.txt', b'fake file content', 'text/plain')},
            )
        self.assertTrue(result.get('id'), result)
        mail = self._mails() - before
        self.assertEqual(len(mail), 1)
        self.assertFalse(mail.attachment_ids, 'nothing may be attached to the outgoing mail')
        self.assertNotEqual(mail.record_name, 'Injected')
        attachments_after = self.env['ir.attachment'].sudo().search([('res_model', '=', 'mail.mail')])
        self.assertEqual(attachments_after, attachments_before, 'the uploaded file must not be stored')
        self.assertFalse(self.env['ir.attachment'].sudo().search([('name', '=', 'qa-fake-upload.txt')]))
        # The lead is still created and does not list the technical fields.
        lead = self._leads()
        self.assertEqual(len(lead), 1)
        self.assertNotIn('Injected', str(lead.description))

    def test_injected_cc_rejected_no_mail_no_lead(self):
        before = self._mails()
        result = self._post(self._data(email_cc='b2b.qa.cc@example.com'))
        self.assertIn('error', result)
        self.assertFalse(self._mails() - before)
        self.assertFalse(self._leads())
        self.assertEqual(self.send.call_count, 0)

    def test_tampered_email_to_never_reaches_recipient(self):
        # The page signs an EMPTY email_to; any other value breaks Odoo's signature check.
        before = self._mails()
        leads_before = self.env['crm.lead'].sudo().with_context(active_test=False).search([])
        result = self._post(self._data(email_to='b2b.qa.attacker@example.com'))
        self.assertIn('error', result)
        self.assertFalse(result.get('id'), result)
        self.assertFalse(self._mails() - before, 'no new mail.mail')
        self.assertFalse(self._leads())
        leads_after = self.env['crm.lead'].sudo().with_context(active_test=False).search([])
        self.assertEqual(leads_after, leads_before, 'no new lead at all')
        self.assertEqual(self.send.call_count, 0)
        self.assertFalse(self.env['mail.mail'].sudo().search([('email_to', 'ilike', 'b2b.qa.attacker')]))

    def test_signed_email_to_still_overwritten(self):
        # Even a correctly signed recipient (e.g. one set on the form in the editor) never wins:
        # on B2B KSA the recipients only come from the system parameter.
        attacker = 'b2b.qa.attacker@example.com'
        signature = hmac(self.env(su=True), 'website_form_signature', attacker)
        before = self._mails()
        result = self._post(self._data(email_to=attacker, website_form_signature=signature))
        self.assertTrue(result.get('id'), result)
        mail = self._mails() - before
        self.assertEqual(len(mail), 1)
        self.assertEqual(mail.email_to, DEST_EMAIL_TO)
        self.assertFalse(mail.email_cc)
        self.assertEqual(len(self._leads()), 1)

    def test_phone_prefix_only_not_stored(self):
        # Odoo's form widget pre-fills an empty tel input with "+966" (geoip).
        self.assertTrue(self._post(self._data(Phone='+966')).get('id'))
        lead = self._leads()
        self.assertEqual(len(lead), 1)
        self.assertFalse(lead.phone)
        self.assertNotIn('Phone:', str(lead.description))
        self._n += 1
        self.assertTrue(self._post(self._data(Phone=' +966500000000 ')).get('id'))
        lead = self._leads()
        self.assertEqual(len(lead), 1)
        self.assertEqual(lead.phone, '+966500000000')
        self.assertIn('Phone: +966500000000', str(lead.description))

    def test_other_website_no_lead_values_untouched(self):
        before = self._mails()
        raw_from = ' QA Tester <B2B.KSA.QA+%s@Example.com> ' % self._n
        result = self._post(self._data(subject='QA other website subject', email_from=raw_from),
                            host=self.OTHER_HOST)
        self.assertTrue(result.get('id'), result)
        mail = self._mails() - before
        self.assertEqual(len(mail), 1)
        self.assertEqual(mail.subject, 'QA other website subject', 'KSA subject rules applied elsewhere')
        self.assertNotIn('b2b.ksa.dest', mail.email_to or '')
        self.assertEqual(mail.reply_to, raw_from, 'KSA e-mail normalisation applied elsewhere')
        self.assertFalse(self._leads(), 'a lead was created from another website')

    def test_pages_rendered_on_b2b_ksa_only(self):
        response = self.url_open('/home', headers={'Host': self.B2B_HOST})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.text.count('wks wks-header'), 1, 'header exactly once')
        self.assertEqual(response.text.count('wks wks-footer'), 1, 'footer exactly once')
        self.assertIn('wks-p-home', response.text)
        root = self.url_open('/', headers={'Host': self.B2B_HOST})
        self.assertEqual(root.status_code, 200)
        self.assertIn('wks-p-home', root.text, '"/" serves the home page')
        for path in ('/', '/home', '/products', '/industries/aviation'):
            other = self.url_open(path, headers={'Host': self.OTHER_HOST})
            self.assertNotIn('wks-header', other.text, path)
            self.assertNotIn('wks-p-', other.text, path)


# ------------------------------------------------------------------------------ 1.0.1 migration

MIGRATION_101 = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                             'migrations', '17.0.1.0.1', 'post-migrate.py')
MIGRATION_LOGGER = 'wks_ksa_b2b_post_migrate_101'
# One image per reset page that only exists since 1.0.1 (the 1.0.0 arch had a placeholder there).
SASO_PAGES = (
    'page_industry_transportation', 'page_industry_facilities', 'page_industry_industrial',
    'page_sector_aviation', 'page_sector_hajj_umrah', 'page_sector_airports',
    'page_sector_ground_transportation', 'page_sector_maritime', 'page_sector_facilities_management',
    'page_sector_restaurants', 'page_sector_hotels', 'page_sector_spas', 'page_sector_sports',
    'page_sector_defense', 'page_sector_industrial_facilities', 'page_science',
)
MIGRATED_MARKERS = {
    'page_home': ('client-sgs.webp', 'client-kaust.webp', 'founder-luisa-javier.webp', SASO_CERT_NO),
    'page_press': ('press-arab-news-esg-leadership.webp', 'press-lideres-mexicanos-369.webp'),
    'page_about': ('founder-luisa-javier.webp', 'founder-sandra-medina.webp'),
    'page_certifications': ('seal-circle-green.webp" alt="" width="76"',),
}
# The SASO certificate number (1.0.1) is the marker of /science and the 15 industry/sector pages.
MIGRATED_MARKERS.update({name: (SASO_CERT_NO,) for name in SASO_PAGES})
OLD_PLACEHOLDERS = ('wks-ref-label', '[Article image pending]', 'press-placeholder-molecules.jpg',
                    'team-luisa-javier.jpg', 'team-sandra-medina.jpg')
# 1.0.0 text of the certificate lines (design brackets).
OLD_SASO = ('<b class="wks-regs-v">[to confirm]</b>', '[Certificate number', 'to confirm with Operations')
IMG_PATH_RE = re.compile(r'/wayakit_website_ksa_b2b/static/src/img/[A-Za-z0-9_.\-]+')


def _load_migration_101():
    spec = importlib.util.spec_from_file_location(MIGRATION_LOGGER, MIGRATION_101)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@tagged('post_install', '-at_install')
class TestKsaB2bMigration101(TransactionCase):
    """migrations/17.0.1.0.1/post-migrate.py: reset_arch('hard') on the 4 pages whose placeholders
    became real images and on the 16 pages that got the SASO number (20 views), nothing else."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.migration = _load_migration_101()
        cls.page_views = {name: cls.env.ref('%s.%s' % (MODULE, name)) for name in MIGRATED_MARKERS}

    def _arch_db(self, view):
        self.env.flush_all()
        self.env.cr.execute("SELECT arch_db FROM ir_ui_view WHERE id = %s", [view.id])
        return self.env.cr.fetchone()[0]

    def _break(self, name):
        """Put a 1.0.0-like placeholder back in place of the 1.0.1 markers (an editor-style edit)."""
        view = self.page_views[name]
        arch = view.arch
        for marker in MIGRATED_MARKERS[name]:
            arch = arch.replace(marker.split('"')[0], 'press-placeholder-molecules.jpg')
        view.write({'arch': arch})
        self.assertIn('press-placeholder-molecules.jpg', view.arch)
        return view

    def _migrate(self):
        self.env.flush_all()
        self.migration.migrate(self.env.cr, '17.0.1.0.0')
        self.env.invalidate_all()

    def test_migration_declares_the_changed_pages(self):
        self.assertEqual(len(MIGRATED_MARKERS), 20)
        self.assertEqual(set(self.migration.CHANGED_PAGES), set(MIGRATED_MARKERS))
        self.assertEqual(len(self.migration.CHANGED_PAGES), 20, 'duplicate in CHANGED_PAGES')
        # Every page view of the module except /products and /contact.
        pages = _module_records(self.env, 'website.page')
        names = {view.get_external_id()[view.id].split('.', 1)[1] for view in pages.view_id}
        self.assertEqual(names - set(self.migration.CHANGED_PAGES), {'page_products', 'page_contact'})
        for view in self.page_views.values():
            self.assertTrue(view.arch_fs, '%s has no arch_fs: reset_arch("hard") would do nothing' % view.key)

    def test_upgraded_pages_have_the_101_arch(self):
        # The pages are noupdate: on a DB upgraded from 1.0.0 only the migration can bring these in.
        for name, view in self.page_views.items():
            arch = view.arch
            for marker in MIGRATED_MARKERS[name]:
                self.assertIn(marker, arch, '%s: %s missing (migration not run?)' % (name, marker))
            for old in OLD_PLACEHOLDERS + OLD_SASO:
                self.assertNotIn(old, arch, '%s still has %s' % (name, old))
        self.assertNotIn('[SGS]', self.page_views['page_home'].arch)
        self.assertIn('Product Conformity Certificate (COC) No. %s' % SASO_CERT_NO, self.page_views['page_science'].arch)

    def _add_translated_copy(self, view, lang='fr_BE'):
        """A translated copy of the current (broken) arch, as editor edits in another language leave."""
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE ir_ui_view SET arch_db = arch_db || jsonb_build_object(%s, arch_db->'en_US') WHERE id = %s",
            [lang, view.id])
        self.assertIn(lang, self._arch_db(view))

    def test_migration_restores_pages_in_every_language(self):
        for name in MIGRATED_MARKERS:
            self._break(name)
        home = self.page_views['page_home']
        self._add_translated_copy(home)
        products = self.env.ref('%s.page_products' % MODULE)
        products.write({'arch': products.arch.replace('wks-p-products', 'wks-p-products qa-editor-edit', 1)})
        self.assertIn('qa-editor-edit', products.arch)

        with self.assertLogs(MIGRATION_LOGGER, 'INFO') as logs:
            self._migrate()
        self.assertIn('20 page views reset to the 1.0.1 arch', '\n'.join(logs.output))

        for name, view in self.page_views.items():
            for lang, arch in self._arch_db(view).items():
                self.assertNotIn('press-placeholder-molecules.jpg', arch, '%s [%s]' % (name, lang))
                for marker in MIGRATED_MARKERS[name]:
                    self.assertIn(marker, arch, '%s [%s]' % (name, lang))
            self.assertFalse(view.arch_updated, name)
        self.assertIn('qa-editor-edit', products.arch, 'a page outside the 1.0.1 list was reset')
        # Still bound to B2B KSA (reset_arch keeps website_id / key).
        b2b = self.env['website']._wk_b2b_ksa_get_website()
        for view in self.page_views.values():
            self.assertEqual(view.website_id, b2b)

    def test_migration_restores_saso_number_over_the_100_text(self):
        # The real 1.0.0 content: "Certificate No. [to confirm]" and the /science bracket line.
        old_science = '[Certificate number — to confirm with Operations]'
        science_line = 'Product Conformity Certificate (COC) No. %s · Technical Regulation for Detergents.' % SASO_CERT_NO
        for name in ('page_home',) + SASO_PAGES:
            view = self.page_views[name]
            if name == 'page_science':
                arch = view.arch.replace(science_line, old_science)
            else:
                arch = view.arch.replace(SASO_CERT_NO, '[to confirm]')
            self.assertNotEqual(arch, view.arch, name)
            view.write({'arch': arch})
            self.assertNotIn(SASO_CERT_NO, view.arch, name)
        self._migrate()
        for name in ('page_home',) + SASO_PAGES:
            arch = self.page_views[name].arch
            self.assertEqual(arch.count(SASO_CERT_NO), 1, name)
            for old in OLD_SASO:
                self.assertNotIn(old, arch, '%s still has %s' % (name, old))
            self.assertFalse(self.page_views[name].arch_updated, name)
        self.assertIn(science_line, self.page_views['page_science'].arch)

    def test_migration_keeps_only_the_en_us_arch(self):
        # post-migrate.py says it keeps only en_US ("UPDATE ir_ui_view SET arch_db = {'en_US': ...}").
        home = self._break('page_home')
        self._add_translated_copy(home)
        self._migrate()
        self.assertEqual(list(self._arch_db(home)), ['en_US'],
                         'translated copies survive: the raw UPDATE runs before the ORM flushes reset_arch')

    def test_migration_is_idempotent(self):
        self._migrate()
        first = {name: view.arch for name, view in self.page_views.items()}
        self._migrate()
        self.assertEqual({name: view.arch for name, view in self.page_views.items()}, first)

    def test_missing_view_is_skipped_with_a_warning(self):
        self._break('page_home')
        self._break('page_about')
        self.env['ir.model.data'].search([('module', '=', MODULE), ('name', '=', 'page_about')]).unlink()
        with self.assertLogs(MIGRATION_LOGGER, 'INFO') as logs:
            self._migrate()
        output = '\n'.join(logs.output)
        self.assertIn('view page_about not found, not reset', output)
        self.assertIn('19 page views reset to the 1.0.1 arch', output)
        self.assertIn('client-sgs.webp', self.page_views['page_home'].arch)
        self.assertIn('press-placeholder-molecules.jpg', self.page_views['page_about'].arch,
                      'a view whose xmlid is gone must not be touched')

    def test_no_view_at_all_does_nothing(self):
        self.env['ir.model.data'].search([('module', '=', MODULE), ('name', 'in', list(MIGRATED_MARKERS))]).unlink()
        with self.assertLogs(MIGRATION_LOGGER, 'WARNING') as logs:
            self._migrate()
        self.assertEqual(len(logs.output), 20)
        self.assertNotIn('reset to the 1.0.1 arch', '\n'.join(logs.output))


@tagged('post_install', '-at_install')
class TestKsaB2bPagesHttp(HttpCase):
    """The pages changed in 1.0.1, rendered on B2B KSA: real images, SASO number, no placeholder, no 404."""
    B2B_HOST = 'b2b-ksa-pages-qa.example.com'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.b2b = cls.env['website']._wk_b2b_ksa_get_website()
        cls.b2b.domain = 'https://' + cls.B2B_HOST
        cls.env.registry.clear_cache()

    def _get(self, path):
        response = self.url_open(path, headers={'Host': self.B2B_HOST})
        self.assertEqual(response.status_code, 200, path)
        self.assertIn('wks-p-', response.text, '%s not served by B2B KSA' % path)
        return response.text

    def test_saso_number_rendered(self):
        # /home, /science and every industry/sector page show the real certificate number.
        paths = ['/home', '/science'] + sorted(u for u in EXPECTED_URLS if u.startswith('/industries/'))
        self.assertEqual(len(paths), 17)
        for path in paths:
            html = self._get(path)
            self.assertEqual(html.count(SASO_CERT_NO), 1, path)
            self.assertNotIn('to confirm]', html, path)
            self.assertNotIn('[Certificate number', html, path)
        self.assertRegex(self._get('/home'),
                         r'Certificate No\.</span>\s*<b class="wks-regs-v">%s</b>' % re.escape(SASO_CERT_NO))
        self.assertIn('Product Conformity Certificate (COC) No. %s · Technical Regulation for Detergents.'
                      % SASO_CERT_NO, self._get('/science'))
        # Pages outside the list do not carry it (nothing invented elsewhere).
        for path in ('/products', '/contact', '/about'):
            self.assertNotIn(SASO_CERT_NO, self._get(path), path)

    def test_pages_show_real_images_and_no_placeholder(self):
        expected = {
            '/home': ['client-%s.webp' % c for c in ('sgs', 'swissport', 'saudia', 'petco', 'kaust')]
                     + ['founder-luisa-javier.webp', 'founder-sandra-medina.webp'] + list(SEAL_FILES),
            '/press': ['press-arab-news-esg-leadership.webp', 'press-revista-contacto-uniandes.webp'],
            '/about': ['founder-luisa-javier.webp', 'founder-sandra-medina.webp'],
            '/certifications': list(SEAL_FILES),
        }
        checked = set()
        for path, files in expected.items():
            html = self._get(path)
            for file in files:
                self.assertIn('/wayakit_website_ksa_b2b/static/src/img/' + file, html, path)
            for old in OLD_PLACEHOLDERS + OLD_SEAL_FILES + SEAL_FILES_103 + COMPANIES_GONE + ('[SGS]', '[KAUST]'):
                self.assertNotIn(old, html, '%s still shows %s' % (path, old))
            checked |= set(IMG_PATH_RE.findall(html))
        self.assertGreater(len(checked), 30)
        for url in sorted(checked):
            response = self.url_open(url, headers={'Host': self.B2B_HOST})
            self.assertEqual(response.status_code, 200, url)
            self.assertTrue(response.headers.get('Content-Type', '').startswith('image/'), url)

    def test_certifications_102_rendered(self):
        # 1.0.2: 6 hero rings + 6 tier cards with the renamed seals, no companies section, the value
        # section followed directly by the night CTA band.
        html = self._get('/certifications')
        for file in SEAL_FILES:
            self.assertEqual(html.count('/wayakit_website_ksa_b2b/static/src/img/' + file), 2, file)
        for gone in OLD_SEAL_FILES + SEAL_FILES_103 + COMPANIES_GONE:
            self.assertNotIn(gone, html)
        self.assertRegex(html, re.compile(r'wks-certifications-value-grid">(?:(?!<section).)*</section>\s*'
                                          r'<section class="wks-section wks-night wks-certifications-cta-band">', re.S),
                         'value section is not followed by the CTA band')
        home = self._get('/home')
        for file in SEAL_FILES:
            self.assertEqual(home.count('/wayakit_website_ksa_b2b/static/src/img/' + file), 1, file)
        for gone in OLD_SEAL_FILES + SEAL_FILES_103:
            self.assertNotIn(gone, home)

    def test_old_seal_urls_are_gone(self):
        # The old names must not be served any more (a stale cached copy is the only way to see them):
        # neither the 1.0.1 names nor (1.0.4) the 1.0.2-1.0.3 PNGs. The WebP seals are served.
        for file in OLD_SEAL_FILES + SEAL_FILES_103:
            response = self.url_open('/wayakit_website_ksa_b2b/static/src/img/' + file, headers={'Host': self.B2B_HOST})
            self.assertEqual(response.status_code, 404, file)
        for file in SEAL_FILES:
            response = self.url_open('/wayakit_website_ksa_b2b/static/src/img/' + file, headers={'Host': self.B2B_HOST})
            self.assertEqual(response.status_code, 200, file)
            self.assertEqual(response.headers.get('Content-Type'), 'image/webp', file)

    @staticmethod
    def _links(html, start, end):
        """[(href, class, text)] of the <a> between the first `start` and the next `end` in html."""
        i = html.index(start) + len(start)
        block = html[i:html.index(end, i)]
        out = []
        for attrs, text in re.findall(r'<a\b([^>]*)>([^<]*)</a>', block):
            href = re.search(r'href="([^"]*)"', attrs)
            cls = re.search(r'class="([^"]*)"', attrs)
            out.append((href and href.group(1), (cls.group(1) if cls else '').split(), html_lib.unescape(text)))
        return out

    def test_science_label_103_rendered(self):
        # Header menu and footer: "Science & proof" then "Certifications", on every page; the old
        # label nowhere (header, footer, page body, <title>, meta tags).
        menu_labels = [('/products', 'Products'), ('/science', SCIENCE_LABEL),
                       ('/certifications', 'Certifications'), ('/about', 'About us'), ('/contact', 'Contact')]
        footer_labels = [('/products', 'Products'), ('/science', SCIENCE_LABEL),
                         ('/certifications', 'Certifications'), ('/press', 'Press'), ('/about', 'About us'),
                         ('/jobs', 'Work with us')]  # 1.0.5: careers page (website_hr_recruitment)
        for path in sorted(EXPECTED_URLS):
            html = self._get(path)
            self.assertFalse(OLD_SCIENCE_LABEL_RE.findall(html), '%s still shows the old label' % path)
            menu = [link for link in self._links(html, 'id="wks-menu"', '</ul>') if 'wks-menu-link' in link[1]]
            self.assertEqual([(href, text) for href, _cls, text in menu], menu_labels, '%s: header menu' % path)
            for href, cls, _text in menu:
                self.assertEqual('is-active' in cls, href == path, '%s: is-active on %s' % (path, href))
            footer = self._links(html, '<div class="wks-footer-title">Company</div>', '</div>')
            self.assertEqual([(href, text) for href, _cls, text in footer], footer_labels, '%s: footer' % path)
            if path != '/science':
                self.assertEqual(len(SCIENCE_LABEL_RE.findall(html)), 2, '%s: header + footer only' % path)
        science = self._get('/science')
        self.assertRegex(science, r'<title>Science (?:&|&amp;) proof · WAYAKIT Saudi Arabia</title>')
        self.assertRegex(science, r'<div class="wks-eyebrow">SCIENCE (?:&|&amp;) PROOF</div>')
        self.assertNotRegex(science, r'SCIENCE (?:&|&amp;) CERTIFICATIONS')
        # /certifications keeps its own title and page.
        self.assertIn('<title>Certifications · WAYAKIT Saudi Arabia</title>', self._get('/certifications'))


# ------------------------------------------------------------------------------ 1.0.2 migration

MIGRATION_102 = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                             'migrations', '17.0.1.0.2', 'post-migrate.py')
MIGRATION_102_LOGGER = 'wks_ksa_b2b_post_migrate_102'
PAGES_102 = ('page_home', 'page_certifications')
# The 1.0.1 companies section, put back as an editor-style edit before the night CTA band.
COMPANIES_101 = ('<section class="wks-bg-white wks-certifications-companies"><div class="wks-container">'
                 '<div class="wks-eyebrow wks-eyebrow--muted">CERTIFIED COMPANIES</div>'
                 '<div class="wks-certifications-logos"><div class="wks-certifications-logo">[Logo]</div></div>'
                 '</div></section>')
CTA_BAND = '<section class="wks-section wks-night wks-certifications-cta-band">'


def _load_migration_102():
    spec = importlib.util.spec_from_file_location(MIGRATION_102_LOGGER, MIGRATION_102)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@tagged('post_install', '-at_install')
class TestKsaB2bMigration102(TransactionCase):
    """migrations/17.0.1.0.2/post-migrate.py: reset_arch('hard') on page_home and page_certifications
    only (renamed seals, "CERTIFIED COMPANIES" removed); every other page keeps its editor edits."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.migration = _load_migration_102()
        cls.page_views = {name: cls.env.ref('%s.%s' % (MODULE, name)) for name in PAGES_102}

    def _arch_db(self, view):
        self.env.flush_all()
        self.env.cr.execute("SELECT arch_db FROM ir_ui_view WHERE id = %s", [view.id])
        return self.env.cr.fetchone()[0]

    def _put_back_101(self, name):
        """The 1.0.1 content of the page: old seal names (and the companies section on /certifications)."""
        view = self.page_views[name]
        arch = view.arch
        for new, old in zip(SEAL_FILES, OLD_SEAL_FILES):
            arch = arch.replace(new, old)
        if name == 'page_certifications':
            self.assertEqual(arch.count(CTA_BAND), 1)
            arch = arch.replace(CTA_BAND, COMPANIES_101 + CTA_BAND)
        view.write({'arch': arch})
        self.assertIn(OLD_SEAL_FILES[0], view.arch)
        self.assertTrue(view.arch_updated)
        return view

    def _assert_102(self, name, arch):
        self.assertEqual(arch.count('seal-circle-'), 6 if name == 'page_home' else 12, name)
        for gone in OLD_SEAL_FILES + COMPANIES_GONE:
            self.assertNotIn(gone, arch, '%s still has %s' % (name, gone))

    def _add_translated_copy(self, view, lang='fr_BE'):
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE ir_ui_view SET arch_db = arch_db || jsonb_build_object(%s, arch_db->'en_US') WHERE id = %s",
            [lang, view.id])
        self.assertIn(lang, self._arch_db(view))

    def _migrate(self):
        self.env.flush_all()
        self.migration.migrate(self.env.cr, '17.0.1.0.1')
        self.env.invalidate_all()

    def test_migration_declares_only_home_and_certifications(self):
        self.assertEqual(tuple(self.migration.CHANGED_PAGES), PAGES_102)
        for name, view in self.page_views.items():
            self.assertEqual(view.arch_fs, '%s/views/%s.xml' % (MODULE, name),
                             'reset_arch("hard") re-reads arch_fs: it must be this page\'s file')

    def test_upgraded_pages_have_the_102_arch(self):
        # On this DB (upgraded from 1.0.1) only the migration can have brought these in (noupdate pages).
        for name, view in self.page_views.items():
            self._assert_102(name, view.arch)
            self.assertFalse(view.arch_updated, name)

    def test_migration_restores_both_pages_and_nothing_else(self):
        for name in PAGES_102:
            self._put_back_101(name)
            self._add_translated_copy(self.page_views[name])
        others = {}
        for name in ('page_press', 'page_products', 'page_about'):
            view = self.env.ref('%s.%s' % (MODULE, name))
            view.write({'arch': view.arch.replace('wks-p-', 'qa-editor-edit wks-p-', 1)})
            self.assertIn('qa-editor-edit', view.arch, name)
            others[name] = view

        with self.assertLogs(MIGRATION_102_LOGGER, 'INFO') as logs:
            self._migrate()
        self.assertIn('2 page views reset to the 1.0.2 arch', '\n'.join(logs.output))

        for name, view in self.page_views.items():
            arch_db = self._arch_db(view)
            self.assertEqual(list(arch_db), ['en_US'], '%s: translated copy survived' % name)
            self._assert_102(name, arch_db['en_US'])
            self._assert_102(name, view.arch)
            self.assertFalse(view.arch_updated, name)
        for name, view in others.items():
            self.assertIn('qa-editor-edit', view.arch, '%s was reset by 1.0.2' % name)
        b2b = self.env['website']._wk_b2b_ksa_get_website()
        for view in self.page_views.values():
            self.assertEqual(view.website_id, b2b)

    def test_migration_is_idempotent(self):
        self._migrate()
        first = {name: view.arch for name, view in self.page_views.items()}
        self._migrate()
        self.assertEqual({name: view.arch for name, view in self.page_views.items()}, first)

    def test_missing_view_is_skipped_with_a_warning(self):
        self._put_back_101('page_home')
        self._put_back_101('page_certifications')
        self.env['ir.model.data'].search([('module', '=', MODULE), ('name', '=', 'page_certifications')]).unlink()
        with self.assertLogs(MIGRATION_102_LOGGER, 'INFO') as logs:
            self._migrate()
        output = '\n'.join(logs.output)
        self.assertIn('view page_certifications not found, not reset', output)
        self.assertIn('1 page views reset to the 1.0.2 arch', output)
        self._assert_102('page_home', self.page_views['page_home'].arch)
        self.assertIn('CERTIFIED COMPANIES', self.page_views['page_certifications'].arch,
                      'a view whose xmlid is gone must not be touched')

    def test_view_without_arch_fs_is_skipped_with_a_warning(self):
        home = self._put_back_101('page_home')
        self._add_translated_copy(home)
        home.arch_fs = False
        with self.assertLogs(MIGRATION_102_LOGGER, 'INFO') as logs:
            self._migrate()
        output = '\n'.join(logs.output)
        self.assertIn('has no arch_fs, not reset', output)
        self.assertIn('1 page views reset to the 1.0.2 arch', output)
        self.assertIn(OLD_SEAL_FILES[0], home.arch, 'view without arch_fs must not be touched')
        self.assertIn('fr_BE', self._arch_db(home), 'its translations must not be stripped')
        self._assert_102('page_certifications', self.page_views['page_certifications'].arch)

    def test_no_view_at_all_does_nothing(self):
        self.env['ir.model.data'].search([('module', '=', MODULE), ('name', 'in', list(PAGES_102))]).unlink()
        with self.assertLogs(MIGRATION_102_LOGGER, 'WARNING') as logs:
            self._migrate()
        self.assertEqual(len(logs.output), 2)
        self.assertNotIn('reset to the 1.0.2 arch', '\n'.join(logs.output))


# ------------------------------------------------------------------------------ 1.0.3 migration

MIGRATION_103 = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                             'migrations', '17.0.1.0.3', 'post-migrate.py')
MIGRATION_103_LOGGER = 'wks_ksa_b2b_post_migrate_103'
SCIENCE_VIEW_NAME = 'WAYAKIT B2B KSA · Science & proof'
SCIENCE_META_TITLE = 'Science & proof · WAYAKIT Saudi Arabia'
OLD_SCIENCE_VIEW_NAME = 'WAYAKIT B2B KSA · Science & certifications'
OLD_SCIENCE_META_TITLE = 'Science & certifications · WAYAKIT Saudi Arabia'
SCIENCE_EYEBROW = '<div class="wks-eyebrow">SCIENCE &amp; PROOF</div>'
OLD_SCIENCE_EYEBROW = '<div class="wks-eyebrow">SCIENCE &amp; CERTIFICATIONS</div>'


def _load_migration_103():
    spec = importlib.util.spec_from_file_location(MIGRATION_103_LOGGER, MIGRATION_103)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@tagged('post_install', '-at_install')
class TestKsaB2bMigration103(TransactionCase):
    """migrations/17.0.1.0.3/post-migrate.py: writes the "Science & proof" view name and meta title on the
    noupdate /science records and reset_arch('hard') on page_science only; every other page keeps its edits."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.migration = _load_migration_103()
        cls.view = cls.env.ref('%s.page_science' % MODULE)
        cls.page = cls.env.ref('%s.page_science_page' % MODULE)

    def _arch_db(self, view):
        self.env.flush_all()
        self.env.cr.execute("SELECT arch_db FROM ir_ui_view WHERE id = %s", [view.id])
        return self.env.cr.fetchone()[0]

    def _meta_title_db(self):
        self.env.flush_all()
        self.env.cr.execute("SELECT website_meta_title FROM ir_ui_view WHERE id = %s", [self.view.id])
        return self.env.cr.fetchone()[0]

    def _put_back_102(self, meta_title=OLD_SCIENCE_META_TITLE):
        """The 1.0.2 state of /science: old eyebrow (as an editor edit), view name and meta title."""
        arch = self.view.arch
        self.assertEqual(arch.count(SCIENCE_EYEBROW), 1)
        self.view.write({'arch': arch.replace(SCIENCE_EYEBROW, OLD_SCIENCE_EYEBROW), 'name': OLD_SCIENCE_VIEW_NAME})
        self.page.with_context(lang='en_US').write({'website_meta_title': meta_title})
        self.assertIn(OLD_SCIENCE_EYEBROW, self.view.arch)
        self.assertTrue(self.view.arch_updated)
        self.assertEqual(self.page.name, OLD_SCIENCE_VIEW_NAME)
        self.assertEqual(self.page.website_meta_title, meta_title)

    def _add_translated_copy(self, view, lang='fr_BE'):
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE ir_ui_view SET arch_db = arch_db || jsonb_build_object(%s, arch_db->'en_US') WHERE id = %s",
            [lang, view.id])
        self.assertIn(lang, self._arch_db(view))

    def _migrate(self):
        self.env.flush_all()
        self.migration.migrate(self.env.cr, '17.0.1.0.2')
        self.env.invalidate_all()

    def _assert_103(self):
        self.assertEqual(self.view.name, SCIENCE_VIEW_NAME)
        self.assertEqual(self.page.name, SCIENCE_VIEW_NAME)
        self.assertEqual(self.page.website_meta_title, SCIENCE_META_TITLE)
        self.assertEqual(self._meta_title_db()['en_US'], SCIENCE_META_TITLE)
        self.assertIn(SCIENCE_EYEBROW, self.view.arch)
        self.assertNotIn(OLD_SCIENCE_EYEBROW, self.view.arch)
        self.assertFalse(OLD_SCIENCE_LABEL_RE.findall(self.view.arch))
        self.assertFalse(self.view.arch_updated)
        # Same record, same URL, same key, still published and bound to B2B KSA.
        self.assertEqual(self.page.url, '/science')
        self.assertEqual(self.view.key, '%s.page_science' % MODULE, 'view key changed (page.write on name?)')
        self.assertTrue(self.page.is_published)
        b2b = self.env['website']._wk_b2b_ksa_get_website()
        self.assertEqual(self.view.website_id, b2b)
        self.assertEqual(self.page.website_id, b2b)

    def test_migration_declares_only_science(self):
        self.assertEqual(tuple(self.migration.CHANGED_PAGES), ('page_science',))
        self.assertEqual(self.view.arch_fs, '%s/views/page_science.xml' % MODULE)
        self.assertEqual(self.page.view_id, self.view)
        self.assertEqual(self.migration.SCIENCE_VIEW_NAME, SCIENCE_VIEW_NAME)
        self.assertEqual(self.migration.SCIENCE_META_TITLE, SCIENCE_META_TITLE)

    def test_upgraded_db_has_the_103_values(self):
        # On this DB (upgraded from 1.0.2) only the migration can have brought these in (noupdate records).
        self._assert_103()
        self.assertEqual(list(self._arch_db(self.view)), ['en_US'])

    def test_migration_renames_and_resets_science_only(self):
        self._put_back_102()
        self._add_translated_copy(self.view)
        others = {}
        for name in ('page_certifications', 'page_home', 'page_products'):
            view = self.env.ref('%s.%s' % (MODULE, name))
            view.write({'arch': view.arch.replace('wks-p-', 'qa-editor-edit wks-p-', 1)})
            others[name] = (view, view.name, view.website_meta_title)
        with self.assertLogs(MIGRATION_103_LOGGER, 'INFO') as logs:
            self._migrate()
        output = '\n'.join(logs.output)
        self.assertIn('1 page views reset to the 1.0.3 arch', output)
        self.assertFalse([line for line in logs.output if line.startswith(('WARNING', 'ERROR'))], output)
        self._assert_103()
        self.assertEqual(list(self._arch_db(self.view)), ['en_US'], 'translated copy survived')
        for name, (view, view_name, title) in others.items():
            self.assertIn('qa-editor-edit', view.arch, '%s was reset by 1.0.3' % name)
            self.assertEqual((view.name, view.website_meta_title), (view_name, title), name)
        self.assertEqual(others['page_certifications'][0].website_meta_title, 'Certifications · WAYAKIT Saudi Arabia')

    def test_custom_meta_title_replaced_with_a_warning(self):
        # A title set by hand in the SEO dialog is overwritten (like the arch), but logged.
        self._put_back_102(meta_title='QA custom title (fake)')
        with self.assertLogs(MIGRATION_103_LOGGER, 'INFO') as logs:
            self._migrate()
        warnings = [line for line in logs.output if line.startswith('WARNING')]
        self.assertEqual(len(warnings), 1, logs.output)
        self.assertIn("'QA custom title (fake)' replaced", warnings[0])
        self._assert_103()

    def test_migration_is_idempotent(self):
        self._put_back_102()
        self._migrate()
        first = (self.view.arch, self.view.name, self.page.website_meta_title)
        with self.assertLogs(MIGRATION_103_LOGGER, 'INFO') as logs:
            self._migrate()
        self.assertFalse([line for line in logs.output if line.startswith('WARNING')], logs.output)
        self.assertEqual((self.view.arch, self.view.name, self.page.website_meta_title), first)
        self._assert_103()

    def test_missing_view_xmlid_is_skipped_with_a_warning(self):
        self._put_back_102()
        self.env['ir.model.data'].search([('module', '=', MODULE), ('name', '=', 'page_science')]).unlink()
        with self.assertLogs(MIGRATION_103_LOGGER, 'INFO') as logs:
            self._migrate()
        output = '\n'.join(logs.output)
        self.assertIn('view page_science not found, not renamed', output)
        self.assertIn('view page_science not found, not reset', output)
        self.assertNotIn('reset to the 1.0.3 arch', output)
        self.assertIn(OLD_SCIENCE_EYEBROW, self.view.arch, 'a view whose xmlid is gone must not be reset')
        self.assertEqual(self.view.name, OLD_SCIENCE_VIEW_NAME)
        # The page record still has its xmlid: its meta title is written.
        self.assertEqual(self.page.website_meta_title, SCIENCE_META_TITLE)

    def test_missing_page_xmlid_is_skipped_with_a_warning(self):
        self._put_back_102()
        self.env['ir.model.data'].search([('module', '=', MODULE), ('name', '=', 'page_science_page')]).unlink()
        with self.assertLogs(MIGRATION_103_LOGGER, 'INFO') as logs:
            self._migrate()
        output = '\n'.join(logs.output)
        self.assertIn('page page_science_page not found, meta title not set', output)
        self.assertIn('1 page views reset to the 1.0.3 arch', output)
        self.assertEqual(self.page.website_meta_title, OLD_SCIENCE_META_TITLE)
        self.assertEqual(self.view.name, SCIENCE_VIEW_NAME)
        self.assertIn(SCIENCE_EYEBROW, self.view.arch)

    def test_view_without_arch_fs_is_skipped_with_a_warning(self):
        self._put_back_102()
        self._add_translated_copy(self.view)
        self.view.arch_fs = False
        with self.assertLogs(MIGRATION_103_LOGGER, 'INFO') as logs:
            self._migrate()
        output = '\n'.join(logs.output)
        self.assertIn('has no arch_fs, not reset', output)
        self.assertNotIn('reset to the 1.0.3 arch', output)
        self.assertIn(OLD_SCIENCE_EYEBROW, self.view.arch, 'view without arch_fs must not be touched')
        self.assertIn('fr_BE', self._arch_db(self.view), 'its translations must not be stripped')
        # Name and meta title are still written (they do not need the file).
        self.assertEqual(self.view.name, SCIENCE_VIEW_NAME)
        self.assertEqual(self.page.website_meta_title, SCIENCE_META_TITLE)

    def test_no_record_at_all_does_nothing(self):
        self.env['ir.model.data'].search([('module', '=', MODULE),
                                          ('name', 'in', ['page_science', 'page_science_page'])]).unlink()
        with self.assertLogs(MIGRATION_103_LOGGER, 'WARNING') as logs:
            self._migrate()
        self.assertEqual(len(logs.output), 3, logs.output)
        self.assertNotIn('reset to the 1.0.3 arch', '\n'.join(logs.output))

    def test_layout_view_has_the_new_label(self):
        # layout.xml is not noupdate: -u alone brings the new label (no migration needed).
        layout = self.env.ref(LAYOUT_XMLID)
        self.assertEqual(layout.arch.count('Science &amp; proof</a>'), 2, 'header + footer')
        self.assertFalse(OLD_SCIENCE_LABEL_RE.findall(layout.arch))


# ------------------------------------------------------------------------------ 1.0.4 migration (WebP)

MIGRATION_104 = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                             'migrations', '17.0.1.0.4', 'post-migrate.py')
MIGRATION_104_LOGGER = 'wks_ksa_b2b_post_migrate_104'
# Every page view of the module: each one shows at least one picture, all of them became .webp.
PAGES_104 = (
    'page_home', 'page_products', 'page_science', 'page_certifications', 'page_about', 'page_contact',
    'page_press', 'page_industry_transportation', 'page_industry_facilities', 'page_industry_industrial',
    'page_sector_aviation', 'page_sector_hajj_umrah', 'page_sector_airports', 'page_sector_ground_transportation',
    'page_sector_maritime', 'page_sector_facilities_management', 'page_sector_restaurants', 'page_sector_hotels',
    'page_sector_spas', 'page_sector_sports', 'page_sector_defense', 'page_sector_industrial_facilities',
)
# Kept as PNG: stored as the website favicon (Odoo turns it into an .ico), WebP not guaranteed there.
KEPT_RASTER = ('favicon-wayakit.png',)
IMG_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'static', 'src', 'img')
MODULE_IMG_RE = re.compile(r'(/wayakit_website_ksa_b2b/static/src/img/)([A-Za-z0-9_\-]+)\.(webp|jpe?g|png)')
# 1.0.3 extensions: photos were JPEG, icons/seals/logos/portraits/client logos PNG.
PHOTO_PREFIXES = ('hero-', 'sector-', 'lab-', 'market-', 'press-', 'about-')


def _load_migration_104():
    spec = importlib.util.spec_from_file_location(MIGRATION_104_LOGGER, MIGRATION_104)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _arch_103(arch):
    """The 1.0.3 arch of a page: every module .webp path back to its .jpg / .png."""
    def back(match):
        if match.group(3) != 'webp':
            return match.group(0)
        ext = '.jpg' if match.group(2).startswith(PHOTO_PREFIXES) else '.png'
        return match.group(1) + match.group(2) + ext
    return MODULE_IMG_RE.sub(back, arch)


def _old_raster_paths(text):
    """Module picture paths in `text` that are not .webp (the kept favicon excepted)."""
    return sorted({m.group(0) for m in MODULE_IMG_RE.finditer(text)
                   if m.group(3) != 'webp' and '%s.%s' % (m.group(2), m.group(3)) not in KEPT_RASTER})


@tagged('post_install', '-at_install')
class TestKsaB2bMigration104(TransactionCase):
    """migrations/17.0.1.0.4/post-migrate.py: reset_arch('hard') on the 22 page views (every picture
    path became .webp), translated copies dropped, views without xmlid / arch_fs skipped and logged."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.migration = _load_migration_104()
        cls.page_views = {name: cls.env.ref('%s.%s' % (MODULE, name)) for name in PAGES_104}

    def _arch_db(self, view):
        self.env.flush_all()
        self.env.cr.execute("SELECT arch_db FROM ir_ui_view WHERE id = %s", [view.id])
        return self.env.cr.fetchone()[0]

    def _put_back_103(self, name):
        """The 1.0.3 content of the page (.jpg/.png paths), as a noupdate page keeps it on -u."""
        view = self.page_views[name]
        view.write({'arch': _arch_103(view.arch)})
        self.assertTrue(_old_raster_paths(view.arch), name)
        self.assertTrue(view.arch_updated)
        return view

    def _assert_104(self, name, arch):
        self.assertFalse(_old_raster_paths(arch), '%s still has %s' % (name, _old_raster_paths(arch)[:3]))
        self.assertIn('.webp', arch, name)

    def _add_translated_copy(self, view, lang='fr_BE'):
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE ir_ui_view SET arch_db = arch_db || jsonb_build_object(%s, arch_db->'en_US') WHERE id = %s",
            [lang, view.id])
        self.assertIn(lang, self._arch_db(view))

    def _migrate(self):
        self.env.flush_all()
        self.migration.migrate(self.env.cr, '17.0.1.0.3')
        self.env.invalidate_all()

    def test_migration_declares_every_page_view(self):
        self.assertEqual(len(self.migration.CHANGED_PAGES), 22)
        self.assertEqual(len(set(self.migration.CHANGED_PAGES)), 22, 'duplicate in CHANGED_PAGES')
        self.assertEqual(set(self.migration.CHANGED_PAGES), set(PAGES_104))
        pages = _module_records(self.env, 'website.page')
        names = {view.get_external_id()[view.id].split('.', 1)[1] for view in pages.view_id}
        self.assertEqual(names, set(PAGES_104), 'every page view of the module, nothing else')
        for name, view in self.page_views.items():
            self.assertEqual(view.arch_fs, '%s/views/%s.xml' % (MODULE, name),
                             'reset_arch("hard") re-reads arch_fs: it must be this page\'s file')

    def test_upgraded_pages_have_the_104_arch(self):
        # On this DB (upgraded from 1.0.3) only the migration can have brought these in (noupdate pages).
        for name, view in self.page_views.items():
            self._assert_104(name, view.arch)
            self.assertFalse(view.arch_updated, name)
            self.assertEqual(list(self._arch_db(view)), ['en_US'], name)
        # layout.xml (not noupdate) got the WebP logos and menu icons from -u alone.
        layout = self.env.ref(LAYOUT_XMLID)
        self._assert_104('layout', layout.arch)
        self.assertIn('logo-blue.webp', layout.arch)
        self.assertIn('logo-white.webp', layout.arch)

    def test_migration_restores_every_page_and_nothing_else(self):
        for name in PAGES_104:
            self._put_back_103(name)
        for name in ('page_home', 'page_products', 'page_contact'):
            self._add_translated_copy(self.page_views[name])
        # An editor edit on a page of another website must survive.
        other = self.env['website.page'].search([('view_id.key', 'not like', MODULE + '.%')]).filtered(
            lambda page: page.view_id.arch.count('id="wrap"') == 1)[:1]
        if other:
            other.view_id.write({'arch': other.view_id.arch.replace('id="wrap"', 'id="wrap" data-qa-editor-edit="1"')})
            self.assertIn('qa-editor-edit', other.view_id.arch)

        with self.assertLogs(MIGRATION_104_LOGGER, 'INFO') as logs:
            self._migrate()
        output = '\n'.join(logs.output)
        self.assertIn('22 page views reset to the 1.0.4 arch', output)
        self.assertFalse([line for line in logs.output if line.startswith(('WARNING', 'ERROR'))], output)

        b2b = self.env['website']._wk_b2b_ksa_get_website()
        for name, view in self.page_views.items():
            arch_db = self._arch_db(view)
            self.assertEqual(list(arch_db), ['en_US'], '%s: translated copy survived' % name)
            self._assert_104(name, arch_db['en_US'])
            self._assert_104(name, view.arch)
            self.assertFalse(view.arch_updated, name)
            self.assertEqual(view.website_id, b2b, name)
        if other:
            self.assertIn('qa-editor-edit', other.view_id.arch, 'a page of another website was reset')

    def test_migration_is_idempotent(self):
        self._migrate()
        first = {name: view.arch for name, view in self.page_views.items()}
        self._migrate()
        self.assertEqual({name: view.arch for name, view in self.page_views.items()}, first)

    def test_missing_view_is_skipped_with_a_warning(self):
        self._put_back_103('page_home')
        self._put_back_103('page_contact')
        self.env['ir.model.data'].search([('module', '=', MODULE), ('name', '=', 'page_contact')]).unlink()
        with self.assertLogs(MIGRATION_104_LOGGER, 'INFO') as logs:
            self._migrate()
        output = '\n'.join(logs.output)
        self.assertIn('view page_contact not found, not reset', output)
        self.assertIn('21 page views reset to the 1.0.4 arch', output)
        self._assert_104('page_home', self.page_views['page_home'].arch)
        self.assertTrue(_old_raster_paths(self.page_views['page_contact'].arch),
                        'a view whose xmlid is gone must not be touched')

    def test_view_without_arch_fs_is_skipped_with_a_warning(self):
        home = self._put_back_103('page_home')
        self._add_translated_copy(home)
        self._put_back_103('page_press')
        home.arch_fs = False
        with self.assertLogs(MIGRATION_104_LOGGER, 'INFO') as logs:
            self._migrate()
        output = '\n'.join(logs.output)
        self.assertIn('has no arch_fs, not reset', output)
        self.assertIn('21 page views reset to the 1.0.4 arch', output)
        self.assertTrue(_old_raster_paths(home.arch), 'view without arch_fs must not be touched')
        self.assertIn('fr_BE', self._arch_db(home), 'its translations must not be stripped')
        self._assert_104('page_press', self.page_views['page_press'].arch)

    def test_no_view_at_all_does_nothing(self):
        self.env['ir.model.data'].search([('module', '=', MODULE), ('name', 'in', list(PAGES_104))]).unlink()
        with self.assertLogs(MIGRATION_104_LOGGER, 'WARNING') as logs:
            self._migrate()
        self.assertEqual(len(logs.output), 22)
        self.assertNotIn('reset to the 1.0.4 arch', '\n'.join(logs.output))


@tagged('post_install', '-at_install')
class TestKsaB2bWebpHttp(HttpCase):
    """1.0.4 as served on B2B KSA: every picture of the 22 pages (and of the page CSS) is a .webp
    answered 200 image/webp, the 1.0.3 .jpg/.png URLs are 404, the favicon is still not WebP."""
    B2B_HOST = 'b2b-ksa-webp-qa.example.com'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.b2b = cls.env['website']._wk_b2b_ksa_get_website()
        cls.b2b.domain = 'https://' + cls.B2B_HOST
        cls.env.registry.clear_cache()

    def _open(self, path):
        return self.url_open(path, headers={'Host': self.B2B_HOST})

    def _css_images(self):
        urls = set()
        css_dir = os.path.join(os.path.dirname(IMG_DIR), 'css')
        for root, _dirs, names in os.walk(css_dir):
            for name in names:
                if name.endswith('.css'):
                    with open(os.path.join(root, name)) as handle:
                        urls |= set(IMG_PATH_RE.findall(handle.read()))
        return urls

    def test_every_page_picture_is_served_as_webp(self):
        seen = set()
        for path in sorted(EXPECTED_URLS):
            response = self._open(path)
            self.assertEqual(response.status_code, 200, path)
            self.assertIn('wks-p-', response.text, '%s not served by B2B KSA' % path)
            self.assertFalse(_old_raster_paths(response.text), '%s: %s' % (path, _old_raster_paths(response.text)))
            urls = set(IMG_PATH_RE.findall(response.text))
            self.assertTrue(urls, path)
            seen |= urls
        css = self._css_images()
        self.assertEqual(len(css), 3, 'about / press / products hero backgrounds')
        seen |= css
        on_disk = {name for name in os.listdir(IMG_DIR) if name.endswith('.webp')}
        self.assertEqual({url.rsplit('/', 1)[1] for url in seen if url.endswith('.webp')}, on_disk,
                         'every .webp of the module is shown on a page and nothing else is referenced')
        for url in sorted(seen):
            response = self._open(url)
            self.assertEqual(response.status_code, 200, url)
            self.assertEqual(response.headers.get('Content-Type'), 'image/webp', url)
            self.assertEqual(response.content[:4] + response.content[8:12], b'RIFFWEBP', url)

    def test_old_jpg_png_urls_are_gone(self):
        # Every 1.0.3 name (each .webp under its old .jpg / .png name) is 404 now.
        checked = 0
        for name in sorted(os.listdir(IMG_DIR)):
            if not name.endswith('.webp'):
                continue
            stem = name[:-len('.webp')]
            old = stem + ('.jpg' if stem.startswith(PHOTO_PREFIXES) else '.png')
            response = self._open('/wayakit_website_ksa_b2b/static/src/img/' + old)
            self.assertEqual(response.status_code, 404, old)
            checked += 1
        self.assertEqual(checked, 75)

    def test_favicon_is_not_webp(self):
        response = self._open('/wayakit_website_ksa_b2b/static/src/img/favicon-wayakit.png')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers.get('Content-Type'), 'image/png')
        html = self._open('/home').text
        icons = re.findall(r'<link[^>]*rel="shortcut icon"[^>]*href="([^"]+)"|<link[^>]*href="([^"]+)"[^>]*rel="shortcut icon"', html)
        hrefs = [a or b for a, b in icons]
        self.assertTrue(hrefs, 'no favicon <link> on /home')
        for href in hrefs:
            self.assertNotIn('.webp', href)
            icon = self._open(href)
            self.assertEqual(icon.status_code, 200, href)
            self.assertNotEqual(icon.headers.get('Content-Type'), 'image/webp', href)
            self.assertNotEqual(icon.content[8:12], b'WEBP', href)
        # No social-share image points to a WebP either (none is declared today).
        self.assertNotRegex(html, r'og:image"[^>]*content="[^"]*/wayakit_website_ksa_b2b/[^"]*\.webp')


# ------------------------------------------------------------------------------ 1.0.5 privacy links

MIGRATION_105 = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                             'migrations', '17.0.1.0.5', 'post-migrate.py')
MIGRATION_105_LOGGER = 'wks_ksa_b2b_post_migrate_105'
PAGES_105 = ('page_home', 'page_contact')
# The WAYAKIT Saudi Arabia store policy (wayakit.sa), chosen by Mafer 2026-12-10.
PRIVACY_URL = 'https://wayakit.sa/en/privacy-policy/page-1969989750'
PRIVACY_A_RE = re.compile(r'<a\b[^>]*href="%s"[^>]*>' % re.escape(PRIVACY_URL))
# Same release, Mafer 2026-12-13: the store Terms of Use, and "Work with us" -> Odoo's /jobs on this site.
TERMS_URL = 'https://wayakit.sa/en/terms-of-use/page-1827816291'
JOBS_URL = '/jobs'
OLD_PRIVACY_RE = re.compile(r'<a href="#">privacy policy</a>', re.I)


def _load_migration_105():
    spec = importlib.util.spec_from_file_location(MIGRATION_105_LOGGER, MIGRATION_105)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _attrs(tag):
    """{name: value} of an HTML/XML start tag."""
    return dict(re.findall(r'\s([\w:-]+)="([^"]*)"', tag))


@tagged('post_install', '-at_install')
class TestKsaB2bMigration105(TransactionCase):
    """migrations/17.0.1.0.5/post-migrate.py: reset_arch('hard') on page_home and page_contact only (the
    consent "privacy policy" link of their form); every other page keeps its editor edits."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.migration = _load_migration_105()
        cls.page_views = {name: cls.env.ref('%s.%s' % (MODULE, name)) for name in PAGES_105}

    def _arch_db(self, view):
        self.env.flush_all()
        self.env.cr.execute("SELECT arch_db FROM ir_ui_view WHERE id = %s", [view.id])
        return self.env.cr.fetchone()[0]

    def _put_back_104(self, name):
        """The 1.0.4 content of the page: the consent link was href="#", as a noupdate page keeps it on -u."""
        view = self.page_views[name]
        arch = PRIVACY_A_RE.sub('<a href="#">', view.arch)
        view.write({'arch': arch})
        self.assertNotIn(PRIVACY_URL, view.arch, name)
        self.assertRegex(view.arch, OLD_PRIVACY_RE)
        self.assertTrue(view.arch_updated)
        return view

    def _assert_105(self, name, arch):
        links = PRIVACY_A_RE.findall(arch)
        self.assertEqual(len(links), 1, '%s: %s privacy links' % (name, len(links)))
        attrs = _attrs(links[0])
        self.assertEqual((attrs.get('target'), attrs.get('rel')), ('_blank', 'noopener'), name)
        self.assertNotRegex(arch, OLD_PRIVACY_RE, name)

    def _add_translated_copy(self, view, lang='fr_BE'):
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE ir_ui_view SET arch_db = arch_db || jsonb_build_object(%s, arch_db->'en_US') WHERE id = %s",
            [lang, view.id])
        self.assertIn(lang, self._arch_db(view))

    def _migrate(self):
        self.env.flush_all()
        self.migration.migrate(self.env.cr, '17.0.1.0.4')
        self.env.invalidate_all()

    def test_migration_declares_only_home_and_contact(self):
        self.assertEqual(tuple(self.migration.CHANGED_PAGES), PAGES_105)
        for name, view in self.page_views.items():
            self.assertEqual(view.arch_fs, '%s/views/%s.xml' % (MODULE, name),
                             'reset_arch("hard") re-reads arch_fs: it must be this page\'s file')

    def test_upgraded_db_has_the_105_links(self):
        # On this DB (upgraded from 1.0.4) only the migration can have brought these in (noupdate pages).
        for name, view in self.page_views.items():
            self._assert_105(name, view.arch)
            self.assertFalse(view.arch_updated, name)
            self.assertEqual(list(self._arch_db(view)), ['en_US'], name)
        # layout.xml (not noupdate) got the footer links from -u alone: privacy, terms, Work with us.
        layout = self.env.ref(LAYOUT_XMLID).arch
        self._assert_105('layout', layout)
        self.assertIn('<a href="%s" target="_blank" rel="noopener">Terms of service</a>' % TERMS_URL, layout)
        self.assertIn('<a href="%s">Work with us</a>' % JOBS_URL, layout)
        self.assertNotIn('href="#"', layout)
        self.assertNotIn('Pending', layout)

    def test_migration_restores_both_pages_and_nothing_else(self):
        for name in PAGES_105:
            self._put_back_104(name)
            self._add_translated_copy(self.page_views[name])
        others = {}
        for name in ('page_press', 'page_products', 'page_about', 'page_certifications'):
            view = self.env.ref('%s.%s' % (MODULE, name))
            view.write({'arch': view.arch.replace('wks-p-', 'qa-editor-edit wks-p-', 1)})
            self.assertIn('qa-editor-edit', view.arch, name)
            others[name] = view

        with self.assertLogs(MIGRATION_105_LOGGER, 'INFO') as logs:
            self._migrate()
        output = '\n'.join(logs.output)
        self.assertIn('2 page views reset to the 1.0.5 arch', output)
        self.assertFalse([line for line in logs.output if line.startswith(('WARNING', 'ERROR'))], output)

        b2b = self.env['website']._wk_b2b_ksa_get_website()
        for name, view in self.page_views.items():
            arch_db = self._arch_db(view)
            self.assertEqual(list(arch_db), ['en_US'], '%s: translated copy survived' % name)
            self._assert_105(name, arch_db['en_US'])
            self._assert_105(name, view.arch)
            self.assertFalse(view.arch_updated, name)
            self.assertEqual(view.website_id, b2b, name)
        for name, view in others.items():
            self.assertIn('qa-editor-edit', view.arch, '%s was reset by 1.0.5' % name)

    def test_migration_is_idempotent(self):
        self._migrate()
        first = {name: view.arch for name, view in self.page_views.items()}
        self._migrate()
        self.assertEqual({name: view.arch for name, view in self.page_views.items()}, first)

    def test_missing_view_is_skipped_with_a_warning(self):
        self._put_back_104('page_home')
        self._put_back_104('page_contact')
        self.env['ir.model.data'].search([('module', '=', MODULE), ('name', '=', 'page_contact')]).unlink()
        with self.assertLogs(MIGRATION_105_LOGGER, 'INFO') as logs:
            self._migrate()
        output = '\n'.join(logs.output)
        self.assertIn('view page_contact not found, not reset', output)
        self.assertIn('1 page views reset to the 1.0.5 arch', output)
        self._assert_105('page_home', self.page_views['page_home'].arch)
        self.assertRegex(self.page_views['page_contact'].arch, OLD_PRIVACY_RE,
                         'a view whose xmlid is gone must not be touched')

    def test_view_without_arch_fs_is_skipped_with_a_warning(self):
        home = self._put_back_104('page_home')
        self._add_translated_copy(home)
        self._put_back_104('page_contact')
        home.arch_fs = False
        with self.assertLogs(MIGRATION_105_LOGGER, 'INFO') as logs:
            self._migrate()
        output = '\n'.join(logs.output)
        self.assertIn('has no arch_fs, not reset', output)
        self.assertIn('1 page views reset to the 1.0.5 arch', output)
        self.assertRegex(home.arch, OLD_PRIVACY_RE, 'view without arch_fs must not be touched')
        self.assertIn('fr_BE', self._arch_db(home), 'its translations must not be stripped')
        self._assert_105('page_contact', self.page_views['page_contact'].arch)

    def test_no_view_at_all_does_nothing(self):
        self.env['ir.model.data'].search([('module', '=', MODULE), ('name', 'in', list(PAGES_105))]).unlink()
        with self.assertLogs(MIGRATION_105_LOGGER, 'WARNING') as logs:
            self._migrate()
        self.assertEqual(len(logs.output), 2)
        self.assertNotIn('reset to the 1.0.5 arch', '\n'.join(logs.output))


@tagged('post_install', '-at_install')
class TestKsaB2bPrivacyHttp(HttpCase):
    """1.0.5 as served on B2B KSA: the footer "Privacy policy" of every page and the consent link of the
    /home and /contact forms open the wayakit.sa policy in a new tab; Terms of service opens the wayakit.sa
    Terms of Use in a new tab; Work with us goes to /jobs on the same site (same tab)."""
    B2B_HOST = 'b2b-ksa-privacy-qa.example.com'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.b2b = cls.env['website']._wk_b2b_ksa_get_website()
        cls.b2b.domain = 'https://' + cls.B2B_HOST
        cls.env.registry.clear_cache()

    def _get(self, path):
        response = self.url_open(path, headers={'Host': self.B2B_HOST})
        self.assertEqual(response.status_code, 200, path)
        self.assertIn('wks-p-', response.text, '%s not served by B2B KSA' % path)
        return response.text

    def test_footer_links_on_every_page(self):
        for path in sorted(EXPECTED_URLS):
            html = self._get(path)
            legal = re.findall(r'<span class="wks-footer-legal">(.*?)</span>', html, re.S)
            self.assertEqual(len(legal), 1, path)
            links = [(_attrs(tag), html_lib.unescape(text)) for tag, text in re.findall(r'(<a\b[^>]*>)([^<]*)</a>', legal[0])]
            self.assertEqual([(a.get('href'), a.get('target'), a.get('rel'), text) for a, text in links], [
                (PRIVACY_URL, '_blank', 'noopener', 'Privacy policy'),
                (TERMS_URL, '_blank', 'noopener', 'Terms of service'),
            ], path)
            self.assertIn('<a href="%s">Work with us</a>' % JOBS_URL, html, path)
            self.assertEqual(html.count(TERMS_URL), 1, path)
            self.assertNotRegex(html, OLD_PRIVACY_RE, path)
            # Footer only, except the two form pages (+ the consent link).
            expected = 2 if path in ('/home', '/contact') else 1
            self.assertEqual(html.count(PRIVACY_URL), expected, path)

    def test_consent_link_in_the_home_and_contact_forms(self):
        for path, ident in (('/home', 'wks-home-privacy'), ('/contact', 'wks-contact-privacy')):
            html = self._get(path)
            labels = re.findall(r'<label class="wks-check[^"]*" for="%s">(.*?)</label>' % ident, html, re.S)
            self.assertEqual(len(labels), 1, path)
            box = re.findall(r'<input\b[^>]*>', labels[0])
            self.assertEqual(len(box), 1, path)
            box = _attrs(box[0])
            self.assertEqual((box.get('id'), box.get('type'), box.get('name'), box.get('value')),
                             (ident, 'checkbox', 'Privacy policy', 'Accepted'), path)
            self.assertIn('required', box, '%s: the consent checkbox must stay required' % path)
            links = re.findall(r'(<a\b[^>]*>)([^<]*)</a>', labels[0])
            self.assertEqual([(_attrs(tag).get('href'), _attrs(tag).get('target'), _attrs(tag).get('rel'), text)
                              for tag, text in links],
                             [(PRIVACY_URL, '_blank', 'noopener', 'privacy policy')], path)
            # The label is inside the B2B KSA mail.mail form.
            form = html.rfind('<form', 0, html.index('for="%s"' % ident))
            self.assertIn('data-model_name="mail.mail"', html[form:html.index('>', form)], path)

    def test_jobs_page_on_b2b_ksa(self):
        # "Work with us" -> /jobs (website_hr_recruitment, not a dependency): 200 on B2B KSA, with this
        # module's header and footer (Odoo's switched off), and no header entry marked active.
        if self.env['ir.module.module'].search([('name', '=', 'website_hr_recruitment')]).state != 'installed':
            self.skipTest('website_hr_recruitment not installed in this DB')
        response = self.url_open(JOBS_URL, headers={'Host': self.B2B_HOST})
        self.assertEqual(response.status_code, 200)
        html = response.text
        self.assertEqual(html.count('id="wks-menu"'), 1, 'B2B KSA header missing')
        self.assertEqual(html.count('class="wks-footer-legal"'), 1, 'B2B KSA footer missing')
        self.assertIn('<a href="%s">Work with us</a>' % JOBS_URL, html)
        self.assertNotRegex(html, r'<header\b[^>]*\bid="top"', "Odoo's own header must stay off")
        self.assertNotIn('is-active', html, 'no header entry may be active on /jobs')
        self.assertIn('o_website_hr_recruitment_jobs_list', html, 'not the website_hr_recruitment page')


# ------------------------------------------------------------------------------ 1.0.6 picture loading

MIGRATION_106 = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                             'migrations', '17.0.1.0.6', 'post-migrate.py')
MIGRATION_106_LOGGER = 'wks_ksa_b2b_post_migrate_106'
# The 3 industry pages did not change in 1.0.6: their editor edits stay.
INDUSTRY_PAGES_106 = ('page_industry_transportation', 'page_industry_facilities', 'page_industry_industrial')
PAGES_106 = tuple(p for p in PAGES_104 if p not in INDUSTRY_PAGES_106)
# CSS hero backgrounds preloaded from the <head>.
PRELOAD_106 = {
    'page_about': 'hero-bg-molecules-light.webp',
    'page_press': 'hero-bg-press.webp',
    'page_products': 'hero-bg-water-molecules.webp',
}
NO_FETCHPRIORITY_106 = ('page_certifications', 'page_contact')
VIEWS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'views')
IMG_TAG_RE = re.compile(r'<img\b[^>]*>')
HEAD_BLOCK_RE = re.compile(r'\s*<t t-set="head">.*?</t>', re.S)


def _load_migration_106():
    spec = importlib.util.spec_from_file_location(MIGRATION_106_LOGGER, MIGRATION_106)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _imgs(text, default=None):
    """[(file, loading, fetchpriority)] of every module <img> of `text`, in order; `default` stands for a
    missing loading attribute (Odoo renders it as "lazy" on the website)."""
    out = []
    for tag in IMG_TAG_RE.findall(text):
        attrs = _attrs(tag)
        src = attrs.get('src', '')
        if MODULE_IMG_RE.match(src):
            out.append((src.rsplit('/', 1)[1], attrs.get('loading', default), attrs.get('fetchpriority')))
    return out


def _file_template(name):
    """Source text of the <template id="name"> of views/<name>.xml (what reset_arch('hard') re-reads)."""
    with open(os.path.join(VIEWS_DIR, name + '.xml')) as handle:
        text = handle.read()
    start = text.index('<template id="%s"' % name)
    return text[start:text.index('</template>', start)]


def _arch_105(arch):
    """The page as 1.0.5 kept it, for this test: no loading / fetchpriority attribute, no head preload."""
    return HEAD_BLOCK_RE.sub('', re.sub(r'\s(?:loading|fetchpriority)="[^"]*"', '', arch))


@tagged('post_install', '-at_install')
class TestKsaB2bMigration106(TransactionCase):
    """migrations/17.0.1.0.6/post-migrate.py: reset_arch('hard') on the 19 page views whose pictures got
    loading/fetchpriority attributes or a hero preload; the 3 industry pages keep their editor edits."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.migration = _load_migration_106()
        cls.page_views = {name: cls.env.ref('%s.%s' % (MODULE, name)) for name in PAGES_106}

    def _arch_db(self, view):
        self.env.flush_all()
        self.env.cr.execute("SELECT arch_db FROM ir_ui_view WHERE id = %s", [view.id])
        return self.env.cr.fetchone()[0]

    def _put_back_105(self, name):
        view = self.page_views[name]
        view.write({'arch': _arch_105(view.arch)})
        self.assertNotEqual(_imgs(view.arch), _imgs(_file_template(name)), name)
        self.assertNotIn('rel="preload"', view.arch, name)
        self.assertTrue(view.arch_updated)
        return view

    def _assert_106(self, name, arch):
        template = _file_template(name)
        self.assertEqual(_imgs(arch), _imgs(template), '%s: pictures/attributes differ from the file' % name)
        if name in PRELOAD_106:
            self.assertEqual(arch.count('rel="preload"'), 1, name)
            self.assertIn('href="/wayakit_website_ksa_b2b/static/src/img/%s"' % PRELOAD_106[name], arch, name)
        else:
            self.assertNotIn('rel="preload"', arch, name)

    def _add_translated_copy(self, view, lang='fr_BE'):
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE ir_ui_view SET arch_db = arch_db || jsonb_build_object(%s, arch_db->'en_US') WHERE id = %s",
            [lang, view.id])
        self.assertIn(lang, self._arch_db(view))

    def _migrate(self):
        self.env.flush_all()
        self.migration.migrate(self.env.cr, '17.0.1.0.5')
        self.env.invalidate_all()

    def test_migration_declares_the_changed_pages(self):
        self.assertEqual(len(self.migration.CHANGED_PAGES), 19)
        self.assertEqual(len(set(self.migration.CHANGED_PAGES)), 19, 'duplicate in CHANGED_PAGES')
        self.assertEqual(set(self.migration.CHANGED_PAGES), set(PAGES_106))
        for name, view in self.page_views.items():
            self.assertEqual(view.arch_fs, '%s/views/%s.xml' % (MODULE, name),
                             'reset_arch("hard") re-reads arch_fs: it must be this page\'s file')

    def test_upgraded_db_has_the_106_arch(self):
        # On this DB (upgraded from 1.0.5) only the migration can have brought these in (noupdate pages).
        for name, view in self.page_views.items():
            self._assert_106(name, view.arch)
            self.assertFalse(view.arch_updated, name)
            self.assertEqual(list(self._arch_db(view)), ['en_US'], name)
        # layout.xml (not noupdate) got the eager logo and e-mail icon from -u alone.
        layout = _imgs(self.env.ref(LAYOUT_XMLID).arch)
        self.assertIn(('logo-blue.webp', 'eager', None), layout)
        self.assertIn(('ico-email.webp', 'eager', None), layout)

    def test_migration_restores_the_19_pages_and_nothing_else(self):
        for name in PAGES_106:
            self._add_translated_copy(self._put_back_105(name))
        others = {}
        for name in INDUSTRY_PAGES_106:
            view = self.env.ref('%s.%s' % (MODULE, name))
            view.write({'arch': view.arch.replace('wks-p-', 'qa-editor-edit wks-p-', 1)})
            self.assertIn('qa-editor-edit', view.arch, name)
            others[name] = view

        with self.assertLogs(MIGRATION_106_LOGGER, 'INFO') as logs:
            self._migrate()
        output = '\n'.join(logs.output)
        self.assertIn('19 page views reset to the 1.0.6 arch', output)
        self.assertFalse([line for line in logs.output if line.startswith(('WARNING', 'ERROR'))], output)

        b2b = self.env['website']._wk_b2b_ksa_get_website()
        for name, view in self.page_views.items():
            arch_db = self._arch_db(view)
            self.assertEqual(list(arch_db), ['en_US'], '%s: translated copy survived' % name)
            self._assert_106(name, arch_db['en_US'])
            self._assert_106(name, view.arch)
            self.assertFalse(view.arch_updated, name)
            self.assertEqual(view.website_id, b2b, name)
        for name, view in others.items():
            self.assertIn('qa-editor-edit', view.arch, '%s was reset by 1.0.6' % name)

    def test_migration_is_idempotent(self):
        self._migrate()
        first = {name: view.arch for name, view in self.page_views.items()}
        self._migrate()
        self.assertEqual({name: view.arch for name, view in self.page_views.items()}, first)

    def test_missing_view_is_skipped_with_a_warning(self):
        self._put_back_105('page_home')
        self._put_back_105('page_contact')
        self.env['ir.model.data'].search([('module', '=', MODULE), ('name', '=', 'page_contact')]).unlink()
        with self.assertLogs(MIGRATION_106_LOGGER, 'INFO') as logs:
            self._migrate()
        output = '\n'.join(logs.output)
        self.assertIn('view page_contact not found, not reset', output)
        self.assertIn('18 page views reset to the 1.0.6 arch', output)
        self._assert_106('page_home', self.page_views['page_home'].arch)
        self.assertNotEqual(_imgs(self.page_views['page_contact'].arch), _imgs(_file_template('page_contact')),
                            'a view whose xmlid is gone must not be touched')

    def test_view_without_arch_fs_is_skipped_with_a_warning(self):
        home = self._put_back_105('page_home')
        self._add_translated_copy(home)
        self._put_back_105('page_products')
        home.arch_fs = False
        with self.assertLogs(MIGRATION_106_LOGGER, 'INFO') as logs:
            self._migrate()
        output = '\n'.join(logs.output)
        self.assertIn('has no arch_fs, not reset', output)
        self.assertIn('18 page views reset to the 1.0.6 arch', output)
        self.assertNotEqual(_imgs(home.arch), _imgs(_file_template('page_home')), 'view without arch_fs must not be touched')
        self.assertIn('fr_BE', self._arch_db(home), 'its translations must not be stripped')
        self._assert_106('page_products', self.page_views['page_products'].arch)

    def test_no_view_at_all_does_nothing(self):
        self.env['ir.model.data'].search([('module', '=', MODULE), ('name', 'in', list(PAGES_106))]).unlink()
        with self.assertLogs(MIGRATION_106_LOGGER, 'WARNING') as logs:
            self._migrate()
        self.assertEqual(len(logs.output), 19)
        self.assertNotIn('reset to the 1.0.6 arch', '\n'.join(logs.output))


@tagged('post_install', '-at_install')
class TestKsaB2bLoadingHttp(HttpCase):
    """1.0.6 as served on B2B KSA: every page's pictures carry the loading attribute of its file (a missing
    one rendered "lazy" by Odoo), the header logo is eager, the CSS hero preloads sit in <head>, and each
    page has at most one high-priority fetch."""
    B2B_HOST = 'b2b-ksa-loading-qa.example.com'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.b2b = cls.env['website']._wk_b2b_ksa_get_website()
        cls.b2b.domain = 'https://' + cls.B2B_HOST
        cls.env.registry.clear_cache()
        pages = _module_records(cls.env, 'website.page')
        cls.urls = {page.view_id.get_external_id()[page.view_id.id].split('.', 1)[1]: page.url for page in pages}

    def _get(self, path):
        response = self.url_open(path, headers={'Host': self.B2B_HOST})
        self.assertEqual(response.status_code, 200, path)
        self.assertIn('wks-p-', response.text, '%s not served by B2B KSA' % path)
        return response.text

    def test_22_pages_mapped(self):
        self.assertEqual(set(self.urls), set(PAGES_104))
        self.assertEqual(set(self.urls.values()), EXPECTED_URLS)

    def test_pictures_served_with_the_file_loading(self):
        for name, url in sorted(self.urls.items()):
            html = self._get(url)
            body = html[html.index('<div id="wrap"'):html.index('<footer')]
            served = _imgs(body)
            self.assertEqual(served, _imgs(_file_template(name), default='lazy'), url)
            self.assertNotIn(None, [loading for _n, loading, _p in served], url)
            header = _imgs(html[:html.index('<div id="wrap"')])
            self.assertIn(('logo-blue.webp', 'eager', None), header, url)
            self.assertIn(('ico-email.webp', 'eager', None), header, url)
            # Industries dropdown icons stay lazy in the HTML (ksa_b2b.js warms them after the load event).
            dropdown = html[html.index('id="wks-dd-menu"'):]
            dropdown = _imgs(dropdown[:dropdown.index('</div>')])
            self.assertTrue(dropdown, url)
            self.assertEqual({loading for _n, loading, _p in dropdown}, {'lazy'}, url)

    def test_preload_in_head_and_one_high_priority_fetch(self):
        for name, url in sorted(self.urls.items()):
            html = self._get(url)
            head, body = html[:html.index('</head>')], html[html.index('</head>'):]
            preloads = re.findall(r'<link\b[^>]*rel="preload"[^>]*as="image"[^>]*>', html)
            self.assertNotIn('rel="preload" as="image"', body, '%s: preload outside <head>' % url)
            if name in PRELOAD_106:
                self.assertEqual(len(preloads), 1, url)
                attrs = _attrs(preloads[0])
                self.assertEqual((attrs.get('type'), attrs.get('fetchpriority'), attrs.get('href')),
                                 ('image/webp', 'high', '/wayakit_website_ksa_b2b/static/src/img/' + PRELOAD_106[name]), url)
                self.assertIn(preloads[0], head, url)
                picture = self.url_open(attrs['href'], headers={'Host': self.B2B_HOST})
                self.assertEqual(picture.status_code, 200, attrs['href'])
                self.assertEqual(picture.headers.get('Content-Type'), 'image/webp', attrs['href'])
            else:
                self.assertEqual(preloads, [], url)
            high = len(re.findall(r'fetchpriority="high"', html))
            self.assertEqual(high, 0 if name in NO_FETCHPRIORITY_106 else 1, url)
