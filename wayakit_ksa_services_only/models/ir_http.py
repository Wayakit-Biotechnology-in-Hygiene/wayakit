# -*- coding: utf-8 -*-
"""301 the old KSA shop URLs to the Salla store.

Done in _pre_dispatch and not by overriding WebsiteSale routes: with the
products unpublished, base ir.http._pre_dispatch already 404s
/shop/<product> on the record rule before any controller runs, and
website_onepage_checkout overrides checkout() without calling super, so a
controller override would depend on MRO order.
"""
from werkzeug.exceptions import abort

from odoo import models
from odoo.http import request

KSA_WEBSITE_ID = 2
SALLA_STORE_URL = 'https://wayakit.sa'

# Exact route strings of addons/website_sale/controllers/main.py (Odoo 17).
# /shop/payment*, /shop/confirmation and /shop/address are left out on purpose:
# an order already paid in the gateway must still land in Odoo.
SHOP_ROUTES = frozenset({
    '/shop',
    '/shop/page/<int:page>',
    '/shop/category/<model("product.public.category"):category>',
    '/shop/category/<model("product.public.category"):category>/page/<int:page>',
    '/shop/<model("product.template"):product>',
    '/shop/product/<model("product.template"):product>',  # pre-v14 product URLs
    '/shop/cart',
    '/shop/checkout',
})


class IrHttp(models.AbstractModel):
    _inherit = 'ir.http'

    @classmethod
    def _pre_dispatch(cls, rule, args):
        # request.website is not set yet here; website_routing is (website _match).
        # The host check comes last so normal traffic never pays for it: it stops
        # an internal user who forced website 2 in the backend from getting a
        # browser-cached 301 on a Mexico host. False = host of no website
        # (staging), where KSA must stay testable.
        if (rule.rule in SHOP_ROUTES
                and request.httprequest.method in ('GET', 'HEAD')
                and getattr(request, 'website_routing', None) == KSA_WEBSITE_ID
                and request.env['website'].sudo()._get_current_website_id(
                    request.httprequest.host, fallback=False) in (False, KSA_WEBSITE_ID)):
            response = request.redirect(SALLA_STORE_URL, code=301, local=False)
            # Browsers cache a bare 301 forever; one day keeps the SEO signal
            # while still letting the shop be reopened.
            response.headers['Cache-Control'] = 'max-age=86400'
            abort(response)
        return super()._pre_dispatch(rule, args)
