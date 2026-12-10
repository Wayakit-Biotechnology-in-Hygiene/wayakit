import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

# The pages whose content changed in 1.0.3: the /science eyebrow "SCIENCE & CERTIFICATIONS"
# became "SCIENCE & PROOF" (the menu showed it next to "Certifications").
CHANGED_PAGES = (
    'page_science',
)

# Values of noupdate records that -u does not rewrite: the view name (also the website.page
# name, via _inherits) and the page's meta title (the browser tab).
SCIENCE_VIEW_NAME = 'WAYAKIT B2B KSA · Science & proof'
SCIENCE_META_TITLE = 'Science & proof · WAYAKIT Saudi Arabia'
OLD_SCIENCE_META_TITLE = 'Science & certifications · WAYAKIT Saudi Arabia'


def _rename_science(env):
    view = env.ref('wayakit_website_ksa_b2b.page_science', raise_if_not_found=False)
    if view:
        view.write({'name': SCIENCE_VIEW_NAME})
    else:
        _logger.warning("wayakit_website_ksa_b2b: view page_science not found, not renamed")
    page = env.ref('wayakit_website_ksa_b2b.page_science_page', raise_if_not_found=False)
    if not page:
        _logger.warning("wayakit_website_ksa_b2b: page page_science_page not found, meta title not set")
        return
    page = page.with_context(lang='en_US')
    if page.website_meta_title not in (OLD_SCIENCE_META_TITLE, SCIENCE_META_TITLE):
        # Set by hand in the SEO dialog: overwritten like the arch below, but leave a trace.
        _logger.warning("wayakit_website_ksa_b2b: /science meta title %r replaced", page.website_meta_title)
    page.write({'website_meta_title': SCIENCE_META_TITLE})


def migrate(cr, version):
    """1.0.3: the /science section is called "Science & proof" (was "Science & certifications").

    The header/footer links live in layout.xml (not noupdate, updated by -u). The page is
    noupdate, so -u keeps the 1.0.2 eyebrow, view name and meta title: write the last two and
    re-read the view from its XML file. This DISCARDS every website-editor edit made on /science.
    """
    env = api.Environment(cr, SUPERUSER_ID, {})
    _rename_science(env)
    views = env['ir.ui.view']
    for name in CHANGED_PAGES:
        view = env.ref('wayakit_website_ksa_b2b.%s' % name, raise_if_not_found=False)
        if view:
            views |= view
        else:
            _logger.warning("wayakit_website_ksa_b2b: view %s not found, not reset", name)
    # reset_arch('hard') silently skips a view without arch_fs: leave those out so the SQL below
    # does not strip their translations and the log counts only what was really reset.
    missing_fs = views.filtered(lambda v: not v.arch_fs)
    for view in missing_fs:
        _logger.warning("wayakit_website_ksa_b2b: view %s has no arch_fs, not reset", view.key)
    views -= missing_fs
    if not views:
        return
    views.reset_arch('hard')
    # reset_arch only writes to the ORM cache; flush it now, otherwise the invalidate below
    # flushes it AFTER the UPDATE and the translated copies come back.
    views.flush_recordset()
    # reset_arch writes en_US and maps the old translations onto the new arch, so a translated
    # copy would keep the old eyebrow. The site is English only: keep only the file's arch.
    cr.execute(
        "UPDATE ir_ui_view SET arch_db = jsonb_build_object('en_US', arch_db->'en_US') WHERE id IN %s",
        [tuple(views.ids)],
    )
    views.invalidate_recordset(['arch_db'])
    env.registry.clear_cache('templates')
    _logger.info("wayakit_website_ksa_b2b: %s page views reset to the 1.0.3 arch", len(views))
