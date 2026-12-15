from . import models


def uninstall_hook(env):
    # The page goes away with the module: do not leave "/" of the website rerouted to it
    # (its URL may have been renamed in the UI; Odoo keeps homepage_url in sync with it).
    page = env.ref('wayakit_website_global.page_home_page', raise_if_not_found=False)
    if page and page.website_id and page.website_id.homepage_url == page.url:
        page.website_id.homepage_url = False
