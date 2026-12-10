import json
import logging

from markupsafe import Markup

from odoo import SUPERUSER_ID, tools
from odoo.http import request

from odoo.addons.website.controllers.form import WebsiteForm

from ..models import mapping
from ..models.website import MODULE

_logger = logging.getLogger(__name__)

LEAD_TEAM_PARAM = MODULE + '.lead_team_id'
LEAD_TAG_XMLID = MODULE + '.crm_tag_b2b_ksa_web'
LEAD_NOTIFY_PARAM = MODULE + '.lead_notify_users'


class WkB2bKsaWebsiteForm(WebsiteForm):

    def insert_attachment(self, model, id_record, files):
        # None of the B2B KSA forms has a file input, and mail.mail sends files right away, From
        # the company address, to the internal recipients: drop anything a visitor posts.
        if files and model.sudo().model == 'mail.mail' and request.website \
                and request.website._wk_b2b_ksa_is_this_website():
            _logger.warning(
                "%s: %s file(s) posted to a form of website %s ignored",
                MODULE, len(files), request.website.id,
            )
            return
        return super().insert_attachment(model, id_record, files)

    def _handle_website_form(self, model_name, **kwargs):
        response = super()._handle_website_form(model_name, **kwargs)
        # Only after Odoo accepted the submission: the mail.mail exists, its signature was
        # checked and it was sent. Errors come back as {'error': ...} / {'error_fields': ...}
        # / false, and must not produce a lead.
        if model_name == 'mail.mail' and request.website \
                and request.website._wk_b2b_ksa_is_this_website():
            try:
                result = json.loads(response)
            except (TypeError, ValueError):
                result = None
            if isinstance(result, dict) and result.get('id'):
                lead = self._wk_b2b_ksa_create_lead(kwargs)
                if lead:
                    self._wk_b2b_ksa_notify_lead(lead, kwargs)
        return response

    def _wk_b2b_ksa_create_lead(self, form):
        """Copy a B2B KSA form submission into the CRM of the website's company.

        The e-mail is what the team relies on, so the lead must never cost it: any failure is
        rolled back to the savepoint and logged, and the visitor still gets the thank-you.
        The submitted values are never logged (personal data). Returns the lead, or None.
        """
        website = request.website
        try:
            with request.env.cr.savepoint():
                company = website.company_id
                env = request.env(su=True)
                values = mapping.lead_values(form)
                values.update({
                    'email_from': tools.email_normalize(values['email_from'] or '') or values['email_from'],
                    # Escaped here: the visitor's text never reaches the lead as markup.
                    'description': tools.plaintext2html(values['description']),
                    'company_id': company.id,
                    # No salesperson and, unless configured, no team: crm's defaults would
                    # put the superuser (the request runs sudo) on every lead.
                    'user_id': False,
                })
                team = self._wk_b2b_ksa_lead_team(env, company)
                values['team_id'] = team.id
                values['type'] = self._wk_b2b_ksa_lead_type(env, team)
                tag = env.ref(LEAD_TAG_XMLID, raise_if_not_found=False)
                if tag:
                    values['tag_ids'] = [(6, 0, tag.ids)]
                medium = env.ref('utm.utm_medium_website', raise_if_not_found=False)
                if medium:
                    values['medium_id'] = medium.id
                lead = env['crm.lead'].with_company(company).with_context(
                    mail_create_nosubscribe=True,
                ).create(values)
                _logger.info("%s: lead %s created from a form of website %s", MODULE, lead.id, website.id)
        except Exception:
            _logger.exception(
                "%s: could not create the CRM lead for a form of website %s (the e-mail was sent)",
                MODULE, website.id,
            )
            return None
        return lead

    def _wk_b2b_ksa_notify_lead(self, lead, form):
        """Make the users of the lead_notify_users parameter followers of the lead and post one
        message to them, so each is notified per their own preference (e-mail or Odoo inbox).

        Own savepoint, after the lead's: a failure here never costs the lead nor the e-mail.
        The notification e-mails are queued/sent after commit, so they cannot roll it back.
        """
        try:
            with request.env.cr.savepoint():
                env = request.env(su=True)
                company = request.website.company_id
                users = self._wk_b2b_ksa_notify_users(env, company)
                if not users:
                    return
                partners = users.partner_id
                lead = lead.with_env(env)
                lead.message_subscribe(partner_ids=partners.ids)
                title, lines = mapping.lead_notification(form)
                # Markup % escapes every argument: the visitor's text never becomes markup.
                body = Markup('<p>%s</p><ul>%s</ul>') % (title, Markup('').join(
                    Markup('<li>%s: %s</li>') % line for line in lines
                ))
                # crm.lead._message_post_after_hook makes a recipient whose e-mail is the lead's
                # the customer of every open lead with that e-mail (e.g. a test submitted with
                # Luisa's address). Such a recipient stays a follower, so is still notified.
                recipients = partners.filtered(lambda p: not (
                    (lead.email_normalized and p.email_normalized == lead.email_normalized)
                    or (lead.email_from and p.email == lead.email_from)
                ))
                # Never the public user as author: the company, else OdooBot.
                author = company.partner_id or env.ref('base.partner_root')
                # nosubscribe: the request user (public) is inactive, so message_post would make
                # the author (the company partner) a follower, and every later Discussion
                # message on the lead would be e-mailed to the company address.
                # subject: the default is the lead's name, visitor text easy to confuse with the
                # form e-mail.
                lead.with_context(mail_create_nosubscribe=True).message_post(
                    subject=title,
                    body=body,
                    message_type='comment',
                    subtype_xmlid='mail.mt_comment',
                    partner_ids=recipients.ids,
                    author_id=author.id,
                )
                _logger.info("%s: lead %s notified to %s user(s)", MODULE, lead.id, len(users))
        except Exception:
            _logger.exception("%s: could not notify lead %s (the lead and the e-mail were kept)", MODULE, lead.id)

    def _wk_b2b_ksa_notify_users(self, env, company):
        """Active internal users whose login is listed in the parameter and who may work in
        `company`. Unknown or ignored entries are logged by login only; empty param -> none.
        """
        logins = mapping.parse_logins(env['ir.config_parameter'].get_param(LEAD_NOTIFY_PARAM, ''))
        users = env['res.users']
        if not logins:
            return users
        # Compared in Python: '=ilike' would read "_" and "%" in a login as wildcards.
        by_login = {
            user.login.lower(): user
            for user in env['res.users'].search([('share', '=', False)])
            if user.login
        }
        for login in logins:
            user = by_login.get(login)
            if not user:
                _logger.warning(
                    "%s: %s lists %s, which is no active internal user: not notified",
                    MODULE, LEAD_NOTIFY_PARAM, login,
                )
            elif company not in user.company_ids:
                _logger.warning(
                    "%s: %s lists %s, who is not allowed in company %s: not notified",
                    MODULE, LEAD_NOTIFY_PARAM, login, company.id,
                )
            else:
                users |= user
        return users

    def _wk_b2b_ksa_lead_team(self, env, company):
        """The sales team named by the system parameter, unless it belongs to another company.

        A team without company is valid for every company, so it is kept.
        """
        team_id = mapping.parse_id(env['ir.config_parameter'].get_param(LEAD_TEAM_PARAM, ''))
        team = env['crm.team'].browse(team_id).exists() if team_id else env['crm.team']
        if team and team.company_id and team.company_id != company:
            _logger.warning(
                "%s: system parameter %s names a team of another company, lead left without team",
                MODULE, LEAD_TEAM_PARAM,
            )
            return env['crm.team']
        return team

    def _wk_b2b_ksa_lead_type(self, env, team):
        """'lead' or 'opportunity', as website_crm decides it for its own forms.

        crm.lead's default checks crm.group_use_lead on the request user, who is the public
        user here: every submission would land in the Pipeline even with Leads enabled.
        """
        if team:
            use_leads = team.use_leads
        else:
            use_leads = env['res.users'].browse(SUPERUSER_ID).has_group('crm.group_use_lead')
        return 'lead' if use_leads else 'opportunity'
