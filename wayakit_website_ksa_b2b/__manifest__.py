{
    'name': 'Wayakit - B2B KSA Website',
    'version': '17.0.1.0.1',
    'summary': 'Pages, header and footer of the "B2B KSA" website (approved design), '
               'DEMO/quotation/question forms sent by e-mail and copied to the CRM',
    'description': """
Ports the approved static design of the B2B Saudi Arabia site to the Odoo website
"B2B KSA" (English): one website.page per page (/home as home, products, science,
certifications, about, contact, press, 3 industry pages and 12 sector pages), the
design's header and footer, and the home / contact forms. Each form submission is sent
by e-mail (mail.mail) to the addresses of the system parameter
wayakit_website_ksa_b2b.form_email_to (never in the page) and copied to a CRM lead of
the website's company, tagged "B2B KSA web".

Everything is bound to "B2B KSA" by website._wk_b2b_ksa_bind (looked up by name, no ids):
other websites of the database (B2B MX, KSA Website) are not affected.
""",
    'author': 'Wayakit',
    'website': 'https://wayakit.com',
    'category': 'Website/Website',
    'license': 'LGPL-3',
    # crm, not website_crm: the forms post to mail.mail and the lead is created in Python.
    'depends': ['website', 'crm'],
    'data': [
        'views/layout.xml',
        'data/crm_data.xml',
        'views/page_home.xml',
        'views/page_products.xml',
        'views/page_science.xml',
        'views/page_certifications.xml',
        'views/page_about.xml',
        'views/page_contact.xml',
        'views/page_press.xml',
        'views/page_industry_transportation.xml',
        'views/page_industry_facilities.xml',
        'views/page_industry_industrial.xml',
        'views/page_sector_aviation.xml',
        'views/page_sector_hajj_umrah.xml',
        'views/page_sector_airports.xml',
        'views/page_sector_ground_transportation.xml',
        'views/page_sector_maritime.xml',
        'views/page_sector_facilities_management.xml',
        'views/page_sector_restaurants.xml',
        'views/page_sector_hotels.xml',
        'views/page_sector_spas.xml',
        'views/page_sector_sports.xml',
        'views/page_sector_defense.xml',
        'views/page_sector_industrial_facilities.xml',
        # Last: binds everything above to the B2B KSA website.
        'data/website_bind.xml',
    ],
    'assets': {
        'web.assets_frontend': [
            'wayakit_website_ksa_b2b/static/src/css/base.css',
            'wayakit_website_ksa_b2b/static/src/css/components.css',
            'wayakit_website_ksa_b2b/static/src/css/pages/home.css',
            'wayakit_website_ksa_b2b/static/src/css/pages/products.css',
            'wayakit_website_ksa_b2b/static/src/css/pages/science.css',
            'wayakit_website_ksa_b2b/static/src/css/pages/certifications.css',
            'wayakit_website_ksa_b2b/static/src/css/pages/about.css',
            'wayakit_website_ksa_b2b/static/src/css/pages/contact.css',
            'wayakit_website_ksa_b2b/static/src/css/pages/press.css',
            'wayakit_website_ksa_b2b/static/src/css/pages/industry.css',
            'wayakit_website_ksa_b2b/static/src/css/pages/sector.css',
            'wayakit_website_ksa_b2b/static/src/js/ksa_b2b.js',
            'wayakit_website_ksa_b2b/static/src/js/pages/home.js',
            'wayakit_website_ksa_b2b/static/src/js/pages/products.js',
            'wayakit_website_ksa_b2b/static/src/js/pages/science.js',
            'wayakit_website_ksa_b2b/static/src/js/pages/certifications.js',
            'wayakit_website_ksa_b2b/static/src/js/pages/about.js',
            'wayakit_website_ksa_b2b/static/src/js/pages/contact.js',
            'wayakit_website_ksa_b2b/static/src/js/pages/press.js',
            'wayakit_website_ksa_b2b/static/src/js/pages/industry.js',
            'wayakit_website_ksa_b2b/static/src/js/pages/sector.js',
        ],
    },
    'uninstall_hook': 'uninstall_hook',
    'installable': True,
    'application': False,
}
