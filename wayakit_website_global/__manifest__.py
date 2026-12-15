{
    'name': 'Wayakit - Global Website (country selector)',
    'version': '17.0.1.0.1',
    'summary': 'WAYAKIT global landing page: country pop-up (Saudi Arabia / México), '
               'banner, client logos, 6 products with pop-ups, footer MX + KSA',
    'description': """
Ports the approved design "WAYAKIT global, página completa"
(https://claude.ai/artifact/VeacHuM57yXvZE4ZfdBqmJ) to an Odoo website: one page (/wayakit,
also served as "/"), its header, footer, floating WhatsApp menu and the country pop-up.

The website is NOT hardcoded: it is looked up by name. The name comes from the system parameter
wayakit_website_global.website_name (default "WAYAKIT Global"). Company, language and domain are
whatever that website record has, so the page can live in any company / database / domain.
Everything is bound to that website only by website._wkg_bind: other websites are not affected.
No forms, no records of any company are read or written.
""",
    'author': 'Wayakit',
    'website': 'https://wayakit.com',
    'category': 'Website/Website',
    'license': 'LGPL-3',
    'depends': ['website'],
    'data': [
        'views/layout.xml',
        'views/page_home.xml',
        # Last: binds everything above to the configured website.
        'data/website_bind.xml',
    ],
    'assets': {
        'web.assets_frontend': [
            'wayakit_website_global/static/src/css/global.css',
            'wayakit_website_global/static/src/js/wk_global.js',
        ],
    },
    'uninstall_hook': 'uninstall_hook',
    'installable': True,
    'application': False,
}
