# -*- coding: utf-8 -*-
"""Odoo tests of wayakit_website_global: binding to the configured website and rendering.

Run (local TEST DB only, never prod):
  cd odoo-17.0 && ~/miniconda3/envs/odoo17/bin/python odoo-bin -c ../odoo.conf \
      -d wayakit_maintest2 -i wayakit_website_global --test-enable \
      --test-tags /wayakit_website_global --stop-after-init --max-cron-threads=0

Everything runs inside the test transaction and is rolled back.
"""
from odoo.exceptions import UserError
from odoo.tests import HttpCase, TransactionCase, tagged

from odoo.addons.wayakit_website_global.models.website import (
    DEFAULT_WEBSITE_NAME, HOME_URL, LAYOUT_XMLID, WEBSITE_NAME_PARAM,
)


@tagged('post_install', '-at_install')
class TestGlobalBind(TransactionCase):

    def _bound_website(self):
        return self.env.ref(LAYOUT_XMLID).website_id

    def test_bound_to_configured_website(self):
        website = self._bound_website()
        self.assertTrue(website, "layout must be bound to a website after install")
        self.assertEqual(website.name, self.env['website']._wkg_website_name())
        self.assertTrue(self.env.ref(LAYOUT_XMLID).active)
        page = self.env.ref('wayakit_website_global.page_home_page')
        self.assertEqual(page.website_id, website)
        self.assertEqual(page.url, HOME_URL)

    def test_default_name_when_param_empty(self):
        self.env['ir.config_parameter'].sudo().set_param(WEBSITE_NAME_PARAM, '  ')
        self.assertEqual(self.env['website']._wkg_website_name(), DEFAULT_WEBSITE_NAME)

    def test_rebind_follows_param_and_is_idempotent(self):
        other = self.env['website'].create({'name': 'WKG test target'})
        self.env['ir.config_parameter'].sudo().set_param(WEBSITE_NAME_PARAM, 'WKG test target')
        self.env['website']._wkg_bind()
        self.env['website']._wkg_bind()
        layout = self.env.ref(LAYOUT_XMLID)
        self.assertEqual(layout.website_id, other)
        self.assertEqual(self.env.ref('wayakit_website_global.page_home_page').website_id, other)
        self.assertEqual(self.env['ir.ui.view'].with_context(active_test=False).search_count(
            [('key', '=', layout.key)]), 1, "no duplicated header view")

    def test_missing_website_stops_the_bind(self):
        self.env['ir.config_parameter'].sudo().set_param(WEBSITE_NAME_PARAM, 'WKG does not exist')
        # Only "fresh" DBs / test mode create the website; force the non-test path.
        self.patch(type(self.env['website']), 'search_count', lambda self, domain, limit=None: 99)
        from odoo import tools
        self.patch(tools.config, 'options', dict(tools.config.options, test_enable=False))
        with self.assertRaises(UserError):
            self.env['website']._wkg_bind()

    def test_refuses_website_with_b2b_header(self):
        target = self.env['website'].create({'name': 'WKG test b2b'})
        self.env['ir.ui.view'].create({
            'name': 'fake B2B MX layout', 'type': 'qweb', 'website_id': target.id,
            'key': 'wayakit_website_mx_b2b.layout_b2b_mx', 'arch': '<t/>',
        })
        self.env['ir.config_parameter'].sudo().set_param(WEBSITE_NAME_PARAM, 'WKG test b2b')
        with self.assertRaises(UserError):
            self.env['website']._wkg_bind()


@tagged('post_install', '-at_install')
class TestGlobalRender(HttpCase):
    """Real HTTP rendering. Websites are told apart by the Host header (website.domain), the
    request itself goes to the test server on 127.0.0.1 (same as wayakit_website_ksa_b2b)."""
    GLOBAL_HOST = 'wayakit-global-qa.example.com'
    OTHER_HOST = 'other-website-global-qa.example.com'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.site = cls.env.ref(LAYOUT_XMLID).website_id
        cls.site.domain = 'https://' + cls.GLOBAL_HOST
        cls.other = cls.env['website'].create({
            'name': 'QA Other Website global (test)', 'domain': 'https://' + cls.OTHER_HOST,
        })
        cls.env.registry.clear_cache()

    def _get(self, url, host):
        return self.url_open(url, headers={'Host': host})

    def test_page_renders_on_its_website(self):
        res = self._get(HOME_URL, self.GLOBAL_HOST)
        self.assertEqual(res.status_code, 200)
        html = res.text
        for needle in ('wkg-country', 'Choose your country', 'wkg-pm-glass-cleaner',
                       'clients.webp', 'https://mx.wayakit.com', 'https://sa.wayakit.com',
                       'data-wkg-autoopen', 'Aviso de privacidad (MX)',
                       'https://wayakit.sa/en/streak-free-glass-cleaner-for-windows-mirrors-wayakit/p1247460437',
                       'https://wayakit.mx/products/hogar-limpiador-de-vidrios'):
            self.assertIn(needle, html)
        self.assertEqual(html.count('class="wkg wkg-footer"'), 1)
        self.assertEqual(html.count('class="wkg wkg-header"'), 1)
        self.assertEqual(html.count('class="wkg-pm" id='), 6)
        # Odoo's own header/footer are off on this website.
        self.assertNotIn('<header id="top"', html)

    def test_root_serves_the_page(self):
        res = self._get('/', self.GLOBAL_HOST)
        self.assertEqual(res.status_code, 200)
        self.assertIn('wkg-home', res.text)

    def test_other_website_untouched(self):
        self.assertEqual(self._get(HOME_URL, self.OTHER_HOST).status_code, 404)
        self.assertNotIn('wkg-country', self._get('/', self.OTHER_HOST).text)
