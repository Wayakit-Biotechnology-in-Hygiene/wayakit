import logging

from odoo import _, api, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

TAG_XMLID = "wayakit_amazon_orders.tag_amazon_order"
AUTO_POST_PARAM = "wayakit_amazon_orders.auto_post_invoices"


class SaleOrder(models.Model):
    _inherit = "sale.order"

    # ------------------------------------------------------------------
    # "Amazon order" tag
    # ------------------------------------------------------------------

    def _wk_amazon_tag(self):
        return self.env.ref(TAG_XMLID, raise_if_not_found=False)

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
                _logger.exception(
                    "Could not add the Amazon order tag to %s", amazon_orders.mapped("name")
                )
        return orders

    def _wk_add_amazon_tag(self):
        tag = self._wk_amazon_tag()
        if not tag:
            return self.browse()
        to_tag = self.filtered(lambda o: o.amazon_order_ref and tag not in o.tag_ids)
        if to_tag:
            # mail_notrack: no chatter noise on hundreds of orders.
            to_tag.with_context(mail_notrack=True).write({"tag_ids": [(4, tag.id)]})
        return to_tag

    @api.model
    def _wk_backfill_amazon_tag(self, notify=False):
        """Tag every existing Amazon order (all companies). Safe to run again."""
        orders = self.with_context(active_test=False).sudo().search(
            [("amazon_order_ref", "!=", False)]
        )
        tagged = orders._wk_add_amazon_tag()
        _logger.info("Amazon order tag added to %s orders (%s Amazon orders in total)",
                     len(tagged), len(orders))
        if notify:
            return self._wk_notification(
                _("Amazon order tag"),
                _("%(new)s orders tagged (%(total)s Amazon orders in total).",
                  new=len(tagged), total=len(orders)),
                "success",
            )
        return tagged

    # ------------------------------------------------------------------
    # One-click invoices
    # ------------------------------------------------------------------

    def _prepare_invoice(self):
        vals = super()._prepare_invoice()
        # The Amazon order number on the invoice, so Accounting can match it with Amazon's
        # reports without opening the order. Only when nobody set a customer reference.
        if self.amazon_order_ref and not vals.get("ref"):
            vals["ref"] = self.amazon_order_ref
        return vals

    def action_wk_create_amazon_invoices(self):
        """Create one invoice per selected Amazon order that is ready to invoice.

        - Only orders with an Amazon reference, confirmed and "To invoice" are touched;
          anything else in the selection is skipped and counted.
        - One invoice per order (grouped=True): never merges two Amazon orders of the same
          buyer into one invoice.
        - Invoices stay in draft unless the system parameter AUTO_POST_PARAM is "True".
        - Each order runs in its own savepoint: one failure does not stop the rest.
        - Nothing is sent to Amazon and no stock move is created: for FBA the connector
          already validated the stock moves when it imported the order.
        """
        candidates = self.filtered(
            lambda o: o.amazon_order_ref and o.state == "sale" and o.invoice_status == "to invoice"
        )
        skipped = len(self) - len(candidates)
        auto_post = self.env["ir.config_parameter"].sudo().get_param(AUTO_POST_PARAM) == "True"

        invoices = self.env["account.move"]
        errors = []
        for order in candidates:
            try:
                with self.env.cr.savepoint():
                    invoice = order._create_invoices(grouped=True)
                    if not invoice:
                        raise UserError(_("No invoice created (check your accounting rights)."))
                    if auto_post:
                        invoice.action_post()
                    invoices |= invoice
            except Exception as exc:  # noqa: BLE001 - report per order, keep going
                _logger.warning("Amazon invoice for %s failed: %s", order.name, exc)
                errors.append("%s: %s" % (order.name, exc))

        for invoice in invoices:
            invoice.message_post(body=_("Created from the Amazon order %(ref)s (one-click action).",
                                        ref=invoice.ref or invoice.invoice_origin))

        lines = [_("%(n)s invoices created (%(state)s).", n=len(invoices),
                   state=_("posted") if auto_post else _("draft"))]
        if skipped:
            lines.append(_("%(n)s selected orders skipped (not Amazon, not confirmed or "
                           "nothing to invoice).", n=skipped))
        if errors:
            lines.append(_("%(n)s failed: %(list)s", n=len(errors), list="; ".join(errors[:10])))
        message = " ".join(lines)

        if invoices:
            action = self.env["ir.actions.act_window"]._for_xml_id(
                "account.action_move_out_invoice_type"
            )
            action["domain"] = [("id", "in", invoices.ids)]
            action["context"] = {"default_move_type": "out_invoice", "create": False}
            return self._wk_notification(
                _("Amazon invoices"), message, "warning" if errors else "success", next_action=action
            )
        return self._wk_notification(
            _("Amazon invoices"), message, "danger" if errors else "warning"
        )

    def _wk_notification(self, title, message, ntype, next_action=None):
        params = {"title": title, "message": message, "type": ntype, "sticky": ntype != "success"}
        if next_action:
            params["next"] = next_action
        return {"type": "ir.actions.client", "tag": "display_notification", "params": params}
