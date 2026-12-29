from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from . import logic

# Customer copy printed on every label, whatever the category.
COPY_FIELDS = (
    "greeting_name_ar", "greeting_name_en", "greeting_ar", "greeting_en",
    "story_1_ar", "story_2_ar", "story_3_ar", "story_4_ar", "story_en",
    "signature_names_ar", "signature_names_en", "signature_role_ar", "signature_role_en",
    "offer_before_ar", "offer_after_ar", "offer_en", "code_label_ar", "code_label_en",
    "expiry_ar", "expiry_en", "step_1_ar", "step_1_en", "step_2_ar", "step_2_en",
    "exclusion_ar", "exclusion_en",
)
# The part Odoo fills in. Losing one prints a label without its date or percentage.
PLACEHOLDERS = {
    "greeting_name_ar": "{name}", "greeting_name_en": "{name}", "offer_en": "{percent}",
    "expiry_ar": "{date}", "expiry_en": "{date}",
}


class RepurchaseText(models.Model):
    """The label's texts: one record, edited by an administrator (the access rights let
    nobody add or delete one)."""
    _name = "wk.repurchase.text"
    _description = "Repurchase Label Texts"

    name = fields.Char(default="Label Texts", required=True, readonly=True)
    greeting_name_ar = fields.Char(string="Greeting (Arabic)", help="Must contain {name}.")
    greeting_name_en = fields.Char(string="Greeting (English)", help="Must contain {name}.")
    greeting_ar = fields.Char(string="Greeting without Name (Arabic)")
    greeting_en = fields.Char(string="Greeting without Name (English)")
    # Under the scene, right to left: one piece per drawing. English is one paragraph.
    story_1_ar = fields.Char(string="Story 1 (Arabic)")
    story_2_ar = fields.Char(string="Story 2 (Arabic)")
    story_3_ar = fields.Char(string="Story 3 (Arabic)")
    story_4_ar = fields.Char(string="Story 4 (Arabic)")
    story_en = fields.Text(string="Story (English)")
    signature_names_ar = fields.Char(string="Signature, Names (Arabic)")
    signature_names_en = fields.Char(string="Signature, Names (English)")
    signature_role_ar = fields.Char(string="Signature, Role (Arabic)")
    signature_role_en = fields.Char(string="Signature, Role (English)")
    # The percentage always comes from the code, never from these texts.
    offer_before_ar = fields.Char(string="Offer, before the % (Arabic)")
    offer_after_ar = fields.Char(string="Offer, after the % (Arabic)")
    offer_en = fields.Char(string="Offer (English)", help="Must contain {percent}.")
    code_label_ar = fields.Char(string="Code Label (Arabic)")
    code_label_en = fields.Char(string="Code Label (English)")
    expiry_ar = fields.Char(string="Expiry (Arabic)", help="Must contain {date}.")
    expiry_en = fields.Char(string="Expiry (English)", help="Must contain {date}.")
    step_1_ar = fields.Char(string="Step 1 (Arabic)")
    step_1_en = fields.Char(string="Step 1 (English)")
    step_2_ar = fields.Char(string="Step 2 (Arabic)")
    step_2_en = fields.Char(string="Step 2 (English)")
    exclusion_ar = fields.Char(string="Exclusion (Arabic)")
    exclusion_en = fields.Char(string="Exclusion (English)")

    @api.constrains(*COPY_FIELDS)
    def _check_copy(self):
        for record in self:
            for fname, part in PLACEHOLDERS.items():
                if record[fname] and part not in record[fname]:
                    raise ValidationError(_("%(field)s must contain %(part)s.") % {
                        "field": self._fields[fname].string, "part": part})
        self.env["salla.backend"]._rp_check_active()

    def _copy_values(self):
        """[(name, {field label: value})] for logic.copy_problems."""
        return [(r.name, {self._fields[f].string: r[f] for f in COPY_FIELDS}) for r in self]
