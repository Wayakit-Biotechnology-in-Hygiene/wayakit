import base64
import logging

from odoo import _, api, models, tools
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

MODULE = 'wayakit_website_global'
# Which website the page lives on is not decided yet (KSA or Mexico company, domain, maybe
# another database): the website is looked up by the name stored in this system parameter.
WEBSITE_NAME_PARAM = MODULE + '.website_name'
DEFAULT_WEBSITE_NAME = 'WAYAKIT Global'
HOME_URL = '/wayakit'
LAYOUT_XMLID = MODULE + '.layout_global'
FAVICON_PATH = MODULE + '/static/src/img/favicon-wayakit.png'
# Header/footer views of the other Wayakit websites. Ours replaces the header and footer
# too: on a website that already has one of these, both would be rendered.
OTHER_LAYOUT_KEYS = (
    'wayakit_website_mx_b2b.layout_b2b_mx',
    'wayakit_website_ksa_b2b.layout_b2b_ksa',
)


class Website(models.Model):
    _inherit = 'website'

    @api.model
    def _wkg_website_name(self):
        name = self.env['ir.config_parameter'].sudo().get_param(WEBSITE_NAME_PARAM) or ''
        return name.strip() or DEFAULT_WEBSITE_NAME

    @api.model
    def _wkg_get_website(self):
        name = self._wkg_website_name()
        websites = self.search([('name', '=', name)])
        if len(websites) == 1:
            return websites
        # Creating the website is only for test / fresh DBs (just the default website).
        # Anywhere else a missing or duplicated name must stop the install/upgrade: binding
        # to a new or wrong website would move the page and header off the real one, and not
        # binding would publish the page on every website.
        if not websites and (tools.config['test_enable'] or self.search_count([]) <= 1):
            vals = {'name': name}
            lang = self.env['res.lang']._lang_get('en_US')
            if lang and lang.active:
                vals.update(language_ids=[(6, 0, lang.ids)], default_lang_id=lang.id)
            _logger.info("%s: website %r not found on a fresh DB, creating it", MODULE, name)
            return self.create(vals)
        raise UserError(_(
            "%(module)s needs exactly one website named %(name)r, found %(count)s. "
            "Create that website by hand (Website > Configuration > Websites), or set the system "
            "parameter %(param)s to the name of the website that must show the global page, "
            "then install / upgrade again.",
            module=MODULE, name=name, count=len(websites), param=WEBSITE_NAME_PARAM,
        ))

    def _wkg_set_favicon(self):
        """Put the WAYAKIT mark as favicon, only while self still has Odoo's default favicon.

        A favicon chosen by hand is never replaced.
        """
        self.ensure_one()
        current = self.with_context(bin_size=False).favicon or b''
        if isinstance(current, str):
            current = current.encode()
        if current != self._default_favicon():
            return False
        with tools.file_open(FAVICON_PATH, 'rb') as f:
            self.favicon = base64.b64encode(f.read())
        return True

    @api.model
    def _wkg_bind(self):
        """Bind the page and website views of this module to the configured website.

        Called from data/website_bind.xml on every install and upgrade, so it must stay
        idempotent. Ids are never hardcoded: the website is looked up by name. Same logic as
        wayakit_website_mx_b2b / wayakit_website_ksa_b2b (see their CLAUDE.md).
        """
        website = self._wkg_get_website()
        Views = self.env['ir.ui.view'].sudo().with_context(active_test=False, no_cow=True)
        other = Views.search([
            ('key', 'in', OTHER_LAYOUT_KEYS),
            ('website_id', '=', website.id),
            ('active', '=', True),
        ], limit=1)
        if other:
            raise UserError(_(
                "%(module)s: website %(name)r already has the header and footer of %(other)s. "
                "The global page needs its own website: set the system parameter %(param)s to "
                "another website name.",
                module=MODULE, name=website.name, other=other.key.split('.')[0],
                param=WEBSITE_NAME_PARAM,
            ))
        data = self.env['ir.model.data'].sudo().search([
            ('module', '=', MODULE),
            ('model', 'in', ('ir.ui.view', 'website.page', 'website.menu')),
        ])
        by_model = {}
        for xmlid in data:
            by_model.setdefault(xmlid.model, []).append(xmlid.res_id)
        # Only frontend (qweb) views: a backend view bound to a website would never apply.
        views = Views.browse(by_model.get('ir.ui.view', [])).exists().filtered(lambda v: v.type == 'qweb')
        pages = self.env['website.page'].sudo().browse(by_model.get('website.page', [])).exists()
        menus = self.env['website.menu'].sudo().browse(by_model.get('website.menu', [])).exists()
        layout = self.env.ref(LAYOUT_XMLID).sudo().with_context(active_test=False, no_cow=True)
        # The layout view is generic only right after the XML created it (first install, or
        # re-created after Odoo COW-moved it): that is when it must be switched on. On a plain
        # upgrade a deliberate archive or homepage change is left as it is.
        first_bind = not layout.website_id
        # After a COW of website.layout, Odoo keeps our layout as an xmlid-less copy (with its
        # active flag) and the upgrade recreates the xmlid one: that is not a first install,
        # so the copy's state wins and homepage_url is left alone.
        stale = Views.search([
            ('key', '=', layout.key),
            ('website_id', '=', website.id),
            ('id', '!=', layout.id),
        ])
        recreated = first_bind and bool(stale)
        stale_active = stale[:1].active

        # website_id first, active afterwards: an inherited view is never active while generic.
        views.filtered(lambda v: v.website_id != website).write({'website_id': website.id})
        # website.page.website_id is related to its view's: normally already done above.
        pages.filtered(lambda p: p.website_id != website).write({'website_id': website.id})
        menus.filtered(lambda m: m.website_id != website).write({'website_id': website.id})

        for view in views.filtered('inherit_id'):
            # If this website has its own copy of the parent (COW), the child must hang from
            # that copy, otherwise Odoo never applies it when rendering this website.
            parents = Views.search([
                ('key', '=', view.inherit_id.key),
                ('website_id', 'in', (False, website.id)),
            ])
            parent = parents.filtered('website_id')[:1] or parents[:1]
            if parent and parent != view.inherit_id:
                view.write({'inherit_id': parent.id})
            # When Odoo COWs the parent it moves our view by copying it (without xmlid) and
            # deleting the original; the upgrade then recreates the xmlid one. Drop such
            # copies or the header would be rendered twice.
            Views.search([
                ('key', '=', view.key),
                ('website_id', '=', website.id),
                ('id', '!=', view.id),
            ]).unlink()
        if first_bind:
            layout.write({'active': stale_active if recreated else True})

        # Two pages with the same URL on one website make Odoo serve either of them.
        clash = self.env['website.page'].sudo().search([
            ('website_id', '=', website.id),
            ('url', 'in', pages.mapped('url')),
            ('id', 'not in', pages.ids),
        ])
        if clash:
            _logger.warning(
                "%s: website %s already has other pages on %s; rename or unpublish them",
                MODULE, website.id, ', '.join(sorted(set(clash.mapped('url')))),
            )

        # "/" serves our page only when nobody chose another homepage for this website.
        if first_bind and not recreated and not website.homepage_url:
            website.homepage_url = HOME_URL
        if first_bind and not recreated:
            website._wkg_set_favicon()
        _logger.info(
            "%s: bound %s views, %s pages, %s menus to website %s (first bind: %s, recreated: %s)",
            MODULE, len(views), len(pages), len(menus), website.id, first_bind, recreated,
        )
        return True
