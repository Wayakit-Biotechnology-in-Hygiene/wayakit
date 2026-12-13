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
from odoo.addons.wayakit_ksa_services_only.models import ir_http as ksa_ir_http
from odoo.tests import HttpCase, tagged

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
