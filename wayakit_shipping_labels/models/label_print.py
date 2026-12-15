from odoo import _, api, fields, models
from odoo.exceptions import UserError


class LabelPrint(models.TransientModel):
    """The 'Shipping Labels' screen: what is ready, what waits for Salla's waybill, and
    the two print buttons."""
    _name = "wk.label.print"
    _description = "Print Shipping Labels"

    ready_count = fields.Integer(compute="_compute_lists", string="Ready")
    kaust_count = fields.Integer(compute="_compute_lists", string="KAUST")
    waiting_count = fields.Integer(compute="_compute_lists", string="Waiting for Waybill")
    to_print_ids = fields.Many2many("stock.picking", compute="_compute_lists",
                                    string="To Print")
    waiting_ids = fields.Many2many("stock.picking", compute="_compute_lists",
                                   string="Waiting for Aramex Waybill")
    batch_id = fields.Many2one("wk.label.batch", string="Batch", readonly=True)
    recent_batch_ids = fields.Many2many("wk.label.batch", compute="_compute_lists",
                                        string="Recent Batches")

    @api.depends("batch_id")
    def _compute_lists(self):
        Picking = self.env["stock.picking"]
        found = Picking._wk_label_candidates()
        to_print = (found["ready"] | found["kaust"])._wk_sorted()
        recent = self.env["wk.label.batch"].search([], limit=10)
        for wizard in self:
            wizard.ready_count = len(found["ready"])
            wizard.kaust_count = len(found["kaust"])
            wizard.waiting_count = len(found["waiting"])
            wizard.to_print_ids = to_print
            wizard.waiting_ids = found["waiting"]
            wizard.recent_batch_ids = recent

    def action_print_labels(self):
        self.ensure_one()
        found = self.env["stock.picking"]._wk_label_candidates()
        pickings = (found["ready"] | found["kaust"])._wk_sorted()
        if not pickings:
            raise UserError(_("No label to print right now."))
        batch = self.env["wk.label.batch"]._create_batch(pickings)
        self.batch_id = batch
        return batch.action_print_labels()

    def action_print_picking_ops(self):
        self.ensure_one()
        batch = self.batch_id or self.env["wk.label.batch"].search(
            [("user_id", "=", self.env.uid), ("reprint", "=", False)], limit=1)
        if not batch:
            raise UserError(_("Print the labels first (button 1): the Picking Operations "
                              "follow the same batch."))
        return batch.action_print_picking_ops()

    def action_refresh(self):
        return self.env["ir.actions.act_window"]._for_xml_id(
            "wayakit_shipping_labels.action_wk_label_print")
