import logging

from odoo import _, api, fields, models

from . import noon_rules

_logger = logging.getLogger(__name__)

# Noon has no connector: the KSA team enters Noon orders by hand and puts this tag on them (tag
# created by hand in prod on 2026-12-17; the module does not create it). Exact name, en_US.
TAG_PARAM = "wayakit_noon_orders.tag_name"
DEFAULT_TAG = "Noon Order KSA"
# Decision 2026-12-20 (Ismail): Noon orders are invoiced like Amazon ones (simplified B2C, posted,
# reported to ZATCA) and paid in the "Noon Payment Gateway" journal. Each switch is ON unless the
# parameter is "False" (emergency stop, Settings > Technical > System Parameters).
AUTO_INVOICE_PARAM = "wayakit_noon_orders.auto_invoice"
AUTO_POST_PARAM = "wayakit_noon_orders.auto_post_invoices"
AUTO_PAY_PARAM = "wayakit_noon_orders.auto_register_payment"
PAY_JOURNAL_PARAM = "wayakit_noon_orders.payment_journal_code"
DEFAULT_PAY_JOURNAL = "NOON"
# Set at install: the cron only handles Noon orders created after this moment.
SINCE_PARAM = "wayakit_noon_orders.auto_invoice_since"
CRON_XMLID = "wayakit_noon_orders.ir_cron_noon_invoices"


class SaleOrder(models.Model):
    _inherit = "sale.order"

    # A note "not invoiced because ..." was already posted for this tagged order: not repeated
    # every hour.
    wk_noon_problem_noted = fields.Boolean(copy=False, readonly=True)

    # ------------------------------------------------------------------
    # Identification
    # ------------------------------------------------------------------

    def _wk_noon_param(self, key, default=False):
        return self.env["ir.config_parameter"].sudo().get_param(key) or default

    def _wk_noon_switch(self, key):
        return self.env["ir.config_parameter"].sudo().get_param(key) != "False"

    @api.model
    def _wk_noon_tag(self):
        name = self._wk_noon_param(TAG_PARAM, DEFAULT_TAG)
        return self.env["crm.tag"].sudo().with_context(lang="en_US").search(
            [("name", "=", name)], limit=1)

    def _wk_noon_status(self, tag=None):
        """noon_rules.noon_order_status for one order."""
        self.ensure_one()
        tag = self._wk_noon_tag() if tag is None else tag
        return noon_rules.noon_order_status(
            has_tag=bool(tag) and tag in self.tag_ids,
            state=self.state,
            amount_total=self.amount_total,
            client_ref=self.client_order_ref,
            country_code=self.company_id.account_fiscal_country_id.code
            or self.company_id.country_id.code,
        )

    def _wk_noon_split(self):
        """(orders to invoice, {order: reason}) among confirmed orders still to invoice."""
        tag = self._wk_noon_tag()
        ok = self.browse()
        problems = {}
        if not tag:
            return ok, problems
        for order in self.filtered(lambda o: o.state == "sale"
                                   and o.invoice_status == "to invoice"):
            status = order._wk_noon_status(tag)
            if status == noon_rules.OK:
                ok |= order
            elif status != noon_rules.NOT_NOON:
                problems[order] = status
        return ok, problems

    def _wk_noon_note_problems(self, problems, force=False):
        for order, reason in problems.items():
            if order.wk_noon_problem_noted and not force:
                continue
            order._wk_note(_("Noon: this order has the Noon tag but it was not invoiced "
                             "automatically: %s. Fix it and the invoice is created within the "
                             "hour, or invoice it by hand.") % reason)
            order.sudo().wk_noon_problem_noted = True

    # ------------------------------------------------------------------
    # Trigger: never inline, so a bulk import of Noon orders never fails because of the invoice
    # ------------------------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        orders = super().create(vals_list)
        orders._wk_noon_trigger_cron()
        return orders

    def write(self, vals):
        res = super().write(vals)
        if {"tag_ids", "state", "client_order_ref", "order_line"} & set(vals):
            # The order changed: a guard that failed may pass now.
            noted = self.filtered("wk_noon_problem_noted")
            if noted:
                noted.sudo().write({"wk_noon_problem_noted": False})
            self._wk_noon_trigger_cron()
        return res

    def _wk_noon_trigger_cron(self):
        try:
            with self.env.cr.savepoint():
                tag = self._wk_noon_tag()
                if not tag or not self.filtered(lambda o: tag in o.tag_ids and o.state == "sale"):
                    return
                cron = self.env.ref(CRON_XMLID, raise_if_not_found=False)
                if cron:
                    cron.sudo()._trigger()
        except Exception:  # noqa: BLE001
            _logger.exception("Noon: could not trigger the invoice cron for %s",
                              self.mapped("name"))

    # ------------------------------------------------------------------
    # Invoice + payment
    # ------------------------------------------------------------------

    def _wk_noon_auto_invoice(self):
        """Create, post (simplified B2C, see account_move) and pay one invoice per Noon order.
        Invoice = order lines as entered (what the buyer paid on Noon); Noon's commission is the
        difference booked when the payout is reconciled with the bank. Reference = Noon order
        number (Odoo copies the Customer Reference). Returns the created invoices."""
        return self._wk_marketplace_auto_invoice(
            label="Noon",
            auto_post=self._wk_noon_switch(AUTO_POST_PARAM),
            auto_pay=self._wk_noon_switch(AUTO_PAY_PARAM),
            journal_code=self._wk_noon_param(PAY_JOURNAL_PARAM, DEFAULT_PAY_JOURNAL),
            memo_field="client_order_ref",
        )

    def _wk_noon_invoices_to_pay(self, since=None, limit=None):
        tag = self._wk_noon_tag()
        if not tag:
            return self.env["account.move"]
        domain = [
            ("move_type", "=", "out_invoice"),
            ("state", "=", "posted"),
            ("payment_state", "=", "not_paid"),
            ("line_ids.sale_line_ids.order_id.tag_ids", "in", tag.ids),
        ]
        if since:
            domain += [("create_date", ">=", since), ("wk_payment_alerted", "=", False)]
        return self.env["account.move"].search(domain, limit=limit, order="id")

    def _wk_noon_pay(self, invoices):
        tag = self._wk_noon_tag()
        invoices = invoices.filtered(lambda m: all(
            o._wk_noon_status(tag) == noon_rules.OK
            for o in m.invoice_line_ids.sale_line_ids.order_id))
        code = self._wk_noon_param(PAY_JOURNAL_PARAM, DEFAULT_PAY_JOURNAL)
        return self._wk_marketplace_pay_invoices(invoices, "Noon", code, "client_order_ref")

    @api.model
    def _cron_wk_noon_invoices(self, limit=50):
        """Invoice, post and pay the Noon orders created after install (woken up by create/write
        of a tagged confirmed order; hourly as a safety net)."""
        if not self._wk_noon_switch(AUTO_INVOICE_PARAM):
            return
        since = self._wk_noon_param(SINCE_PARAM)
        tag = self._wk_noon_tag()
        if not since or not tag:
            return
        orders = self.search([
            ("tag_ids", "in", tag.ids),
            ("state", "=", "sale"),
            ("invoice_status", "=", "to invoice"),
            ("create_date", ">=", since),
            ("wk_noon_problem_noted", "=", False),
            ("wk_invoice_failed_noted", "=", False),
        ], limit=limit, order="id")
        to_invoice, problems = orders._wk_noon_split()
        self._wk_noon_note_problems(problems)
        if to_invoice:
            to_invoice._wk_noon_auto_invoice()
        if self._wk_noon_switch(AUTO_PAY_PARAM):
            self._wk_noon_pay(self._wk_noon_invoices_to_pay(since=since, limit=limit))

    @api.model
    def _wk_noon_process_all_pending(self):
        """By hand only (server action): invoice, post and pay the Noon orders of ANY date still
        to invoice, then pay every posted, unpaid Noon invoice (switches ignored for the payment,
        respected for posting)."""
        tag = self._wk_noon_tag()
        orders = self.search([
            ("tag_ids", "in", tag.ids),
            ("state", "=", "sale"),
            ("invoice_status", "=", "to invoice"),
        ], order="id") if tag else self.browse()
        to_invoice, problems = orders._wk_noon_split()
        self._wk_noon_note_problems(problems, force=True)
        invoices = to_invoice._wk_noon_marketplace_invoice_manual()
        paid = self._wk_noon_pay(self._wk_noon_invoices_to_pay())
        unpaid_left = len(self._wk_noon_invoices_to_pay())
        ok = len(invoices) == len(orders) and not unpaid_left
        message = _("%(inv)s invoices created out of %(total)s pending Noon orders; "
                    "%(paid)s payments registered; %(left)s Noon invoices still unpaid.",
                    inv=len(invoices), total=len(orders), paid=paid, left=unpaid_left)
        if not tag:
            message = _("No tag named \"%s\" found: nothing done.") % self._wk_noon_param(
                TAG_PARAM, DEFAULT_TAG)
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Noon invoices"),
                "message": message,
                "type": "success" if ok and tag else "warning",
                "sticky": True,
            },
        }

    def _wk_noon_marketplace_invoice_manual(self):
        """Like _wk_noon_auto_invoice, but payment is left to the caller (paid in one pass)."""
        return self._wk_marketplace_auto_invoice(
            label="Noon",
            auto_post=self._wk_noon_switch(AUTO_POST_PARAM),
            auto_pay=False,
            journal_code=self._wk_noon_param(PAY_JOURNAL_PARAM, DEFAULT_PAY_JOURNAL),
            memo_field="client_order_ref",
        )
