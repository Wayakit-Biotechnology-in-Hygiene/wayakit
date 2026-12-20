import base64

from odoo import _, fields, models
from odoo.exceptions import UserError

from . import logic

BARCODE_PARAM = "wayakit_shipping_labels.barcode_value"
OPEN_STATES = ("waiting", "confirmed", "assigned")


class StockPicking(models.Model):
    _inherit = "stock.picking"

    wk_label_batch_id = fields.Many2one("wk.label.batch", string="Label Batch",
                                        readonly=True, copy=False, index=True)
    wk_label_printed = fields.Boolean(string="Shipping Label Printed", readonly=True,
                                      copy=False)

    # ------------------------------------------------------------------ selection
    def _wk_label_domain(self):
        """Salla deliveries still to be labelled (no batch yet). Pickup orders and orders
        cancelled in Salla never get a label."""
        return [
            ("picking_type_code", "=", "outgoing"),
            ("return_id", "=", False),
            ("state", "in", OPEN_STATES),
            ("wk_label_printed", "=", False),
            ("sale_id.salla_order_id", "!=", False),
            ("sale_id.state", "=", "sale"),
            ("sale_id.salla_delivery_method", "!=", "pickup"),
            ("sale_id.salla_status", "not in", ("canceled", "cancelled", "refunded")),
            ("company_id", "in", self.env.companies.ids),
        ] + self._wk_from_date_domain()

    def _wk_from_date_domain(self):
        value = self.env["ir.config_parameter"].sudo().get_param(logic.FROM_DATE_PARAM)
        try:
            start = fields.Datetime.to_datetime(value) if value else False
        except ValueError:
            start = False
        return [("sale_id.date_order", ">=", start)] if start else []

    def _wk_sorted(self):
        return self.sorted(lambda p: logic.sort_key(p.sale_id.sudo().date_order, p.name))

    def _wk_class(self):
        self.ensure_one()
        order = self.sale_id.sudo()
        return logic.classify(order.salla_is_kaust, bool(order.wk_waybill_attachment_id))

    def _wk_label_candidates(self):
        """-> {"ready": pickings, "waiting": pickings, "kaust": pickings}, each sorted."""
        # sudo: the domain reads Salla fields of the order, which a warehouse user may
        # not be allowed to read; the pickings come back in the user's own env.
        found = self.browse(self.sudo().search(self._wk_label_domain()).ids)
        out = {"ready": self.browse(), "waiting": self.browse(), "kaust": self.browse()}
        for picking in found:
            out[picking._wk_class()] |= picking
        return {k: v._wk_sorted() for k, v in out.items()}

    # ------------------------------------------------------------------ label data
    def _wk_label_barcode(self):
        self.ensure_one()
        mode = self.env["ir.config_parameter"].sudo().get_param(
            BARCODE_PARAM, logic.DEFAULT_BARCODE_MODE)
        order = self.sale_id.sudo()
        return logic.barcode_value(mode, self.name, order.name,
                                   order.salla_tracking_number)

    def _wk_label_barcode_src(self):
        """Code128 of _wk_label_barcode as a data URI: rendered here, never fetched by
        wkhtmltopdf over HTTP."""
        self.ensure_one()
        return self._wk_code128_src(self._wk_label_barcode())

    def _wk_validate_barcode_src(self):
        """Code 2 of the box label: the barcode app's Validate command."""
        return self._wk_code128_src(logic.VALIDATE_COMMAND)

    def _wk_code128_src(self, value):
        png = self.env["ir.actions.report"].barcode(
            "Code128", value, width=600, height=110, quiet=0)
        return "data:image/png;base64,%s" % base64.b64encode(png).decode()

    # ------------------------------------------------------------------ Picking Operations
    def _wk_sheet_extras(self):
        """Our additions to Picking Operations (variant chips, products without the
        stock) apply only to the companies of logic.CHIP_COMPANIES_PARAM (default KSA)."""
        self.ensure_one()
        # get_param returns False (not None) when the parameter is missing: pass the default.
        allowed = logic.company_ids(self.env["ir.config_parameter"].sudo().get_param(
            logic.CHIP_COMPANIES_PARAM, logic.DEFAULT_CHIP_COMPANIES))
        return self.company_id.id in allowed

    def _wk_show_variant_chips(self):
        return self._wk_sheet_extras()

    def _wk_without_stock_lines(self):
        """[(product, quantity, uom)] still without stock on this transfer, for Picking
        Operations: Odoo's sheet lists only reserved move lines, so these were missing.
        Only moves that take from stock: a WH/OUT fed by a WH/PICK is waiting for the
        pick, not for stock (the PICK shows the shortage). Same product merged."""
        self.ensure_one()
        if self.state in ("done", "cancel") or not self._wk_sheet_extras():
            return []
        out = {}
        for move in self.move_ids:
            if move.state in ("done", "cancel") or move.move_orig_ids \
                    or move.product_id.type != "product":
                continue
            qty = logic.missing_qty(move.product_uom_qty, move.quantity,
                                    move.product_uom.rounding)
            if not qty:
                continue
            key = (move.product_id.id, move.product_uom.id)
            if key in out:
                out[key][1] += qty
            else:
                out[key] = [move.product_id, qty, move.product_uom]
        return [tuple(v) for v in out.values()]

    def _wk_variant_chips(self, product):
        """Chips (attribute, value, missing) under a product on Picking Operations, for
        the companies of logic.CHIP_COMPANIES_PARAM only."""
        self.ensure_one()
        if not product or not self._wk_show_variant_chips():
            return []
        values = [(ptav.attribute_id.name, ptav.name) for ptav in
                  product.sudo().with_context(lang="en_US").product_template_attribute_value_ids]
        return logic.variant_chips(values)

    def _wk_ops_pickings(self):
        """What the batch's Picking Operations prints, in the batch order. With 2-step
        delivery the rack locations are on the WH/PICK before each WH/OUT: that one is
        printed. A delivery created in 1 step (no PICK) prints itself."""
        out = self.browse()
        for picking in self:
            upstream = picking.move_ids.move_orig_ids.picking_id.filtered(
                lambda p: p.state != "cancel" and p.picking_type_code != "outgoing")
            out |= upstream.sorted("id") or picking
        return out

    def _wk_deliveries(self):
        """Outgoing deliveries of these pickings: a WH/PICK maps to the WH/OUT it feeds."""
        out = self.filtered(lambda p: p.picking_type_code == "outgoing")
        for picking in self - out:
            out |= picking.move_ids.move_dest_ids.picking_id.filtered(
                lambda p: p.picking_type_code == "outgoing")
        return out

    def _wk_label_lines(self):
        """(rows, more, total) for the order label: products of this delivery, English
        names (Ops read English), same product merged, at most logic.MAX_LABEL_ROWS."""
        self.ensure_one()
        lines = []
        for move in self.move_ids.filtered(lambda m: m.state != "cancel"):
            product = move.product_id.with_context(lang="en_US")
            lines.append((product.default_code or "", product.name or "",
                          move.product_uom_qty))
        kaust = self.sale_id.sudo().salla_is_kaust
        rows, more, total = logic.label_rows(
            lines, logic.MAX_LABEL_ROWS_KAUST if kaust else logic.MAX_LABEL_ROWS)
        return [(sku, logic.short_name(name), logic.fmt_qty(qty))
                for sku, name, qty in rows], more, logic.fmt_qty(total)

    # ------------------------------------------------------------------ actions
    def action_wk_print_shipping_labels(self):
        """Reprint from the delivery / the order: a one-off batch with these deliveries.
        Labels already printed stay printed; new ones are marked printed."""
        pickings = self._wk_deliveries().filtered(
            lambda p: p.state != "cancel" and p.sale_id.sudo().salla_order_id)
        if not pickings:
            raise UserError(_("No Salla delivery to print here."))
        # Waiting for the waybill: blocked, unless Odoo gave up downloading it (then our
        # label alone, the waybill comes from Salla).
        gave_up = pickings.filtered(
            lambda p: p._wk_class() == "waiting"
            and p.sale_id.sudo().wk_waybill_tries >= logic.MAX_DOWNLOAD_TRIES)
        waiting = pickings.filtered(lambda p: p._wk_class() == "waiting") - gave_up
        if waiting:
            raise UserError(_("Salla's Aramex waybill of %s is not in Odoo yet: wait a few "
                              "minutes, or print the others alone.")
                            % ", ".join(waiting.mapped("name")))
        for picking in gave_up:
            picking.sale_id.sudo().message_post(body=_(
                "Shipping labels: %s printed with our label only (the Aramex waybill PDF "
                "could not be downloaded). Print the waybill from Salla.") % picking.name,
                subtype_xmlid="mail.mt_note")
        batch = self.env["wk.label.batch"]._create_batch(pickings, reprint=True)
        return batch.action_print_labels()
