# -*- coding: utf-8 -*-
"""Tests for wayakit_ksa_services_only (needs a real Odoo DB, e.g. cw_test).

Run (throwaway DB only):
  cd odoo-17.0 && ~/miniconda3/envs/odoo17/bin/python odoo-bin -c ../odoo.conf -d cw_test \
      -u wayakit_ksa_services_only --test-enable \
      --test-tags /wayakit_ksa_services_only --stop-after-init

A fresh DB has no "KSA Website" with id 2, so the id constants are patched to
records created here. The HTTP tests point KSA_WEBSITE_ID at the website that
serves the test server (the only website of the DB, no domain set: the test host
belongs to no website, like the staging host).
"""
from unittest.mock import patch

import odoo
from odoo.addons.http_routing.models.ir_http import slug
from odoo.addons.wayakit_ksa_services_only import hooks
from odoo.addons.wayakit_ksa_services_only.models import ir_http as ksa_ir_http
from odoo.exceptions import UserError
from odoo.tests import HttpCase, TransactionCase, tagged

SALLA = 'https://wayakit.sa'


@tagged('post_install', '-at_install')
class TestShopRedirect(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.website = cls.env['website'].get_current_website()
        cls.category = cls.env['product.public.category'].create({'name': 'KSA Test Category'})
        cls.published = cls.env['product.template'].create({
            'name': 'KSA Test Published Product', 'sale_ok': True, 'list_price': 10,
            'is_published': True, 'public_categ_ids': [(6, 0, cls.category.ids)],
        })
        cls.unpublished = cls.env['product.template'].create({
            'name': 'KSA Test Unpublished Product', 'sale_ok': True, 'list_price': 10,
            'is_published': False, 'website_id': cls.website.id,
        })

    def _ksa_on(self, website_id=None):
        self.patch(ksa_ir_http, 'KSA_WEBSITE_ID', website_id or self.website.id)

    def assertSalla(self, url, head=False):
        res = self.url_open(url, allow_redirects=False, head=head)
        self.assertEqual(res.status_code, 301, f"{url}: expected 301, got {res.status_code}")
        self.assertEqual(res.headers.get('Location'), SALLA, url)
        # a bare 301 is cached by browsers forever; the module caps it at one day
        self.assertEqual(res.headers.get('Cache-Control'), 'max-age=86400', url)

    def assertNotSalla(self, url):
        res = self.url_open(url, allow_redirects=False)
        self.assertNotEqual(res.headers.get('Location'), SALLA, url)
        return res

    def shop_urls(self):
        return [
            '/shop',
            '/shop?search=x',
            '/shop/page/2',
            f'/shop/category/{slug(self.category)}',
            f'/shop/category/{slug(self.category)}/page/2',
            self.published.website_url,
            self.unpublished.website_url,
            f'/shop/product/{self.published.id}',
            '/shop/cart',
            '/shop/checkout',
        ]

    def test_01_shop_routes_redirect_to_salla(self):
        self._ksa_on()
        for url in self.shop_urls():
            with self.subTest(url=url):
                self.assertSalla(url)

    def test_02_unpublished_product_is_301_not_404(self):
        """Key case: the record rule would 404 an anonymous visitor."""
        self._ksa_on()
        self.assertTrue(self.unpublished.website_url.startswith('/shop/'))
        self.assertSalla(self.unpublished.website_url)
        self.assertSalla(f'/shop/product/{self.unpublished.id}')

    def test_03_head_requests_redirect_too(self):
        self._ksa_on()
        self.assertSalla('/shop', head=True)
        self.assertSalla(self.published.website_url, head=True)

    def test_04_lang_prefix_redirects(self):
        lang = self.env['res.lang']._activate_lang('ar_001')
        self.website.language_ids |= lang
        self._ksa_on()
        url_code = lang.url_code
        for url in ('/shop', f'/shop/category/{slug(self.category)}',
                    self.unpublished.website_url, '/shop/cart', '/shop/checkout'):
            with self.subTest(url=url):
                self.assertSalla(f'/{url_code}{url}')

    def test_05_other_website_not_redirected(self):
        self._ksa_on(self.website.id + 1000)
        res = self.url_open('/shop', allow_redirects=False)
        self.assertEqual(res.status_code, 200)
        res = self.url_open(self.published.website_url, allow_redirects=False)
        self.assertEqual(res.status_code, 200)
        self.assertIn('KSA Test Published Product', res.text)
        res = self.url_open(f'/shop/category/{slug(self.category)}', allow_redirects=False)
        self.assertEqual(res.status_code, 200)
        # Without the redirect an unpublished product 404s (what test_02 guards against)
        res = self.url_open(self.unpublished.website_url, allow_redirects=False)
        self.assertEqual(res.status_code, 404)

    def test_06_payment_routes_not_redirected(self):
        """An order already paid in the gateway must still land in Odoo."""
        self._ksa_on()
        # /shop/payment/validate is left out: without an order core website_sale
        # raises (ensure_one on an empty sale.order), unrelated to this module.
        for url in ('/shop/payment', '/shop/confirmation', '/shop/address'):
            with self.subTest(url=url):
                self.assertNotSalla(url)

    def test_07_non_shop_pages_not_redirected(self):
        self._ksa_on()
        res = self.assertNotSalla('/')
        self.assertLess(res.status_code, 500)
        self.assertNotSalla('/contactus')

    def _force_website(self, website):
        """What the backend website switcher does: force_website_id in session."""
        self.authenticate(None, None)
        self.session['force_website_id'] = website.id
        odoo.http.root.session_store.save(self.session)

    def test_08_forced_ksa_on_another_websites_host_not_redirected(self):
        """Internal user forced website KSA while browsing a Mexico host: no 301."""
        mexico = self.env['website'].create({'name': 'Mexico Test', 'domain': self.base_url()})
        self._ksa_on()
        self._force_website(self.website)
        for url in ('/shop', self.published.website_url, '/shop/cart', '/shop/checkout'):
            with self.subTest(url=url):
                self.assertNotSalla(url)
        # Proof the session really routes to KSA: only the host check stops the 301
        with patch.object(type(self.env['website']), '_get_current_website_id',
                          lambda *args, **kwargs: False):
            self.assertSalla('/shop')
        # Control: same forced session, host now belongs to the KSA website -> 301
        mexico.domain = False
        self.website.domain = self.base_url()
        self.assertSalla('/shop')
        self.assertSalla(self.unpublished.website_url)

    def test_09_forced_ksa_on_unknown_host_redirected(self):
        """Staging: host of no website, KSA picked with the switcher -> 301."""
        self._ksa_on()
        self._force_website(self.website)
        self.assertSalla('/shop')
        self.assertSalla('/shop/cart')


@tagged('post_install', '-at_install')
class TestPostInitHook(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ar = cls.env['res.lang']._activate_lang('ar_001')

    def _snapshot(self):
        env = self.env
        return {
            'homepages': env['website'].search([]).mapped(lambda w: (w.id, w.homepage_url)),
            'published_products': env['product.template'].search_count([('is_published', '=', True)]),
            'menus': env['website.menu'].search([]).mapped(lambda m: (m.id, m.name, m.url)),
            'pages': env['website.page'].search([]).mapped(lambda p: (p.id, p.is_published)),
        }

    def test_01_hook_on_non_ksa_db_changes_nothing(self):
        website2 = self.env['website'].browse(hooks.KSA_WEBSITE_ID).exists()
        if website2:
            website2.name = 'Not the KSA website'
        self.env['product.template'].create({'name': 'Published', 'is_published': True})
        before = self._snapshot()
        with self.assertLogs('odoo.addons.wayakit_ksa_services_only.hooks', 'WARNING') as logs:
            hooks.post_init_hook(self.env)
        self.assertIn('nothing changed', logs.output[0])
        self.assertEqual(self._snapshot(), before)

    def _appointment_installed(self):
        return bool(self.env['ir.module.module'].search_count(
            [('name', '=', 'website_appointment'), ('state', '=', 'installed')]))

    def _build_ksa_scenario(self):
        """KSA + Mexico websites with the records the hook expects, ids patched."""
        if not self._appointment_installed():
            self.skipTest('website_appointment not installed: the hook raises on purpose')
        Menu, Page = self.env['website.menu'], self.env['website.page']
        company = self.env.company
        ksa = self.env['website'].create({'name': 'KSA Website', 'company_id': company.id})
        mx = self.env['website'].create({'name': 'Mexico Website', 'company_id': company.id})
        (ksa | mx).write({'send_abandoned_cart_email': True})
        s = {'ksa': ksa, 'mx': mx}
        for key, website in (('ksa', ksa), ('mx', mx)):
            s[key + '_shop'] = Menu.create({'name': 'Online Store', 'url': '/shop',
                                           'website_id': website.id, 'parent_id': website.menu_id.id})
            s[key + '_linkedin'] = Menu.create({'name': 'LinkedIn OAuth Callback',
                                               'url': '/linkedin-oauth-callback',
                                               'website_id': website.id,
                                               'parent_id': website.menu_id.id})
            s[key + '_product'] = self.env['product.template'].create({
                'name': f'{key} product', 'is_published': True, 'website_id': website.id})
        s['shared_product'] = self.env['product.template'].create(
            {'name': 'all websites product', 'is_published': True})
        pages = {}
        for url, website in (('/pet-kit', ksa), ('/furniture-care-kit', ksa), ('/kit-pets', ksa),
                             ('/pet-kit', mx)):
            name = url.strip('/')
            pages[(url, website.id)] = Page.create({
                'name': name, 'url': url, 'website_id': website.id, 'is_published': True,
                'type': 'qweb', 'key': f'test_ksa.{name}_{website.id}',
                'arch': f'<t t-name="test_ksa.{name}"><div>{name}</div></t>',
            })
        s['ksa_pages'] = Page.browse([pages[(u, ksa.id)].id
                                      for u in ('/pet-kit', '/furniture-care-kit', '/kit-pets')])
        s['mx_page'] = pages[('/pet-kit', mx.id)]

        self.patch(hooks, 'KSA_WEBSITE_ID', ksa.id)
        self.patch(hooks, 'KSA_COMPANY_ID', company.id)
        self.patch(hooks, 'SHOP_MENU_ID', s['ksa_shop'].id)
        self.patch(hooks, 'LINKEDIN_MENU_ID', s['ksa_linkedin'].id)
        self.patch(hooks, 'KIT_PAGES', {p.id: p.url for p in s['ksa_pages']})
        return s

    def test_02_hook_full_run_touches_only_ksa(self):
        s = self._build_ksa_scenario()
        s['ksa_shop'].with_context(lang='ar_001').name = 'المتجر'
        mx_home = s['mx'].homepage_url

        hooks.post_init_hook(self.env)

        self.assertEqual(s['ksa'].homepage_url, '/appointment')
        self.assertEqual(s['mx'].homepage_url, mx_home)
        # Odoo's abandoned-cart e-mail links to /shop/cart, now a 301 to Salla
        self.assertFalse(s['ksa'].send_abandoned_cart_email)
        self.assertTrue(s['mx'].send_abandoned_cart_email)
        # Shop menu repointed in KSA only; the Arabic label is left for a human
        self.assertEqual((s['ksa_shop'].name, s['ksa_shop'].url), ('Shop', SALLA))
        self.assertEqual(s['ksa_shop'].with_context(lang='ar_001').name, 'المتجر')
        self.assertEqual((s['mx_shop'].name, s['mx_shop'].url), ('Online Store', '/shop'))
        # LinkedIn menu removed in KSA only
        self.assertFalse(s['ksa_linkedin'].exists())
        self.assertTrue(s['mx_linkedin'].exists())
        # Products: only those of the KSA website
        self.assertFalse(s['ksa_product'].is_published)
        self.assertTrue(s['mx_product'].is_published)
        self.assertTrue(s['shared_product'].is_published)
        # Kit pages: only the KSA ones
        self.assertEqual(s['ksa_pages'].mapped('is_published'), [False, False, False])
        self.assertTrue(s['mx_page'].is_published)

    def test_03_guards_skip_mismatched_records(self):
        s = self._build_ksa_scenario()
        s['ksa_shop'].name = 'Store'                      # renamed menu
        s['ksa_linkedin'].url = '/somewhere-else'         # another menu at that id
        s['ksa_pages'][0].url = '/pet-kit-v2'             # page url changed
        with self.assertLogs('odoo.addons.wayakit_ksa_services_only.hooks', 'WARNING') as logs:
            hooks.post_init_hook(self.env)
        self.assertEqual((s['ksa_shop'].name, s['ksa_shop'].url), ('Store', '/shop'))
        self.assertTrue(s['ksa_linkedin'].exists())
        self.assertTrue(s['ksa_pages'][0].is_published)
        self.assertEqual(s['ksa_pages'][1:].mapped('is_published'), [False, False])
        self.assertEqual(len(logs.output), 3, logs.output)

    def test_04_guard_rejects_mexico_record_at_ksa_id(self):
        """If an id points to a Mexico record with the same name/url, skip it."""
        s = self._build_ksa_scenario()
        self.patch(hooks, 'SHOP_MENU_ID', s['mx_shop'].id)
        self.patch(hooks, 'LINKEDIN_MENU_ID', s['mx_linkedin'].id)
        self.patch(hooks, 'KIT_PAGES', {s['mx_page'].id: '/pet-kit'})
        hooks.post_init_hook(self.env)
        self.assertEqual((s['mx_shop'].name, s['mx_shop'].url), ('Online Store', '/shop'))
        self.assertTrue(s['mx_linkedin'].exists())
        self.assertTrue(s['mx_page'].is_published)

    def test_05_linkedin_menu_under_main_menu_not_unlinked(self):
        """unlink() of a main_menu child would also delete Mexico's same-url menus."""
        s = self._build_ksa_scenario()
        s['ksa_linkedin'].parent_id = self.env.ref('website.main_menu')
        hooks.post_init_hook(self.env)
        self.assertTrue(s['ksa_linkedin'].exists())
        self.assertTrue(s['mx_linkedin'].exists())

    def test_06_wrong_company_changes_nothing(self):
        s = self._build_ksa_scenario()
        self.patch(hooks, 'KSA_COMPANY_ID', self.env.company.id + 1000)
        hooks.post_init_hook(self.env)
        self.assertTrue(s['ksa_product'].is_published)
        self.assertEqual(s['ksa_shop'].url, '/shop')
        self.assertTrue(s['ksa_linkedin'].exists())

    def test_07_no_website_appointment_raises_before_any_change(self):
        """Homepage left at /shop would make the KSA root itself 301 to Salla."""
        s = self._build_ksa_scenario()
        home = s['ksa'].homepage_url
        Module = type(self.env['ir.module.module'])
        real_count = Module.search_count

        def search_count(model, domain, *args, **kwargs):
            if ('name', '=', 'website_appointment') in domain:
                return 0
            return real_count(model, domain, *args, **kwargs)

        self.patch(Module, 'search_count', search_count)
        with self.assertRaises(UserError):
            hooks.post_init_hook(self.env)
        self.assertEqual(s['ksa'].homepage_url, home)
        self.assertTrue(s['ksa'].send_abandoned_cart_email)
        self.assertEqual((s['ksa_shop'].name, s['ksa_shop'].url), ('Online Store', '/shop'))
        self.assertTrue(s['ksa_linkedin'].exists())
        self.assertTrue(s['ksa_product'].is_published)
        self.assertEqual(s['ksa_pages'].mapped('is_published'), [True, True, True])
