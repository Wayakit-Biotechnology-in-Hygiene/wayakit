import logging

from odoo import _, api, fields, models
from odoo.addons.salla_connector.models import mapping

from .repurchase_coupon import CRON_XMLID

_logger = logging.getLogger(__name__)

# Whoever reads the codes: an accountant or a portal user reads orders, not codes.
CODE_GROUPS = "stock.group_stock_user,sales_team.group_sale_salesman"


class SaleOrder(models.Model):
    _inherit = "sale.order"

    repurchase_coupon_ids = fields.One2many(
        "wk.repurchase.coupon", "order_id", string="Repurchase Codes", copy=False,
        groups=CODE_GROUPS)
    repurchase_coupon_id = fields.Many2one(
        "wk.repurchase.coupon", string="Repurchase Code",
        compute="_compute_repurchase_coupon_id", compute_sudo=True, groups=CODE_GROUPS,
        help="For message templates: repurchase_coupon_id.code and "
             "repurchase_coupon_id.effective_expiry.")

    @api.depends("repurchase_coupon_ids")
    def _compute_repurchase_coupon_id(self):
        for order in self:
            order.repurchase_coupon_id = order.repurchase_coupon_ids[:1]

    def _rp_cancelled(self):
        self.ensure_one()
        return self.state == "cancel" or mapping.is_cancel_status(self.salla_status)

    # ------------------------------------------------------------------ Salla import
    def _salla_confirm(self):
        """Wake the codes cron, so that the code is ready before Ops print. Only a trigger,
        in a savepoint: this runs in the import of a paid order and must never stop it."""
        confirmed = super()._salla_confirm()
        if confirmed:
            try:
                with self.env.cr.savepoint():
                    if self.salla_backend_id.sudo().rp_active:
                        self.env.ref(CRON_XMLID).sudo()._trigger()
            except Exception as e:  # noqa: BLE001 - the 15 min interval picks it up
                _logger.warning("Repurchase labels: cron not woken for %s (%s)", self.name,
                                type(e).__name__)
        return confirmed

    @api.model
    def _create_from_salla(self, backend, order, plan, products, buyer=None):
        """After the import: was it paid with one of our codes? Never stops the import."""
        so = super()._create_from_salla(backend, order, plan, products, buyer=buyer)
        if so:
            try:
                with self.env.cr.savepoint():
                    self.env["wk.repurchase.coupon"].sudo()._link_redemption(so)
            except Exception as e:  # noqa: BLE001
                _logger.warning("Repurchase labels: code used in %s not linked (%s)", so.name,
                                type(e).__name__)
        return so

    # ------------------------------------------------------------------ review
    def _rp_review_coupon(self):
        """The order's code, when a review extends it instead of earning the review coupon.
        Only a printed one: a customer whose box had no label never saw the code, and the
        review earns the usual coupon. Never on an order whose review coupon was already
        started: it ends as it began (no second reward, none abandoned in flight)."""
        self.ensure_one()
        order = self.sudo()
        if order.salla_backend_id.rp_review_extra_days < 1 \
                or order.salla_review_coupon_attempted:
            return self.env["wk.repurchase.coupon"]
        return order.repurchase_coupon_id.filtered(
            lambda c: c.state == "created" and c.printed_at)

    def _salla_review_reward(self, review, commit=None):
        coupon = self._rp_review_coupon()
        if coupon:
            return coupon._extend_for_review(review, commit=commit)
        return super()._salla_review_reward(review, commit=commit)

    def _salla_review_give_up(self, detail):
        coupon = self._rp_review_coupon()
        if not coupon:
            return super()._salla_review_give_up(detail)
        coupon._extension_failed(
            _("no confirmed answer from Salla after repeated tries: %s") % detail)

    # ------------------------------------------------------------------ printing
    def action_print_repurchase_labels(self):
        return self.env["wk.repurchase.coupon"]._action_print(self)
