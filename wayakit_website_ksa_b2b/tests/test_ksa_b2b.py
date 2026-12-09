# -*- coding: utf-8 -*-
"""Odoo tests of wayakit_website_ksa_b2b: binding to "B2B KSA", the mail.mail form filter and
the /website/form/mail.mail controller path (e-mail + CRM lead).

Run (local TEST DB only, never prod):
  cd odoo-17.0 && ~/miniconda3/envs/odoo17/bin/python odoo-bin -c ../odoo.conf \
      -d wayakit_maintest2 -u wayakit_website_ksa_b2b --test-enable \
      --test-tags /wayakit_website_ksa_b2b --stop-after-init --max-cron-threads=0

Nothing is ever sent: mail.mail.send is patched (and Odoo skips SMTP in test mode anyway),
reCAPTCHA is patched to "human". Every address, name and phone is an obviously fake value.
Everything runs inside the test transaction and is rolled back.
"""
import json
from types import SimpleNamespace
from unittest.mock import patch

from odoo import SUPERUSER_ID
from odoo.exceptions import UserError
from odoo.tests import HttpCase, TransactionCase, tagged
from odoo.tools.misc import hmac

from odoo.addons.wayakit_website_ksa_b2b import uninstall_hook
from odoo.addons.wayakit_website_ksa_b2b.controllers.form import (
    LEAD_TAG_XMLID, LEAD_TEAM_PARAM, WkB2bKsaWebsiteForm,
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
        cls.tag = cls.env.ref(LEAD_TAG_XMLID)
        cls.team = cls.env['crm.team'].create({'name': 'QA KSA team (test)', 'company_id': cls.company.id})
        cls.attachment = cls.env['ir.attachment'].create({'name': 'qa-secret-fake.txt', 'raw': b'fake'})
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
