# -*- coding: utf-8 -*-
"""Turn the KSA website (id 2) into a services-only site on install.

Every id below was checked against production on 2026-12-06. Each step
re-checks its record before writing and only warns when it does not match, so
installing on a fresh or test DB never breaks and never edits the wrong record
(Mexico websites 3 and 5 share these models). The one exception is the
homepage on the real KSA website, see _set_homepage.
"""
import logging

from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

KSA_WEBSITE_ID = 2
KSA_COMPANY_ID = 1
SHOP_MENU_ID = 38
LINKEDIN_MENU_ID = 70
KIT_PAGES = {22: '/pet-kit', 23: '/furniture-care-kit', 33: '/kit-pets'}


def post_init_hook(env):
    env = env(context=dict(env.context, lang='en_US'))
    website = env['website'].browse(KSA_WEBSITE_ID).exists()
    if not (website and website.name == 'KSA Website' and website.company_id.id == KSA_COMPANY_ID):
        _logger.warning("KSA services only: website %s is not 'KSA Website' of company %s, "
                        "nothing changed", KSA_WEBSITE_ID, KSA_COMPANY_ID)
        return
    _set_homepage(website)
    _disable_abandoned_cart_email(website)
    _repoint_shop_menu(env)
    _remove_linkedin_menu(env)
    _unpublish_products(env)
    _unpublish_kit_pages(env)


def _set_homepage(website):
    installed = website.env['ir.module.module'].search_count(
        [('name', '=', 'website_appointment'), ('state', '=', 'installed')])
    if not installed:
        # Not a warning: website index() reroutes / to homepage_url, so a homepage
        # left at /shop would turn the site root itself into a cached 301 to Salla.
        raise UserError("KSA services only: website_appointment is not installed, so the "
                        "KSA homepage cannot move off %s. Install it first." % website.homepage_url)
    website.homepage_url = '/appointment'


def _disable_abandoned_cart_email(website):
    # Odoo's reminder links to /shop/cart?access_token=..., which now goes to Salla.
    website.send_abandoned_cart_email = False


def _repoint_shop_menu(env):
    menu = env['website.menu'].browse(SHOP_MENU_ID).exists()
    if not (menu and menu.website_id.id == KSA_WEBSITE_ID and menu.name == 'Online Store'
            and menu.url in ('https://ksasystem.wayakit.com/shop', '/shop')):
        _logger.warning("KSA services only: menu %s is not the KSA 'Online Store' menu, skipped",
                        SHOP_MENU_ID)
        return
    # Arabic is left for a human: an en_US write keeps an existing ar_001 value.
    _logger.info("KSA services only: menu %s ar_001 name (en_US fallback if none stored): %r, "
                 "review by hand", SHOP_MENU_ID, menu.with_context(lang='ar_001').name)
    menu.write({'name': 'Shop', 'url': 'https://wayakit.sa'})


def _remove_linkedin_menu(env):
    menu = env['website.menu'].browse(LINKEDIN_MENU_ID).exists()
    if not (menu and menu.website_id.id == KSA_WEBSITE_ID
            and menu.url == '/linkedin-oauth-callback'):
        _logger.warning("KSA services only: menu %s is not the KSA LinkedIn callback menu, skipped",
                        LINKEDIN_MENU_ID)
        return
    # website.menu.unlink() also deletes every other website's menu with the same
    # url when the parent is website.main_menu; that would reach Mexico.
    main_menu = env.ref('website.main_menu', raise_if_not_found=False)
    if main_menu and menu.parent_id == main_menu:
        _logger.warning("KSA services only: menu %s hangs from website.main_menu, skipped",
                        LINKEDIN_MENU_ID)
        return
    # Only the menu: the OAuth flow still needs the published page behind it.
    menu.unlink()


def _unpublish_products(env):
    products = env['product.template'].search(
        [('website_id', '=', KSA_WEBSITE_ID), ('is_published', '=', True)])
    _logger.info("KSA services only: unpublishing %s products of website %s",
                 len(products), KSA_WEBSITE_ID)
    products.write({'is_published': False})


def _unpublish_kit_pages(env):
    for page_id, url in KIT_PAGES.items():
        page = env['website.page'].browse(page_id).exists()
        if not (page and page.website_id.id == KSA_WEBSITE_ID and page.url == url):
            _logger.warning("KSA services only: page %s is not KSA %s, skipped", page_id, url)
            continue
        page.is_published = False
