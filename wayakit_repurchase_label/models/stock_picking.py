from odoo import models


class StockPicking(models.Model):
    _inherit = "stock.picking"

    def action_print_repurchase_labels(self):
        """From a batch, a WH/OUT or the WH/PICK that feeds it: one label per order, in the
        order of these transfers."""
        # sudo: a warehouse user who is also a salesman may only read their own orders.
        orders = self._wk_deliveries().sale_id.sudo().filtered("salla_order_id")
        return self.env["wk.repurchase.coupon"]._action_print(orders)
