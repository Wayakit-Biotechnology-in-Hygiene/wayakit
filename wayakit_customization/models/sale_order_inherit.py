# -*- coding: utf-8 -*-
import logging

from odoo import api, fields, models
from odoo.exceptions import UserError

from .review_text import (DEFAULT_BASE_URL, REVIEW_ANCHOR, build_review_text,
                          build_salla_review_text, parse_template_id,
                          salla_template_layout)

_logger = logging.getLogger(__name__)

# Campaign 16 widened to Salla orders: their review link and (optional) own template.
# Set by hand in Settings > Technical > System Parameters (no salla_connector dependency).
SALLA_REVIEW_URL_PARAM = 'wayakit.salla_review_orders_url'
SALLA_REVIEW_TEMPLATE_PARAM = 'wayakit.salla_review_whatsapp_template_id'

# "Car Wash Loyalty – Buy 4 Get 1 Free". Created in the UI, no xmlid, so
# matched by ID (same in prod and staging copies)
CARWASH_LOYALTY_PROGRAM_ID = 13


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    # The DELIVERY address's code, not the customer's: Ops copy it from here onto the
    # Aramex waybill, and a repeat customer can ship to another address (a delivery
    # child) than the one on their contact. Was related to partner_id until 1.0.57.
    x_national_short_code = fields.Char(
        compute='_compute_x_national_short_code',
        inverse='_inverse_x_national_short_code',
        search='_search_x_national_short_code',
        string="National Address Short Code",
        size=8,
        readonly=False,
        store=False,
        # Like the related field it replaces: readable by whoever can read the order.
        compute_sudo=True,
        help="Saudi National Address short code of this order's delivery address. Empty "
             "when the delivery address has none: the customer's own code belongs to "
             "another building. Editing it here writes it on the delivery address, so "
             "other orders shipping there reuse it.",
    )

    # No fallback to the customer's code (Mafer, 2026-12-03): on an order shipping to a
    # delivery child it would show another building's code, which Ops copy onto the
    # waybill. When the order ships to the customer's own contact, partner_shipping_id
    # IS the customer, so it shows the same code as before.
    @api.depends('partner_shipping_id.x_national_short_code', 'partner_id.x_national_short_code')
    def _compute_x_national_short_code(self):
        for order in self:
            ship = order.partner_shipping_id or order.partner_id
            order.x_national_short_code = ship.x_national_short_code

    def _inverse_x_national_short_code(self):
        for order in self:
            target = order.partner_shipping_id or order.partner_id
            code = (order.x_national_short_code or '').strip().upper() or False
            if target and (target.x_national_short_code or False) != code:
                target.write({'x_national_short_code': code})

    def _search_x_national_short_code(self, operator, value):
        # Same rule as the compute: the delivery address's code; the customer's only
        # when the order has no delivery address at all.
        return ['|',
                '&', ('partner_shipping_id', '!=', False),
                ('partner_shipping_id.x_national_short_code', operator, value),
                '&', ('partner_shipping_id', '=', False),
                ('partner_id.x_national_short_code', operator, value)]

    def _get_confirmation_template(self):
        """Send the B2B confirmation template when the channel is B2B.

        "Channel" on the SO form is the Studio field x_studio_channel ('B2B'/'B2C'),
        NOT the UTM medium_id: 1047 orders carry x_studio_channel, only 6 carry
        medium_id. Studio fields live in the DB and never reach git, hence the
        _fields guard.

        Also covers the manual "Send by Email" button on a confirmed order,
        which routes here through _find_mail_template().
        """
        self.ensure_one()
        template = self.env.ref(
            'wayakit_customization.mail_template_sale_confirmation_b2b',
            raise_if_not_found=False,
        )
        if not template or 'x_studio_channel' not in self._fields:
            # Data file never loaded, or the Studio field was renamed/dropped.
            # Without this log the B2C fallback below is silent.
            _logger.warning(
                "B2B confirmation template disabled on %s: template=%s, has x_studio_channel=%s",
                self.name, template, 'x_studio_channel' in self._fields,
            )
        elif self.x_studio_channel == 'B2B':
            return template
        else:
            _logger.info(
                "%s: channel %r is not B2B, using default confirmation template",
                self.name, self.x_studio_channel,
            )
        # ponytail: a missing/deleted record degrades to B2C, never blocks confirmation.
        return super()._get_confirmation_template()

    def _wayakit_review_text(self):
        """One-line 'Product: review link' list for this order, '' if nothing to review.

        Filter agreed on the ticket: skip delivery lines and keep only products
        whose template has a website_url (an unpublished product has no review
        page). Deduplicated by product.template so two variants of the same
        product give one link.
        """
        self.ensure_one()
        base_url = (self.website_id.get_base_url() if self.website_id else DEFAULT_BASE_URL).rstrip('/')
        items, seen = [], set()
        for line in self.order_line:
            # wayakit_customization does not depend on `delivery`, so is_delivery
            # may not exist on this database's sale.order.line.
            if line.display_type or getattr(line, 'is_delivery', False):
                continue
            tmpl = line.product_id.product_tmpl_id
            if not tmpl or tmpl.id in seen or not tmpl.website_url:
                continue
            seen.add(tmpl.id)
            items.append((tmpl.name, '%s%s%s' % (base_url, tmpl.website_url, REVIEW_ANCHOR)))
        return build_review_text(items)

    def _wayakit_is_salla_order(self):
        """Imported by salla_connector. Checked through _fields: this module must work
        (and install) without salla_connector."""
        self.ensure_one()
        return 'salla_order_id' in self._fields and bool(self.salla_order_id)

    def _wayakit_salla_review_template(self, default):
        """Template for a Salla order: the one in ir.config_parameter
        SALLA_REVIEW_TEMPLATE_PARAM when it is usable, else `default` (38) with a WARNING.

        Usable = exists, active, approved, applies to sale.order, sends from the same
        WhatsApp account as 38 (or, without 38, an account allowed for the order's
        company), and its layout is body-only with a single free text {{2}}
        (review_text.salla_template_layout): anything else would put a demo value or
        the wrong sender in front of the customer.

        Resolved once per batch, on its first Salla order: the company check (only
        used when 38 is missing) assumes one company per batch, true while Salla is
        KSA-only."""
        value = self.env['ir.config_parameter'].sudo().get_param(SALLA_REVIEW_TEMPLATE_PARAM)
        template_id = parse_template_id(value)
        if not template_id:
            return default
        template = self.env['whatsapp.template'].sudo().with_context(
            active_test=False).browse(template_id).exists()
        reason = ''
        if not template:
            reason = 'not found'
        elif not template.active:
            reason = 'archived'
        elif template.status != 'approved':
            reason = 'status %s' % template.status
        elif template.model != self._name:
            reason = 'applies to %s' % template.model
        elif default and template.wa_account_id != default.wa_account_id:
            reason = 'another WhatsApp account than %s' % default.template_name
        elif not default and self.company_id not in template.wa_account_id.allowed_company_ids:
            reason = 'its WhatsApp account is not allowed for %s' % self.company_id.name
        else:
            ok, reason = salla_template_layout(
                [(v.line_type, v.field_type, v.name) for v in template.variable_ids])
            if ok:
                return template
        _logger.warning(
            "Review WhatsApp: %s=%s not usable (%s), using %s", SALLA_REVIEW_TEMPLATE_PARAM,
            template_id, reason, default.template_name if default else None)
        return default

    def _wayakit_salla_review_phone(self, template):
        """Salla branch only: the customer's `phone` when the template's phone field
        (38: partner_id.mobile) is empty and WhatsApp's own formatter accepts it. A Salla
        buyer matched onto an existing contact may have only `phone` filled. None = let
        the template's phone field decide."""
        self.ensure_one()
        try:
            current = self._find_value_from_field_path(template.phone_field)
        except Exception:  # noqa: BLE001
            current = None
        phone = self.partner_id.phone
        if current or not phone:
            return None
        if self._whatsapp_phone_format(number=phone, raise_on_format_error=False):
            return phone
        return None

    def wayakit_send_review_whatsapp(self):
        """Server Action entry point: post-purchase review request over WhatsApp.

        Called from ir.actions.server `action_send_review_whatsapp` (marketing
        campaign 16 "Whatsapp Feedback + Coupon", ~14 days after the order). Runs in
        parallel with the existing review email, it does not replace it.

        Salla orders (campaign widened to them): {{2}} is the store's "My orders" link
        (ir.config_parameter SALLA_REVIEW_URL_PARAM), never the Odoo product pages: a
        Salla customer can only review from the order in Salla. No URL set -> nothing
        sent for that order. With the override template (SALLA_REVIEW_TEMPLATE_PARAM)
        {{2}} is the bare link, its body already explains how to review; only 38 gets
        the link plus SALLA_REVIEW_HINT.
        """
        default = self.env.ref(
            'wayakit_customization.whatsapp_template_review_feedback',
            raise_if_not_found=False,
        )
        if not default:
            _logger.warning(
                "Review WhatsApp: xmlid whatsapp_template_review_feedback not found")
        salla_url = self.env['ir.config_parameter'].sudo().get_param(SALLA_REVIEW_URL_PARAM)
        salla_template = None
        for order in self:
            if order._wayakit_is_salla_order():
                text = build_salla_review_text(salla_url, hint=False)
                if not text:
                    _logger.info("%s: Salla order but %s is not set, no review WhatsApp "
                                 "sent", order.name, SALLA_REVIEW_URL_PARAM)
                    continue
                if salla_template is None:
                    salla_template = order._wayakit_salla_review_template(default)
                template = salla_template
                if template == default:
                    # 38's body says nothing about Salla: the hint is the only how-to.
                    text = build_salla_review_text(salla_url)
                phone = template and order._wayakit_salla_review_phone(template)
            else:
                text = order._wayakit_review_text()
                if not text:
                    _logger.info("%s: no reviewable product, no WhatsApp sent", order.name)
                    continue
                template, phone = default, None
            if not template:
                _logger.warning("%s: no review WhatsApp template, nothing sent", order.name)
                continue
            # Template 38 applies to sale.order: send on the order itself, it is
            # what resolves phone_field 'partner_id.mobile' and {{1}} 'partner_id.name'.
            order._wayakit_send_whatsapp(template, [text], phone=phone or None)

    def _get_program_domain(self):
        """Al Khozama hotel bookings stay out of the car wash 4+1 loyalty.

        Agreed with KSA: guests already get the MOU discount. Every program
        lookup in sale_loyalty goes through this domain, so the order neither
        earns points nor claims the reward.
        """
        domain = super()._get_program_domain()
        tag = self.env.ref('wayakit_customization.crm_tag_alkhozama', raise_if_not_found=False)
        if tag and tag in self.tag_ids:
            domain = domain + [('id', '!=', CARWASH_LOYALTY_PROGRAM_ID)]
        return domain

    def _get_reward_values_product(self, reward, coupon, product=None, **kwargs):
        """One free wash per booking in the car wash program.

        Core claims every multiple of required_points at once
        (sale_loyalty/models/sale_order.py:145): 8 points gave 2 free washes
        and spent all 8. Cap to one reward so the rest stays on the card.
        Also applies when sales claims the reward by hand, and survives the
        recompute in action_confirm, which calls this same method.
        """
        vals_list = super()._get_reward_values_product(reward, coupon, product=product, **kwargs)
        if reward.program_id.id == CARWASH_LOYALTY_PROGRAM_ID and not reward.clear_wallet:
            for vals in vals_list:
                vals['product_uom_qty'] = reward.reward_product_qty
                vals['points_cost'] = reward.required_points
        return vals_list

    def _wayakit_carwash_note(self, text):
        """Chatter note with a fixed prefix so sales can filter them."""
        self.message_post(body="Car Wash Loyalty: %s" % text)

    def _wayakit_apply_carwash_reward(self, card):
        """Claim the free Exterior wash of `card` on this draft booking SO.

        Called by the booking controller when the customer came through the
        WhatsApp link /carwash/reward/<code>. Same result as the manual process:
        apply the product reward, then remove the booked wash so the customer
        does not pay it twice. Every exit leaves a "Car Wash Loyalty:" note.
        Raises UserError if the reward does not survive the recompute; the
        caller runs this in a savepoint so the booking itself is never lost.
        """
        self.ensure_one()
        if not card:
            return False
        if card.partner_id.commercial_partner_id != self.partner_id.commercial_partner_id:
            self._wayakit_carwash_note(
                "WhatsApp reward link of card %s (%s) used by another customer, "
                "reward not applied." % (card.code, card.partner_id.display_name))
            return False

        rewards = card.program_id.reward_ids.filtered(lambda r: r.reward_type == 'product')
        booked_line = self.order_line.filtered(
            lambda l: not l.reward_id and l.product_id in rewards.reward_product_id)[:1]
        if not booked_line:
            self._wayakit_carwash_note(
                "customer came from the WhatsApp reward link but booked a "
                "non-eligible wash, check manually.")
            return False
        reward = rewards.filtered(lambda r: r.reward_product_id == booked_line.product_id)[:1]

        # card.points, not _get_real_points_for_coupon: the latter also counts
        # the point this booking would earn, and that point disappears with
        # the booked line we remove below.
        if card.points < reward.required_points:
            self._wayakit_carwash_note(
                "card %s has %s points, %s needed; reward not applied."
                % (card.code, card.points, reward.required_points))
            return False

        self._update_programs_and_rewards()
        claimable = self._get_claimable_rewards(forced_coupons=card)
        if reward not in claimable.get(card, self.env['loyalty.reward']):
            self._wayakit_carwash_note(
                "%s is not claimable with card %s (%s points), reward not applied."
                % (reward.description, card.code, card.points))
            return False

        # Core only auto-loads cards whose partner_id is exactly the SO
        # partner, and action_confirm recomputes rewards dropping lines whose
        # card is not on the order (sale_loyalty/models/sale_order.py:868).
        self.applied_coupon_ids |= card
        result = self._apply_program_reward(reward, card)
        if result.get('error'):
            self._wayakit_carwash_note("reward not applied: %s" % result['error'])
            return False

        if booked_line.product_uom_qty > 1:
            booked_line.product_uom_qty -= 1
        else:
            booked_line.unlink()
        # The free wash earns no point: refresh this order's point entry
        self._update_programs_and_rewards()
        if reward not in self.order_line.reward_id:
            raise UserError("Car Wash Loyalty: reward line dropped after removing the booked wash on %s" % self.name)

        self._wayakit_carwash_note(
            "Free %s applied from WhatsApp reward link." % reward.reward_product_id.display_name)
        return True
