{
    "name": "Wayakit Shipping Labels",
    "summary": "Salla orders (KSA): print the day's 4x6 labels in batches (Aramex waybill "
               "from Salla + Wayakit order label; KAUST: order label only) and the Letter "
               "Picking Operations, from one 'Shipping Labels' app. No PrintNode: the PDFs "
               "are printed from the browser.",
    "category": "Inventory/Delivery",
    "version": "17.0.1.2.0",
    "author": "Wayakit",
    "website": "https://wayakit.com",
    "license": "LGPL-3",
    "depends": ["salla_connector", "sale_stock", "wayakit_name_latin"],
    "external_dependencies": {"python": ["requests"]},
    "data": [
        "security/ir.model.access.csv",
        "security/label_security.xml",
        "data/ir_sequence.xml",
        "data/ir_cron.xml",
        "report/paperformats.xml",
        "report/order_label.xml",
        "report/picking_letter.xml",
        "views/label_views.xml",
    ],
    "post_init_hook": "post_init_hook",
    "application": True,
    "installable": True,
}
