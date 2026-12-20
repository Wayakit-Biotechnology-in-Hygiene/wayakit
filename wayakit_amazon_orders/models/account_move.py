from odoo import fields, models


class AccountMove(models.Model):
    _inherit = "account.move"

    # Set when the automatic marketplace payment (Amazon / Noon journal) could not be registered:
    # the order already has a note, the hourly cron does not retry it (no note spam); the manual
    # "all dates" server actions still do.
    wk_payment_alerted = fields.Boolean(copy=False, readonly=True)
    # Marketplace sale without connector reference (Noon): frozen when the invoice is posted, so the
    # ZATCA type of the invoice and of its credit notes never changes if the order's tag changes.
    wk_marketplace_simplified = fields.Boolean(copy=False, readonly=True)

    def _wk_is_amazon_invoice(self):
        """Customer invoice (or credit note of one) that comes from an Amazon order."""
        self.ensure_one()
        moves = self | self.reversed_entry_id
        return bool(moves.invoice_line_ids.sale_line_ids.order_id.filtered("amazon_order_ref"))

    def _l10n_sa_is_simplified(self):
        """ZATCA: Amazon invoices are always simplified (B2C, "reporting"), even when Amazon
        flags the buyer's address as "Commercial" and the connector creates the buyer as a
        company (decision 2026-12-16, Ismail). Every other invoice keeps Odoo's rule."""
        self.ensure_one()
        if self.move_type in ("out_invoice", "out_refund") and self._wk_is_amazon_invoice():
            return True
        return super()._l10n_sa_is_simplified()
