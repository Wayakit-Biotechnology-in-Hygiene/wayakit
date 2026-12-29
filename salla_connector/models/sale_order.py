import logging
import threading
import time
from datetime import timedelta

from markupsafe import Markup
from psycopg2 import errors as pg_errors

from odoo import api, fields, models, SUPERUSER_ID, _
from odoo.exceptions import AccessError, UserError
from odoo.osv import expression
from odoo.tools import html_escape

from . import mapping

_logger = logging.getLogger(__name__)

# Postgres names an _sql_constraints entry "<table>_<key>". Only a violation of THIS
# constraint means "the webhook/cron race already imported it"; anything else is a bug.
SALLA_ORDER_CONSTRAINT = "sale_order_salla_order_uniq"
PUSH_BATCH = 30               # orders per push cron run; it re-triggers itself when full
# Safety net for a validation whose push was never marked (the picking hook only logs):
# the cron re-checks orders with a delivery done this recently and nothing pushed.
PUSH_SWEEP_WINDOW = timedelta(days=2)
# F5: orders confirmed by hand (mismatch fixed, bank transfer checked) are invoiced by the
# invoice cron when confirmed this recently. Bounded so a first run never invoices old
# orders in bulk (each posted invoice goes to ZATCA and cannot be undone).
INVOICE_SWEEP_WINDOW = timedelta(days=14)
# Incomplete delivery address alert (v17.0.5.3.0): confirmed orders imported at least
# INCOMPLETE_ADDRESS_AFTER ago (time for the customer's order.updated to arrive) and
# less than INCOMPLETE_ADDRESS_WINDOW ago (older ones were handled by hand already).
INCOMPLETE_ADDRESS_AFTER = timedelta(minutes=30)
INCOMPLETE_ADDRESS_WINDOW = timedelta(days=14)
INCOMPLETE_ADDRESS_BATCH = 50
# sale.order field <- key of mapping.ADDRESS_KEYS
ADDRESS_FIELDS = {"street": "street", "street2": "street2", "city": "city", "zip": "zip",
                  "short_code": "x_national_short_code"}
# v17.0.5.4.0 attribution: mapping.order_attribution key -> sale.order Char field.
ATTRIBUTION_FIELDS = {"source": "salla_source", "utm_source": "salla_utm_source",
                      "utm_medium": "salla_utm_medium", "utm_campaign": "salla_utm_campaign",
                      "utm_term": "salla_utm_term", "utm_content": "salla_utm_content",
                      "device": "salla_device"}
# Native utm.mixin field, its model, and the attribution key that names the record.
# Source is not here: Odoo's Source of every Salla order is the channel, SALLA_UTM_SOURCE
# (Mafer, 2026-12-06); who sent the visit (utm_source, e.g. "meta") stays in
# salla_utm_source.
UTM_NATIVE_FIELDS = (("medium_id", "utm.medium", "utm_medium"),
                     ("campaign_id", "utm.campaign", "utm_campaign"))
SALLA_UTM_SOURCE = "Salla"
NATIVE_UTM_FIELD_NAMES = ("source_id",) + tuple(f for f, _m, _k in UTM_NATIVE_FIELDS)
# salla_source when Salla sent none: never empty after the import, so the backfill
# (which picks orders with an empty salla_source) does not re-read them on every click.
UNKNOWN_SOURCE = "unknown"
ATTRIBUTION_BATCH = 100       # orders per click of "Salla: Fill Order Attribution"
# Stop calling Salla after this many seconds in one click: the click runs in an HTTP
# worker, and hitting its time limit would roll back everything filled so far.
ATTRIBUTION_TIME_BUDGET = 60
UTM_LOCK_TIMEOUT = "3s"       # wait for a utm name another import is inserting
# v17.0.6.0.0: Studio "Shipping details" fields of sale.order (prod DB, not in git; a
# renamed field or selection value makes the write a no-op). x_studio_shipped is never
# written: Ops tick it when they validate the WH/OUT (it may drive automations).
TRACKING_NUMBER_FIELD = "x_studio_tracking_number"
SHIPPING_COMPANY_FIELD = "x_studio_shipping_company"
TRACKING_URL_FIELD = "x_studio_tracking_url"
ARAMEX_COMPANY_KEY = "ARAMEX"
ARAMEX_TRACKING_URL_KEY = "https://www.aramex.com/us/en/track/shipments"
# Another transaction on the same order (queue vs push cron): retrying later works,
# swallowing it would lose the value. Re-raised by the *_safe helpers of the sync.
RETRYABLE_DB_ERRORS = (pg_errors.SerializationFailure, pg_errors.LockNotAvailable)


class SaleOrder(models.Model):
    _inherit = "sale.order"

    salla_backend_id = fields.Many2one("salla.backend", string="Salla Backend",
                                       readonly=True, copy=False)
    # No index=True: the UNIQUE constraint below already creates the index.
    salla_order_id = fields.Char(string="Salla Order ID", readonly=True, copy=False)
    salla_reference = fields.Char(string="Salla Order #", readonly=True, copy=False)
    salla_status = fields.Char(string="Salla Status", readonly=True, copy=False)
    salla_payment_method = fields.Char(
        string="Salla Payment Method", readonly=True, copy=False,
        help="Decides whether \"under review\" may be confirmed (cash on delivery only).")
    salla_pushed_status = fields.Char(
        string="Status Pushed to Salla", readonly=True, copy=False,
        help="Last status Odoo successfully notified to Salla (F3). Remember what was "
             "sent, never compare with the previous value: webhooks arrive repeated and "
             "out of order.",
    )
    salla_alerted_status = fields.Char(
        string="Cancellation Handled", readonly=True, copy=False,
        help="First cancellation-type status from Salla that Odoo acted on (cancelled the "
             "order, or alerted Ops). Once set, later cancel/refund/return statuses do "
             "nothing: Salla redelivers and reorders webhooks.",
    )
    # --- F3: status push Odoo -> Salla. Set inside the picking validation, sent by the
    # push cron in its own transaction: Salla failing never touches the validation.
    salla_push_pending = fields.Char(
        string="Salla Status to Push", readonly=True, copy=False,
        help="Status waiting to be sent to Salla: \"completed\" once the tax invoice is "
             "on Salla (sent after the backend's Completed Delay; Next Try shows when), "
             "\"shipped\" once every delivery is done. Empty = nothing to send.")
    salla_push_attempts = fields.Integer(string="Salla Push Attempts", readonly=True,
                                         copy=False)
    salla_push_next_try = fields.Datetime(
        string="Salla Push Next Try", readonly=True, copy=False,
        help="UTC. Empty while pending = retries exhausted: use Push Status to Salla.")
    salla_push_error = fields.Char(string="Salla Push Error", readonly=True, copy=False)
    salla_push_alerted = fields.Boolean(
        string="Salla Push Failure Alerted", readonly=True, copy=False,
        help="Ops already got the activity for this failure; reset on the next attempt "
             "cycle (a new validation or the button).")
    salla_completed_alerted = fields.Boolean(
        string="Waybill Hold Alerted", readonly=True, copy=False,
        help="Ops already got the activity saying an invoice problem keeps the order from "
             "being set to Completed in Salla (no Aramex waybill yet); reset by Upload "
             "Invoice to Salla on its invoice.")
    salla_invoice_failed = fields.Boolean(
        string="Salla Auto-Invoice Failed", readonly=True, copy=False,
        help="Odoo could not create the invoice automatically and Accounting was alerted. "
             "The invoice cron no longer retries it: invoice the order by hand (it is "
             "then uploaded to Salla as usual).")
    salla_total = fields.Monetary(string="Salla Total", readonly=True, copy=False,
                                  currency_field="currency_id")
    salla_total_mismatch = fields.Boolean(
        string="Salla Total Mismatch", readonly=True, copy=False,
        help="Odoo's total (VAT included) differs from what the customer paid on Salla "
             "beyond rounding. The order is left as a quotation: fix the lines, then "
             "confirm by hand.",
    )

    # --- v17.0.5.3.0: the customer's address changes after the import (order.updated).
    salla_ship_to_fingerprint = fields.Char(
        string="Salla Address Fingerprint", readonly=True, copy=False,
        help="Hash of the last delivery address Salla sent for this order (the address "
             "itself is not stored here). An order.updated with the same address changes "
             "nothing, so a fix typed by hand in Odoo is only replaced when the customer "
             "changes the address in Salla.")
    salla_ship_to_incomplete = fields.Boolean(
        string="Salla Address Incomplete", readonly=True, copy=False,
        help="The delivery address Salla last sent has no street or no national short "
             "code. Salla issues the Aramex waybill from its own address, so the order is "
             "not set to Completed until the customer fixes it in Salla (validating the "
             "delivery still does). Empty on orders imported before v17.0.6.0.0.")
    salla_tracking_number = fields.Char(
        string="Tracking Number Written by Odoo", readonly=True, copy=False,
        help="Last tracking number Odoo copied from Salla's waybill. The tracking field "
             "is only updated while it is empty or still shows this value: a number "
             "typed by hand is never overwritten.")
    # v17.0.6.3.0: link to Salla's waybill PDF (mapping.shipment_label_url) for the
    # waybill whose number Odoo shows. Opens the label with the customer's name and
    # address: system-only; wayakit_shipping_labels downloads it as a private attachment.
    salla_waybill_url = fields.Char(
        string="Waybill PDF Link (Salla)", readonly=True, copy=False,
        groups="base.group_system")
    # v17.0.6.3.0: delivered by Wayakit, never by Aramex (mapping.is_kaust on the delivery
    # contact, as _salla_completed_scope reads it). Stored for the label list and the
    # KAUST "shipped" WhatsApp automation.
    salla_is_kaust = fields.Boolean(
        string="KAUST Delivery", compute="_compute_salla_is_kaust", store=True,
        help="Salla order delivered to KAUST / Thuwal by Wayakit (no Aramex waybill).")
    salla_tracking_noted = fields.Char(
        string="Salla Tracking Number Noted", readonly=True, copy=False,
        help="Salla tracking number last reported in the chatter as differing from the "
             "one typed by hand (reported once per value).")
    salla_delivery_method = fields.Char(
        string="Salla Delivery Method", readonly=True, copy=False,
        help="\"shipping\" or \"pickup\" as Salla sent it (webhook, else the order "
             "detail); empty = unknown, treated as shipping.")
    salla_address_alerted = fields.Boolean(
        string="Incomplete Address Alerted", readonly=True, copy=False,
        help="Ops already got the activity saying this order's delivery address has no "
             "street or no national short code.")

    # --- v17.0.5.4.0: marketing attribution as Salla recorded it, set once at import
    # (it never changes). The raw values stay here; the native campaign/medium/source
    # (utm.mixin) carry the same for Sales reports and grouping.
    salla_source = fields.Char(
        string="Salla Source", readonly=True, copy=False,
        help="Where the order was placed in Salla (store, buy_now...). \"unknown\" = "
             "Salla sent none (or the order could not be read when filling old orders).")
    salla_utm_source = fields.Char(string="Salla UTM Source", readonly=True, copy=False)
    salla_utm_medium = fields.Char(string="Salla UTM Medium", readonly=True, copy=False)
    salla_utm_campaign = fields.Char(string="Salla UTM Campaign", readonly=True, copy=False)
    salla_utm_term = fields.Char(
        string="Salla UTM Term", readonly=True, copy=False,
        help="Meta ads: the ad set name or id.")
    salla_utm_content = fields.Char(
        string="Salla UTM Content", readonly=True, copy=False,
        help="Meta ads: the ad name.")
    salla_device = fields.Char(string="Salla Device", readonly=True, copy=False)

    _sql_constraints = [
        ("salla_order_uniq", "unique(salla_order_id)",
         "This Salla order is already imported."),
    ]

    # ------------------------------------------------------------- import
    @api.model
    def _salla_find(self, salla_order_id):
        if not salla_order_id:
            return self.browse()
        return self.with_context(active_test=False).search(
            [("salla_order_id", "=", salla_order_id)], limit=1)

    @api.model
    def _salla_match_products(self, backend, skus):
        """{default_code: product.product}. Archived products match too (a paid order is
        never dropped for that) but an active one wins; only products the KSA company
        can sell (company_id False or the backend's)."""
        skus = [s for s in set(skus) if s]
        if not skus:
            return {}
        Product = self.env["product.product"].with_context(active_test=False)
        found = {}
        for product in Product.search([
                ("default_code", "in", skus),
                ("company_id", "in", [False, backend.company_id.id])],
                order="active desc, id"):
            found.setdefault(product.default_code, product)
        return found

    # ------------------------------------------------------------- customer (F2b)
    @api.model
    def _salla_usable_phone(self, phone):
        """`phone` (already a KSA mobile per mapping.e164_ksa) if Odoo's own validator,
        the one WhatsApp calls inside action_confirm, accepts it too; else "". A number
        that is not written cannot break the confirmation (Trendyol §11)."""
        if not phone:
            return ""
        try:
            from odoo.addons.phone_validation.tools import phone_validation
        except ImportError:
            return phone
        try:
            formatted = phone_validation.phone_format(phone, "SA", 966, force_format="E164",
                                                      raise_exception=True)
        except Exception:
            return ""
        return formatted if formatted == phone else ""

    @api.model
    def _salla_match_ids(self, backend, phone="", email=""):
        """Contact ids (archived included, company 1 or none) whose phone or mobile is
        `phone`, or whose email is `email`. SQL on purpose: contacts Ops typed by hand
        hold "050 123 4567" or "+966 50..." and an exact domain misses them, while
        phone_mobile_search only exists with the sms module and misses the "0" form.
        Candidates by the last 9 digits, then confirmed in Python with the same
        normalizer. Email: exact after trim + lower, no ilike wildcards."""
        Partner = self.env["res.partner"]
        # A contact created earlier in this same cron run must be found.
        Partner.flush_model(["phone", "mobile", "email", "company_id"])
        company = backend.company_id.id
        if phone:
            tail = "%" + phone[-9:]
            self.env.cr.execute("""
                SELECT id, phone, mobile FROM res_partner
                 WHERE (company_id IS NULL OR company_id = %s)
                   AND (regexp_replace(coalesce(phone, ''), '[^0-9]', '', 'g') LIKE %s
                        OR regexp_replace(coalesce(mobile, ''), '[^0-9]', '', 'g') LIKE %s)
            """, (company, tail, tail))
            return [pid for pid, p1, p2 in self.env.cr.fetchall()
                    if phone in (mapping.e164_ksa(p1), mapping.e164_ksa(p2))]
        if email:
            self.env.cr.execute("""
                SELECT id FROM res_partner
                 WHERE (company_id IS NULL OR company_id = %s) AND lower(trim(email)) = %s
            """, (company, email))
            return [r[0] for r in self.env.cr.fetchall()]
        return []

    @api.model
    def _salla_internal_partners(self, partners):
        """The subset of `partners` that are Wayakit's own: partner of an internal user
        (archived users too), a company's partner or any contact under it. Never a Salla
        buyer (mapping.pick_partner)."""
        if not partners:
            return partners
        users = self.env["res.users"].sudo().with_context(active_test=False).search(
            [("partner_id", "in", partners.ids), ("share", "=", False)])
        # Every company partner, not only those in `partners`: a contact under the
        # company (an employee without a user, sharing the office phone) is ours too.
        company_partners = self.env["res.company"].sudo().search([]).partner_id
        return users.partner_id | partners.filtered(
            lambda p: p.commercial_partner_id in company_partners)

    @api.model
    def _salla_not_buyers(self, backend, partners):
        """The subset of `partners` a Salla order must never use as its customer:
        Wayakit's own contacts, except the ones an admin listed in the backend's
        Team Members Who Buy (founders with an Odoo user and purchases of their own).
        Only for choosing the customer: _salla_partner_shared keeps using
        _salla_internal_partners, so a listed contact's address is never edited in
        place."""
        allowed = backend.sudo().with_context(active_test=False).internal_buyer_ids
        return self._salla_internal_partners(partners) - allowed

    @api.model
    def _salla_pick(self, backend, ids, ref, guest, what, notes, guest_ids=()):
        """mapping.pick_partner over `ids` (the shared guest never counts; a contact
        holding one of `guest_ids` counts as not linked). Ambiguity -> note, without the
        phone/email itself."""
        Partner = self.env["res.partner"].with_context(active_test=False)
        partners = Partner.browse(ids).exists() - guest
        internal = self._salla_not_buyers(backend, partners)
        # A Team Member Who Buys is one known person: their phone/e-mail is enough, also
        # when they check out as a guest (no id) or with another Salla account. For
        # anybody else a contact holding another id stays not eligible.
        listed = backend.sudo().with_context(active_test=False).internal_buyer_ids
        chosen, eligible = mapping.pick_partner([{
            "id": p.id, "active": p.active,
            "salla_customer_id": "" if p in listed else p.salla_customer_id,
            "type": p.type, "parent_id": p.parent_id.id, "internal": p in internal}
            for p in partners], ref, guest_ids)
        partner = Partner.browse(chosen) if chosen else Partner
        if eligible > 1:
            notes.append(("note", _(
                "Salla: %(n)s contacts match this customer's %(what)s; the order uses "
                "%(name)s (id %(id)s). If they are the same person, merge them.") % {
                    "n": eligible, "what": what, "name": partner.display_name,
                    "id": partner.id}))
        return partner

    @api.model
    def _salla_partner(self, backend, buyer):
        """Customer and delivery address of a Salla order. -> (partner, shipping, notes)

        `buyer` = mapping.buyer(order). `notes` = [(kind, text)] for the order's chatter
        once it exists ("alert" pings the notify users, "note" does not).

        Dedup: salla_customer_id, then the E.164 mobile (phone or mobile field), then
        the email; archived contacts too, only company 1 or none, never the shared
        guest and never a contact linked to ANOTHER Salla id (mapping.pick_partner).
        A guest id (backend Guest Customer IDs: Salla gives every unregistered buyer the
        same one) is dropped up front: the order dedups by mobile/email as if it had no
        id, and that id is never written on a contact. A contact found by id whose
        phone/mobile/email all disagree with the buyer's (mapping.same_buyer) is not
        reused either: likely a shared id not listed yet, so a note and the same
        id-less path.
        A found contact only gets EMPTY fields filled: Ops data always wins, and the
        phone is written only when both phone and mobile are empty (otherwise the
        contact would carry two inconsistent numbers). Country is always SA, whatever
        the payload says: the fiscal position, hence the VAT, hence the total, hang on
        it. Nothing usable (no id other than a guest id, no phone, no email) -> the
        shared guest, never written.

        Address: like website_sale. A new contact, or one without any address, gets the
        order's address on itself. A contact whose address is a different one keeps it
        and the order ships to a delivery child (reused when the same street/city comes
        again), country SA too because sale.order computes the fiscal position from
        partner_shipping_id."""
        notes = []
        Partner = self.env["res.partner"].with_context(active_test=False)
        guest = self.env.ref("salla_connector.partner_salla_guest", raise_if_not_found=False) \
            or Partner
        country = self.env.ref("base.sa", raise_if_not_found=False)
        has_code_field = "x_national_short_code" in Partner._fields
        guest_ids = mapping.parse_id_list(backend.sudo().guest_customer_ids)
        ref = mapping.buyer_ref(buyer.get("ref"), guest_ids)
        phone = self._salla_usable_phone(buyer.get("phone"))
        email = buyer.get("email") or ""
        addr = buyer.get("address") or {}
        if buyer.get("phone_state") == "invalid" or (buyer.get("phone") and not phone):
            notes.append(("note", _(
                "Salla: the customer's phone number is not a valid Saudi mobile, so it was "
                "not saved on the contact (WhatsApp confirmations need one). Add it by hand "
                "if needed.")))
        if buyer.get("address_missing"):
            notes.append(("alert", _(
                "Salla did not send the shipping address for this order (imported without "
                "its webhook): add it by hand before shipping.")))
        code = addr.get("short_code") if has_code_field else ""
        if addr.get("short_code_state") == "invalid":
            notes.append(("alert", _(
                "Salla: the National Address short code \"%s\" is not valid (4 letters + "
                "4 digits, e.g. RRRD2929), so it was not saved. Check it with the customer "
                "before shipping.") % (addr.get("short_code_raw") or "")[:32]))

        partner = Partner
        if ref:
            found = Partner.search([("salla_customer_id", "=", ref), ("id", "!=", guest.id),
                                    ("company_id", "in", [False, backend.company_id.id])],
                                   order="active desc, id")
            # Someone typing a Salla id on an employee/company contact must not make it
            # the buyer either.
            found -= self._salla_not_buyers(backend, found)
            same = found.filtered(lambda p: mapping.same_buyer(
                {"phone": p.phone, "mobile": p.mobile, "email": p.email},
                {"phone": phone, "email": email}))
            if found and not same:
                notes.append(("note", _(
                    "Salla: customer id %(ref)s came with a different phone and e-mail "
                    "than contact %(name)s (id %(id)s), so that contact was not reused. "
                    "If Salla shares this id between buyers, add it to Guest Customer IDs "
                    "on the Salla backend.") % {
                        "ref": ref, "name": found[:1].display_name, "id": found[:1].id}))
                # Matched by phone/email like an id-less order; the id is not saved.
                ref = ""
            found = same
            partner = found[:1]
            if len(found) > 1:
                notes.append(("note", _(
                    "Salla: %(n)s contacts carry Salla customer id %(ref)s; the order uses "
                    "%(name)s (id %(id)s). Merge them.") % {
                        "n": len(found), "ref": ref, "name": partner.display_name,
                        "id": partner.id}))
        if not partner and phone:
            partner = self._salla_pick(backend, self._salla_match_ids(backend, phone=phone),
                                       ref, guest, _("mobile number"), notes, guest_ids)
        if not partner and email:
            partner = self._salla_pick(backend, self._salla_match_ids(backend, email=email),
                                       ref, guest, _("email"), notes, guest_ids)
        if not partner and not (ref or phone or email):
            # The shared guest has no phone/email to fall back on (and must never get one).
            return guest, self._salla_delivery(
                guest, addr, code, country, self._salla_delivery_contact(buyer, Partner),
                shared=True), notes

        addr_vals = {k: addr.get(k) or False for k in ("street", "street2", "city", "zip")}
        if not partner:
            vals = {
                "name": buyer.get("name") or (_("Salla customer %s") % ref if ref
                                              else _("Salla customer")),
                "type": "contact",
                "customer_rank": 1,
                "company_id": backend.company_id.id,
                "country_id": country.id if country else False,
                "salla_customer_id": ref or False,
                "email": email or False,
                # Same number on both: template 7 reads phone, the others read mobile.
                "phone": phone or False,
                "mobile": phone or False,
            }
            vals.update(addr_vals if addr else {"city": buyer.get("city") or False})
            if code:
                vals["x_national_short_code"] = code
            return Partner.create(vals), Partner.browse(), notes

        incoming = {"country_id": country.id if country else False,
                    "salla_customer_id": ref or False, "email": email or False}
        # A guest id held from before the fix counts as empty: the buyer's real id (a
        # guest who registered later) replaces it. ref itself is never a guest id here.
        current = {"country_id": partner.country_id.id,
                   "salla_customer_id": mapping.buyer_ref(partner.salla_customer_id,
                                                          guest_ids) or False,
                   "email": partner.email}
        if phone and not partner.phone and not partner.mobile:
            incoming.update(phone=phone, mobile=phone)
        shipping = Partner.browse()
        own = {"street": partner.street, "street2": partner.street2, "city": partner.city,
               "zip": partner.zip}
        if not addr:
            incoming["city"] = buyer.get("city") or False
            current["city"] = partner.city
        elif mapping.address_fillable(own, addr):
            incoming.update(addr_vals)
            current.update(own)
            if code:
                incoming["x_national_short_code"] = code
                current["x_national_short_code"] = partner.x_national_short_code
        else:
            shipping = self._salla_delivery(partner, addr, code, country,
                                            self._salla_delivery_contact(buyer, partner))
        vals = mapping.fill_empty(current, incoming)
        if vals:
            partner.write(vals)
        return partner, shipping, notes

    @api.model
    def _salla_first_phone(self, *numbers):
        """The first of `numbers` (any format: "05...", "+966 5...", E.164) that is a
        Saudi mobile Odoo's WhatsApp validator accepts, as E.164; "" when none."""
        for number in numbers:
            phone = self._salla_usable_phone(mapping.e164_ksa(number))
            if phone:
                return phone
        return ""

    @api.model
    def _salla_delivery_contact(self, buyer, partner):
        """{"phone", "email"} for the delivery contact of an order: the receiver's
        (webhook ship_to) when usable, else the Salla customer's (customer.mobile /
        customer.email), else the Odoo customer `partner`'s. Phone always E.164."""
        return {
            "phone": self._salla_first_phone(buyer.get("receiver_phone"), buyer.get("phone"),
                                             partner.phone, partner.mobile),
            "email": mapping.first_email(buyer.get("receiver_email"), buyer.get("email"),
                                         partner.email),
        }

    @api.model
    def _salla_delivery(self, partner, addr, code, country, contact=None, shared=False):
        """Delivery child of `partner` for `addr` (empty recordset when there is no
        address): an existing child with the same street/city is reused and only gets
        empty fields filled, else one is created. `contact` = _salla_delivery_contact():
        written on a new child, and on a reused one only where empty (mapping.contact_fill).
        `shared` (the shared guest): two strangers can ship to the same street, so a child
        already holding ANOTHER phone is not reused (the courier would call the wrong one)."""
        Partner = self.env["res.partner"].with_context(active_test=False)
        if not addr:
            return Partner.browse()
        contact = contact or {}
        vals = {k: addr.get(k) or False for k in ("street", "street2", "city", "zip")}
        vals["country_id"] = country.id if country else False
        if code:
            vals["x_national_short_code"] = code
        # Active children only: an address Ops archived was wrong or obsolete.
        for child in self.env["res.partner"].search([("parent_id", "=", partner.id),
                                                     ("type", "=", "delivery")], order="id"):
            if mapping.same_address({"street": child.street, "city": child.city}, addr):
                if shared and contact.get("phone") and (child.phone or child.mobile) and \
                        contact["phone"] not in (mapping.e164_ksa(child.phone),
                                                 mapping.e164_ksa(child.mobile)):
                    continue
                current = {k: child[k] for k in vals if k != "country_id"}
                current["country_id"] = child.country_id.id
                fill = mapping.fill_empty(current, vals)
                fill.update(mapping.contact_fill(
                    {"phone": child.phone, "mobile": child.mobile, "email": child.email},
                    contact))
                if fill:
                    child.write(fill)
                return child
        vals.update(type="delivery", parent_id=partner.id, name=addr.get("name") or False,
                    company_id=partner.company_id.id,
                    phone=contact.get("phone") or False, email=contact.get("email") or False)
        return Partner.create(vals)

    @api.model
    def _salla_backfill_delivery_contacts(self):
        """One-off fix for delivery contacts created before v17.0.5.1.2 without phone/
        email: for every Salla order (origin ilike "Salla", company of a Salla backend)
        whose delivery contact is a child of the order's customer and has no phone, copy
        the customer's phone (E.164 Saudi mobile only) and email where the child's are
        empty (mapping.contact_fill: a hand-typed value is never overwritten).
        Idempotent: a second run finds nothing left to fill. -> counts dict, also logged.
        No phone or email in the log, only counts. sudo: the server action is admin-only
        (groups_id, checked by ir.actions.server.run), and without it the company switcher
        would silently hide KSA orders from an admin who has only Mexico selected."""
        companies = self.env["salla.backend"].sudo().with_context(
            active_test=False).search([]).company_id
        orders = self.sudo().with_context(active_test=False).search([
            ("origin", "ilike", "Salla"), ("company_id", "in", companies.ids),
            ("partner_shipping_id.type", "=", "delivery"),
            ("partner_shipping_id.phone", "in", [False, ""])], order="id")
        counts = {"orders": len(orders), "updated": 0, "no_data": 0, "not_child": 0}
        seen = set()
        for order in orders:
            ship, customer = order.partner_shipping_id, order.partner_id
            if ship.id in seen:
                continue
            seen.add(ship.id)
            if ship == customer or ship.parent_id != customer:
                counts["not_child"] += 1
                continue
            vals = mapping.contact_fill(
                {"phone": ship.phone, "mobile": ship.mobile, "email": ship.email},
                {"phone": self._salla_first_phone(customer.phone, customer.mobile),
                 "email": mapping.first_email(customer.email)})
            if not vals:
                counts["no_data"] += 1
                continue
            ship.write(vals)
            counts["updated"] += 1
        _logger.info("Salla delivery contacts backfill: %(orders)s orders checked, "
                     "%(updated)s contacts updated, %(no_data)s without usable customer "
                     "data (or a mobile already set), %(not_child)s skipped (not a child of "
                     "the order's customer)", counts)
        return counts

    # ------------------------------------------------------------- address updates
    # v17.0.5.3.0. Ops type the Aramex waybill by hand from the order's delivery address,
    # so the address Salla sends AFTER the import (order.updated, ~35 s after
    # order.created, once the customer finishes it) must reach the order too. From
    # v17.0.6.0.0 Salla issues the waybill from its own address at "completed".
    @api.model
    def _salla_address_of(self, partner, has_code):
        """`partner`'s address under mapping.ADDRESS_KEYS ("" for empty values)."""
        return {key: (partner[name] or "") if (key != "short_code" or has_code) else ""
                for key, name in ADDRESS_FIELDS.items()}

    def _salla_partner_shared(self, partner):
        """True when `partner` must not be edited in place for this order: the shared
        guest, one of Wayakit's own contacts, a company or a contact with active
        type=contact children, or a contact any OTHER sale order uses (customer, invoice
        or delivery address). Editing it would rewrite the address
        shown on those orders. sudo + archived + every company: a hidden order counts."""
        self.ensure_one()
        guest = self.env.ref("salla_connector.partner_salla_guest", raise_if_not_found=False)
        if not partner or partner == guest or self._salla_internal_partners(partner):
            return True
        # res.partner._children_sync copies a street/city written on a partner to its
        # type=contact children, so editing a company or a parent of contacts would move
        # them too.
        if partner.is_company or partner.child_ids.filtered(lambda c: c.type == "contact"):
            return True
        # A type=contact child takes its parent's address (_fields_sync / the parent's
        # _children_sync): an address written on it is overwritten on the parent's next
        # edit. A delivery child (type=delivery) keeps its own and stays editable.
        if partner.parent_id and partner.type == "contact":
            return True
        return bool(self.sudo().with_context(active_test=False).search_count([
            ("id", "!=", self.id), "|", "|", ("partner_id", "=", partner.id),
            ("partner_invoice_id", "=", partner.id), ("partner_shipping_id", "=", partner.id)],
            limit=1))

    def _salla_address_vals(self, address, country, has_code, current=None):
        """res.partner values for `address` (mapping.address_update_plan()["address"]).
        With `current` (the partner's _salla_address_of), only the fields that differ:
        an in-place update leaves the others alone."""
        vals = {}
        for key, name in ADDRESS_FIELDS.items():
            if key == "short_code" and not has_code:
                continue
            value = address.get(key) or ""
            if current is None or value != (current.get(key) or ""):
                vals[name] = value or False
        if country:
            vals["country_id"] = country.id
        return vals

    @api.model
    def _salla_delivery_exact(self, customer, address, country, contact, name="", shared=False):
        """Delivery address of `customer` for `address`: the customer itself or an active
        type=delivery child whose street, street2, city, zip AND short code all match
        (mapping.address_fingerprint), else a new child. Stricter than _salla_delivery
        (street + city, fills empty fields): a reused contact here is never rewritten
        except for an empty phone/email (mapping.contact_fill). `shared` (the shared
        guest): a child holding ANOTHER phone is not reused, as in _salla_delivery."""
        Partner = self.env["res.partner"]
        has_code = "x_national_short_code" in Partner._fields
        wanted = mapping.address_fingerprint(address)
        candidates = Partner.search([("parent_id", "=", customer.id),
                                     ("type", "=", "delivery")], order="id")
        if not shared:
            candidates = customer | candidates
        for partner in candidates:
            if mapping.address_fingerprint(self._salla_address_of(partner, has_code)) != wanted:
                continue
            if shared and contact.get("phone") and (partner.phone or partner.mobile) and \
                    contact["phone"] not in (mapping.e164_ksa(partner.phone),
                                             mapping.e164_ksa(partner.mobile)):
                continue
            if partner != customer:
                fill = mapping.contact_fill(
                    {"phone": partner.phone, "mobile": partner.mobile, "email": partner.email},
                    contact)
                if fill:
                    partner.write(fill)
            return partner
        vals = self._salla_address_vals(address, country, has_code)
        vals.update(type="delivery", parent_id=customer.id, name=name or False,
                    company_id=customer.company_id.id,
                    phone=contact.get("phone") or False, email=contact.get("email") or False)
        return Partner.create(vals)

    def _salla_set_shipping(self, target):
        """Point the order and its open deliveries to `target`.

        fiscal_position_id is written in the same call so its compute (it depends on
        partner_shipping_id) keeps the current one: the total was reconciled with what
        the customer paid and an address change must not move the VAT. sale_stock's
        write() schedules a "You should probably update the partner" warning on every
        open picking when partner_shipping_id changes; the outgoing ones are updated here
        right after, so the warnings that write created are removed (only those: one
        already there before stays)."""
        self.ensure_one()
        pickings = self.sudo().picking_ids.filtered(lambda p: p.state not in ("done", "cancel"))
        warning = self.env.ref("mail.mail_activity_data_warning", raise_if_not_found=False)
        Activity = self.env["mail.activity"].sudo()
        domain = [("res_model", "=", "stock.picking"), ("res_id", "in", pickings.ids),
                  ("activity_type_id", "=", warning.id if warning else 0)]
        before = Activity.search(domain).ids if pickings and warning else []
        self.write({"partner_shipping_id": target.id,
                    "fiscal_position_id": self.fiscal_position_id.id})
        if pickings and warning:
            Activity.search(domain + [("id", "not in", before)]).unlink()
        outgoing = self._salla_out_pickings().filtered(
            lambda p: p.state not in ("done", "cancel") and p.partner_id != target)
        if outgoing:
            outgoing.write({"partner_id": target.id})

    def _salla_apply_ship_to(self, ship_to):
        """Apply the address of a queue row (order.created / order.updated) to an order
        Odoo already has. -> outcome: "none" | "unchanged" | "incomplete" | "baseline" |
        "differs" | "same" | "updated" | "moved" | "shipped" | "pickup" | "cancelled"

        Only a change of what Salla sends counts (mapping.address_update_plan): equal
        fingerprint -> nothing, so a hand fix in Odoo survives every status webhook; an
        emptier address never replaces a fuller one; a legacy order (no fingerprint), or
        one imported without an address whose contact Ops then edited
        (_salla_address_hand_edited), is only filled, and only on the same street + city
        (another street, city or short code -> "differs": nothing written, a note and an
        Ops activity). Then:
          not shipped, delivery contact used by no other order -> edited in place, like
            website_sale does ("updated");
          not shipped, contact shared (repeat customer, guest) -> left as is; the order
            and its open deliveries move to an exactly matching delivery address of the
            customer, or a new one ("moved"), holding only Salla's values (an old code
            or postal code is not carried over: mapping.address_without_kept);
          shipped (a done outgoing picking) -> order and pickings untouched, they record
            where it went; the address is saved as a delivery address of the customer
            for the next order, and Ops always gets an activity ("shipped").
        The customer (partner_id) and its name/phone/email are never changed; a receiver
        name/phone that differs only goes in the note. A new delivery child carries the
        receiver's phone (_salla_delivery_contact). The note is internal; Ops get an
        activity when the waybill may already exist (mapping.address_change_alerts_ops).

        Out-of-order webhooks: the queue hands over its NEWEST row (_queued_ship_to), and
        that is the only ordering there is. Salla's payload carries no field verified to
        date the address, so an older order.updated delivered after a newer one (a Salla
        retry) would win until the customer's next change. Accepted: never seen, and a
        field name is not invented without a real payload."""
        self.ensure_one()
        if self.state == "cancel":
            return "cancelled"
        if self.salla_delivery_method == "pickup":
            return "pickup"
        buyer = mapping.buyer(mapping.with_ship_to({}, ship_to))
        if buyer["address"]:
            # Whatever Odoo does with it below (kept, ignored, applied): the waybill is
            # issued from Salla's address, so the "completed" hold follows Salla's.
            incomplete = mapping.ship_to_incomplete(buyer["address"])
            if incomplete != self.salla_ship_to_incomplete:
                self.salla_ship_to_incomplete = incomplete
        Partner = self.env["res.partner"]
        has_code = "x_national_short_code" in Partner._fields
        ship = self.partner_shipping_id
        current = self._salla_address_of(ship, has_code)
        shipped = any(p.state == "done" for p in self._salla_out_pickings())
        plan = mapping.address_update_plan(buyer["address"], current,
                                           self.salla_ship_to_fingerprint, has_code,
                                           shipped=shipped,
                                           protected=self._salla_address_hand_edited(ship))
        action = plan["action"]
        if action in ("none", "unchanged", "incomplete"):
            if action == "incomplete":
                _logger.info("Salla order %s (%s): address update without street or city, "
                             "ignored", self.salla_order_id, self.name)
            return action
        if action in ("baseline", "same"):
            self.salla_ship_to_fingerprint = plan["fingerprint"]
            _logger.info("Salla order %s (%s): address fingerprint stored (%s)",
                         self.salla_order_id, self.name, action)
            return action
        if action == "differs":
            self.salla_ship_to_fingerprint = plan["fingerprint"]
            self._salla_address_differs_note(plan)
            _logger.info("Salla order %s (%s): Salla's address differs from Odoo's, not "
                         "applied, fields: %s", self.salla_order_id, self.name,
                         ", ".join(k for k, _old, _new in plan["changes"]))
            return action
        country = self.env.ref("base.sa", raise_if_not_found=False)
        guest = self.env.ref("salla_connector.partner_salla_guest", raise_if_not_found=False)
        customer = self.partner_id
        contact = self._salla_delivery_contact(buyer, customer)
        receiver = buyer["address"].get("name") or ""
        if shipped:
            plan = mapping.address_without_kept(plan, current)
            target = self._salla_delivery_exact(customer, plan["address"], country, contact,
                                                name=receiver, shared=customer == guest)
            outcome = "shipped"
        elif not self._salla_partner_shared(ship):
            vals = self._salla_address_vals(plan["address"], country, has_code,
                                            current=current)
            ship.write(vals)
            target, outcome = ship, "updated"
        else:
            # A new delivery address only holds what Salla sent (address_without_kept):
            # the next import's _salla_delivery reuses it by street + city, and would
            # ship to an old code copied onto it.
            plan = mapping.address_without_kept(plan, current)
            target = self._salla_delivery_exact(customer, plan["address"], country, contact,
                                                name=receiver, shared=customer == guest)
            if target != ship:
                self._salla_set_shipping(target)
            outcome = "moved"
        self.salla_ship_to_fingerprint = plan["fingerprint"]
        body = self._salla_address_note(plan, buyer, target, outcome)
        # A kept short code belongs to the OLD building, next to the new street: the
        # incomplete-address cron never sees it (the code is not empty), so Ops get it
        # now, even inside the quiet window.
        if "short_code" in plan["kept"] or mapping.address_change_alerts_ops(
                self.state, shipped, self.create_date, fields.Datetime.now()):
            summary = _("Salla: address changed after shipping") if shipped else \
                _("Salla: delivery address changed")
            self._salla_ops_alert(summary, body)
        else:
            self.message_post(body=body, subtype_xmlid="mail.mt_note")
        # Keys only: the values are the customer's address.
        _logger.info("Salla order %s (%s): delivery address %s, fields changed: %s",
                     self.salla_order_id, self.name, outcome,
                     ", ".join(k for k, _old, _new in plan["changes"]))
        return outcome

    def _salla_address_hand_edited(self, ship):
        """True for an order imported WITHOUT an address (NO_ADDRESS_FINGERPRINT, e.g. a
        reconcile import after a lost webhook) whose delivery contact was written after
        the import: Ops typed the address by hand. Salla can later echo an address back
        (the order.updated that follows our own status push), and that must not replace
        theirs: address_update_plan(protected=True) then only fills. write_date and
        create_date are both the transaction time (cr.now()), so the import's own writes
        are equal, not later. Any later write counts (safe side: fill + note at worst).
        Not seen: Ops pointing the order to ANOTHER existing contact (partner_shipping_id
        is not tracked); that contact's write_date tells nothing about this order."""
        self.ensure_one()
        if self.salla_ship_to_fingerprint != mapping.NO_ADDRESS_FINGERPRINT:
            return False
        return bool(ship and ship.write_date and self.create_date
                    and ship.write_date > self.create_date)

    def _salla_address_differs_note(self, plan):
        """Note plus an Ops activity, in any state, when Salla's address is
        not applied because Odoo's contact already has another street, city or short
        code (legacy or hand-edited order, address_update_plan "differs"). Ops copy
        Odoo's onto the waybill, so someone has to decide which one is right. Not only
        confirmed orders: the fingerprint is stored now, so a quotation confirmed later
        would never raise it again. Cancelled orders never get here (_salla_apply_ship_to
        returns "cancelled" first)."""
        labels = self._salla_address_labels()
        items = [Markup("<li>%s: Odoo %s, Salla %s</li>") % (labels[k], old or "-", new)
                 for k, old, new in plan["changes"]]
        body = Markup("<p>%s</p><ul>%s</ul>") % (_(
            "Salla: the customer sent a delivery address that differs from the one Odoo "
            "has for this order. Odoo's address was set before the import or edited by "
            "hand, so it was not changed. The Aramex waybill is issued from Salla's address: "
            "if Odoo's is right, correct it in Salla before the order is set to "
            "Completed."), Markup("").join(items))
        self._salla_ops_alert(_("Salla: delivery address differs"), body)

    def _salla_address_note(self, plan, buyer, target, outcome):
        """Chatter body (Markup, values escaped) for an applied address change."""
        labels = self._salla_address_labels()
        if outcome == "shipped":
            head = _("Salla: the customer changed the address after the delivery was "
                     "validated. The package may be going to the old address: check with "
                     "Aramex / the customer. Nothing was changed on this order or its "
                     "delivery; the new address was saved as %s for future orders.") % \
                target.display_name
        else:
            head = _("Salla: the customer changed the delivery address after the order was "
                     "imported. Odoo is updated. If the order was already set to Completed "
                     "in Salla, check that its Aramex waybill has the new address.")
            if outcome == "moved":
                head += " " + _("The previous address is used by other orders and was not "
                                "edited: this order now ships to %s.") % target.display_name
        items = [Markup("<li>%s: %s &rarr; %s</li>") % (labels[k], old or "-", new or "-")
                 for k, old, new in plan["changes"]]
        extra = []
        # An invalid code was sent, not missing: it gets its own sentence below.
        kept = [k for k in plan["kept"] if not (k == "short_code" and plan["code_invalid"])]
        if kept:
            extra.append(_("Salla sent no %s for the new address, so the previous value was "
                           "kept: check that it belongs to the new address.") % ", ".join(
                               labels[k] for k in kept))
        # A new delivery address does not inherit the old contact's values.
        missing = [k for k in plan.get("missing") or []
                   if not (k == "short_code" and plan["code_invalid"])]
        if missing:
            extra.append(_("Salla sent no %s for the new address, and the previous one was "
                           "not copied (it belongs to the old address): get it from the "
                           "customer before shipping.") % ", ".join(
                               labels[k] for k in missing))
        if plan["code_invalid"]:
            line = _("Salla sent a national short code that is not valid (4 letters + "
                     "4 digits, e.g. RRRD2929): \"%s\". It was not saved.") % (
                         buyer["address"].get("short_code_raw") or "")[:32]
            if "short_code" in plan["kept"]:
                line += " " + _("The previous code was kept: check that it belongs to the "
                                "new address.")
            elif "short_code" in (plan.get("missing") or []):
                line += " " + _("The new delivery address has no code: get it from the "
                                "customer before shipping.")
            extra.append(line)
        receiver = buyer["address"].get("name") or ""
        if receiver and " ".join(receiver.casefold().split()) != \
                " ".join((target.name or "").casefold().split()):
            extra.append(_("Receiver name in Salla: %s (not changed in Odoo).") % receiver)
        phone = buyer.get("receiver_phone") or ""
        if phone and phone not in (mapping.e164_ksa(target.phone),
                                   mapping.e164_ksa(target.mobile)):
            extra.append(_("Receiver phone in Salla: %s (not changed in Odoo).") % phone)
        body = Markup("<p>%s</p>") % head
        if items:
            body += Markup("<ul>%s</ul>") % Markup("").join(items)
        for line in extra:
            body += Markup("<p>%s</p>") % line
        return body

    @api.model
    def _salla_address_labels(self):
        return {"street": _("Street"), "street2": _("Street 2 / district"),
                "city": _("City"), "zip": _("Postal code"),
                "short_code": _("National short code")}

    def _salla_note_address_conflicts(self, address):
        """At import: a reused contact only had its EMPTY fields filled, so Odoo may ship
        to a value that differs from what Salla sent (an older short code next to the
        same street). The fingerprint stored is Salla's, so a later identical order.updated
        changes nothing: tell Ops now. Internal note; best effort, never blocks the import."""
        self.ensure_one()
        if not address:
            return
        has_code = "x_national_short_code" in self.env["res.partner"]._fields
        try:
            conflicts = mapping.address_conflicts(
                address, self._salla_address_of(self.partner_shipping_id, has_code), has_code)
            if not conflicts:
                return
            labels = self._salla_address_labels()
            items = [Markup("<li>%s: Odoo %s, Salla %s</li>") % (labels[k], odoo, salla)
                     for k, odoo, salla in conflicts]
            body = Markup("<p>%s</p><ul>%s</ul>") % (_(
                "Salla: the delivery address Odoo already had for this customer was "
                "kept, and it differs from the one Salla sent. The Aramex waybill is "
                "issued from Salla's address: if Odoo's is right, correct it in Salla "
                "before the order is set to Completed."),
                Markup("").join(items))
            with self.env.cr.savepoint():
                # Another building's short code is what Ops would type on the waybill,
                # and the incomplete-address cron cannot see it (a code is present):
                # an activity, not a note nobody reads. Other fields: a note.
                if any(k in ("short_code", "street", "city") for k, _o, _s in conflicts):
                    self._salla_ops_alert(_("Salla: delivery address differs"), body)
                else:
                    self.message_post(body=body, subtype_xmlid="mail.mt_note")
            _logger.info("Salla order %s (%s): import kept Odoo's address, differs from "
                         "Salla on: %s", self.salla_order_id, self.name,
                         ", ".join(k for k, _o, _s in conflicts))
        except Exception as e:
            _logger.warning("Salla order %s (%s): address conflict note failed (%s)",
                            self.salla_order_id, self.name, type(e).__name__)

    def _salla_selection_ok(self, fname, key):
        """True when sale.order has the Studio selection field `fname` with `key`."""
        field = self._fields.get(fname)
        return bool(field) and field.type == "selection" \
            and key in (field.get_values(self.env) or [])

    def _salla_apply_tracking(self, tracking):
        """Record the waybill Salla issued (mapping.shipment_tracking) in the Studio
        shipping fields, as mapping.tracking_action decides: the number is written only
        while the field is empty or still holds Odoo's own last value
        (salla_tracking_number); a number Ops typed is never overwritten, a differing
        one from Salla is noted once (company and URL then stay as they are). Salla
        orders ship with Aramex (Mafer 2026-12-07): when Odoo writes an Aramex number,
        company and tracking URL are set to Aramex whatever they held (open orders kept
        a stale "UPS" Studio default), if the selections have the Aramex keys.
        -> "write" | "conflict" | "none"."""
        self.ensure_one()
        number = mapping.text((tracking or {}).get("tracking_number"))
        if not number or TRACKING_NUMBER_FIELD not in self._fields:
            return "none"
        current = self[TRACKING_NUMBER_FIELD] or ""
        action = mapping.tracking_action(number, current, self.salla_tracking_number,
                                         self.salla_tracking_noted, self.salla_status,
                                         self.salla_pushed_status)
        label_url = mapping.text(tracking.get("label_url"))
        if action == "none" and label_url and current == number \
                and label_url != (self.sudo().salla_waybill_url or ""):
            # Same waybill, its PDF link arrived (or changed) on a later webhook.
            self.sudo().salla_waybill_url = label_url
            return action
        if action == "conflict":
            self.salla_tracking_noted = number
            self.message_post(body=_(
                "Salla: the waybill in Salla has tracking number %(s)s, Odoo has %(o)s "
                "(typed by hand). Odoo's was kept: check which one is right.") % {
                    "s": number, "o": current}, subtype_xmlid="mail.mt_note")
            return action
        if action != "write":
            return action
        vals = {TRACKING_NUMBER_FIELD: number, "salla_tracking_number": number}
        # A new waybill: its own PDF link, or none yet (the old link is another waybill).
        # salla_waybill_reissued: a NEW waybill number, not just a new link for the same
        # waybill (wayakit_shipping_labels re-prints only then).
        if (self.sudo().salla_waybill_url or "") != label_url:
            self.sudo().with_context(salla_waybill_reissued=True).salla_waybill_url = \
                label_url or False
        if tracking.get("courier") == mapping.ARAMEX_COURIER:
            if self._salla_selection_ok(SHIPPING_COMPANY_FIELD, ARAMEX_COMPANY_KEY) \
                    and self[SHIPPING_COMPANY_FIELD] != ARAMEX_COMPANY_KEY:
                vals[SHIPPING_COMPANY_FIELD] = ARAMEX_COMPANY_KEY
            if self._salla_selection_ok(TRACKING_URL_FIELD, ARAMEX_TRACKING_URL_KEY) \
                    and self[TRACKING_URL_FIELD] != ARAMEX_TRACKING_URL_KEY:
                vals[TRACKING_URL_FIELD] = ARAMEX_TRACKING_URL_KEY
        self.write(vals)
        if current:
            body = _("Salla: tracking number changed from %(o)s to %(n)s (new waybill in "
                     "Salla).") % {"o": current, "n": number}
        else:
            body = _("Salla: tracking number %s recorded from Salla's waybill.") % number
        if SHIPPING_COMPANY_FIELD in vals:
            # Ops see why a UPS / DHL value they may have read before changed.
            body += " " + _("Shipping company set to Aramex (Salla's waybill).")
        self.message_post(body=body, subtype_xmlid="mail.mt_note")
        _logger.info("Salla order %s (%s): shipping details updated from Salla (%s)",
                     self.salla_order_id, self.name, ", ".join(sorted(vals)))
        return action

    def _salla_apply_tracking_safe(self, tracking):
        """_salla_apply_tracking in a savepoint with a catch-all: it runs inside the import
        and the status refresh, neither of which it may block. A concurrent update or
        lock (another cron on this order) is re-raised: the sync then ends in "error"
        and keeps the queue rows, so the number is retried instead of lost."""
        self.ensure_one()
        if not tracking:
            return "none"
        try:
            with self.env.cr.savepoint():
                return self._salla_apply_tracking(tracking)
        except RETRYABLE_DB_ERRORS:
            raise
        except Exception as e:
            _logger.warning("Salla order %s (%s): shipping details not updated (%s)",
                            self.salla_order_id, self.name, type(e).__name__)
            return "none"

    def _salla_set_delivery_method_safe(self, method):
        """Store the delivery method a webhook carried on an order Odoo already has
        (the light API detail lacks it). Never replaced by an empty value; own savepoint
        + catch-all: it must not block the status refresh nor the queue (a concurrent
        update / lock is re-raised so the queue rows are kept and retried)."""
        self.ensure_one()
        method = mapping.text(method)[:mapping.DELIVERY_METHOD_MAX_LEN]
        if not method or method == self.salla_delivery_method:
            return False
        try:
            with self.env.cr.savepoint():
                self.salla_delivery_method = method
            return True
        except RETRYABLE_DB_ERRORS:
            raise
        except Exception as e:
            _logger.warning("Salla order %s (%s): delivery method not stored (%s)",
                            self.salla_order_id, self.name, type(e).__name__)
            return False

    def _salla_apply_ship_to_safe(self, ship_to):
        """_salla_apply_ship_to in a savepoint with a catch-all: it runs before the
        status of a known order is refreshed, and nothing here may block that nor the
        queue. A failure leaves a note pinging the notify users. Logged without values
        (the exception text may carry the address): order ids and the error type."""
        self.ensure_one()
        if not ship_to:
            return "none"
        try:
            with self.env.cr.savepoint():
                return self._salla_apply_ship_to(ship_to)
        except Exception as e:
            _logger.warning("Salla order %s (%s): delivery address update failed (%s)",
                            self.salla_order_id, self.name, type(e).__name__)
            _logger.debug("Salla order %s: address update traceback", self.salla_order_id,
                          exc_info=True)
            try:
                with self.env.cr.savepoint():
                    self._salla_alert(_(
                        "Salla: the customer sent a new delivery address, but Odoo could not "
                        "apply it (%s). Compare the address with the order in Salla before "
                        "shipping.") % str(e)[:300])
            except Exception:
                _logger.warning("Salla order %s (%s): address failure note not posted",
                                self.salla_order_id, self.name)
            return "failed"

    @api.model
    def _salla_alert_incomplete_addresses(self, backend, limit=INCOMPLETE_ADDRESS_BATCH):
        """Safety net for addresses that stay incomplete (2 real customers, 2026-12-03):
        one Ops activity per confirmed, not shipped Salla order imported between
        INCOMPLETE_ADDRESS_AFTER and INCOMPLETE_ADDRESS_WINDOW ago whose delivery address
        has no street or no national short code. Once per order (salla_address_alerted).
        Pickup orders are skipped (unknown method = shipping). -> orders alerted."""
        now = fields.Datetime.now()
        has_code = "x_national_short_code" in self.env["res.partner"]._fields
        incomplete = [("partner_shipping_id.street", "in", [False, ""])]
        if has_code:
            incomplete = ["|"] + incomplete + [
                ("partner_shipping_id.x_national_short_code", "in", [False, ""])]
        # Salla's own address incomplete (v17.0.6.0.0) holds the waybill even when Odoo's
        # was completed by hand.
        incomplete = ["|", ("salla_ship_to_incomplete", "=", True)] + incomplete
        # Shipped orders are excluded in the domain, not after it: they would match on
        # every run and fill the batch.
        orders = self.search([
            ("salla_backend_id", "=", backend.id), ("state", "=", "sale"),
            ("salla_address_alerted", "=", False),
            ("salla_delivery_method", "!=", "pickup"),
            ("create_date", "<=", now - INCOMPLETE_ADDRESS_AFTER),
            ("create_date", ">=", now - INCOMPLETE_ADDRESS_WINDOW),
            ("picking_ids", "not any", [("picking_type_code", "=", "outgoing"),
                                        ("state", "=", "done")]),
        ] + incomplete, order="id", limit=limit)
        alerted = 0
        for order in orders:
            ship = order.partner_shipping_id
            code = ship.x_national_short_code if has_code else ""
            if not (mapping.address_incomplete(ship.street, code, has_code)
                    or order.salla_ship_to_incomplete) or any(
                    p.state == "done" for p in order._salla_out_pickings()):
                continue
            missing = []
            if not ship.street:
                missing.append(_("street"))
            if has_code and not code:
                missing.append(_("national short code"))
            what = _("no %s") % " / ".join(missing) if missing else \
                _("in Salla: no street or short code")
            body = _("Salla: the delivery address is incomplete (%s). Send the customer "
                     "Salla's address update link before shipping.") % what
            if order.salla_ship_to_incomplete \
                    and order._salla_completed_decision() != "skip":
                body += " " + _(
                    "Odoo will not set the order to Completed in Salla (no Aramex "
                    "waybill) until the address is fixed IN SALLA; fixing it only in "
                    "Odoo does not reach the waybill.")
            try:
                with self.env.cr.savepoint():
                    order.salla_address_alerted = True
                    order._salla_ops_alert(_("Salla: incomplete delivery address"), body)
                alerted += 1
            except Exception as e:
                # Error type only, like _salla_apply_ship_to_safe: the traceback may
                # carry the address.
                _logger.warning("Salla order %s: incomplete address alert failed (%s), "
                                "retried next run", order.name, type(e).__name__)
        if alerted:
            _logger.info("Salla backend %s: %s order(s) alerted for an incomplete delivery "
                         "address", backend.name, alerted)
        return alerted

    def _salla_line_vals(self, product, name, qty, price_unit, line_id=False, delivery=False):
        vals = {
            "product_id": product.id,
            "name": name,
            "product_uom_qty": qty,
            "price_unit": price_unit,
            # Explicit 0: Odoo 17 computes discount from the pricelist, which would
            # discount Salla's already-final price a second time.
            "discount": 0.0,
            "salla_line_id": line_id or False,
        }
        if delivery and "is_delivery" in self.env["sale.order.line"]._fields:
            vals["is_delivery"] = True
        return vals

    # ------------------------------------------------------------- attribution
    # v17.0.5.4.0. Read-only towards Salla. Attribution is nice-to-have: nothing here may
    # block, roll back or delay an order import.
    @api.model
    def _salla_utm_record(self, model, name):
        """Id of the utm.source/medium/campaign called `name`, created when missing;
        False when there is no name or it cannot be had. Own savepoint (flushed on exit):
        utm names are UNIQUE, and a concurrent import creating the same one must cost
        only this value, never the order."""
        if not name:
            return False
        cr = self.env.cr
        # The order import runs a whole batch in one transaction: a parallel import
        # that inserted the same name holds the unique index until it commits, which
        # can be minutes of API calls. Wait briefly, then go without (the backfill
        # fills it later from the stored Char). SET LOCAL lasts until the end of the
        # transaction, so the previous value is put back after the savepoint.
        cr.execute("SHOW lock_timeout")
        previous = cr.fetchone()[0]
        try:
            with cr.savepoint():
                cr.execute("SET LOCAL lock_timeout = %s", (UTM_LOCK_TIMEOUT,))
                return self.env["utm.mixin"].sudo()._find_or_create_record(model, name).id
        except pg_errors.UniqueViolation:
            # The other import committed it. Visible only if this transaction's
            # snapshot (REPEATABLE READ) started after that commit; else the order goes
            # without it and the next order with the same name links it.
            found = self.env[model].sudo().with_context(active_test=False).search(
                [("name", "=", name)], limit=1)
            if not found:
                _logger.warning("Salla: %s created concurrently and not visible yet; "
                                "order imported without it", model)
            return found.id
        except Exception as e:
            _logger.warning("Salla: %s could not be resolved (%s); order imported without "
                            "it", model, type(e).__name__)
            return False
        finally:
            cr.execute("SET LOCAL lock_timeout = %s", (previous,))

    @api.model
    def _salla_attribution_vals(self, attribution, current=None):
        """sale.order vals for mapping.order_attribution(): the raw Char fields, plus the
        native campaign/medium/source resolved (or created). `current` (an order): its
        native fields already set are kept (someone chose them by hand)."""
        attribution = attribution or {}
        vals = {field: attribution.get(key) or False
                for key, field in ATTRIBUTION_FIELDS.items()}
        vals["salla_source"] = attribution.get("source") or UNKNOWN_SOURCE
        for field, model, key in UTM_NATIVE_FIELDS:
            if current is not None and current[field]:
                continue
            record_id = self._salla_utm_record(model, attribution.get(key))
            if record_id:
                vals[field] = record_id
        if current is None or not current.source_id:
            record_id = self._salla_utm_record("utm.source", SALLA_UTM_SOURCE)
            if record_id:
                vals["source_id"] = record_id
        return vals

    @api.model
    def _salla_backfill_attribution(self, limit=ATTRIBUTION_BATCH):
        """Fill the attribution of Salla orders, `limit` per call. Two kinds:
        - salla_source empty (imported before v17.0.5.4.0): one GET /orders/{id} each
          (_salla_backfill_one), until `limit` are filled, none is left or the time
          budget is spent. Failed orders are excluded from the next search of the same
          click, so a run of failures never blocks the orders behind them. Idempotent:
          a filled or "unknown" order is never read again. Orders of a backend that may
          not call its store (neutralized database, see
          salla.backend._salla_store_allowed) are not even searched, only counted as
          skipped.
        - salla_source set, a Char UTM value stored but its native campaign/medium/
          source empty (a utm name clash at import): resolved from the Char, no API.
        Counts only in the log. sudo: admin-only server action (groups_id), and the
        company switcher must not hide KSA orders. Writes sale orders only, never the
        salla.backend row (token refresh rule, salla_backend.py)."""
        Order = self.sudo().with_context(active_test=False)
        counts = {"orders": 0, "updated": 0, "with_utm": 0, "unknown": 0, "failed": 0,
                  "skipped": 0, "natives": 0}
        natives = Order.search(self._salla_missing_native_domain(), order="id desc",
                               limit=limit)
        for order in natives:
            vals = self._salla_attribution_vals(
                {key: order[field] or "" for key, field in ATTRIBUTION_FIELDS.items()},
                current=order)
            native = {f: vals[f] for f in NATIVE_UTM_FIELD_NAMES if f in vals}
            if native:
                order.write(native)
                counts["natives"] += 1
        # Backends that may call their store, filtered BEFORE the search: skipped orders
        # keep an empty salla_source, and searching them first would fill every batch
        # with the same blocked orders while the allowed ones are never reached.
        backends = self.env["salla.backend"].sudo().with_context(active_test=False).search(
            [])
        allowed = backends.filtered(lambda b: b._salla_store_allowed())
        blocked = Order.search_count(self._salla_no_attribution_domain()
                                     + [("salla_backend_id", "not in", allowed.ids)])
        counts["skipped"] = blocked
        deadline = time.monotonic() + ATTRIBUTION_TIME_BUDGET
        dead, tried, done = set(), set(), 0   # dead: backends that answered 401/403
        while done < limit and time.monotonic() <= deadline:
            # Re-searched past the orders already tried in this click: a batch of
            # failures never stops the click from reaching the orders behind them.
            orders = Order.search(
                self._salla_no_attribution_domain()
                + [("salla_backend_id", "in", list(set(allowed.ids) - dead)),
                   ("id", "not in", list(tried))],
                order="id desc", limit=limit - done)
            if not orders:
                break
            for order in orders:
                tried.add(order.id)
                backend = order.salla_backend_id
                if backend.id in dead or time.monotonic() > deadline:
                    continue
                counts["orders"] += 1
                outcome = self._salla_backfill_one(order, backend, dead)
                counts[outcome] += 1
                if outcome in ("updated", "with_utm", "unknown"):
                    done += 1
                if outcome == "with_utm":
                    counts["updated"] += 1
        counts["remaining"] = Order.search_count(self._salla_no_attribution_domain()) + \
            Order.search_count(self._salla_missing_native_domain())
        _logger.info("Salla attribution backfill: %(orders)s orders checked, %(updated)s "
                     "filled from Salla (%(with_utm)s with UTM), %(natives)s campaign/"
                     "source/medium filled from the stored UTM, %(unknown)s unknown, "
                     "%(failed)s failed, %(skipped)s skipped, %(remaining)s left", counts)
        return counts

    @api.model
    def _salla_backfill_one(self, order, backend, dead):
        """One GET /orders/{id} -> "updated" | "with_utm" | "unknown" | "failed".
        401/403 adds the backend to `dead` (token revoked or scope missing: every order
        of it would fail the same way; never "unknown", that would hide them for good).
        A per-order permanent answer (404 gone, 422...) -> "unknown", so it is not
        picked again; anything else stays empty and is retried next click."""
        try:
            with self.env.cr.savepoint():
                res = backend._request("GET", "/orders/%s" % order.salla_order_id)
                data = res.get("data") if isinstance(res, dict) else None
                attribution = mapping.order_attribution(data)
                order.write(self._salla_attribution_vals(attribution, current=order))
        except Exception as e:
            status = getattr(e, "http_status", None)
            if status in (401, 403):
                dead.add(backend.id)
                _logger.warning("Salla backend %s: attribution backfill stopped (HTTP %s)",
                                backend.name, status)
                return "failed"
            if not mapping.is_permanent_error(status):
                _logger.warning("Salla order %s: attribution not read (%s), retried on the "
                                "next run", order.id, type(e).__name__)
                return "failed"
            order.write({"salla_source": UNKNOWN_SOURCE})
            return "unknown"
        return "with_utm" if attribution["utm_source"] or attribution["utm_campaign"] \
            else "updated"

    @api.model
    def _salla_no_attribution_domain(self):
        return [("salla_order_id", "!=", False), ("salla_backend_id", "!=", False),
                ("salla_source", "in", [False, ""])]

    @api.model
    def _salla_missing_native_domain(self):
        """Orders with a stored Char UTM value whose native field is empty, or without
        Odoo's Source (always SALLA_UTM_SOURCE, no Char needed)."""
        pairs = [[(char, "not in", [False, ""]), (native, "=", False)]
                 for native, _model, key in UTM_NATIVE_FIELDS
                 for char in [ATTRIBUTION_FIELDS[key]]] + [[("source_id", "=", False)]]
        return expression.AND([
            [("salla_order_id", "!=", False), ("salla_source", "not in", [False, ""])],
            expression.OR(pairs)])

    @api.model
    def _create_from_salla(self, backend, order, plan, products, buyer=None):
        """Create the sale.order for one normalized Salla order. Returns the order, or
        False when the webhook/cron race already created it (caller re-reads it).

        `plan` = mapping.build_lines(); `products` = {sku: product.product} covering
        every SKU (the caller skipped the order otherwise); `buyer` = mapping.buyer() of
        the raw order (None: id and name only, as in F2a)."""
        extra_products = {"shipping": backend.shipping_product_id,
                          "cod": backend.cod_product_id,
                          "discount": backend.discount_product_id}
        lines = [self._salla_line_vals(products[p["sku"]], products[p["sku"]].display_name,
                                       p["quantity"], p["price_unit"], p["line_id"])
                 for p in plan["products"]]
        for extra in plan["extras"]:
            product = extra_products[extra["kind"]]
            label = extra["name"] if extra["kind"] != "discount" else \
                _("Discount: %s") % extra["name"]
            lines.append(self._salla_line_vals(product, label, 1, extra["price_unit"],
                                               delivery=extra["kind"] == "shipping"))
        vals = {
            "company_id": backend.company_id.id,
            "warehouse_id": backend.warehouse_id.id,
            "website_id": backend.website_id.id or False,
            # Explicit: the partner's default pricelist could be in another currency or
            # carry discounts. Prices come from Salla, the pricelist only fixes SAR.
            "pricelist_id": backend.pricelist_id.id,
            # Explicit even when empty, so the default never stamps whoever clicked.
            "user_id": backend.salesperson_id.id or False,
            "origin": "Salla %s" % order["reference"],
            "client_order_ref": order["reference"],
            "date_order": order["created_at"] or fields.Datetime.now(),
            "salla_backend_id": backend.id,
            "salla_order_id": order["id"],
            "salla_reference": order["reference"],
            "salla_status": order["status"] or False,
            "salla_payment_method": order.get("payment_method") or False,
            "salla_total": order["total"] or 0.0,
            "salla_delivery_method": order.get("delivery_method") or False,
            # The address this import used, as a hash: a later order.updated is applied
            # only when the customer changed it in Salla (_salla_apply_ship_to).
            "salla_ship_to_fingerprint": mapping.import_fingerprint(
                (buyer or {}).get("address")),
            "salla_ship_to_incomplete": mapping.ship_to_incomplete(
                (buyer or {}).get("address")),
            "order_line": [(0, 0, l) for l in lines],
            # website_sale mails "abandoned cart" reminders for website quotations; a
            # Salla order left as a quotation (mismatch, unknown status) must never get one.
            "cart_recovery_email_sent": True,
        }
        # Studio field: lives in the DB, not in git. Write it only where it exists.
        if "x_studio_channel" in self._fields:
            vals["x_studio_channel"] = "B2C"
        # Outside the order savepoint (each utm record in its own): a utm name clash with
        # a concurrent import must not look like the order race below. Never blocks.
        try:
            vals.update(self._salla_attribution_vals(order.get("attribution")))
        except Exception as e:
            _logger.warning("Salla order %s: attribution not stored (%s)", order["id"],
                            type(e).__name__)
        try:
            # Partner and order in ONE savepoint: a race loser must not leave behind a
            # duplicate contact for the customer.
            with self.env.cr.savepoint():
                # Cheap pre-check; the unique constraint is the real guard.
                if self._salla_find(order["id"]):
                    return False
                partner, shipping, partner_notes = self._salla_partner(
                    backend, buyer or dict(order["customer"], phone="", email="",
                                           phone_state="missing", address={}))
                vals.update(partner_id=partner.id, partner_invoice_id=partner.id,
                            partner_shipping_id=(shipping or partner).id)
                so = self.create(vals)
        except pg_errors.UniqueViolation as e:
            if e.diag.constraint_name == SALLA_ORDER_CONSTRAINT:
                _logger.info("Salla order %s: imported concurrently by another worker",
                             order["id"])
                return False
            raise
        for kind, body in partner_notes:
            if kind == "alert":
                so._salla_alert(body)
            else:
                so.message_post(body=body, subtype_xmlid="mail.mt_note")
        so._salla_note_address_conflicts((buyer or {}).get("address"))
        if plan.get("cod_not_charged"):
            # Not an alert: the total reconciled, nothing to fix. Visible for the audit
            # of why a COD order carries no COD line.
            _logger.info("Salla order %s: COD fee %s not in Salla's total, no COD line",
                         order["id"], mapping.fmt_money(plan["cod_not_charged"]))
            so.message_post(body=_(
                "Salla: the order carries a cash-on-delivery fee of %s, but Salla's total "
                "does not include it, so no COD line was added. Check with the courier "
                "whether the fee is collected on delivery.") % mapping.fmt_money(
                    plan["cod_not_charged"]),
                subtype_xmlid="mail.mt_note")
        so._salla_reconcile_total(plan)
        # Before the confirmation on purpose: confirming reserves stock, and then every
        # order would read as short of its own quantity (Trendyol Phase 5).
        so._salla_notify_new_order(plan)
        so._salla_confirm_if_paid()
        return so

    # ------------------------------------------------------------- totals
    def _salla_reconcile_total(self, plan):
        """Golden rule: Odoo total incl. VAT == Salla total.

        Policy (F2a): exact -> nothing. Within rounding tolerance (mapping.total_tolerance:
        per-line rounding, or Salla sending a net already rounded to 2 decimals) -> one or
        two "rounding adjustment" lines plus an internal note, so the invoice matches what
        the customer paid. Beyond it ->
        the order is KEPT (never lose a paid order) but flagged, not confirmed, with a
        chatter note and a WARNING: confirming would create a delivery and later a ZATCA
        invoice for the wrong amount, while a quotation costs one click to fix."""
        self.ensure_one()
        odoo_vat = plan.get("odoo_vat_rate", plan["vat_rate"])
        verdict, diff = mapping.total_check(self.amount_total, plan["salla_total"],
                                            plan["tolerance"])
        if abs(plan["vat_rate"] - odoo_vat) > 0.001:
            # Salla charged another VAT rate than Odoo's tax applies: no rounding line can
            # (or should) paper over that. A human decides.
            self.salla_total_mismatch = True
            _logger.warning("Salla order %s (%s): Salla VAT %s%% vs Odoo %s%%, left as "
                            "quotation", self.salla_order_id, self.name, plan["vat_rate"],
                            odoo_vat)
            self._salla_alert(_(
                "Salla: the order carries VAT %(s)s%% but Odoo applies %(o)s%% (Odoo total "
                "%(ot)s vs Salla total %(st)s). The order was NOT confirmed: check the tax "
                "settings of the Salla store and correct the order before confirming it.") % {
                    "s": plan["vat_rate"], "o": odoo_vat,
                    "ot": mapping.fmt_money(self.amount_total),
                    "st": mapping.fmt_money(plan["salla_total"])})
            return False
        if verdict == "adjust":
            adjust_diff = diff
            # Sized with Odoo's rate: the rounding line is taxed by Odoo's product tax.
            nets = mapping.adjustment_nets(diff, odoo_vat)
            if nets:
                product = self.salla_backend_id.discount_product_id
                self.write({"order_line": [(0, 0, self._salla_line_vals(
                    product, _("Rounding adjustment (Salla total)"), 1, net)) for net in nets]})
                verdict, diff = mapping.total_check(self.amount_total, plan["salla_total"], 0)
            if verdict == "ok":
                _logger.info("Salla order %s: %s rounding adjustment line(s) added",
                             self.salla_order_id, len(nets))
                # Internal note, no ping: visible on the order for whoever audits it.
                self.message_post(body=_(
                    "Salla: rounding adjustment of %(diff)s added so the total equals what "
                    "the customer paid on Salla (%(total)s).") % {
                        "diff": mapping.fmt_money(adjust_diff),
                        "total": mapping.fmt_money(plan["salla_total"])},
                    subtype_xmlid="mail.mt_note")
                return True
            verdict = "mismatch"
        if verdict == "ok":
            return True
        self.salla_total_mismatch = True
        if verdict == "unknown":
            reason = _("Salla's total could not be read from the order")
        else:
            reason = _("Odoo total %(odoo)s vs Salla total %(salla)s (difference %(diff)s)") % {
                "odoo": mapping.fmt_money(self.amount_total),
                "salla": mapping.fmt_money(plan["salla_total"]),
                "diff": mapping.fmt_money(diff)}
        _logger.warning("Salla order %s (%s): total does not match, left as quotation. %s. "
                        "Extras read as %s.", self.salla_order_id, self.name, reason,
                        plan["extras_basis"])
        self._salla_alert(_(
            "Salla: the total does not match — %(reason)s. Shipping/COD/discount amounts "
            "were read as %(basis)s. The order was NOT confirmed: correct the lines so the "
            "total equals what the customer paid, then confirm it by hand.") % {
                "reason": reason, "basis": plan["extras_basis"]})
        return False

    # ------------------------------------------------------------- notices
    def _salla_alert(self, body, extra_partners=None):
        """Internal note that also lands in the notify users' Discuss inbox. A note, not
        a comment: from F2b the customer is a follower with an email, and none of these
        notices is meant for them. `extra_partners`: also pinged (F3 Ops alert users)."""
        self.ensure_one()
        partners = self.salla_backend_id.notify_user_ids.partner_id | (
            extra_partners or self.env["res.partner"])
        self.message_post(body=body, partner_ids=partners.ids, subtype_xmlid="mail.mt_note")

    def _salla_notify_new_order(self, plan):
        """Ordered vs available per product, flagging what must be manufactured (same
        reason as Trendyol Phase 5: KSA often sits at zero free stock and a bare "new
        order" ping hides that). Idempotent by construction: runs once per creation,
        and creation happens once per salla_order_id."""
        self.ensure_one()
        backend = self.salla_backend_id
        partners = backend.notify_user_ids.partner_id
        if not partners:
            _logger.warning("Salla order %s: no Notify on New Order users on backend %s, "
                            "nobody was notified", self.salla_reference, backend.name)
            return False
        warehouse = backend.warehouse_id
        stock = []
        for line in self.order_line.filtered(
                lambda l: not l.display_type and l.product_id and l.salla_line_id):
            product = line.product_id.with_context(warehouse=warehouse.id) if warehouse \
                else line.product_id
            stock.append((line.product_id.display_name, line.product_uom_qty,
                          product.free_qty, line.product_id.type == "product"))
        rows, short = mapping.stock_rows(stock)
        # %g: UoM conversion leaves 25.000000000000004, which reads as broken.
        items = "".join("<li>%s — %g ordered, %g available%s</li>" % (
            html_escape(r["name"]), r["ordered"], r["available"],
            " <b>&#9888; must be manufactured</b>" if r["short"] else "") for r in rows)
        body = Markup("<p>New Salla order <b>%s</b> (%s)%s.</p><ul>%s</ul>%s" % (
            html_escape(self.salla_reference or ""), html_escape(self.name),
            " — <b>stock is short</b>" if short else "", items,
            "<p>Manufacturing has to produce the missing quantity before the delivery "
            "can be picked and shipped.</p>" if short else ""))
        # Subscribed too, so later notices on this order reach them.
        self.message_subscribe(partner_ids=partners.ids)
        self._salla_alert(body)
        return True

    # ------------------------------------------------------------- confirmation
    def _salla_confirm_if_paid(self):
        self.ensure_one()
        status = self.salla_status
        if not self.salla_backend_id.auto_confirm or self.salla_total_mismatch:
            return False
        if not mapping.should_confirm(status, self.salla_payment_method):
            if status in mapping.REVIEW_STATUSES:
                # Only a bank transfer lands here: its receipt is not checked by Salla.
                self._salla_alert(_(
                    "Salla: status \"%(s)s\" with payment method \"%(m)s\" (bank transfer): "
                    "not confirmed until the transfer is verified. The order was left as a "
                    "quotation; confirm it by hand once the payment is checked.") % {
                        "s": status, "m": self.salla_payment_method or _("unknown")})
            elif mapping.should_import(status):
                # Unknown/empty status: a custom status, or the field misread. Visible.
                self._salla_alert(_(
                    "Salla: status \"%s\" is not known as paid, the order was left as a "
                    "quotation. Confirm it by hand once checked.") % (status or "?"))
            return False
        return self._salla_confirm()

    def _salla_confirm(self):
        """Confirm, but never lose the order: action_confirm() runs in a savepoint, so a
        failure in any confirm hook (automation rule, WhatsApp template, stock rule,
        loyalty) rolls back the WHOLE confirmation and the order stays a quotation with
        a note. The state is checked afterwards, not the absence of an exception: Odoo
        writes state='sale' early and fails late (Trendyol §11).
        mail_notify_force_send=False: mails generated inside the savepoint go to the
        queue instead of a post-commit send of records the rollback may have removed."""
        self.ensure_one()
        if self.state not in ("draft", "sent"):
            return self.state == "sale"
        total_before = self.amount_total
        try:
            with self.env.cr.savepoint():
                self.with_context(mail_notify_force_send=False).action_confirm()
        except Exception as e:
            _logger.exception("Salla order %s (%s): confirmation failed, left as quotation",
                              self.salla_order_id, self.name)
            self._salla_alert(_(
                "Salla: automatic confirmation failed, the order was left as a quotation "
                "(nothing was lost). Confirm it by hand. Error: %s") % str(e)[:300])
            return False
        if self.state != "sale":
            self._salla_alert(_("Salla: confirmation did not move the order to Sales Order "
                                "(state %s). Check it by hand.") % self.state)
            return False
        # sale_loyalty's action_confirm applies automatic promotions, which can add a
        # reward line AFTER our total check.
        if mapping.total_check(self.amount_total, total_before, 0)[0] != "ok":
            self.salla_total_mismatch = True
            _logger.warning("Salla order %s (%s): total changed during confirmation "
                            "(%s -> %s)", self.salla_order_id, self.name,
                            mapping.fmt_money(total_before), mapping.fmt_money(self.amount_total))
            self._salla_alert(_(
                "Salla: the total changed during confirmation (%(a)s -> %(b)s), most likely "
                "an automatic promotion added a line. The customer paid %(c)s on Salla: "
                "remove the extra line.") % {"a": mapping.fmt_money(total_before),
                                              "b": mapping.fmt_money(self.amount_total),
                                              "c": mapping.fmt_money(self.salla_total)})
            return True
        # F5: right after the confirmation, never inside it.
        self._salla_auto_invoice_safe()
        return True

    def _salla_auto_invoice_safe(self):
        """_salla_auto_invoice in a savepoint with a catch-all: it runs inside the import
        (anything escaping would roll back the paid order) and in the cron sweep. A crash
        marks the order salla_invoice_failed (no endless retries) and leaves a note."""
        self.ensure_one()
        try:
            with self.env.cr.savepoint():
                return self._salla_auto_invoice()
        except Exception as e:
            _logger.warning("Salla order %s (%s): automatic invoicing crashed (%s)",
                            self.salla_order_id, self.name, type(e).__name__, exc_info=True)
            self.salla_invoice_failed = True
            self.message_post(body=_(
                "Salla: automatic invoicing failed unexpectedly (%s). The order is confirmed; "
                "invoice it by hand.") % type(e).__name__, subtype_xmlid="mail.mt_note")
            return "failed"

    def _salla_apply_status(self, status):
        """Status of an order we already have (queue, reconcile or push cron). Only
        forward: a confirmable status retries a confirmation that never happened (only
        when the status actually changed, or a failing confirm would post every 30 min),
        and a cancellation is handled once (_salla_handle_cancel). completed (set by our
        own push, v17.0.6.0.0) and delivered only refresh salla_status: the order is never
        locked (Ops, 2026-10-21)."""
        self.ensure_one()
        previous = self.salla_status
        if status and status != previous:
            self.salla_status = status
        if mapping.is_cancel_status(status):
            self._salla_handle_cancel(status, previous=previous)
            return
        if status and status != previous and self.state in ("draft", "sent") \
                and mapping.should_confirm(status, self.salla_payment_method) \
                and self.salla_backend_id.auto_confirm \
                and not self.salla_total_mismatch:
            self._salla_confirm()

    # ------------------------------------------------------------- F3: cancellation
    def _salla_out_pickings(self):
        """The order's deliveries to the customer: outgoing type, returns excluded (a
        return of a WH/OUT is not a shipment, whatever its picking type)."""
        self.ensure_one()
        has_return = "return_id" in self.env["stock.picking"]._fields
        return self.sudo().picking_ids.filtered(
            lambda p: p.picking_type_code == "outgoing"
            and not (has_return and p.return_id)
            and not p.move_ids.origin_returned_move_id)

    def _salla_handle_cancel(self, status, previous=None):
        """Salla cancelled / refunded / returned the order (Ops, 2026-10-21): nothing
        shipped -> cancel the order and its open deliveries here too, after a full credit
        note when the invoice is posted (F5, backend auto-invoicing on); shipped (or the
        cancel / credit note fails) -> change nothing, Ops gets an activity. Once per
        order (salla_alerted_status): "canceled" then "restored", or the same webhook
        three times, act once. Refunds are made by hand in the payment gateway.
        `previous` = salla_status before this one: at completed (or with "completed"
        pushed) Salla may hold an Aramex waybill, Ops is told to cancel it there."""
        self.ensure_one()
        to_credit, drafted = self._salla_open_invoices()
        action = mapping.cancel_action(
            self.state, self._salla_out_pickings().mapped("state"), bool(to_credit),
            already_handled=mapping.is_cancel_status(self.salla_alerted_status),
            auto_credit_note=self.salla_backend_id.auto_invoice and not drafted)
        if action == "none":
            if not self.salla_alerted_status:
                self.salla_alerted_status = status
            return action
        self.salla_alerted_status = status
        if mapping.waybill_cancel_alert(action, previous, self.salla_pushed_status):
            # Before the cancel below, which has its own savepoints and early returns;
            # once per order like the rest (salla_alerted_status).
            self._salla_ops_alert(_("Salla: cancel the Aramex waybill"), _(
                "Salla: the order is now \"%s\" after it was set to Completed in Salla, so "
                "Salla may already have issued an Aramex waybill for it. Nothing was "
                "shipped from Odoo: check the order's shipment in Salla and cancel the "
                "waybill there.") % status)
        if action == "credit_note":
            refunds = self._salla_credit_note(to_credit, status)
            if not refunds:
                return "failed"
            return action if self._salla_cancel_now(status, credited=refunds) else "failed"
        if action == "cancel":
            return action if self._salla_cancel_now(status) else "failed"
        if action == "alert_shipped":
            self._salla_ops_alert(_("Salla: cancelled after shipping"), _(
                "Salla: the order is now \"%s\" but it was already shipped from Odoo. "
                "Nothing was changed in Odoo: handle the return with the courier (and the "
                "refund in the payment gateway).") % status)
        else:
            self._salla_ops_alert(_("Salla: cancelled, invoice posted"), _(
                "Salla: the order is now \"%s\". Nothing was shipped, but it has a posted "
                "invoice, so Odoo did not cancel it: cancel it by hand with a credit "
                "note. Any refund is made in the payment gateway.") % status)
        return action

    def _salla_cancel_now(self, status, credited=None):
        """Cancel the order and its open deliveries (F3). -> True when cancelled.
        `credited` = the credit notes just posted (F5), named in the note."""
        self.ensure_one()
        # Stock picked/packed by an internal step stays where it was put: a cancel
        # only cancels the moves that are not done yet.
        picked = self.sudo().picking_ids.filtered(
            lambda p: p.state == "done" and p.picking_type_code != "outgoing")
        try:
            with self.env.cr.savepoint():
                # _action_cancel, not action_cancel: the latter can return a wizard
                # (draft invoices) or refuse a locked order, neither of which a cron
                # can answer. It cancels the open pickings and draft invoices; posted
                # invoices and credit notes are left as they are.
                self.with_context(mail_notify_force_send=False)._action_cancel()
                if self.state != "cancel":
                    raise UserError(_("the order is still in state %s") % self.state)
        except Exception as e:
            _logger.warning("Salla order %s (%s): automatic cancellation failed",
                            self.salla_order_id, self.name, exc_info=True)
            self._salla_ops_alert(_("Salla: automatic cancellation failed"), _(
                "Salla: the order is now \"%(s)s\" and nothing was shipped, but Odoo "
                "could not cancel it automatically (%(e)s). Cancel the order and its "
                "delivery by hand. Any refund is made in the payment gateway.") % {
                    "s": status, "e": str(e)[:300]})
            return False
        _logger.info("Salla order %s (%s): cancelled in Odoo after Salla status %s",
                     self.salla_order_id, self.name, status)
        extra = ""
        if credited:
            extra += _(" Credit note %s posted for the whole invoice.") % ", ".join(
                credited.mapped("name"))
        if picked:
            extra += _(" Already picked/packed (%s): put that stock back.") % \
                ", ".join(picked.mapped("name"))
        if "mrp_production_count" in self._fields and self.sudo().mrp_production_count:
            extra += _(" Check the related manufacturing orders.")
        self._salla_alert(_(
            "Salla: the order is now \"%s\" and nothing was shipped, so Odoo cancelled "
            "it and its open deliveries. Any refund is made in the payment gateway.")
            % status + extra)
        return True

    def _salla_ops_alert(self, summary, body):
        """The chatter alert (notify users) plus a To-Do activity for each Ops alert
        user (notify users when none is set). One user who cannot be assigned (no
        access to the order) must not cost the others their activity, nor the caller
        its transaction."""
        self.ensure_one()
        backend = self.salla_backend_id
        ops = backend.ops_alert_user_ids
        # Ops partners are pinged in the chatter too: an inbox notification reaches them
        # even if their activity cannot be created.
        self._salla_alert(body, extra_partners=ops.partner_id)
        failed = self.env["res.users"]
        if ops:
            failed = self._salla_schedule_activities(ops, summary, body)
            if failed == ops and backend.notify_user_ids:
                # Nobody on the Ops side got the To-Do: it must not vanish.
                self._salla_schedule_activities(backend.notify_user_ids, summary, body)
        elif backend.notify_user_ids:
            self._salla_schedule_activities(backend.notify_user_ids, summary, body)
        else:
            _logger.warning("Salla order %s: no Ops Alerts / Notify users on backend %s, "
                            "no activity created: %s", self.name, backend.name, summary)
        if failed:
            self.message_post(body=_(
                "Salla: the activity could not be assigned to %s. Check their access on "
                "the Salla backend's Ops Alerts.") % ", ".join(failed.mapped("name")),
                subtype_xmlid="mail.mt_note")

    def _salla_schedule_activities(self, users, summary, body, record=None):
        """A To-Do per user on `record` (default: the order), each in its own savepoint:
        one user who cannot be assigned must not cost the others theirs, nor the caller
        its transaction. -> users that failed."""
        record = record or self
        failed = self.env["res.users"]
        for user in users:
            try:
                with self.env.cr.savepoint():
                    record.sudo().activity_schedule(
                        "mail.mail_activity_data_todo", user_id=user.id,
                        summary=summary, note=body)
            except Exception:
                failed |= user
                _logger.warning("Salla order %s: activity for user %s not created",
                                self.name, user.id, exc_info=True)
        return failed

    # ------------------------------------------------------------- F5: invoices
    def _salla_accounting_alert(self, summary, body, record=None):
        """Accounting's version of _salla_ops_alert: a note on `record` (the invoice, or
        the order by default) pinging the Accounting Alerts users and a To-Do for each
        (Notify on New Order users when none is set, or when none could be assigned).
        Also a plain note on the order when the record is an invoice, so whoever looks
        at the order sees it. Never raises past a savepoint for the activities."""
        self.ensure_one()
        record = (record or self).sudo()
        backend = self.salla_backend_id
        users = backend.accounting_alert_user_ids or backend.notify_user_ids
        try:
            # The alert must not cost the caller its transaction (it often runs inside
            # an order import); the activities below still try.
            with self.env.cr.savepoint():
                record.message_post(body=body, partner_ids=users.partner_id.ids,
                                    subtype_xmlid="mail.mt_note")
                if record._name != self._name:
                    self.message_post(body=body, subtype_xmlid="mail.mt_note")
        except Exception:
            _logger.warning("Salla order %s: accounting alert note not posted: %s",
                            self.name, summary, exc_info=True)
        if not users:
            _logger.warning("Salla order %s: no Accounting Alerts / Notify users on backend "
                            "%s, no activity created: %s", self.name, backend.name, summary)
            return
        failed = self._salla_schedule_activities(users, summary, body, record=record)
        if failed == users and backend.accounting_alert_user_ids and backend.notify_user_ids:
            self._salla_schedule_activities(backend.notify_user_ids, summary, body,
                                            record=record)
        if failed:
            record.message_post(body=_(
                "Salla: the activity could not be assigned to %s. Check their access on "
                "the Salla backend's Accounting Alerts.") % ", ".join(failed.mapped("name")),
                subtype_xmlid="mail.mt_note")

    def _salla_waybill_hold_alert(self, reason):
        """Ops side of an invoice problem that stops the tax invoice upload (v17.0.6.0.0):
        without the upload the order is not set to "completed" in Salla, so Salla issues
        no Aramex waybill. Once per order (salla_completed_alerted), only while
        "completed" is still to come (mapping.waybill_hold_alert). Accounting's alert is
        separate and unchanged. Never raises: it runs inside invoicing and uploads."""
        self.ensure_one()
        order = self.sudo()
        try:
            if not mapping.waybill_hold_alert(
                    order.state, order.salla_status, order.salla_pushed_status,
                    order._salla_out_pickings().mapped("state"),
                    order.salla_completed_alerted, **order._salla_completed_scope()):
                return False
            with self.env.cr.savepoint():
                order.salla_completed_alerted = True
                order._salla_ops_alert(_("Salla: no Aramex waybill yet"), _(
                    "Salla: the invoice of this order is not on Salla (%s). Until it is "
                    "uploaded, Odoo does not set the order to Completed in Salla, so no "
                    "Aramex waybill is created. Accounting was alerted. Validating the "
                    "delivery still sets it to Completed, then Shipped.") % reason)
            return True
        except Exception:
            _logger.warning("Salla order %s: waybill hold alert not created", order.name,
                            exc_info=True)
            return False

    def _salla_open_invoices(self):
        """Posted customer invoices of the order that no POSTED credit note reverses yet:
        what a cancellation must credit. -> (invoices, drafted): `drafted` = those of
        them Accounting already has a draft credit note for (the cancel then only
        alerts: _action_cancel would cancel that draft, and a second note must not be
        made)."""
        self.ensure_one()
        Move = self.env["account.move"].sudo()
        invoices = self.sudo().invoice_ids.filtered(
            lambda m: m.move_type == "out_invoice" and m.state == "posted")
        if not invoices:
            return invoices, Move
        refunds = Move.search([("reversed_entry_id", "in", invoices.ids),
                               ("move_type", "=", "out_refund"), ("state", "!=", "cancel")])
        open_ = invoices - refunds.filtered(lambda m: m.state == "posted").reversed_entry_id
        return open_, open_ & refunds.filtered(lambda m: m.state == "draft").reversed_entry_id

    def _salla_auto_invoice(self):
        """Invoice a confirmed Salla order (proposal C): create the invoice in the
        backend's ZATCA journal, check it against what the customer paid, post it and
        register the payment. -> "posted" | "draft" | "failed" | "skip"

        Each step in its own savepoint, after the confirmation: a failure never undoes
        the confirmation, it leaves the order (or a draft invoice) for Accounting with an
        alert. Posting raises when ZATCA's checks fail (account_edi _post): the invoice is
        then kept as a draft. Never emails the invoice: the customer gets it on Salla."""
        self.ensure_one()
        backend = self.salla_backend_id
        has_invoice = bool(self.sudo().invoice_ids.filtered(lambda m: m.state != "cancel"))
        if not mapping.should_auto_invoice(self.state, self.salla_total_mismatch,
                                           self.invoice_status, has_invoice,
                                           backend.auto_invoice, self.salla_invoice_failed):
            if mapping.should_auto_invoice(self.state, self.salla_total_mismatch,
                                           "to invoice", has_invoice, backend.auto_invoice,
                                           self.salla_invoice_failed):
                # Everything allows it but Odoo sees nothing to invoice: a product
                # invoiced on delivered quantities. Said once, never silent.
                self.salla_invoice_failed = True
                self._salla_accounting_alert(_("Salla: nothing to invoice"), _(
                    "Salla: the order is confirmed and paid on Salla, but Odoo has nothing "
                    "to invoice yet (invoice status \"%s\": a product is probably invoiced "
                    "on delivered quantities). Invoice it by hand; it is then uploaded to "
                    "Salla.") % self.invoice_status)
                self._salla_waybill_hold_alert(_("Odoo has nothing to invoice yet"))
            return "skip"
        journal = backend.invoice_journal_id
        problem = backend._invoice_config_problem()
        invoice = self.env["account.move"]
        if not problem:
            try:
                with self.env.cr.savepoint():
                    if self.journal_id != journal:
                        self.journal_id = journal
                    moves = self.with_context(mail_notify_force_send=False)._create_invoices()
                    if len(moves) != 1 or moves.move_type != "out_invoice":
                        raise UserError(_("expected one invoice, got %s") % len(moves))
                    invoice = moves
            except Exception as e:
                _logger.warning("Salla order %s (%s): invoice not created",
                                self.salla_order_id, self.name, exc_info=True)
                problem = str(e)[:300]
        if problem:
            self.salla_invoice_failed = True
            self._salla_accounting_alert(_("Salla: invoice not created"), _(
                "Salla: Odoo could not create the invoice of this order (%s). Nothing was "
                "posted. Create the invoice by hand: once posted it is uploaded to Salla "
                "as usual.") % problem)
            self._salla_waybill_hold_alert(_("Odoo could not create it"))
            return "failed"
        verdict, diff = mapping.total_check(invoice.amount_total, self.salla_total, 0)
        if verdict != "ok":
            _logger.warning("Salla order %s (%s): invoice %s total %s vs Salla %s, left draft",
                            self.salla_order_id, self.name, invoice.id,
                            mapping.fmt_money(invoice.amount_total),
                            mapping.fmt_money(self.salla_total))
            self._salla_accounting_alert(_("Salla: invoice left in draft"), _(
                "Salla: the invoice total %(i)s differs from what the customer paid on "
                "Salla (%(s)s), so it was NOT posted. Correct it and post it by hand (it "
                "is then uploaded to Salla).") % {
                    "i": mapping.fmt_money(invoice.amount_total),
                    "s": mapping.fmt_money(self.salla_total)}, record=invoice)
            self._salla_waybill_hold_alert(_("its total differs from what the customer "
                                             "paid, it was left in draft"))
            return "draft"
        try:
            with self.env.cr.savepoint():
                invoice.with_context(mail_notify_force_send=False).action_post()
                if invoice.state != "posted":
                    raise UserError(_("the invoice is still in state %s") % invoice.state)
        except Exception as e:
            _logger.warning("Salla order %s (%s): invoice %s not posted",
                            self.salla_order_id, self.name, invoice.id, exc_info=True)
            self._salla_accounting_alert(_("Salla: invoice not posted"), _(
                "Salla: the invoice was created but could not be posted, it stays in "
                "draft. Fix the cause and post it by hand (it is then uploaded to Salla "
                "and its payment registered). Error: %s") % str(e)[:300], record=invoice)
            self._salla_waybill_hold_alert(_("it could not be posted"))
            return "draft"
        _logger.info("Salla order %s (%s): invoice %s posted", self.salla_order_id,
                     self.name, invoice.name)
        try:
            # Own savepoint: a payment problem must never take the posted invoice back.
            with self.env.cr.savepoint():
                invoice._salla_register_payment()
        except Exception:
            _logger.warning("Salla order %s (%s): payment registration crashed; the cron "
                            "retries it", self.salla_order_id, self.name, exc_info=True)
        return "posted"

    @api.model
    def _salla_invoice_sweep(self, now, limit):
        """Invoice the Salla orders confirmed outside the import (by hand after a total
        mismatch or a transfer check, or a confirmation retried by a status webhook that
        failed to invoice inline). Orders that already have an invoice, failed before or
        are not to invoice never match. -> orders processed."""
        orders = self.search([
            ("salla_order_id", "!=", False), ("salla_backend_id.active", "=", True),
            ("salla_backend_id.auto_invoice", "=", True), ("state", "=", "sale"),
            ("salla_total_mismatch", "=", False), ("salla_invoice_failed", "=", False),
            ("invoice_status", "=", "to invoice"),
            ("date_order", ">=", now - INVOICE_SWEEP_WINDOW)], order="id", limit=limit)
        # date_order is the confirmation time once confirmed (sale's action_confirm).
        return orders.filtered(lambda o: o.date_order >= (
            o.salla_backend_id.invoice_from or now) and not o.invoice_ids.filtered(
            lambda m: m.state != "cancel"))

    def _salla_credit_note(self, invoices, status):
        """Full credit note of each of `invoices` (posted, not yet reversed), posted.
        Through Odoo's reversal wizard, as Accounting would do it: it carries the
        reason that ZATCA requires on a Saudi credit note (l10n_sa_edi refuses a refund
        without reason/origin) and keeps the sale order link. All or nothing in one
        savepoint. -> the credit notes, or an empty recordset after alerting (Ops and
        Accounting: the order is then NOT cancelled, nothing must ship)."""
        self.ensure_one()
        Move = self.env["account.move"].sudo()
        refunds = Move
        reason = _("Order %(ref)s cancelled on Salla (%(s)s)") % {
            "ref": self.salla_reference or self.name, "s": status}
        try:
            with self.env.cr.savepoint():
                for invoice in invoices.sudo():
                    wizard = self.env["account.move.reversal"].sudo().with_context(
                        active_model="account.move", active_ids=invoice.ids).create({
                            "reason": reason,
                            "journal_id": invoice.journal_id.id,
                        })
                    wizard.reverse_moves()
                    refund = wizard.new_move_ids
                    if len(refund) != 1:
                        raise UserError(_("the reversal produced %s moves") % len(refund))
                    refund.with_context(mail_notify_force_send=False).action_post()
                    if refund.state != "posted":
                        raise UserError(_("credit note still in state %s") % refund.state)
                    refunds |= refund
        except Exception as e:
            _logger.warning("Salla order %s (%s): credit note failed", self.salla_order_id,
                            self.name, exc_info=True)
            body = _(
                "Salla: the order is now \"%(s)s\" and nothing was shipped, but Odoo could "
                "not create the credit note of its posted invoice (%(e)s). The order was NOT "
                "cancelled: do not ship it. Accounting: issue the credit note by hand, then "
                "cancel the order. Any refund is made in the payment gateway.") % {
                    "s": status, "e": str(e)[:300]}
            self._salla_ops_alert(_("Salla: cancelled, credit note failed"), body)
            self._salla_accounting_alert(_("Salla: credit note failed"), body)
            return Move
        _logger.info("Salla order %s (%s): credit note(s) %s posted after Salla status %s",
                     self.salla_order_id, self.name, refunds.mapped("name"), status)
        methods = self.salla_payment_method or _("unknown")
        self._salla_accounting_alert(_("Salla: refund to make by hand"), _(
            "Salla: the order was cancelled on Salla before shipping. Credit note %(cn)s "
            "was posted for the whole invoice and goes to Salla once ZATCA accepts it. "
            "The refund itself must be made by hand in the payment gateway that collected "
            "it (payment method \"%(m)s\"), then registered on the credit note.") % {
                "cn": ", ".join(refunds.mapped("name")), "m": methods}, record=refunds[:1])
        return refunds

    # ------------------------------------------------------------- F3: push status
    def _salla_ship_decision(self):
        self.ensure_one()
        return mapping.ship_push_decision(self.state, self.salla_status,
                                          self.salla_pushed_status,
                                          self._salla_out_pickings().mapped("state"))

    def _salla_completed_due(self):
        """When "completed" may go: the order date + the backend's Completed Delay.
        date_order is the confirmation time once confirmed (sale's action_confirm), i.e.
        the import, a minute or so after the customer ordered: never earlier."""
        self.ensure_one()
        return mapping.completed_due_at(self.date_order,
                                        self.salla_backend_id.completed_delay_minutes)

    @api.depends("partner_shipping_id.city", "partner_shipping_id.street2",
                 "partner_shipping_id.zip", "partner_id.city", "partner_id.street2",
                 "partner_id.zip", "salla_order_id")
    def _compute_salla_is_kaust(self):
        for order in self:
            ship = order.sudo().partner_shipping_id or order.sudo().partner_id
            order.salla_is_kaust = bool(order.salla_order_id) and mapping.is_kaust(
                ship.city, ship.street2, ship.zip)

    def _salla_completed_scope(self):
        """Keyword args of mapping.completed_applies for this order (cutoff, pickup,
        KAUST). KAUST is read from the delivery contact as it is now: an address changed
        to/from Thuwal before the push is honoured."""
        self.ensure_one()
        ship = self.sudo().partner_shipping_id or self.sudo().partner_id
        return {"order_date": self.date_order,
                "completed_from": self.salla_backend_id.completed_from,
                "delivery_method": self.salla_delivery_method or "",
                "kaust": mapping.is_kaust(ship.city, ship.street2, ship.zip)}

    def _salla_completed_decision(self, now=None):
        """mapping.completed_push_decision; `now` None = no delay nor address hold (the
        button, and deciding whether to mark at all)."""
        self.ensure_one()
        return mapping.completed_push_decision(
            self.state, self.salla_status, self.salla_pushed_status,
            self._salla_completed_due(), now,
            address_incomplete=self.salla_ship_to_incomplete,
            **self._salla_completed_scope())

    def _salla_completed_hold(self, now):
        """"completed" waits (delay not over, or Salla's address incomplete): next try
        at the due time, else in 30 min; not a failed attempt. Only the delay gets its
        own cron trigger, the address re-check rides the 30 min interval."""
        self.ensure_one()
        due = self._salla_completed_due()
        if due and due > now:
            next_try = due
            cron = self.env.ref("salla_connector.ir_cron_salla_push_status",
                                raise_if_not_found=False)
            if cron:
                cron.sudo()._trigger(at=next_try)
        else:
            next_try = now + timedelta(minutes=mapping.PUSH_RETRY_MINUTES[1])
        self.salla_push_next_try = next_try
        return "wait", ""

    def _salla_mark_push(self, trigger=True):
        """Called from the picking validation/cancellation (sudo). Only marks the order
        and wakes the push cron: no API call here, the validation must never wait on or
        fail because of Salla (golden rule 5). Replaces a pending "completed" still in
        its delay: the shipped push sends "completed" first (mapping.push_steps)."""
        for order in self.filtered(lambda o: o.salla_order_id and o.salla_backend_id):
            if order._salla_ship_decision() != "push":
                continue
            order.write({"salla_push_pending": mapping.SHIPPED_STATUS,
                         "salla_push_attempts": 0,
                         "salla_push_next_try": fields.Datetime.now(),
                         "salla_push_error": False, "salla_push_alerted": False})
            if trigger:
                self.env.ref("salla_connector.ir_cron_salla_push_status").sudo()._trigger()

    def _salla_mark_completed(self, trigger=True):
        """Called once a tax invoice of the order is on Salla (upload cron, sudo). Marks
        "completed" for the push cron, due at the end of the backend's Completed Delay,
        and wakes the cron then. No API call here: the upload code never pushes the
        status itself. Never replaces a pending status (a pending "shipped" sends
        "completed" first; a pending "completed" keeps its schedule)."""
        now = fields.Datetime.now()
        cron = self.env.ref("salla_connector.ir_cron_salla_push_status",
                            raise_if_not_found=False)
        for order in self.filtered(lambda o: o.salla_order_id and o.salla_backend_id):
            if order.salla_push_pending or order._salla_completed_decision() == "skip":
                continue
            due = order._salla_completed_due()
            next_try = max(now, due) if due else now
            order.write({"salla_push_pending": mapping.COMPLETED_STATUS,
                         "salla_push_attempts": 0, "salla_push_next_try": next_try,
                         "salla_push_error": False, "salla_push_alerted": False})
            if trigger and cron:
                cron.sudo()._trigger(at=next_try)

    def _salla_manual_target(self):
        """Status the button sends (mapping.manual_push_target)."""
        self.ensure_one()
        uploaded = bool(self.sudo().invoice_ids.filtered(
            lambda m: m.move_type == "out_invoice" and m.salla_invoice_id))
        return mapping.manual_push_target(self.salla_push_pending, self._salla_ship_decision(),
                                          self._salla_completed_decision(), uploaded)

    def _salla_post_status(self, slug, lang=""):
        """POST one status to Salla and record it at once (salla_pushed_status + note), so
        a later failure of the next step never makes Odoo send this one again. `lang` =
        the Salla customer's language from the order _salla_push_now just re-read (the
        language of the tracking note; no extra GET here)."""
        self.ensure_one()
        backend = self.salla_backend_id
        # v17.0.6.1.0: "shipped" carries the Aramex tracking number as its note (shown
        # in the customer's status SMS). Never on "completed".
        number, note = "", ""
        if slug == mapping.SHIPPED_STATUS and TRACKING_NUMBER_FIELD in self._fields:
            number = mapping.awb_number(self[TRACKING_NUMBER_FIELD])
            # Salla orders ship with Aramex (Mafer 2026-12-07): the Studio company is
            # not consulted (open orders kept a stale "UPS" default). v17.0.6.2.1
            note = mapping.tracking_note(number, "", lang)
        # "completed" issues a waybill: never re-POSTed blindly after a timeout / 5xx
        # (Salla may have taken it); the next attempt re-reads Salla first and skips.
        sms = mapping.status_sms(slug, backend.send_status_sms)
        path = "/orders/%s/status" % self.salla_order_id
        idempotent = slug != mapping.COMPLETED_STATUS
        note_outcome = "sent" if note else ""
        try:
            backend._request("POST", path, payload=mapping.status_payload(slug, sms, note=note),
                             idempotent=idempotent)
        except Exception as e:
            http_status = getattr(e, "http_status", None)
            if not mapping.retry_without_note(note, http_status):
                raise
            # 400/422: the body was refused. Re-read first: if Salla is somehow there
            # already, a second POST would only send the customer a second SMS.
            raw = backend._fetch_order(self.salla_order_id)
            if raw and mapping.status_reached(slug, mapping.order_status(raw)):
                note_outcome = "already"
            else:
                backend._request("POST", path, payload=mapping.status_payload(slug, sms),
                                 idempotent=idempotent)
                note_outcome = "refused"
            _logger.warning("Salla order %s (%s): status %s with a tracking note refused "
                            "(HTTP %s): %s", self.salla_order_id, self.name, slug,
                            http_status, "already there in Salla" if
                            note_outcome == "already" else "sent without the note")
        self.salla_pushed_status = slug
        if slug == mapping.COMPLETED_STATUS:
            # No SMS on completed (mapping.status_sms): the customer hears at Shipped.
            body = _("Salla: order set to \"%s\" in Salla (no message to the customer), "
                     "so Salla issues the Aramex waybill.") % slug
        else:
            body = _("Salla: order set to \"%s\" in Salla (every delivery validated).") % slug
            if note_outcome == "sent":
                body += " " + _("Aramex tracking number %s sent to Salla as the status "
                                "note.") % number
            elif note_outcome == "refused":
                body += " " + _("Salla refused the tracking note, so \"%s\" was sent "
                                "without it: the customer's message has no Aramex tracking "
                                "number.") % slug
            elif note_outcome == "already":
                body += " " + _("Salla refused the status with the tracking note, but the "
                                "order was already \"%s\" in Salla: not sent again.") % slug
        self.message_post(body=body, subtype_xmlid="mail.mt_note")
        _logger.info("Salla order %s (%s): status %s pushed", self.salla_order_id,
                     self.name, slug)

    def _salla_push_now(self, manual=False):
        """Send salla_push_pending to Salla for ONE order. -> (outcome, detail)
        outcome: "pushed" | "wait" | "skip" | "failed". `manual`: the button; a failure
        is reported to whoever clicked instead of retried and alerted, and neither the
        Completed Delay nor the incomplete-address hold applies (Ops chose to send it).

        The order is re-read from Salla first: a cancellation whose webhook was lost (or
        is still in the queue) must not be overwritten by "shipped", which could revive
        it. A fresh status that differs is applied before it (salla_status written, row
        locked during the POST): a status webhook the queue cron processes meanwhile then
        fails on this row and is retried ~25 min later, which is harmless.
        "completed" still inside its delay, or with an incomplete delivery address ->
        "wait": next try at the due time (or in 30 min), not counted as an attempt.
        A "shipped" whose "completed" was never sent POSTs "completed" first
        (mapping.push_steps); each step is recorded as soon as Salla takes it, so a
        retry after a failed "shipped" does not resend "completed".
        Not serialised with the button: both may POST "shipped" (two SMS with
        send_status_sms on). Accepted: it needs a click inside the cron's seconds."""
        self.ensure_one()
        backend = self.salla_backend_id
        target = self._salla_manual_target() if manual \
            else self.salla_push_pending or mapping.SHIPPED_STATUS
        clear = {"salla_push_pending": False, "salla_push_attempts": 0,
                 "salla_push_next_try": False, "salla_push_error": False}
        now = fields.Datetime.now()
        if target == mapping.COMPLETED_STATUS and not manual \
                and self._salla_completed_decision(now) == "wait":
            # Local hold first: no GET to Salla every 30 min while it waits.
            return self._salla_completed_hold(now)
        try:
            with self.env.cr.savepoint():
                raw = backend._fetch_order(self.salla_order_id)
                fresh = mapping.order_status(raw) if raw else ""
                if fresh and fresh != self.salla_status:
                    self._salla_apply_status(fresh)
                if target == mapping.COMPLETED_STATUS:
                    decision = self._salla_completed_decision(None if manual else now)
                    if decision == "wait":
                        return self._salla_completed_hold(now)
                else:
                    decision = self._salla_ship_decision()
                if decision != "push":
                    self.write(clear)
                    _logger.info("Salla order %s (%s): no %s push (%s, Salla status %s)",
                                 self.salla_order_id, self.name, target, decision,
                                 self.salla_status)
                    return decision, self.salla_status or ""
                steps = mapping.push_steps(target, self.salla_status,
                                           self.salla_pushed_status,
                                           **self._salla_completed_scope())
                lang = mapping.customer_lang(raw)
                for slug in steps[:-1]:
                    self._salla_post_status(slug, lang=lang)
            # Own savepoint: a failure here keeps the step(s) Salla already accepted.
            with self.env.cr.savepoint():
                self._salla_post_status(steps[-1], lang=lang)
                self.write(clear)
        except Exception as e:
            return self._salla_push_failed(e, target=target, manual=manual)
        return "pushed", target

    def _salla_push_failed(self, error, target=None, manual=False):
        """Count the failure, schedule the retry, alert Ops once when retries run out.
        salla_push_pending stays set: the button (or a new validation) can retry.
        Manual: no automatic retry and no activity, the person who clicked sees it."""
        self.ensure_one()
        http_status = getattr(error, "http_status", None)
        attempts = mapping.PUSH_MAX_ATTEMPTS if manual else self.salla_push_attempts + 1
        next_try = None if manual else mapping.push_next_try(
            attempts, fields.Datetime.now(), mapping.is_permanent_error(http_status))
        # UserErrors from _request carry Salla's error body (truncated there), never a
        # token. Anything else is a bug: its type is enough here, the traceback is logged.
        detail = (error.args[0] if isinstance(error, UserError) and error.args
                  else type(error).__name__)
        detail = str(detail)[:300]
        _logger.warning("Salla order %s (%s): status push failed (attempt %s, %s): %s",
                        self.salla_order_id, self.name, attempts,
                        "retry %s UTC" % next_try if next_try else "giving up", detail,
                        exc_info=not isinstance(error, UserError))
        self.write({"salla_push_pending": target or self.salla_push_pending
                    or mapping.SHIPPED_STATUS,
                    "salla_push_attempts": attempts, "salla_push_next_try": next_try or False,
                    "salla_push_error": detail})
        if next_try is None and not manual and not self.salla_push_alerted:
            self.salla_push_alerted = True
            status = self.salla_push_pending or mapping.SHIPPED_STATUS
            consequence = _("The delivery in Odoo stays validated.")
            if status == mapping.COMPLETED_STATUS:
                consequence = _("Salla has not issued the Aramex waybill for it.")
            self._salla_ops_alert(_("Salla: status push failed"), _(
                "Salla: Odoo could not set the order to \"%(s)s\" in Salla after %(n)s "
                "attempt(s). %(c)s Set the status in the Salla dashboard by hand, or fix "
                "the cause and click \"Push Status to Salla\". Error: %(e)s") % {
                    "s": status, "n": attempts, "c": consequence, "e": detail})
        return "failed", detail

    @api.model
    def cron_salla_push_status(self, limit=PUSH_BATCH):
        """Push the pending statuses that are due. One transaction per order: a push
        Salla accepted stays recorded whatever happens to the next order, and a
        SerializationFailure (the queue cron writing the same order for the status
        webhook our push caused) costs only that order a retry, its pending intact."""
        now = fields.Datetime.now()
        testing = getattr(threading.current_thread(), "testing", False)
        self._salla_sweep_unmarked(now, limit)
        self._salla_sweep_completed(now, limit)
        if not testing:
            # Kept apart from the per-order rollbacks below.
            self.env.cr.commit()
        orders = self.search([("salla_push_pending", "!=", False),
                              ("salla_push_next_try", "!=", False),
                              ("salla_push_next_try", "<=", now),
                              ("salla_push_attempts", "<", mapping.PUSH_MAX_ATTEMPTS),
                              ("salla_backend_id.active", "=", True)],
                             order="salla_push_next_try, id", limit=limit)
        counters = {}
        for order_id in orders.ids:
            order = self.browse(order_id)
            try:
                outcome = order._salla_push_now()[0]
                if not testing:
                    self.env.cr.commit()
            except Exception:
                # Bookkeeping itself failed (e.g. SerializationFailure): nothing of this
                # order is kept, it is still pending and due, so the next run retries.
                _logger.warning("Salla order %s: status push bookkeeping failed, retried "
                                "next run", order_id, exc_info=True)
                if testing:
                    raise
                self.env.cr.rollback()
                outcome = "rolled_back"
            counters[outcome] = counters.get(outcome, 0) + 1
        if len(orders) == limit:
            self.env.ref("salla_connector.ir_cron_salla_push_status").sudo()._trigger()
        if counters:
            _logger.info("Salla status push: %s", counters)
        return counters

    @api.model
    def _salla_sweep_unmarked(self, now, limit):
        """Mark orders a picking hook failed to mark: a delivery done in the last
        PUSH_SWEEP_WINDOW, nothing (or only "completed") pending or pushed. The domain is
        coarse (any picking matches); _salla_mark_push applies the real rule, and once the
        push re-reads the order from Salla a stale "skip" stops matching the local
        decision. No sweep for "completed" itself: on its first run it would issue
        waybills for orders uploaded before v17.0.6.0.0 that Ops already made by hand; a
        missed mark is caught by the shipped push (completed first) or the button."""
        candidates = self.search([
            ("salla_order_id", "!=", False), ("salla_backend_id.active", "=", True),
            ("state", "=", "sale"),
            ("salla_push_pending", "in", [False, mapping.COMPLETED_STATUS]),
            ("salla_pushed_status", "in", [False, mapping.COMPLETED_STATUS]),
            ("picking_ids.picking_type_code", "=", "outgoing"),
            ("picking_ids.date_done", ">=", now - PUSH_SWEEP_WINDOW)],
            # Newest first: orders that legitimately wait (open backorder) match every
            # run and must not starve a fresh one out of the batch.
            order="id desc", limit=limit)
        for order in candidates:
            try:
                with self.env.cr.savepoint():
                    order._salla_mark_push(trigger=False)
            except Exception:
                _logger.warning("Salla order %s: push sweep could not mark it", order.name,
                                exc_info=True)

    @api.model
    def _salla_sweep_completed(self, now, limit):
        """Mark "completed" for orders whose tax invoice reached Salla in the last
        PUSH_SWEEP_WINDOW but whose mark failed in the upload transaction: nothing
        pending, nothing pushed. Only documents with salla_uploaded_at (v17.0.6.0.0 on),
        so the first run never issues waybills for older orders. _salla_mark_completed
        applies the real rule; a "skip" after the push's fresh GET stops matching it."""
        moves = self.env["account.move"].search([
            ("move_type", "=", "out_invoice"), ("salla_uploaded_at", ">=", now - PUSH_SWEEP_WINDOW),
            ("salla_sale_order_id.state", "=", "sale"),
            ("salla_sale_order_id.salla_backend_id.active", "=", True),
            ("salla_sale_order_id.salla_push_pending", "=", False),
            ("salla_sale_order_id.salla_pushed_status", "=", False)],
            order="salla_uploaded_at desc, id desc", limit=limit)
        for order in moves.salla_sale_order_id:
            try:
                with self.env.cr.savepoint():
                    # No trigger: a due time ahead is caught by the 30 min interval.
                    order._salla_mark_completed(trigger=False)
            except Exception:
                _logger.warning("Salla order %s: completed sweep could not mark it",
                                order.name, exc_info=True)

    def action_salla_push_status(self):
        """Manual retry for Ops: reset the attempts and push now, reporting the outcome.
        Same path as the cron (fresh GET, same decision) except that a "completed" does
        not wait for the Completed Delay nor a complete address; it sends "shipped" once
        every delivery is done, else what is pending or due (_salla_manual_target).
        Run as OdooBot like the other Salla buttons; rights are checked here since any
        method is callable over RPC."""
        self.ensure_one()
        if not self.env.user.has_group("sales_team.group_sale_salesman"):
            raise AccessError(_("Only the sales team can push a status to Salla."))
        self.check_access_rights("write")
        self.check_access_rule("write")
        if not (self.salla_order_id and self.salla_backend_id):
            raise UserError(_("This is not a Salla order."))
        # No write before the call: the order row would stay locked during the API call
        # and the status webhook our POST causes would collide with it.
        outcome, detail = self.with_user(SUPERUSER_ID)._salla_push_now(manual=True)
        messages = {
            "pushed": (_("Salla status set to \"%s\".") % detail, False),
            "wait": (_("Not pushed: not every delivery of this order is validated yet "
                       "(or none is). \"completed\" is sent once its tax invoice is on "
                       "Salla."), True),
            "skip": (_("Nothing to push: already sent, or Salla is already at \"%s\".")
                     % (detail or "?"), False),
            "failed": (_("Salla refused or did not answer: %s") % detail, True),
        }
        message, warning = messages[outcome]
        return self.salla_backend_id._notify(message, warning=warning)


class SaleOrderLine(models.Model):
    _inherit = "sale.order.line"

    salla_line_id = fields.Char(
        string="Salla Item ID", readonly=True, copy=False,
        help="Salla's order item id (F3 needs it to push per-item updates). Empty on "
             "shipping/COD/discount lines.",
    )
