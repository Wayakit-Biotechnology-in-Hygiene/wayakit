from odoo import fields


def post_init_hook(env):
    """Start the automatic Noon invoicing from now on: Noon orders created before the install
    are invoiced and paid only by hand, with the "all dates" server action."""
    env["ir.config_parameter"].sudo().set_param(
        "wayakit_noon_orders.auto_invoice_since", fields.Datetime.to_string(fields.Datetime.now()))
