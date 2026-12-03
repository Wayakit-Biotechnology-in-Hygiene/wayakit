# -*- coding: utf-8 -*-
import logging
import re

from markupsafe import Markup

from odoo import api, models
from odoo.tools import html2plaintext

_logger = logging.getLogger(__name__)

# Saudi National Address short code: 4 letters followed by 4 digits (e.g. RRRD2929).
_SHORT_CODE_RE = re.compile(r'\b([A-Za-z]{4}\d{4})\b')


class WhatsappMessage(models.Model):
    _inherit = 'whatsapp.message'

    @api.model_create_multi
    def create(self, vals_list):
        messages = super().create(vals_list)
        # Capture is best-effort: a parsing problem must never block message creation.
        try:
            messages._wayakit_capture_national_short_code()
        except Exception:  # noqa: BLE001
            _logger.exception("Failed to capture National Address short code from WhatsApp message")
        return messages

    def _wayakit_capture_national_short_code(self):
        """Scan inbound WhatsApp messages for a Saudi National Address short code,
        store it on the related customer (on the order's delivery address when the
        conversation comes from a sale order), and confirm back over WhatsApp.

        A reply always reflects the customer's latest intent, so a new valid code
        overwrites whatever was stored before (this is how the customer corrects a
        wrong code). On every valid code we send an automatic WhatsApp confirmation
        stating the stored value and how to correct it, except when the
        conversation comes from a Salla order: the code is still captured, but
        Salla customers only get Salla templates and Salla already provides the
        short code with the order address, so the auto-reply is skipped."""
        for msg in self:
            if msg.message_type != 'inbound':
                continue

            plain = html2plaintext(msg.body or '').strip()
            if not plain:
                continue

            match = _SHORT_CODE_RE.search(plain)
            if not match:
                continue

            short_code = match.group(1).upper()

            source = msg._wayakit_find_source_document()
            partner = msg._wayakit_resolve_partner(source)
            if not partner:
                _logger.info(
                    "WhatsApp short code %s found but no partner could be resolved (message %s)",
                    short_code, msg.id,
                )
                continue

            # A code sent about an order belongs to where that order ships: its
            # delivery address (the customer itself on most website orders).
            partner = self._wayakit_short_code_target(source, partner)

            # Overwrite on every reply: the latest code the customer sends wins
            # (this is how the customer corrects a wrong code).
            if partner.x_national_short_code != short_code:
                partner.sudo().write({'x_national_short_code': short_code})
                partner.message_post(
                    body=Markup("✅ National Address short code captured via WhatsApp: <b>%s</b>") % short_code,
                    message_type='notification',
                    subtype_xmlid='mail.mt_note',
                )
                # The source is the latest outgoing WhatsApp to this number, which may
                # be about an older order (e.g. the 14-day review message): say on the
                # order which address took the code, so Ops can spot a mismatch.
                msg._wayakit_note_short_code_on_order(source, partner, short_code)

            if self._wayakit_is_salla_order(source):
                _logger.info(
                    "WhatsApp short code: confirmation reply skipped for Salla order sale.order(%s) (message %s)",
                    source.id, msg.id,
                )
                continue

            # Confirm back to the customer over WhatsApp (within the 24h window).
            msg._wayakit_send_short_code_confirmation(short_code)

    @api.model
    def _wayakit_short_code_target(self, source, partner):
        """The contact the captured code is written on: the delivery address of a
        sale order source (sale.order's x_national_short_code shows that one), else
        ``partner`` as resolved. Checked by field presence: other documents (and a
        source without a delivery address) keep the resolved partner."""
        if (source and source._name == 'sale.order'
                and 'partner_shipping_id' in source._fields and source.partner_shipping_id):
            return source.partner_shipping_id
        return partner

    def _wayakit_note_short_code_on_order(self, source, partner, short_code):
        """Internal note on a sale order source naming the address the captured code
        was written on. Best effort: a failed note never undoes the capture."""
        if not source or source._name != 'sale.order':
            return
        try:
            with self.env.cr.savepoint():
                source.sudo().message_post(
                    body=Markup(
                        "National Address short code <b>%s</b> received via WhatsApp and "
                        "saved on the delivery address <b>%s</b>. If the customer meant "
                        "another order, correct both addresses.") % (
                            short_code, partner.display_name),
                    message_type='comment',
                    subtype_xmlid='mail.mt_note',
                )
        except Exception:
            _logger.warning("WhatsApp short code: note on sale.order(%s) failed (message %s)",
                            source.id, self.id)

    @api.model
    def _wayakit_is_salla_order(self, source):
        """True when the source document is an order imported from Salla.

        Checked by field presence because this module must not depend on
        ``salla_connector``: without it installed no order is ever Salla."""
        return bool(
            source
            and source._name == 'sale.order'
            and 'salla_order_id' in source._fields
            and source.salla_order_id
        )

    def _wayakit_send_short_code_confirmation(self, short_code):
        """Send an automatic WhatsApp reply confirming the stored short code.

        Not called for Salla orders (see ``_wayakit_capture_national_short_code``).
        Best-effort: a send failure must never break capture. Only valid inside
        WhatsApp's 24h customer-service window, which always holds here because the
        customer just messaged us. Posting to the channel with message_type
        ``whatsapp_message`` creates an outbound message and triggers the send
        (see ``discuss.channel.message_post``). The outbound reply is never
        re-captured because capture only processes inbound messages."""
        self.ensure_one()
        mail_msg = self.mail_message_id
        if not (mail_msg and mail_msg.model == 'discuss.channel' and mail_msg.res_id):
            return
        channel = self.env['discuss.channel'].browse(mail_msg.res_id).exists()
        if not channel or channel.channel_type != 'whatsapp':
            return
        # Arabic first, then English (text reviewed by Customer Relations).
        body = Markup(
            "✅ تم حفظ الرمز المختصر لعنوانك الوطني: <b>%(code)s</b>.<br/><br/>"
            "إذا كان صحيحاً فلا داعي للرد. وإذا كان خاطئاً، فقط أرسل الرمز الصحيح مرة أخرى "
            "(4 أحرف + 4 أرقام، مثال: RRRD2929).<br/><br/>—<br/><br/>"
            "✅ We saved your National Address short code: <b>%(code)s</b>.<br/><br/>"
            "If this is correct, no need to reply. If it is wrong, just send the "
            "correct code again (4 letters + 4 numbers, e.g. RRRD2929)."
        ) % {'code': short_code}
        try:
            channel.sudo().message_post(body=body, message_type='whatsapp_message')
        except Exception:  # noqa: BLE001
            _logger.exception(
                "Failed to send WhatsApp short code confirmation (message %s)", self.id,
            )

    def _wayakit_find_source_document(self):
        """Return the document (e.g. a sale order) this conversation was started
        from, or ``False`` when none carrying a customer can be found.

        Only documents with a ``partner_id`` count, so the record returned is
        always one the customer can be resolved from:
          1. The real WhatsApp flow does NOT anchor the channel to the source
             document, but the *outbound* message that "Send WhatsApp" creates
             from a sale order keeps ``mail_message_id.model == 'sale.order'``.
             Inbound replies share the same ``mobile_number_formatted``, so we
             walk the most recent outbound messages for that number and take
             the originating document.
          2. The originating document via the channel (kept for flows where the
             channel *is* anchored to the source record).
        """
        self.ensure_one()
        mail_msg = self.mail_message_id

        # 1) Anchor on the most recent outbound WhatsApp for this number that
        #    was sent from a document carrying a customer (e.g. a sale order).
        if self.mobile_number_formatted:
            outbound = self.search([
                ('message_type', '=', 'outbound'),
                ('mobile_number_formatted', '=', self.mobile_number_formatted),
            ], order='id desc')
            for out in outbound:
                src_msg = out.mail_message_id
                if (src_msg and src_msg.model and src_msg.res_id
                        and src_msg.model != 'discuss.channel'):
                    source = self.env[src_msg.model].browse(src_msg.res_id).exists()
                    if source and 'partner_id' in source._fields and source.partner_id:
                        _logger.info(
                            "WhatsApp short code: resolved partner from outbound %s -> %s(%s) for message %s",
                            out.id, src_msg.model, src_msg.res_id, self.id,
                        )
                        return source

        # 2) Anchor on the originating document via the channel.
        if mail_msg and mail_msg.model == 'discuss.channel' and mail_msg.res_id:
            channel = self.env['discuss.channel'].browse(mail_msg.res_id).exists()
            source_msg = channel.whatsapp_mail_message_id if channel else False
            if source_msg and source_msg.model and source_msg.res_id:
                source = self.env[source_msg.model].browse(source_msg.res_id).exists()
                if source and 'partner_id' in source._fields and source.partner_id:
                    return source

        return False

    def _wayakit_resolve_partner(self, source=None):
        """Resolve the customer this inbound message belongs to.

        Resolution order, most reliable first:
          1-2. The customer of the document the conversation was started from
             (see ``_wayakit_find_source_document``). This is the stable
             account reused across orders, so the customer is not asked again.
          3. The WhatsApp contact tied to the channel (``author_id``).
          4. A phone-number lookup as a last resort.

        ``source`` is the result of ``_wayakit_find_source_document`` when the
        caller already has it (``False`` = looked up, none found); ``None``
        looks it up here.
        """
        self.ensure_one()
        mail_msg = self.mail_message_id

        if source is None:
            source = self._wayakit_find_source_document()
        if source:
            return source.partner_id

        # 3) The WhatsApp contact for this conversation.
        if mail_msg and mail_msg.author_id:
            _logger.info(
                "WhatsApp short code: using channel contact (no source document) for message %s",
                self.id,
            )
            return mail_msg.author_id

        # 4) Phone-number fallback.
        if self.mobile_number_formatted:
            partner = self.env['res.partner'].search([
                '|',
                ('phone', 'like', self.mobile_number_formatted),
                ('mobile', 'like', self.mobile_number_formatted),
            ], limit=1)
            if partner:
                _logger.info(
                    "WhatsApp short code: resolved partner by phone fallback for message %s",
                    self.id,
                )
            return partner

        return self.env['res.partner']
