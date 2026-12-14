from odoo import fields


def post_init_hook(env):
    """Tag the Amazon orders that already exist, and start the automatic invoicing from now on
    (older orders are invoiced only by hand, with the server action)."""
    env["sale.order"]._wk_backfill_amazon_tag()
    env["ir.config_parameter"].sudo().set_param(
        "wayakit_amazon_orders.auto_invoice_since", fields.Datetime.to_string(fields.Datetime.now())
    )
