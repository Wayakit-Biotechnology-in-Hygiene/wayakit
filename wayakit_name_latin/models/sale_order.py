# -*- coding: utf-8 -*-
import logging

from odoo import api, fields, models

from . import latin_logic as logic

_logger = logging.getLogger(__name__)


class SaleOrder(models.Model):
    _inherit = "sale.order"

    # Editable from the order: writing here writes the contact, so it counts as a
    # hand correction (res.partner.write) and the scheduled action leaves it alone.
    partner_name_latin = fields.Char(
        related="partner_id.name_latin", readonly=False, string="Customer name (Latin letters)")
    shipping_name_latin = fields.Char(
        related="partner_shipping_id.name_latin", readonly=False,
        string="Delivery contact name (Latin letters)")
    # partner_shipping_id is restricted to account.group_delivery_invoice_address in the
    # form, so the view cannot use it in a modifier: this compute answers "show it?".
    name_latin_show_shipping = fields.Boolean(compute="_compute_name_latin_show_shipping")
    name_latin_print = fields.Char(
        compute="_compute_name_latin_print", string="Name to print (Latin letters)",
        help="What the quotation/order PDF prints: the delivery contact's Latin name, "
             "else the customer's.")

    @api.depends("partner_id", "partner_shipping_id")
    def _compute_name_latin_show_shipping(self):
        for order in self:
            order.name_latin_show_shipping = bool(
                order.partner_shipping_id and order.partner_shipping_id != order.partner_id)

    @api.depends("partner_id.name_latin", "partner_shipping_id.name_latin")
    def _compute_name_latin_print(self):
        for order in self:
            order.name_latin_print = (order.partner_shipping_id.name_latin
                                      or order.partner_id.name_latin or False)

    @api.model
    def _salla_partner(self, backend, buyer):
        """salla_connector's customer/delivery lookup. After it, when either contact has
        an Arabic name and no Latin one, the scheduled action is asked to run soon. Only
        a cron trigger here: the API call never happens inside the order import, and a
        failure here never stops the import."""
        result = super()._salla_partner(backend, buyer)
        try:
            partner, shipping = result[0], result[1]
            if any(logic.has_arabic(p.name) and not p.name_latin
                   for p in (partner | shipping)):
                self.env["res.partner"]._name_latin_trigger()
        except Exception:  # noqa: BLE001
            _logger.warning("wayakit_name_latin: post-import hook failed", exc_info=True)
        return result
