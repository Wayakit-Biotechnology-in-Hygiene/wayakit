{
    "name": "WAYAKIT Repurchase Label",
    "summary": "Salla orders (KSA): a 4x6 label for inside the box with the customer's own "
               "discount code for the next purchase. One code per order, created in Salla by "
               "a scheduled action; printed from 'Shipping Labels' (button 3); a review "
               "extends it; report of the codes used and what they sold.",
    "category": "Inventory/Delivery",
    "version": "17.0.1.0.1",
    "author": "Wayakit",
    "website": "https://wayakit.com",
    "license": "LGPL-3",
    # Brings salla_connector (coupons, reviews), wayakit_name_latin and sale_stock.
    "depends": ["wayakit_shipping_labels"],
    "data": [
        "security/ir.model.access.csv",
        "security/repurchase_security.xml",
        "data/repurchase_category_data.xml",
        "data/repurchase_text_data.xml",
        "data/ir_cron.xml",
        "report/paperformats.xml",
        "report/repurchase_label.xml",
        "views/salla_backend_views.xml",
        "views/repurchase_views.xml",
        "views/label_views.xml",
    ],
    "application": False,
    "installable": True,
}
