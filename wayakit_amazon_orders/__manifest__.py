{
    "name": "Wayakit Amazon Orders",
    "summary": "Tags the sales orders created by the Amazon connector with \"Amazon order\" "
               "and lets Accounting create their invoices in one click (one draft invoice "
               "per order, nothing sent to Amazon, no stock touched).",
    "category": "Sales/Sales",
    "version": "17.0.1.0.0",
    "author": "Wayakit",
    "website": "https://wayakit.com",
    "license": "LGPL-3",
    "depends": ["sale_amazon"],
    "data": [
        "data/crm_tag_data.xml",
        "data/ir_actions_server.xml",
        "views/sale_order_views.xml",
    ],
    "post_init_hook": "post_init_hook",
    "application": False,
    "installable": True,
}
