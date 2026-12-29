from odoo import api, fields, models
from odoo.exceptions import ValidationError

from . import logic


class RepurchaseCategory(models.Model):
    """What the customer buys most, read from the SKU, decides the label's phrase and
    drawing. Odoo's product categories do not work here: packs and Sports have none."""
    _name = "wk.repurchase.category"
    _description = "Repurchase Label Category"
    _order = "sequence, id"

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    sku_prefixes = fields.Char(
        string="SKU Prefixes",
        help="Separated by commas. The longest one that matches wins: with FP-HOM on Home "
             "and FP-HOM-035 on Babies, a SKU starting with FP-HOM-035 is Babies. Empty = "
             "the generic category, used when no product matches (only one).")
    phrase_ar = fields.Char(string="Phrase (Arabic)")
    phrase_en = fields.Char(string="Phrase (English)")
    drawing = fields.Binary(
        help="The whole scene strip. Black and white without greys: the printer is thermal.")

    @api.constrains("name", "active", "sku_prefixes", "phrase_ar", "phrase_en", "drawing")
    def _check_categories(self):
        problems = logic.prefix_problems([(c.name, c.sku_prefixes) for c in self.search([])])
        for category in self:
            problems += logic.phrase_problems(category.name, category.phrase_ar, category.phrase_en)
        if problems:
            raise ValidationError("\n".join(problems))
        self.env["salla.backend"]._rp_check_active()

    @api.model
    def _prefixes(self):
        """{SKU prefix: category id} of the active categories."""
        return {prefix: category.id for category in self.search([])
                for prefix in logic.parse_prefixes(category.sku_prefixes)}

    @api.model
    def _generic(self):
        return self.search([]).filtered(
            lambda c: not logic.parse_prefixes(c.sku_prefixes))[:1]

    def _copy_values(self):
        """[(name, {field label: value})] for logic.copy_problems."""
        return [(c.name, {"Phrase (Arabic)": c.phrase_ar, "Phrase (English)": c.phrase_en,
                          "Drawing": bool(c.drawing)}) for c in self]
