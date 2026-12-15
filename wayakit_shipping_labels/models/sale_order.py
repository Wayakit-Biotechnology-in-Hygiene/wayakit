import logging
from datetime import timedelta

import requests

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.addons.salla_connector.models import mapping

from . import logic

_logger = logging.getLogger(__name__)

DOWNLOAD_TIMEOUT = (5, 20)
CRON_XMLID = "wayakit_shipping_labels.ir_cron_download_waybills"
CRON_BATCH = 50


class SaleOrder(models.Model):
    _inherit = "sale.order"

    # Salla's Aramex waybill PDF, downloaded from salla_waybill_url (salla_connector).
    # It carries the customer's name and address: a private attachment of the order.
    wk_waybill_attachment_id = fields.Many2one(
        "ir.attachment", string="Aramex Waybill (PDF)", readonly=True, copy=False,
        ondelete="set null")
    wk_waybill_tries = fields.Integer(string="Waybill Download Tries", readonly=True,
                                      copy=False)
    wk_waybill_next_try = fields.Datetime(string="Waybill Next Try", readonly=True,
                                          copy=False)
    wk_waybill_error = fields.Char(string="Waybill Download Error", readonly=True,
                                   copy=False)

    def write(self, vals):
        if "salla_waybill_url" not in vals:
            return super().write(vals)
        old = {o.id: o.sudo().salla_waybill_url or "" for o in self}
        res = super().write(vals)
        changed = self.filtered(lambda o: (o.sudo().salla_waybill_url or "") != old[o.id])
        if changed:
            changed._wk_waybill_changed(
                reissued=bool(self.env.context.get("salla_waybill_reissued")))
        return res

    def _wk_waybill_changed(self, reissued=False):
        """The waybill link changed: the PDF is downloaded again. `reissued` = a NEW
        waybill number (salla_connector's context flag): labels already printed carry the
        old waybill, so they go back to "To print" and Ops are told. A new link for the
        same waybill only re-downloads. Runs inside the Salla import: never raises."""
        orders = self.sudo()
        try:
            with self.env.cr.savepoint():
                atts = orders.mapped("wk_waybill_attachment_id")
                orders.write({"wk_waybill_attachment_id": False, "wk_waybill_tries": 0,
                              "wk_waybill_next_try": False, "wk_waybill_error": False})
                atts.unlink()
                if orders.filtered("salla_waybill_url"):
                    cron = self.env.ref(CRON_XMLID, raise_if_not_found=False)
                    if cron:
                        cron._trigger()
        except Exception as e:  # noqa: BLE001
            _logger.warning("Shipping labels: waybill change not applied to %s (%s)",
                            ", ".join(self.mapped("name")), type(e).__name__)
            return
        if not reissued:
            return
        printed = orders.mapped("picking_ids").filtered(
            lambda p: p.picking_type_code == "outgoing" and p.wk_label_printed
            and p.state not in ("done", "cancel"))
        for order in printed.mapped("sale_id"):
            try:
                with self.env.cr.savepoint():
                    printed.filtered(lambda p: p.sale_id == order).write(
                        {"wk_label_printed": False})
                    order._salla_ops_alert(
                        _("Aramex waybill re-issued after printing"),
                        _("Shipping labels: Salla issued a new Aramex waybill for this order "
                          "after its labels were printed. Throw away the old waybill; the "
                          "delivery is back in Shipping Labels to print."))
            except Exception as e:  # noqa: BLE001
                _logger.warning("Shipping labels: re-issue of %s not flagged (%s)",
                                order.name, type(e).__name__)

    # ------------------------------------------------------------------ download
    @api.model
    def _wk_cron_download_waybills(self):
        """Download Salla's waybill PDF of the orders that have its link and no PDF yet.
        Never inside the webhook (salla_connector rule 3). Commit per order."""
        now = fields.Datetime.now()
        orders = self.sudo().search([
            ("salla_waybill_url", "!=", False),
            ("wk_waybill_attachment_id", "=", False),
            ("state", "=", "sale"),
            ("salla_is_kaust", "=", False),
            ("wk_waybill_tries", "<", logic.MAX_DOWNLOAD_TRIES),
            "|", ("wk_waybill_next_try", "=", False), ("wk_waybill_next_try", "<=", now),
        ], order="id", limit=CRON_BATCH)
        for order in orders:
            order._wk_download_waybill_safe()
            self.env.cr.commit()
        if len(orders) == CRON_BATCH:
            self.env.ref(CRON_XMLID).sudo()._trigger()

    def _wk_download_waybill_safe(self):
        self.ensure_one()
        try:
            with self.env.cr.savepoint():
                self._wk_download_waybill()
        except Exception as e:  # noqa: BLE001 - one bad order never stops the others
            # Never the URL nor the body in the log: the PDF holds the customer's address.
            _logger.warning("Shipping labels: waybill of %s not downloaded (%s)",
                            self.name, type(e).__name__)
            self._wk_download_failed(type(e).__name__)

    def _wk_download_waybill(self):
        self.ensure_one()
        order = self.sudo()
        url = order.salla_waybill_url or ""
        if not mapping.is_allowed_label_url(url):
            raise ValueError("link not allowed")
        response = requests.get(url, timeout=DOWNLOAD_TIMEOUT, allow_redirects=False,
                                stream=True, headers={"Accept-Encoding": "identity"})
        try:
            if response.status_code != 200:
                raise ValueError("HTTP %s" % response.status_code)
            try:
                length = int(response.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            if length > logic.MAX_WAYBILL_BYTES:
                raise ValueError("file too big")
            buffer = bytearray()
            # Raw bytes (no gzip inflation) read in bounded pieces.
            while True:
                chunk = response.raw.read(64 * 1024, decode_content=False)
                if not chunk:
                    break
                buffer += chunk
                if len(buffer) > logic.MAX_WAYBILL_BYTES:
                    raise ValueError("file too big")
            content = bytes(buffer)
        finally:
            response.close()
        if not logic.pdf_ok(content):
            raise ValueError("not a PDF")
        tracking = mapping.text(order.salla_tracking_number) or order.name
        att = self.env["ir.attachment"].sudo().create({
            "name": "Aramex waybill %s.pdf" % tracking,
            "raw": content,
            "mimetype": "application/pdf",
            "res_model": "sale.order",
            "res_id": order.id,
            "public": False,
        })
        order.write({"wk_waybill_attachment_id": att.id, "wk_waybill_error": False,
                     "wk_waybill_next_try": False})
        _logger.info("Shipping labels: waybill of %s downloaded (%s bytes)",
                     order.name, len(content))

    def _wk_download_failed(self, reason):
        order = self.sudo()
        tries = order.wk_waybill_tries + 1
        wait = logic.retry_minutes(tries)
        order.write({
            "wk_waybill_tries": tries,
            "wk_waybill_error": reason[:100],
            "wk_waybill_next_try": fields.Datetime.now() + timedelta(minutes=wait)
            if wait else False,
        })
        if wait is None:
            body = _("Shipping labels: Salla's Aramex waybill PDF could not be downloaded "
                     "after %(n)s tries (%(r)s). The order will not appear in the label "
                     "batch: print the waybill from Salla, or press 'Retry Waybill "
                     "Download' on the order.") % {"n": tries, "r": reason}
            try:
                with self.env.cr.savepoint():
                    order._salla_ops_alert(_("Waybill PDF not downloaded"), body)
            except Exception as e:  # noqa: BLE001
                _logger.warning("Shipping labels: alert for %s not created (%s)",
                                order.name, type(e).__name__)

    def action_wk_retry_waybill(self):
        if not self.env.user.has_group("stock.group_stock_user"):
            raise UserError(_("Only Inventory users can retry the waybill download."))
        orders = self.sudo().filtered(lambda o: o.salla_waybill_url and not o.salla_is_kaust)
        if not orders:
            raise UserError(_("Salla has not sent this order's waybill PDF link yet."))
        orders.write({"wk_waybill_tries": 0, "wk_waybill_next_try": False,
                      "wk_waybill_error": False})
        self.env.ref(CRON_XMLID).sudo()._trigger()
        return True

    def action_wk_print_shipping_labels(self):
        """Print (again) the labels of this order's deliveries: extra boxes, a lost label."""
        pickings = self.picking_ids.filtered(
            lambda p: p.picking_type_code == "outgoing" and p.state != "cancel")
        return pickings.action_wk_print_shipping_labels()
