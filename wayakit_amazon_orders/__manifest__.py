{
    "name": "Wayakit Amazon Orders",
    "summary": "Amazon orders (KSA, FBA): tag \"Amazon Order KSA\" and automatic invoice when "
               "the connector imports the order (posted only if the system parameter says so; "
               "no stock touched, nothing sent to Amazon).",
    "category": "Sales/Sales",
    "version": "17.0.1.1.0",
    "author": "Wayakit",
    "website": "https://wayakit.com",
    "license": "LGPL-3",
    "depends": ["sale_amazon"],
    "data": [
        "data/crm_tag_data.xml",
        "data/ir_actions_server.xml",
        "data/ir_cron.xml",
        "views/sale_order_views.xml",
    ],
    "post_init_hook": "post_init_hook",
    "application": False,
    "installable": True,
}
