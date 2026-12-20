import logging
from datetime import timedelta

from odoo import _, api, fields, models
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
# Decision 2026-12-20 (Ismail): the payment of each Amazon invoice is registered in the "Amazon
# Payment Gateway" journal (bank type, like Salla's). "False" → invoices stay unpaid.
AUTO_PAY_PARAM = "wayakit_amazon_orders.auto_register_payment"
# Code of that journal (created by hand in the KSA company).
PAY_JOURNAL_PARAM = "wayakit_amazon_orders.payment_journal_code"
DEFAULT_PAY_JOURNAL = "AMZN"
# Set at 17.0.1.4.0: the hourly cron only pays Amazon invoices created after this moment (older
# ones only with the "register payment" server action).
PAY_SINCE_PARAM = "wayakit_amazon_orders.auto_pay_since"


class SaleOrder(models.Model):
    _inherit = "sale.order"

    # The automatic invoice of this order failed once and a note was posted: the hourly crons skip
    # it (no note every hour, no blocked queue) until the order lines change or the "all dates"
    # server action is run.
    wk_invoice_failed_noted = fields.Boolean(copy=False, readonly=True)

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

    def write(self, vals):
        res = super().write(vals)
        if "order_line" in vals:
            flagged = self.filtered("wk_invoice_failed_noted")
            if flagged:
                flagged.sudo().write({"wk_invoice_failed_noted": False})
        return res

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

    def _wk_amazon_auto_pay_enabled(self):
        return self.env["ir.config_parameter"].sudo().get_param(AUTO_PAY_PARAM) != "False"

    def _wk_amazon_auto_invoice(self):
        """Create, post and pay one invoice per Amazon order (left in draft if AUTO_POST_PARAM is
        "False", or on a staging copy still in ZATCA Production mode).

        Invoice = what the buyer paid (the connector's order lines: items, shipping, gift wrap,
        promotions); Amazon's commission is not deducted and gets no line (it is the difference
        booked when Amazon's payout is reconciled with the bank). Default sales journal and
        receivable account. Simplified (B2C) for ZATCA: see account_move._l10n_sa_is_simplified.
        Payment in the "Amazon Payment Gateway" journal (code in PAY_JOURNAL_PARAM).
        Returns the created invoices.
        """
        icp = self.env["ir.config_parameter"].sudo()
        return self._wk_amazon_invoiceable()._wk_marketplace_auto_invoice(
            label="Amazon",
            auto_post=self._wk_amazon_auto_post_enabled(),
            auto_pay=self._wk_amazon_auto_pay_enabled(),
            journal_code=icp.get_param(PAY_JOURNAL_PARAM) or DEFAULT_PAY_JOURNAL,
            memo_field="amazon_order_ref",
        )

    # ------------------------------------------------------------------
    # Generic marketplace invoice + payment (Amazon here, Noon in wayakit_noon_orders)
    # ------------------------------------------------------------------

    def _wk_marketplace_auto_invoice(self, label, auto_post, auto_pay, journal_code, memo_field):
        """Create one invoice per order, post it and register the marketplace payment.

        Never raises and never touches stock or the marketplace. Each step has its own savepoint;
        a failure leaves a note on the order (the hourly cron retries invoices not created).
        No posting on a staging copy still in ZATCA Production mode, and no payment on an invoice
        that is not posted. Returns the created invoices.
        """
        invoices = self.env["account.move"]
        for order in self:
            try:
                with self.env.cr.savepoint():
                    invoice = order.with_context(
                        mail_notify_force_send=False)._create_invoices(grouped=True)
                    if len(invoice) != 1:
                        raise UserError(_("expected one invoice, got %s") % len(invoice))
            except Exception as e:  # noqa: BLE001
                _logger.warning("%s order %s: invoice not created", label, order.name,
                                exc_info=True)
                if not order.wk_invoice_failed_noted:
                    order._wk_note(_("%(label)s: the invoice could not be created automatically "
                                     "(%(err)s). Fix the cause: it is retried when the order lines "
                                     "change; or create it by hand.",
                                     label=label, err=str(e)[:300]))
                    order.sudo().wk_invoice_failed_noted = True
                continue
            if order.wk_invoice_failed_noted:
                order.sudo().wk_invoice_failed_noted = False
            invoices |= invoice
            if not auto_post:
                continue
            if self._wk_zatca_prod_blocked(invoice.company_id):
                _logger.warning("%s order %s: invoice %s left in draft, staging database with "
                                "ZATCA in Production mode", label, order.name, invoice.id)
                order._wk_note(_("%s: the invoice was left in draft because this is a copy of "
                                 "production (staging) and ZATCA is still in Production mode. "
                                 "Nothing was reported to ZATCA.") % label)
                continue
            try:
                with self.env.cr.savepoint():
                    invoice.with_context(mail_notify_force_send=False).action_post()
                    if invoice.state != "posted":
                        raise UserError(_("the invoice is still in state %s") % invoice.state)
            except Exception as e:  # noqa: BLE001
                _logger.warning("%s order %s: invoice %s not posted", label, order.name,
                                invoice.id, exc_info=True)
                order._wk_note(_("%(label)s: the invoice was created but could not be posted, it "
                                 "stays in draft. Fix the cause and post it by hand. Error: %(err)s",
                                 label=label, err=str(e)[:300]))
                continue
            if auto_pay:
                order._wk_marketplace_register_payment(invoice, label, journal_code,
                                                       order[memo_field])
        return invoices

    def _wk_marketplace_payment_journal(self, company, code):
        return self.env["account.journal"].sudo().search([
            ("company_id", "=", company.id),
            ("code", "=", code),
            ("type", "in", ("bank", "cash")),
        ], limit=1)

    def _wk_marketplace_payment_date(self, move):
        """Invoice date, but never inside a locked accounting period (old invoices paid by the
        "all dates" server actions): then the day after the lock date."""
        date = move.invoice_date or fields.Date.context_today(move)
        company = move.company_id
        locks = [d for d in (company.period_lock_date, company.fiscalyear_lock_date) if d]
        if locks and date <= max(locks):
            date = max(locks) + timedelta(days=1)
        return date

    def _wk_marketplace_register_payment(self, invoice, label, journal_code, memo):
        """Register the full payment of a posted customer invoice in the marketplace journal
        (bank type, like "Salla Payment Gateway"): the money the marketplace collected from the
        buyer, still to be paid out to us. Memo = marketplace order number, to match the payout
        report. -> "paid" | "failed" | "skip"

        A missing journal, a partial or already paid invoice, or any error registers nothing,
        posts one note on the order and flags the invoice (the cron does not retry it; the
        "all dates" server action does)."""
        self.ensure_one()
        move = invoice.sudo()
        if move.move_type != "out_invoice" or move.state != "posted" \
                or move.payment_state != "not_paid":
            return "skip"
        journal = self._wk_marketplace_payment_journal(move.company_id, journal_code)
        problem = ""
        if not journal:
            problem = _("there is no bank journal with code %(code)s in %(company)s",
                        code=journal_code, company=move.company_id.name)
        elif not journal._get_available_payment_method_lines("inbound"):
            problem = _("journal %s has no incoming payment method") % journal.display_name
        elif move.currency_id.compare_amounts(move.amount_residual, move.amount_total) != 0:
            problem = _("the invoice is already partly paid")
        elif not memo:
            problem = _("the order has no %s order number to put in the payment memo") % label
        payments = self.env["account.payment"]
        if not problem:
            try:
                with self.env.cr.savepoint():
                    wizard = self.env["account.payment.register"].sudo().with_context(
                        active_model="account.move", active_ids=move.ids).create({
                            "journal_id": journal.id,
                            "payment_date": self._wk_marketplace_payment_date(move),
                            "communication": memo,
                        })
                    payments = wizard._create_payments()
                    if not payments:
                        raise UserError(_("no payment was created"))
            except Exception as e:  # noqa: BLE001
                _logger.warning("%s invoice %s: payment not registered", label, move.id,
                                exc_info=True)
                problem = str(e)[:300]
        if problem:
            move.wk_payment_alerted = True
            self._wk_note(_("%(label)s: the payment of invoice %(inv)s was not registered "
                            "automatically: %(problem)s. Register it by hand in the %(label)s "
                            "Payment Gateway journal.", label=label, inv=move.name,
                            problem=problem))
            return "failed"
        move.wk_payment_alerted = False
        _logger.info("%s invoice %s: payment %s registered in %s", label, move.name,
                     payments.mapped("name"), journal.name)
        return "paid"

    def _wk_marketplace_pay_invoices(self, invoices, label, journal_code, memo_field):
        """Register the payment of posted, unpaid customer invoices of these orders."""
        paid = 0
        for move in invoices.filtered(lambda m: m.move_type == "out_invoice"
                                      and m.state == "posted" and m.payment_state == "not_paid"):
            order = move.invoice_line_ids.sale_line_ids.order_id[:1]
            if not order:
                continue
            if order._wk_marketplace_register_payment(move, label, journal_code,
                                                      order[memo_field]) == "paid":
                paid += 1
        return paid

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
            ("wk_invoice_failed_noted", "=", False),
        ], limit=limit, order="id")
        if orders:
            orders._wk_amazon_auto_invoice()
        self._wk_amazon_pay_pending(since_only=True, limit=limit)

    def _wk_amazon_invoices_to_pay(self, since_only, limit=None):
        domain = [
            ("move_type", "=", "out_invoice"),
            ("state", "=", "posted"),
            ("payment_state", "=", "not_paid"),
            ("line_ids.sale_line_ids.order_id.amazon_order_ref", "!=", False),
        ]
        if since_only:
            pay_since = self.env["ir.config_parameter"].sudo().get_param(PAY_SINCE_PARAM)
            if not pay_since:
                return self.env["account.move"]
            domain += [("create_date", ">=", pay_since), ("wk_payment_alerted", "=", False)]
        return self.env["account.move"].search(domain, limit=limit, order="id")

    @api.model
    def _wk_amazon_pay_pending(self, since_only=True, limit=None):
        """Pay the posted, unpaid Amazon invoices (cron: only new ones, never retried after a
        failure note; server action: every date)."""
        if not self._wk_amazon_auto_pay_enabled() and since_only:
            return 0, 0
        invoices = self._wk_amazon_invoices_to_pay(since_only, limit)
        if not invoices:
            return 0, 0
        code = self.env["ir.config_parameter"].sudo().get_param(PAY_JOURNAL_PARAM) \
            or DEFAULT_PAY_JOURNAL
        paid = self._wk_marketplace_pay_invoices(invoices, "Amazon", code, "amazon_order_ref")
        return paid, len(invoices)

    @api.model
    def _wk_register_payment_all_unpaid_amazon_invoices(self):
        """By hand only (server action): register the payment of every posted, unpaid Amazon
        invoice of ANY date (the ones invoiced before 17.0.1.4.0 included)."""
        paid, total = self._wk_amazon_pay_pending(since_only=False)
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Amazon payments"),
                "message": _("%(n)s payments registered out of %(total)s unpaid Amazon invoices.",
                             n=paid, total=total),
                "type": "success" if paid == total else "warning",
                "sticky": True,
            },
        }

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
