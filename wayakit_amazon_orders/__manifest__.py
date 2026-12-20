{
    "name": "Wayakit Amazon Orders",
    "summary": "Amazon orders (KSA, FBA): tag \"Amazon Order KSA\"; automatic simplified (B2C) "
               "invoice on import, posted and reported to ZATCA, payment registered in the "
               "\"Amazon Payment Gateway\" journal (switches wayakit_amazon_orders.auto_invoice / "
               "auto_post_invoices / auto_register_payment = False turn them off). "
               "Never posts on a staging copy still in ZATCA Production mode. No stock touched, "
               "nothing sent to Amazon.",
    "category": "Sales/Sales",
    "version": "17.0.1.4.0",
    "author": "Wayakit",
    "website": "https://wayakit.com",
    "license": "LGPL-3",
    # l10n_sa_edi: Amazon invoices are forced to ZATCA simplified (B2C); our override of
    # account.move._l10n_sa_is_simplified must load after it. Installed in prod.
    "depends": ["sale_amazon", "l10n_sa_edi"],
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
