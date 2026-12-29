import io

from odoo import models
from odoo.tools.pdf import NameObject, NumberObject, PdfFileReader, PdfFileWriter

LABEL_REPORT = "wayakit_repurchase_label.report_repurchase_label"


class LabelBatch(models.Model):
    _inherit = "wk.label.batch"

    def action_print_repurchase_labels(self):
        self.ensure_one()
        return self._wk_pickings().action_print_repurchase_labels()


class IrActionsReport(models.Model):
    _inherit = "ir.actions.report"

    def _render_qweb_pdf(self, report_ref, res_ids=None, data=None):
        content, kind = super()._render_qweb_pdf(report_ref, res_ids=res_ids, data=data)
        # kind is "html" when Odoo's tests run without wkhtmltopdf.
        if kind == "pdf" and self._get_report(report_ref).report_name == LABEL_REPORT:
            content = self._wk_rotate_pages(content)
        return content, kind

    def _wk_rotate_pages(self, content):
        """The label is drawn landscape and leaves as 4x6 portrait, like the waybills: Ops
        never change the paper nor the orientation. /Rotate is set by hand because the
        method's name differs between PyPDF2 1.x and pypdf."""
        reader, writer = PdfFileReader(io.BytesIO(content), strict=False), PdfFileWriter()
        for i in range(reader.getNumPages()):
            page = reader.getPage(i)
            page[NameObject("/Rotate")] = NumberObject(90)
            writer.addPage(page)
        with io.BytesIO() as buffer:
            writer.write(buffer)
            return buffer.getvalue()
