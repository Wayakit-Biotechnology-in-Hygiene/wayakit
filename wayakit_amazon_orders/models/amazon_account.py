from odoo import models


class AmazonAccount(models.Model):
    _inherit = "amazon.account"

    def _generate_stock_moves(self, order):
        """FBA: the connector validates the stock moves right after creating the order, so the
        order is "To invoice" from here on. Invoice it now, like Salla orders. The invoice step
        has its own savepoint and never raises: the imported order always survives."""
        res = super()._generate_stock_moves(order)
        if order._wk_amazon_auto_invoice_enabled():
            order._wk_amazon_auto_invoice()
        return res
