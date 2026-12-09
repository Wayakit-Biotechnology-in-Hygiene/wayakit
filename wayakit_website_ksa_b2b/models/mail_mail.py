import logging

from odoo import models, tools

from . import mapping
from .website import MODULE

_logger = logging.getLogger(__name__)

RECIPIENTS_PARAM = MODULE + '.form_email_to'


class MailMail(models.Model):
    _inherit = 'mail.mail'

    def website_form_input_filter(self, request, values):
        """Recipients and headers of the B2B KSA website forms ("send an e-mail" forms).

        The addresses never appear in the page (the HTML is public and would be scraped):
        they come from the system parameter wayakit_website_ksa_b2b.form_email_to, set by hand.
        On B2B KSA any recipient sent by the browser is overwritten, so no form of that website
        can be used to send mail to arbitrary addresses. Other websites (B2B MX, KSA Website)
        are left untouched.
        """
        parent = getattr(super(), 'website_form_input_filter', None)
        if parent:
            values = parent(request, values)
        website = request.website
        if not website or not website._wk_b2b_ksa_is_this_website():
            return values
        param = self.env['ir.config_parameter'].sudo().get_param(RECIPIENTS_PARAM, '').strip()
        email_to = tools.email_split_and_format(param)
        if not email_to:
            # Empty or without any valid address (typo): the company inbox rather than nobody.
            # The value itself is never logged.
            email_to = tools.email_split_and_format(website.company_id.email or '')
            _logger.warning(
                "%s: system parameter %s is %s, form of website %s sent to the company address",
                MODULE, RECIPIENTS_PARAM, 'invalid' if param else 'empty', website.id,
            )
        values['email_to'] = ','.join(email_to)
        if not values['email_to']:
            # The visitor still sees the thank-you message (and the CRM lead keeps the data):
            # make the undelivered e-mail visible.
            _logger.error(
                "%s: no recipient for the forms of website %s (set %s or the company e-mail)",
                MODULE, website.id, RECIPIENTS_PARAM,
            )
        values.pop('email_cc', None)
        values.pop('email_bcc', None)
        # Whitelisted for mail.mail by website (mail_mail_data.xml): a plain-text
        # attachment_ids=<id> would be turned into (6, 0, [id]) and the record is created as
        # superuser, so send() would mail ANY ir.attachment (invoice, payslip, ...) to the
        # inbox with the visitor as Reply-To. No KSA form posts either field.
        values.pop('attachment_ids', None)
        values.pop('record_name', None)
        values['subject'] = mapping.clean_subject(values.get('subject'))
        # Reply-To: one well-formed address or none (the raw value stays in the body, where
        # the form controller lists it as "email").
        if 'email_from' in values:
            values['email_from'] = tools.email_normalize(values['email_from'] or '') or False
        # Our forms never send a body: the body is the list of fields, escaped by the controller.
        values.pop('body_html', None)
        return values
