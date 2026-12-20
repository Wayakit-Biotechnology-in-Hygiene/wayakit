import logging

from odoo import SUPERUSER_ID, api, fields

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """17.0.1.4.0: payment of Amazon invoices in the "Amazon Payment Gateway" journal (decision
    2026-12-20, Ismail). The hourly cron only pays invoices created from this upgrade on; the ones
    already posted are paid only by hand, with the "register payment ... (all dates)" server action.
    """
    env = api.Environment(cr, SUPERUSER_ID, {})
    now = fields.Datetime.to_string(fields.Datetime.now())
    env["ir.config_parameter"].sudo().set_param("wayakit_amazon_orders.auto_pay_since", now)
    _logger.info("wayakit_amazon_orders: auto_pay_since set to %s", now)
