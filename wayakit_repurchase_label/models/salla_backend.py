from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.addons.salla_connector.models.salla_backend import SECRET_GROUP

from . import logic


class SallaBackend(models.Model):
    _inherit = "salla.backend"

    # Admin-only IN PYTHON, like the review rewards: they decide who gets a discount.
    rp_active = fields.Boolean(
        string="Repurchase Labels", copy=False, groups=SECRET_GROUP,
        help="On: every Salla order from Orders From gets its own discount code, created in "
             "Salla after the order is confirmed and printed on the label that goes inside "
             "the box (Shipping Labels, button 3).")
    rp_from = fields.Datetime(
        string="Orders From", copy=False, groups=SECRET_GROUP,
        help="Only orders placed from this moment get a code. Shown and typed in your own "
             "timezone (stored as UTC).")
    rp_percent = fields.Float(
        string="Discount %", default=15.0, groups=SECRET_GROUP,
        help="An order keeps the percentage it was given: changing this only affects the "
             "next orders.")
    rp_valid_days = fields.Integer(
        string="Valid Days", default=15, groups=SECRET_GROUP,
        help="Counted from the base date (day 0). The printed date never changes, also on a "
             "reprint.")
    rp_date_base = fields.Selection(
        [("purchase", "Purchase date"), ("delivery", "Estimated delivery")],
        string="Count From", default="purchase", required=True, groups=SECRET_GROUP,
        help="Estimated delivery = purchase date + Delivery Days: Salla never says when an "
             "order was delivered.")
    rp_delivery_days = fields.Integer(
        string="Delivery Days", default=0, groups=SECRET_GROUP,
        help="Used only when Count From is Estimated delivery.")
    rp_review_extra_days = fields.Integer(
        string="Extra Days for a Review", default=3, groups=SECRET_GROUP,
        help="A review left while the code is valid extends the SAME code by these days, "
             "instead of the review coupon (needs Review Rewards on). 0 = no extension: "
             "the review earns its own coupon, as on orders without a label.")
    rp_max_amount = fields.Float(
        string="Maximum Discount (SAR)", default=0.0, groups=SECRET_GROUP,
        help="0 = no maximum.")
    rp_apply_with_offers = fields.Boolean(
        string="Adds to Offers", default=True, groups=SECRET_GROUP,
        help="On: the code also works on an order that already has a Salla offer, on top "
             "of it.")
    rp_exclude_sale_products = fields.Boolean(
        string="Not on Sale Products", default=False, groups=SECRET_GROUP,
        help="On: products already on sale get no discount from the code.")
    rp_excluded_category_ids = fields.Char(
        string="Excluded Salla Categories", groups=SECRET_GROUP,
        help="Salla category numbers separated by commas. The code gives no discount on "
             "their products: the hidden category that holds WAYAPASS and the kits.")

    @api.constrains("rp_active", "rp_from", "rp_percent", "rp_valid_days", "rp_delivery_days",
                    "rp_review_extra_days", "rp_max_amount", "rp_excluded_category_ids",
                    "review_shop_url")
    def _check_rp_config(self):
        for backend in self.sudo():
            problems = logic.config_problems(
                active=backend.rp_active, date_from=backend.rp_from,
                percent=backend.rp_percent, valid_days=backend.rp_valid_days,
                delivery_days=backend.rp_delivery_days,
                review_extra_days=backend.rp_review_extra_days,
                max_amount=backend.rp_max_amount,
                category_ids=backend.rp_excluded_category_ids,
                shop_url=backend.review_shop_url)
            if backend.rp_active:
                categories = self.env["wk.repurchase.category"].sudo().search([])
                texts = self.env["wk.repurchase.text"].sudo().search([], limit=1)
                problems += logic.prefix_problems(
                    [(c.name, c.sku_prefixes) for c in categories], need_generic=True)
                problems += logic.copy_problems(
                    categories._copy_values() + texts._copy_values())
            if problems:
                raise ValidationError("\n".join(problems))

    @api.model
    def _rp_check_active(self):
        """A category or a text changed: while the labels are on nothing can be left empty,
        it would print a label with a hole."""
        self.sudo().search([("rp_active", "=", True)])._check_rp_config()
