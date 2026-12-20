{
    "name": "Wayakit Noon Orders",
    "summary": "Noon orders (KSA, entered by hand with the tag \"Noon Order KSA\"): automatic "
               "simplified (B2C) invoice, posted and reported to ZATCA, payment registered in "
               "the \"Noon Payment Gateway\" journal. Switches wayakit_noon_orders.auto_invoice / "
               "auto_post_invoices / auto_register_payment = False turn them off. Never posts on "
               "a staging copy in ZATCA Production mode.",
    "category": "Sales/Sales",
    "version": "17.0.1.0.0",
    "author": "Wayakit",
    "website": "https://wayakit.com",
    "license": "LGPL-3",
    # wayakit_amazon_orders: reuses its generic marketplace invoice / post / pay helpers, the
    # ZATCA staging lock and the wk_payment_alerted flag. l10n_sa_edi: simplified override.
    "depends": ["sale", "l10n_sa_edi", "wayakit_amazon_orders"],
    "data": [
        "data/ir_actions_server.xml",
        "data/ir_cron.xml",
        "views/sale_order_views.xml",
    ],
    "post_init_hook": "post_init_hook",
    "application": False,
    "installable": True,
}
