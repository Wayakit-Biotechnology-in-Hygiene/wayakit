{
    "name": "Wayakit Latin Names",
    "summary": "Customer names in Latin letters for B2C packing: contacts that come from "
               "Salla with an Arabic name get a Latin spelling generated with the Claude "
               "API; a hand correction always wins.",
    "category": "Sales/Sales",
    "version": "17.0.1.0.0",
    "author": "Wayakit",
    "website": "https://wayakit.com",
    "license": "LGPL-3",
    "depends": ["sale", "salla_connector"],
    "external_dependencies": {"python": ["anthropic"]},
    "data": [
        "data/ir_config_parameter.xml",
        "data/ir_cron.xml",
        "views/res_partner_views.xml",
        "views/sale_order_views.xml",
        "report/sale_report_templates.xml",
    ],
    "application": False,
    "installable": True,
}
