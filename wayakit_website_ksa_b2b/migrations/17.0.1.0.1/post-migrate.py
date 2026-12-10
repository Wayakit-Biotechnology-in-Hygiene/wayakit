import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

# The pages whose content changed in 1.0.1: placeholders that became real images (home, press,
# about, certifications) and the SASO certificate number (home, science, every industry/sector page).
CHANGED_PAGES = (
    'page_home',
    'page_press',
    'page_about',
    'page_certifications',
    'page_science',
    'page_industry_transportation',
    'page_industry_facilities',
    'page_industry_industrial',
    'page_sector_aviation',
    'page_sector_hajj_umrah',
    'page_sector_airports',
    'page_sector_ground_transportation',
    'page_sector_maritime',
    'page_sector_facilities_management',
    'page_sector_restaurants',
    'page_sector_hotels',
    'page_sector_spas',
    'page_sector_sports',
    'page_sector_defense',
    'page_sector_industrial_facilities',
)


def migrate(cr, version):
    """1.0.1: client logos, press photos, founder portraits, Environmental Circle seals and the
    SASO certificate number.

    The pages are noupdate, so -u keeps the 1.0.0 content: re-read the views above from their
    XML files. This DISCARDS every website-editor edit made on these pages; /products and
    /contact are not touched. Images that kept their file name (seal-*-circle.png) need
    nothing here: they are static files.
    """
    env = api.Environment(cr, SUPERUSER_ID, {})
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
    # copy would keep the placeholders. The site is English only: keep only the file's arch.
    cr.execute(
        "UPDATE ir_ui_view SET arch_db = jsonb_build_object('en_US', arch_db->'en_US') WHERE id IN %s",
        [tuple(views.ids)],
    )
    views.invalidate_recordset(['arch_db'])
    env.registry.clear_cache('templates')
    _logger.info("wayakit_website_ksa_b2b: %s page views reset to the 1.0.1 arch", len(views))
