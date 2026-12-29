from odoo import _, models
from odoo.exceptions import UserError


class LabelPrint(models.TransientModel):
    _inherit = "wk.label.print"

    def action_print_repurchase_labels(self):
        """Same batch as button 2 (action_print_picking_ops)."""
        self.ensure_one()
        batch = self.batch_id or self.env["wk.label.batch"].search(
            [("user_id", "=", self.env.uid), ("reprint", "=", False)], limit=1)
        if not batch:
            raise UserError(_("Print the labels first (button 1): the repurchase labels "
                              "follow the same batch."))
        return batch.action_print_repurchase_labels()
