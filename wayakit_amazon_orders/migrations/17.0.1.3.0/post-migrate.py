import logging

from odoo import SUPERUSER_ID, api, fields

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """17.0.1.3.0: automatic invoice + posting are ON by default (decision 2026-12-16).

    - The old switches meant "off until Accounting decides"; any value left from that phase is
      removed so the new default (ON) applies. From now on only "False" turns them off.
    - The automatic invoicing starts at this upgrade: Amazon orders imported before it are NOT
      invoiced by the hourly cron (only by hand, with the "all dates" server action).
    """
    env = api.Environment(cr, SUPERUSER_ID, {})
    icp = env["ir.config_parameter"].sudo()
    for key in ("wayakit_amazon_orders.auto_invoice", "wayakit_amazon_orders.auto_post_invoices"):
        old = icp.get_param(key)
        if old is not False:
            icp.set_param(key, False)  # deletes the parameter
            _logger.info("wayakit_amazon_orders: removed %s (was %r)", key, old)
    now = fields.Datetime.to_string(fields.Datetime.now())
    icp.set_param("wayakit_amazon_orders.auto_invoice_since", now)
    _logger.info("wayakit_amazon_orders: auto_invoice_since reset to %s", now)
