import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

MODULE = 'wayakit_website_global'
# Pages whose content changed in 1.0.1: each product pop-up links to that product's page on
# wayakit.sa instead of the store's home page.
CHANGED_PAGES = ('page_home',)


def migrate(cr, version):
    """1.0.1: product pop-ups link to each product on wayakit.sa (and bigger client logos, CSS).

    The page is noupdate, so -u keeps the 1.0.0 content: re-read it from its XML file. This
    DISCARDS every website-editor edit made on the global page. Same pattern as
    wayakit_website_ksa_b2b/migrations/17.0.1.0.2.
    """
    env = api.Environment(cr, SUPERUSER_ID, {})
    views = env['ir.ui.view']
    for name in CHANGED_PAGES:
        view = env.ref('%s.%s' % (MODULE, name), raise_if_not_found=False)
        if view:
            views |= view
        else:
            _logger.warning("%s: view %s not found, not reset", MODULE, name)
    # reset_arch('hard') silently skips a view without arch_fs: leave those out.
    missing_fs = views.filtered(lambda v: not v.arch_fs)
    for view in missing_fs:
        _logger.warning("%s: view %s has no arch_fs, not reset", MODULE, view.key)
    views -= missing_fs
    if not views:
        return
    views.reset_arch('hard')
    # reset_arch only writes to the ORM cache: flush BEFORE the UPDATE below, otherwise the
    # invalidate flushes it afterwards and the translated copies come back.
    views.flush_recordset()
    # The page is English only: keep only the file's arch (translated copies would keep the old links).
    cr.execute(
        "UPDATE ir_ui_view SET arch_db = jsonb_build_object('en_US', arch_db->'en_US') WHERE id IN %s",
        [tuple(views.ids)],
    )
    views.invalidate_recordset(['arch_db'])
    env.registry.clear_cache('templates')
    _logger.info("%s: %s page views reset to the 1.0.1 arch", MODULE, len(views))
