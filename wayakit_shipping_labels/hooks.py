from datetime import timedelta

from odoo import fields

from .models import logic


def post_init_hook(env):
    """Labels only for orders from 3 days before the install: older open deliveries
    (forgotten ones included) never land in the first batch. Editable afterwards."""
    ICP = env["ir.config_parameter"].sudo()
    if not ICP.get_param(logic.FROM_DATE_PARAM):
        start = fields.Datetime.now() - timedelta(days=logic.FROM_DATE_DAYS_BACK)
        ICP.set_param(logic.FROM_DATE_PARAM, fields.Datetime.to_string(start))
