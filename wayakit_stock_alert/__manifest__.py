{
    "name": "Wayakit Low Stock Alert",
    "summary": "KSA: one low stock e-mail and one Odoo activity per working day (Sunday to "
               "Thursday, 8:00 Riyadh) with the products below their reordering rule minimum "
               "that were sold in the last 90 days. Uses the quantity on hand of the whole "
               "warehouse stock, not the forecast. Installed off and without recipients.",
    "category": "Inventory/Inventory",
    "version": "17.0.1.0.0",
    "author": "Wayakit",
    "website": "https://wayakit.com",
    "license": "LGPL-3",
    "depends": ["sale_stock", "mrp"],
    "data": [
        "security/ir.model.access.csv",
        "security/stock_alert_security.xml",
        "views/stock_alert_views.xml",
        "views/stock_alert_email.xml",
        "data/ir_cron.xml",
    ],
    "post_init_hook": "post_init_hook",
    "application": False,
    "installable": True,
}
