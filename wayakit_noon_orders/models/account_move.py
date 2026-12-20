from odoo import models


class AccountMove(models.Model):
    _inherit = "account.move"

    def _wk_is_noon_invoice(self):
        """Customer invoice (or credit note of one) from an order with the Noon tag, read from the
        order (only used until the invoice is posted; afterwards wk_marketplace_simplified)."""
        self.ensure_one()
        tag = self.env["sale.order"]._wk_noon_tag()
        if not tag:
            return False
        moves = self | self.reversed_entry_id
        orders = moves.invoice_line_ids.sale_line_ids.order_id
        return bool(orders.filtered(lambda o: tag in o.tag_ids))

    def _wk_noon_simplified_now(self):
        self.ensure_one()
        if self.move_type not in ("out_invoice", "out_refund"):
            return False
        if self.wk_marketplace_simplified or self.reversed_entry_id.wk_marketplace_simplified:
            return True
        return self.state == "draft" and self._wk_is_noon_invoice()

    def _post(self, soft=True):
        # Freeze the Noon (simplified) decision before posting, so it never depends on the tag
        # the order has later.
        for move in self:
            if not move.wk_marketplace_simplified and move._wk_noon_simplified_now():
                move.wk_marketplace_simplified = True
        return super()._post(soft=soft)

    def _l10n_sa_is_simplified(self):
        """ZATCA: Noon invoices are always simplified (B2C, "reporting"), like Amazon ones
        (decision 2026-12-20, Ismail): the buyer is a Noon consumer even if the contact was
        entered as a company. Every other invoice keeps the previous rule."""
        self.ensure_one()
        if self._wk_noon_simplified_now():
            return True
        return super()._l10n_sa_is_simplified()
