import logging

from odoo import _, api, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

TAG_XMLID = "wayakit_amazon_orders.tag_amazon_order"
# Decision 2026-12-16 (Ismail): Amazon orders are invoiced automatically on import, as simplified
# (B2C) invoices, posted and reported to ZATCA. Both switches are ON unless the parameter is set to
# "False" (emergency kill switch, by hand in Settings > Technical > System Parameters).
# "False" → no automatic invoice at all (only the manual server action invoices).
AUTO_INVOICE_PARAM = "wayakit_amazon_orders.auto_invoice"
# "False" → invoices are created but left in draft (nothing reported to ZATCA).
AUTO_POST_PARAM = "wayakit_amazon_orders.auto_post_invoices"
# Set at install: the hourly safety net only invoices Amazon orders created after this moment.
SINCE_PARAM = "wayakit_amazon_orders.auto_invoice_since"


class SaleOrder(models.Model):
    _inherit = "sale.order"

    # ------------------------------------------------------------------
    # "Amazon Order KSA" tag
    # ------------------------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        orders = super().create(vals_list)
        amazon_orders = orders.filtered("amazon_order_ref")
        if amazon_orders:
            # Never let the tag break the hourly Amazon import: the order matters more.
            try:
                with self.env.cr.savepoint():
                    amazon_orders._wk_add_amazon_tag()
            except Exception:
                _logger.exception("Could not tag Amazon orders %s", amazon_orders.mapped("name"))
        return orders

    def _wk_add_amazon_tag(self):
        tag = self.env.ref(TAG_XMLID, raise_if_not_found=False)
        if not tag:
            return self.browse()
        to_tag = self.filtered(lambda o: o.amazon_order_ref and tag not in o.tag_ids)
        if to_tag:
            to_tag.with_context(mail_notrack=True).write({"tag_ids": [(4, tag.id)]})
        return to_tag

    @api.model
    def _wk_backfill_amazon_tag(self):
        """Tag every existing Amazon order. Safe to run again."""
        orders = self.sudo().search([("amazon_order_ref", "!=", False)])
        tagged = orders._wk_add_amazon_tag()
        _logger.info("Amazon tag added to %s orders (%s Amazon orders in total)",
                     len(tagged), len(orders))
        return tagged

    # ------------------------------------------------------------------
    # Automatic invoice (Amazon orders arrive already paid)
    # ------------------------------------------------------------------

    def _prepare_invoice(self):
        vals = super()._prepare_invoice()
        # Amazon order number as invoice reference, so Accounting can match it with Amazon's
        # reports without opening the order.
        if self.amazon_order_ref and not vals.get("ref"):
            vals["ref"] = self.amazon_order_ref
        return vals

    def _wk_amazon_invoiceable(self):
        return self.filtered(
            lambda o: o.amazon_order_ref and o.state == "sale" and o.invoice_status == "to invoice"
        )

    def _wk_amazon_auto_invoice_enabled(self):
        return self.env["ir.config_parameter"].sudo().get_param(AUTO_INVOICE_PARAM) != "False"

    def _wk_amazon_auto_post_enabled(self):
        return self.env["ir.config_parameter"].sudo().get_param(AUTO_POST_PARAM) != "False"

    def _wk_zatca_prod_blocked(self, company):
        """True on a neutralized copy of production (odoo.sh staging) whose company is still in
        ZATCA Production mode: posting there would report to the real ZATCA. Odoo's own
        neutralization switches the mode to Sandbox; this is the second lock in case it did not."""
        if not self.env["ir.config_parameter"].sudo().get_param("database.is_neutralized"):
            return False
        return "l10n_sa_api_mode" in company._fields and company.l10n_sa_api_mode == "prod"

    def _wk_amazon_auto_invoice(self):
        """Create and post one invoice per Amazon order (left in draft if AUTO_POST_PARAM is
        "False", or on a staging copy still in ZATCA Production mode).

        Invoice = what the buyer paid (the connector's order lines: items, shipping, gift wrap,
        promotions); Amazon's commission is not deducted and gets no line. Default sales journal
        and receivable account, like any other customer invoice. Simplified (B2C) for ZATCA: see
        account_move._l10n_sa_is_simplified.

        Never raises and never touches stock or Amazon. Each order has its own savepoint; a
        failure leaves a note on the order and the hourly cron retries it.
        Returns the created invoices.
        """
        auto_post = self._wk_amazon_auto_post_enabled()
        invoices = self.env["account.move"]
        for order in self._wk_amazon_invoiceable():
            try:
                with self.env.cr.savepoint():
                    invoice = order.with_context(
                        mail_notify_force_send=False)._create_invoices(grouped=True)
                    if len(invoice) != 1:
                        raise UserError(_("expected one invoice, got %s") % len(invoice))
            except Exception as e:  # noqa: BLE001
                _logger.warning("Amazon order %s (%s): invoice not created",
                                order.amazon_order_ref, order.name, exc_info=True)
                order._wk_note(_("Amazon: the invoice could not be created automatically (%s). "
                                 "It is retried every hour; or create it by hand.") % str(e)[:300])
                continue
            invoices |= invoice
            if not auto_post:
                continue
            if self._wk_zatca_prod_blocked(invoice.company_id):
                _logger.warning("Amazon order %s (%s): invoice %s left in draft, staging database "
                                "with ZATCA in Production mode", order.amazon_order_ref,
                                order.name, invoice.id)
                order._wk_note(_("Amazon: the invoice was left in draft because this is a copy of "
                                 "production (staging) and ZATCA is still in Production mode. "
                                 "Nothing was reported to ZATCA."))
                continue
            try:
                with self.env.cr.savepoint():
                    invoice.with_context(mail_notify_force_send=False).action_post()
                    if invoice.state != "posted":
                        raise UserError(_("the invoice is still in state %s") % invoice.state)
            except Exception as e:  # noqa: BLE001
                _logger.warning("Amazon order %s (%s): invoice %s not posted",
                                order.amazon_order_ref, order.name, invoice.id, exc_info=True)
                order._wk_note(_("Amazon: the invoice was created but could not be posted, it "
                                 "stays in draft. Fix the cause and post it by hand. Error: %s")
                               % str(e)[:300])
        return invoices

    def _wk_note(self, body):
        try:
            with self.env.cr.savepoint():
                self.message_post(body=body, message_type="comment",
                                  subtype_xmlid="mail.mt_note")
        except Exception:  # noqa: BLE001
            _logger.exception("Could not post a note on %s", self.name)

    @api.model
    def _cron_wk_amazon_invoices(self, limit=50):
        """Safety net: invoice the Amazon orders created after install that are still
        "To invoice" (import hook failed, connector changed, ...)."""
        if not self._wk_amazon_auto_invoice_enabled():
            return
        since = self.env["ir.config_parameter"].sudo().get_param(SINCE_PARAM)
        if not since:
            return
        orders = self.search([
            ("amazon_order_ref", "!=", False),
            ("state", "=", "sale"),
            ("invoice_status", "=", "to invoice"),
            ("create_date", ">=", since),
        ], limit=limit, order="id")
        if orders:
            orders._wk_amazon_auto_invoice()

    @api.model
    def _wk_invoice_all_pending_amazon_orders(self):
        """By hand only (server action): invoice the Amazon orders of ANY date still to invoice,
        i.e. the ones imported before this module existed."""
        orders = self.search([
            ("amazon_order_ref", "!=", False),
            ("state", "=", "sale"),
            ("invoice_status", "=", "to invoice"),
        ], order="id")
        invoices = orders._wk_amazon_auto_invoice()
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Amazon invoices"),
                "message": _("%(n)s invoices created out of %(total)s pending Amazon orders.",
                             n=len(invoices), total=len(orders)),
                "type": "success" if len(invoices) == len(orders) else "warning",
                "sticky": True,
            },
        }
