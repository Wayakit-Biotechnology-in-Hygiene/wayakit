import json
import logging

from odoo import SUPERUSER_ID, tools
from odoo.http import request

from odoo.addons.website.controllers.form import WebsiteForm

from ..models import mapping
from ..models.website import MODULE

_logger = logging.getLogger(__name__)

LEAD_TEAM_PARAM = MODULE + '.lead_team_id'
LEAD_TAG_XMLID = MODULE + '.crm_tag_b2b_ksa_web'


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
                self._wk_b2b_ksa_create_lead(kwargs)
        return response

    def _wk_b2b_ksa_create_lead(self, form):
        """Copy a B2B KSA form submission into the CRM of the website's company.

        The e-mail is what the team relies on, so the lead must never cost it: any failure is
        rolled back to the savepoint and logged, and the visitor still gets the thank-you.
        The submitted values are never logged (personal data).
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
