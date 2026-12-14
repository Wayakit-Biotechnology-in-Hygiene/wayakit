{
    "name": "Wayakit Amazon Orders",
    "summary": "Amazon orders (KSA, FBA): tag \"Amazon Order KSA\"; automatic invoice on import "
               "when the system parameter wayakit_amazon_orders.auto_invoice is True (posted "
               "only if wayakit_amazon_orders.auto_post_invoices is True). No stock touched, "
               "nothing sent to Amazon.",
    "category": "Sales/Sales",
    "version": "17.0.1.2.2",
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
