import io
import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools.pdf import PdfFileReader, PdfFileWriter

from . import logic

_logger = logging.getLogger(__name__)

LABELS_REPORT = "wayakit_shipping_labels.report_batch_labels"
ORDER_LABEL_REPORT = "wayakit_shipping_labels.action_report_order_label"
PICKING_LETTER_REPORT = "wayakit_shipping_labels.action_report_picking_letter"
MAX_ONE_BY_ONE = 15


def _page_size(page):
    """(width, height) in points, pypdf or PyPDF2 1.x."""
    box = page.mediaBox
    try:
        return float(box.width), float(box.height)
    except AttributeError:
        return float(box.getWidth()), float(box.getHeight())


class LabelBatch(models.Model):
    _name = "wk.label.batch"
    _description = "Shipping Label Batch"
    _order = "id desc"

    name = fields.Char(required=True, readonly=True, copy=False, default="/")
    user_id = fields.Many2one("res.users", string="Printed By", readonly=True,
                              default=lambda self: self.env.user)
    company_id = fields.Many2one("res.company", readonly=True,
                                 default=lambda self: self.env.company)
    reprint = fields.Boolean(string="Reprint", readonly=True,
                             help="Made from a delivery or an order (extra boxes, a lost "
                                  "label), not from the 'Shipping Labels' screen.")
    picking_ids = fields.Many2many("stock.picking", "wk_label_batch_picking_rel",
                                   "batch_id", "picking_id", string="Deliveries",
                                   readonly=True)
    picking_count = fields.Integer(compute="_compute_counts", string="Deliveries")
    kaust_count = fields.Integer(compute="_compute_counts", string="KAUST")

    @api.depends("picking_ids")
    def _compute_counts(self):
        for batch in self:
            batch.picking_count = len(batch.picking_ids)
            batch.kaust_count = len(batch.picking_ids.filtered(
                lambda p: p.sale_id.sudo().salla_is_kaust))

    @api.model
    def _create_batch(self, pickings, reprint=False):
        """New batch with `pickings`, marked printed. Rows are locked first so two people
        pressing Print at the same time never get the same deliveries twice."""
        if not pickings:
            raise UserError(_("Nothing to print."))
        self.env.cr.execute("SELECT id FROM stock_picking WHERE id IN %s ORDER BY id FOR UPDATE",
                            (tuple(pickings.ids),))
        pickings.invalidate_recordset(["wk_label_printed"])
        if not reprint:
            pickings = pickings.filtered(lambda p: not p.wk_label_printed)
            if not pickings:
                raise UserError(_("These labels were just printed by someone else: open "
                                  "the batch history to reprint them."))
        batch = self.create({
            "name": self.env["ir.sequence"].next_by_code("wk.label.batch") or "/",
            "reprint": reprint,
            "picking_ids": [(6, 0, pickings.ids)],
        })
        new = pickings.filtered(lambda p: not p.wk_label_printed)
        new.write({"wk_label_printed": True, "wk_label_batch_id": batch.id})
        return batch

    def _wk_pickings(self):
        self.ensure_one()
        return self.picking_ids._wk_sorted()

    # ------------------------------------------------------------------ actions
    def action_print_labels(self):
        self.ensure_one()
        return self.env.ref("wayakit_shipping_labels.action_report_batch_labels") \
            .report_action(self)

    def action_print_picking_ops(self):
        self.ensure_one()
        return self.env.ref(PICKING_LETTER_REPORT).report_action(
            self._wk_pickings()._wk_ops_pickings())

    # ------------------------------------------------------------------ PDF
    def _wk_render_labels_pdf(self):
        """One PDF: for each delivery our 4x6 label, then Salla's Aramex waybill (none
        for KAUST). Pages are only added, never scaled or merged."""
        writer = PdfFileWriter()
        for batch in self:
            pickings = batch._wk_pickings()
            label_pages = batch._wk_label_pages(pickings)
            for picking, label_page in zip(pickings, label_pages):
                writer.addPage(label_page)
                for page in batch._wk_waybill_pages(picking):
                    writer.addPage(page)
        with io.BytesIO() as buffer:
            writer.write(buffer)
            return buffer.getvalue()

    def _wk_label_pages(self, pickings):
        """Our labels, one page each. One render for the whole batch; if the page count
        does not match (a label overflowed), each one is rendered alone and only its
        first page is kept."""
        Report = self.env["ir.actions.report"]
        pdf = Report._render_qweb_pdf(ORDER_LABEL_REPORT, pickings.ids)[0]
        reader = PdfFileReader(io.BytesIO(pdf), strict=False)
        if reader.getNumPages() == len(pickings):
            return [reader.getPage(i) for i in range(len(pickings))]
        _logger.warning("Shipping labels: batch %s rendered %s pages for %s labels, "
                        "rendering one by one", self.name, reader.getNumPages(),
                        len(pickings))
        if len(pickings) > MAX_ONE_BY_ONE:
            # One wkhtmltopdf call per label would outlast the request time limit.
            raise UserError(_(
                "The labels of batch %(b)s did not come out one per page (%(p)s pages for "
                "%(n)s deliveries). Tell IT; meanwhile print from each delivery.")
                % {"b": self.name, "p": reader.getNumPages(), "n": len(pickings)})
        pages = []
        for picking in pickings:
            pdf = Report._render_qweb_pdf(ORDER_LABEL_REPORT, picking.ids)[0]
            pages.append(PdfFileReader(io.BytesIO(pdf), strict=False).getPage(0))
        return pages

    def _wk_waybill_pages(self, picking):
        order = picking.sale_id.sudo()
        if not order or order.salla_is_kaust or not order.wk_waybill_attachment_id:
            return []
        raw = order.wk_waybill_attachment_id.raw
        try:
            reader = PdfFileReader(io.BytesIO(raw), strict=False)
            pages = [reader.getPage(i) for i in range(reader.getNumPages())]
        except Exception as e:  # noqa: BLE001 - a broken file must not stop the batch
            _logger.warning("Shipping labels: waybill of %s unreadable (%s)",
                            order.name, type(e).__name__)
            order.message_post(body=_(
                "Shipping labels (batch %s): the Aramex waybill PDF could not be read, it "
                "was left out. Print it from Salla.") % self.name,
                subtype_xmlid="mail.mt_note")
            return []
        if pages and not self.reprint and not all(logic.is_4x6(*_page_size(p)) for p in pages):
            order.message_post(body=_(
                "Shipping labels (batch %s): the Aramex waybill is not 4x6. It was printed "
                "as it is: check it fits the label.") % self.name,
                subtype_xmlid="mail.mt_note")
        return pages


class IrActionsReport(models.Model):
    _inherit = "ir.actions.report"

    def _render_qweb_pdf(self, report_ref, res_ids=None, data=None):
        report = self._get_report(report_ref)
        if report.report_name == LABELS_REPORT:
            if isinstance(res_ids, int):
                res_ids = [res_ids]
            batches = self.env["wk.label.batch"].browse(res_ids or [])
            batches.check_access_rights("read")
            batches.check_access_rule("read")
            return batches._wk_render_labels_pdf(), "pdf"
        return super()._render_qweb_pdf(report_ref, res_ids=res_ids, data=data)
