# Copyright © 2024 Garazd Creation (https://garazd.biz)
# @author: Yurii Razumovskyi (support@garazd.biz)
# @author: Iryna Razumovska (support@garazd.biz)
# License OPL-1 (https://www.odoo.com/documentation/master/legal/licenses.html#odoo-apps).

{
    'name': 'Odoo Cookies Consent Management',
    'version': '20.0.1.0.1',
    'category': 'Website',
    'author': 'Garazd Creation',
    'website': 'https://garazd.biz/odoo-website-tracking',
    'license': 'OPL-1',
    'summary': 'Cookies Consent Management Base',
    'images': ['static/description/banner.png', 'static/description/icon.png'],
    'live_test_url': 'https://garazd.biz/r/FUu',
    'depends': [
        'website',
    ],
    'data': [
        'views/website_views.xml',
        'views/res_config_settings_views.xml',
        'views/website_templates.xml',
    ],
    'assets': {
        'web.assets_frontend': [
            'website_cookies_consent/static/src/js/cookies_consent.js',
        ],
    },
    # --------------------
    # LICENSE RESTRICTIONS
    # --------------------
    # This module is not licensed for standalone sale, distribution, or use.
    #
    # The right to use this module is granted exclusively as an integral part of
    # a complete Odoo solution provided by Garazd Creation. Purchasing or licensing
    # the complete solution is a mandatory condition for any authorized use of this
    # module.
    #
    # Any standalone use, copying, distribution, resale, sublicensing, modification,
    # or inclusion of this module in other solutions without prior written permission
    # from Garazd Creation is strictly prohibited.
    #
    # If you require a different licensing arrangement, please contact Garazd Creation.
    'support': 'support@garazd.biz',
    'application': False,
    'installable': True,
    'auto_install': False,
}
