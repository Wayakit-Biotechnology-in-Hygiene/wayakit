import logging
import threading
from datetime import timedelta

from odoo import api, fields, models, SUPERUSER_ID, _
from odoo.exceptions import AccessError, UserError

from . import mapping

_logger = logging.getLogger(__name__)

CARTS_PATH = "/carts/abandoned"
CART_PER_PAGE = 60            # Salla max page size
# 69 carts on prod (2026-12-06), ~33 days deep: 30 pages = 1 800 carts. Hitting the cap
# means the listing is incomplete, and then nothing is closed (a cart on an unread page
# is not gone).
MAX_CART_PAGES = 30
# An order this long after the cart left the listing still counts as its recovery: the
# cron only looks every 2 h and the order import can lag behind the checkout.
RECOVERY_GRACE_MINUTES = 60
# Gone carts this recent are re-checked every run for an order that arrived after the
# close (import lag, or the close and the import ran at the same time and neither saw
# the other). Far longer than the recovery window itself, which ends gone_at + 1 h.
RECOVERY_SWEEP = timedelta(days=1)
# After an order import, the cart sync runs again this much later: a bought cart leaves
# Salla's list, and its quotation must not sit next to the real order for the full 2 h.
CART_RECHECK_MINUTES = 10
# Cart quotations are created, refreshed, cancelled, restored and deleted with this
# context: no tracking values, no "created" log, no follower added, so nothing about
# them can reach the customer (or the chatter) whatever the subtype settings.
QUIET = {"tracking_disable": True, "mail_create_nolog": True,
         "mail_create_nosubscribe": True, "mail_notrack": True,
         "mail_auto_subscribe_no_notify": True}
RECOVERY_LOCK_TIMEOUT = "3s"  # order import waiting on a cart row the sync is writing


class SallaAbandonedCart(models.Model):
    """Reporting copy of Salla's abandoned carts (v17.0.5.4.0), each owning a draft
    quotation since v17.0.5.5.0 (Sales > Quotations, like Odoo's website carts).

    Nothing goes back to Salla. The customer is the contact carrying the cart's Salla
    customer id; without one, the contact is found or created from the cart's customer
    the way the order import does it (_salla_partner). Name, phone, e-mail and the
    checkout link (a payment link) are never stored on the cart.

    Quotation life (mapping.cart_quotation_step / cart_gone_quotation_action):
    open with at least one product known in Odoo -> draft quotation, lines refreshed
    when the cart changes (a cart of unknown SKUs only gets no quotation); nothing
    sellable left -> cancelled ("parked") and restored if that changes; gone without a
    purchase -> cancelled; bought (recovered) -> deleted, only the real order remains;
    listed again -> restored to draft (or a new one if it was deleted)."""
    _name = "salla.abandoned.cart"
    _description = "Salla Abandoned Cart"
    _order = "cart_created_at desc, id desc"
    _rec_name = "salla_cart_id"

    backend_id = fields.Many2one("salla.backend", required=True, ondelete="cascade",
                                 index=True, readonly=True)
    company_id = fields.Many2one(related="backend_id.company_id", store=True)
    salla_cart_id = fields.Char(string="Salla Cart ID", required=True, readonly=True)
    salla_status = fields.Char(
        string="Salla Status", readonly=True,
        help="As Salla reports it: new, reminder_sent, not_updated, moved_to_store, "
             "sending_error...")
    reminder_status = fields.Char(string="Reminder Status", readonly=True)
    reminder_channel = fields.Char(string="Reminder Channel", readonly=True)
    partner_id = fields.Many2one(
        "res.partner", string="Customer", readonly=True, index="btree_not_null",
        help="The contact with this Salla customer id; without one, found or created "
             "from the cart's customer like the order import does (by mobile, then "
             "e-mail). Empty for a cart without any customer data.")
    customer_city = fields.Char(string="City", readonly=True)
    currency_id = fields.Many2one("res.currency", readonly=True)
    amount_total = fields.Monetary(string="Total", readonly=True)
    amount_subtotal = fields.Monetary(string="Subtotal", readonly=True)
    amount_discount = fields.Monetary(
        string="Salla Discount", readonly=True,
        help="Salla's total_discount as sent. Its meaning is unclear (about 10 % of the "
             "total while total equals subtotal): do not add it to revenue figures.")
    coupon_code = fields.Char(string="Coupon", readonly=True)
    cart_created_at = fields.Datetime(string="Cart Created", readonly=True)
    cart_updated_at = fields.Datetime(string="Cart Updated", readonly=True)
    first_seen_at = fields.Datetime(string="First Seen", readonly=True)
    last_seen_at = fields.Datetime(string="Last Seen", readonly=True)
    state = fields.Selection(
        [("open", "Open"), ("gone", "Gone")], default="open", required=True,
        readonly=True,
        help="Open: Salla still lists it as abandoned. Gone: it left the list (bought, "
             "emptied or expired); see Recovered Order.")
    gone_at = fields.Datetime(string="Gone At", readonly=True)
    recovered_order_id = fields.Many2one(
        "sale.order", string="Recovered Order", readonly=True, index="btree_not_null",
        help="Heuristic: the customer's first Salla order imported between one hour "
             "before the cart was last seen in Salla's list and one hour after it left "
             "it. Guests are never linked.")
    is_recovered = fields.Boolean(string="Recovered", compute="_compute_is_recovered",
                                  store=True)
    line_ids = fields.One2many("salla.abandoned.cart.line", "cart_id", string="Lines",
                               readonly=True)
    line_count = fields.Integer(string="# Lines", compute="_compute_line_count", store=True)
    # v17.0.5.5.0 quotation of the cart.
    quotation_ids = fields.One2many("sale.order", "salla_abandoned_cart_id",
                                    string="Quotations", readonly=True)
    quotation_id = fields.Many2one(
        "sale.order", string="Quotation", compute="_compute_quotation_id",
        help="Draft quotation that mirrors this cart in Sales > Quotations. Cancelled when "
             "the cart disappears without a purchase, deleted when it was bought.")
    quotation_made = fields.Boolean(
        string="Quotation Created", readonly=True, copy=False,
        help="A quotation was created while the cart is open. One deleted by hand is not "
             "created again until the cart leaves Salla's list and comes back.")
    quotation_parked = fields.Boolean(
        string="Quotation Parked", readonly=True, copy=False,
        help="The sync cancelled the quotation because no item of the cart is a product "
             "known in Odoo any more; it goes back to draft if one becomes sellable.")
    quotation_fingerprint = fields.Char(
        string="Quotation Lines Fingerprint", readonly=True, copy=False,
        help="Hash of the cart lines last copied to the quotation: its lines are only "
             "rewritten when the cart changes, so an edit by hand survives until then.")

    _sql_constraints = [
        ("backend_cart_uniq", "unique(backend_id, salla_cart_id)",
         "This Salla cart is already imported."),
    ]

    @api.depends("recovered_order_id")
    def _compute_is_recovered(self):
        for cart in self:
            cart.is_recovered = bool(cart.recovered_order_id)

    @api.depends("line_ids")
    def _compute_line_count(self):
        for cart in self:
            cart.line_count = len(cart.line_ids)

    @api.depends("quotation_ids")
    def _compute_quotation_id(self):
        for cart in self:
            cart.quotation_id = cart.quotation_ids.sorted("id", reverse=True)[:1]

    def _salla_quotation(self):
        """The cart's quotation (newest; there is only one) read fresh with sudo: a
        cached one2many would still hold one deleted in this transaction."""
        self.ensure_one()
        return self.env["sale.order"].sudo().with_context(active_test=False).search(
            [("salla_abandoned_cart_id", "=", self.id)], order="id desc", limit=1)

    # ------------------------------------------------------------------ cron
    # Transaction rules (above salla_backend._set_token_cache): nothing here writes the
    # salla_backend row, so a token refresh inside _request never meets our lock.
    @api.model
    def _cron_sync_abandoned_carts(self):
        """Every active backend that imports orders and holds a token. One backend
        failing never stops the others. Private and superuser-only: it calls Salla and
        writes with sudo, so it must not be reachable over RPC."""
        if not self.env.su:
            raise AccessError(_("The Salla abandoned carts sync runs only as the scheduled "
                                "action."))
        testing = getattr(threading.current_thread(), "testing", False)
        commit = None if testing else self.env.cr.commit
        for backend in self.env["salla.backend"].search([("active", "=", True),
                                                         ("import_orders", "=", True)]):
            if not backend.sudo().access_token or not backend._salla_store_allowed():
                continue
            try:
                self._salla_sync_backend(backend, commit=commit)
                if commit:
                    commit()
            except Exception:
                _logger.warning("Salla backend %s: abandoned carts sync failed",
                                backend.name, exc_info=True)
                if testing:
                    raise
                self.env.cr.rollback()

    @api.model
    def _salla_sync_backend(self, backend, commit=None):
        """List every abandoned cart of `backend`, upsert them, and (only when the whole
        listing was read) close the open ones Salla no longer lists. `commit` (cron
        path): called after each page, so a failure later keeps what was stored.
        -> counts dict (also logged; counts only, never customer data)."""
        backend.ensure_one()
        now = fields.Datetime.now()
        counts = {"listed": 0, "created": 0, "updated": 0, "reopened": 0, "failed": 0,
                  "closed": 0, "recovered": 0, "complete": False,
                  # v17.0.5.5.0 quotations
                  "q_created": 0, "q_updated": 0, "q_restored": 0, "q_cancelled": 0,
                  "q_removed": 0, "q_failed": 0, "q_no_customer": 0,
                  "contacts_created": 0, "late_recovered": 0}
        # Checked once: a backend that cannot build orders cannot build quotations
        # either (no pricelist/warehouse); the carts themselves are still stored.
        quote_problem = backend._order_config_problem({})
        if quote_problem:
            _logger.warning("Salla backend %s: no cart quotations (%s)", backend.name,
                            quote_problem)
        seen, page, complete, read = set(), 1, False, 0
        for _i in range(MAX_CART_PAGES):
            res = backend._request("GET", CARTS_PATH,
                                   params={"page": page, "per_page": CART_PER_PAGE})
            batch = res.get("data") if isinstance(res, dict) else None
            if not isinstance(batch, list):
                # An unexpected body is not "no carts": closing on it would mark every
                # open cart gone.
                _logger.warning("Salla backend %s: %s page %s has no data list; listing "
                                "incomplete", backend.name, CARTS_PATH, page)
                break
            pagination = res.get("pagination")
            read += len(batch)
            carts, buyers = [], {}
            for raw in batch:
                cart = mapping.normalize_abandoned_cart(raw)
                if cart:
                    carts.append(cart)
                    # PII, in memory only: for the contact step of the quotation.
                    buyers[cart["id"]] = mapping.cart_buyer(raw)
            if len(carts) != len(batch):
                _logger.warning("Salla backend %s: %s cart(s) without id skipped",
                                backend.name, len(batch) - len(carts))
            if carts:
                counts["listed"] += len(carts)
                seen.update(c["id"] for c in carts)
                self._salla_upsert_carts(backend, carts, now, counts, buyers=buyers,
                                         quotations=not quote_problem)
                if commit:
                    commit()
            page, complete = mapping.cart_listing_step(pagination, len(batch), page, read)
            if not page:
                if not complete:
                    # Counts only: the pagination block carries no customer data.
                    _logger.warning("Salla backend %s: %s listing not provably complete "
                                    "(%s item(s) read, pagination total %s); no cart "
                                    "closed", backend.name, CARTS_PATH, read,
                                    pagination.get("total") if isinstance(pagination, dict)
                                    else "missing")
                break
        else:
            _logger.warning("Salla backend %s: %s stopped at the %s-page cap; listing "
                            "incomplete, no cart closed", backend.name, CARTS_PATH,
                            MAX_CART_PAGES)
        counts["complete"] = complete
        if complete:
            self._salla_close_carts(backend, seen, now, counts)
        # Independent of the listing: it only reads Odoo orders.
        self._salla_sweep_gone_carts(backend, now, counts)
        # Counts only, never customer data.
        _logger.info("Salla backend %s: abandoned carts -> %s listed, %s created, %s "
                     "updated, %s reopened, %s closed, %s recovered (%s late), %s failed%s; "
                     "quotations: %s created, %s updated, %s restored, %s cancelled, %s "
                     "removed (bought), %s without customer, %s failed; %s new contact(s)",
                     backend.name, counts["listed"], counts["created"], counts["updated"],
                     counts["reopened"], counts["closed"], counts["recovered"],
                     counts["late_recovered"], counts["failed"],
                     "" if complete else " (listing incomplete)", counts["q_created"],
                     counts["q_updated"], counts["q_restored"], counts["q_cancelled"],
                     counts["q_removed"], counts["q_no_customer"], counts["q_failed"],
                     counts["contacts_created"])
        return counts

    @api.model
    def _salla_cart_partners(self, backend, refs):
        """{salla customer id: res.partner} by EXACT salla_customer_id only: archived
        too, company of the backend or none, never the shared guest, a guest id (Salla
        gives every unregistered buyer the same one) or one of Wayakit's own contacts."""
        guest_ids = mapping.parse_id_list(backend.sudo().guest_customer_ids)
        refs = {mapping.buyer_ref(r, guest_ids) for r in refs} - {""}
        if not refs:
            return {}
        Partner = self.env["res.partner"].sudo().with_context(active_test=False)
        guest = self.env.ref("salla_connector.partner_salla_guest", raise_if_not_found=False)
        found = Partner.search([("salla_customer_id", "in", list(refs)),
                                ("id", "!=", guest.id if guest else 0),
                                ("company_id", "in", [False, backend.company_id.id])],
                               order="active desc, id")
        found -= self.env["sale.order"]._salla_internal_partners(found)
        out = {}
        for partner in found:
            out.setdefault(partner.salla_customer_id, partner)
        return out

    @api.model
    def _salla_currency(self, code, backend, cache):
        if code not in cache:
            cache[code] = self.env["res.currency"].with_context(active_test=False).search(
                [("name", "=", code)], limit=1) if code else self.env["res.currency"]
        return cache[code] or backend.company_id.currency_id

    def _salla_current_line_keys(self, digits):
        """mapping.cart_line_key of the stored lines, sorted: equal to the incoming
        lines' keys when nothing changed, so lines are not rewritten every run."""
        return sorted(mapping.cart_line_key({
            "line_id": l.salla_line_id, "salla_product_id": l.salla_product_id,
            "sku": l.sku, "name": l.name, "quantity": l.quantity,
            "price_unit": l.price_unit, "tax_percent": l.tax_percent,
            "total": l.price_total}, digits) for l in self.line_ids)

    @api.model
    def _salla_upsert_carts(self, backend, carts, now, counts, buyers=None,
                            quotations=True):
        """Create or refresh the carts of one listing page, then their quotations
        (`buyers` = {cart id: mapping.cart_buyer()}, PII for the contact step only;
        `quotations` False = backend not configured for them). Each cart, and each
        quotation, in its own savepoint: a quotation that fails never loses the cart
        and is retried next run. Errors are logged with the Salla cart id only."""
        Cart = self.sudo().with_context(active_test=False)
        existing = {c.salla_cart_id: c for c in Cart.search([
            ("backend_id", "=", backend.id),
            ("salla_cart_id", "in", [c["id"] for c in carts])])}
        partners = self._salla_cart_partners(backend, [c["customer_ref"] for c in carts])
        products = self.env["sale.order"]._salla_match_products(
            backend, [l["sku"] for c in carts for l in c["lines"]])
        currencies = {}
        # price_unit is stored with this precision: compare with it.
        digits = self.env["decimal.precision"].precision_get("Product Price")
        buyers = buyers or {}
        for cart in carts:
            record, reopened = None, False
            try:
                with self.env.cr.savepoint():
                    record = existing.get(cart["id"])
                    vals = {
                        "salla_status": cart["status"] or False,
                        "reminder_status": cart["reminder_status"] or False,
                        "reminder_channel": cart["reminder_channel"] or False,
                        "customer_city": cart["city"] or False,
                        "currency_id": self._salla_currency(cart["currency"], backend,
                                                            currencies).id,
                        "amount_total": cart["total"],
                        "amount_subtotal": cart["subtotal"],
                        "amount_discount": cart["discount"],
                        "coupon_code": cart["coupon_code"] or False,
                        "cart_created_at": cart["created_at"] or False,
                        "cart_updated_at": cart["updated_at"] or False,
                        "last_seen_at": now,
                    }
                    partner = partners.get(cart["customer_ref"])
                    # Never replaced once set: the quotation was made for that contact.
                    if partner and not (record and record.partner_id):
                        vals["partner_id"] = partner.id
                    lines = [(0, 0, {
                        "salla_line_id": l["line_id"] or False,
                        "salla_product_id": l["salla_product_id"] or False,
                        "sku": l["sku"] or False,
                        "name": l["name"] or False,
                        "product_id": products[l["sku"]].id if l["sku"] in products
                        else False,
                        "quantity": l["quantity"],
                        "price_unit": l["price_unit"],
                        "tax_percent": l["tax_percent"],
                        "price_total": l["total"],
                    }) for l in cart["lines"]]
                    if not record:
                        vals.update(backend_id=backend.id, salla_cart_id=cart["id"],
                                    first_seen_at=now, state="open", line_ids=lines)
                        record = Cart.create(vals)
                        counts["created"] += 1
                    else:
                        if record.state == "gone":
                            # Back in the list: it was not bought after all. A new open
                            # spell: its quotation comes back (restored or new).
                            vals.update(state="open", gone_at=False,
                                        recovered_order_id=False, quotation_made=False)
                            counts["reopened"] += 1
                            reopened = True
                        if record._salla_current_line_keys(digits) != sorted(
                                mapping.cart_line_key(l, digits) for l in cart["lines"]):
                            vals["line_ids"] = [(5, 0, 0)] + lines
                        record.write(vals)
                        counts["updated"] += 1
            except Exception as e:
                counts["failed"] += 1
                _logger.warning("Salla backend %s: abandoned cart %s not stored (%s)",
                                backend.name, cart["id"], type(e).__name__, exc_info=True)
                continue
            if quotations:
                record._salla_sync_quotation_safe(backend, cart, buyers.get(cart["id"]),
                                                  products, digits, reopened, counts)

    @api.model
    def _salla_close_carts(self, backend, seen, now, counts):
        """Open carts missing from a COMPLETE listing -> gone, then the recovery guess
        (mapping.recovery_match) against that customer's Salla orders of this backend."""
        Cart = self.sudo().with_context(active_test=False)
        open_carts = Cart.search([("backend_id", "=", backend.id), ("state", "=", "open")])
        gone_ids = mapping.carts_to_close(seen, open_carts.mapped("salla_cart_id"), True)
        for cart in open_carts.filtered(lambda c: c.salla_cart_id in gone_ids):
            try:
                with self.env.cr.savepoint():
                    vals = {"state": "gone", "gone_at": now}
                    match = cart._salla_recovery_order(backend, now)
                    if match:
                        vals["recovered_order_id"] = match
                        counts["recovered"] += 1
                    cart.write(vals)
                    counts["closed"] += 1
            except Exception as e:
                counts["failed"] += 1
                _logger.warning("Salla backend %s: abandoned cart %s not closed (%s)",
                                backend.name, cart.salla_cart_id, type(e).__name__,
                                exc_info=True)
                continue
            # Own savepoint: a quotation that cannot be cancelled/deleted must not keep
            # the cart open. A bought cart's leftover is retried by the sweep.
            cart._salla_quotation_gone_safe(backend, counts)

    def _salla_recovery_order(self, backend, until):
        """Id of the Salla order that most likely bought this cart, or None
        (mapping.recovery_match over the customer's Salla orders of `backend`; window
        from the last sighting minus the grace to `until` (the moment the cart was
        found gone) plus the grace). Guests are never linked: no partner, no match."""
        self.ensure_one()
        # last_seen_at still holds the previous sighting: the cart was not in the
        # listing that closed it. An order before it did not empty the cart.
        start = mapping.recovery_window_start(
            self.cart_created_at or None, self.last_seen_at or None,
            grace_minutes=RECOVERY_GRACE_MINUTES)
        if not (self.partner_id and start and until):
            return None
        # create_date = import time, minutes after the checkout; date_order is
        # rewritten when the order is confirmed.
        orders = self.env["sale.order"].sudo().with_context(active_test=False).search([
            ("salla_backend_id", "=", backend.id),
            ("salla_order_id", "!=", False),
            ("partner_id", "=", self.partner_id.id),
            ("state", "!=", "cancel"),
            ("create_date", ">=", start)])
        return mapping.recovery_match(start, until, [(o.id, o.create_date) for o in orders],
                                      grace_minutes=RECOVERY_GRACE_MINUTES)

    @api.model
    def _salla_sweep_gone_carts(self, backend, now, counts):
        """Carts gone in the last RECOVERY_SWEEP. It only ever DELETES the quotation of
        a bought cart, never cancels anything, so a quotation a person put back to
        draft after its cart was closed as NOT bought is left alone (a bought cart's is
        still deleted, Mafer's rule). It acts on two kinds of carts:
        (a) closed as not bought, whose order was imported later inside the same window
            (the import and the close ran at the same time and neither saw the other's
            uncommitted rows): recovered now, quotation deleted;
        (b) recovered whose quotation is still there: that can only be a deletion that
            failed earlier (close and import delete it in the same step), retried.
        Every other gone cart (not bought, no match) is skipped. Idempotent; each cart
        in its own savepoint."""
        Cart = self.sudo().with_context(active_test=False)
        for cart in Cart.search([("backend_id", "=", backend.id), ("state", "=", "gone"),
                                 ("gone_at", ">=", now - RECOVERY_SWEEP)]):
            if not cart.recovered_order_id:
                try:
                    with self.env.cr.savepoint():
                        match = cart._salla_recovery_order(backend, cart.gone_at)
                        if not match:
                            continue
                        cart.write({"recovered_order_id": match})
                        counts["recovered"] += 1
                        counts["late_recovered"] += 1
                except Exception as e:
                    counts["failed"] += 1
                    _logger.warning("Salla backend %s: abandoned cart %s recovery not "
                                    "checked (%s)", backend.name, cart.salla_cart_id,
                                    type(e).__name__)
                    continue
            cart._salla_quotation_gone_safe(backend, counts, remove_only=True)

    # ------------------------------------------------------------- quotation
    def _salla_sync_quotation_safe(self, backend, cart, buyer, products, digits,
                                   reopened, counts):
        """_salla_sync_quotation in its own savepoint, counted; never raises."""
        self.ensure_one()
        try:
            with self.env.cr.savepoint():
                outcome = self._salla_sync_quotation(backend, cart, buyer, products,
                                                     digits, reopened, counts)
        except Exception as e:
            counts["q_failed"] += 1
            # Error type only, no traceback: the contact step can fail on a res.partner
            # create whose message carries the customer's name or e-mail.
            _logger.warning("Salla backend %s: quotation of abandoned cart %s not synced "
                            "(%s)", backend.name, self.salla_cart_id, type(e).__name__)
            return
        if outcome:
            counts["q_" + outcome] += 1

    def _salla_sync_quotation(self, backend, cart, buyer, products, digits, reopened,
                              counts):
        """Bring the quotation of this OPEN cart in line with `cart` (normalized).
        -> "created" | "updated" | "restored" | "cancelled" | "no_customer" | None.
        Only ever touches a quotation in draft/cancel (mapping.QUOTATION_OWNED_STATES)."""
        self.ensure_one()
        quotation = self._salla_quotation()
        plan = mapping.cart_quotation_plan(
            cart["lines"], {sku: p.id for sku, p in products.items()}, digits)
        step = mapping.cart_quotation_step(
            bool(plan["products"]), quotation.state or "", self.quotation_made, reopened,
            parked=self.quotation_parked)
        if step == "none":
            return None
        if step == "cancel":
            # Nothing sellable left (every SKU unknown to Odoo): no sale happened, so
            # cancelled rather than deleted; restored if a line becomes sellable.
            quotation.with_context(disable_cancel_warning=True, **QUIET)._action_cancel()
            self.write({"quotation_parked": True})
            return "cancelled"
        pricelist = backend.pricelist_id
        if cart["currency"] and cart["currency"] != pricelist.currency_id.name:
            # Unit prices are in the cart's currency: a SAR pricelist would mislabel
            # them. Never seen (prod: SAR only); not created rather than wrong.
            raise UserError("cart currency %s, pricelist currency %s" % (
                cart["currency"], pricelist.currency_id.name))
        if step == "create":
            partner = self._salla_quotation_partner(backend, buyer, counts)
            if not partner:
                return "no_customer"
            self._salla_create_quotation(backend, partner, plan)
            vals = {"quotation_made": True, "quotation_parked": False,
                    "quotation_fingerprint": plan["fingerprint"]}
            if not self.partner_id:
                vals["partner_id"] = partner.id
            self.write(vals)
            return "created"
        outcome = None
        quiet = quotation.with_context(**QUIET)
        if step == "restore":
            quiet.action_draft()
            self.write({"quotation_parked": False})
            outcome = "restored"
        if self.quotation_fingerprint != plan["fingerprint"]:
            quiet.write({"order_line": [(5, 0, 0)] + self._salla_quotation_lines(plan)})
            self.write({"quotation_fingerprint": plan["fingerprint"]})
            outcome = outcome or "updated"
        return outcome

    def _salla_quotation_partner(self, backend, buyer, counts):
        """The quotation's customer: the cart's contact (Salla customer id), else the
        order import's own helper finds one by mobile/e-mail or creates it from the
        cart's customer (_salla_partner, same rules as a buyer). A contact created here
        gets NO salesperson: prod automations ("Get in Touch - Welcome email") e-mail a
        contact whose salesperson is one of some users. An existing contact is used as
        it is, never written (write_existing=False). Its chatter notes (ambiguity,
        invalid phone) are dropped: the order import posts them on the real order.
        Empty recordset for a cart without customer data (the shared guest is never a
        cart's customer)."""
        self.ensure_one()
        Partner = self.env["res.partner"]
        if self.partner_id:
            return self.partner_id
        if not buyer:
            return Partner
        guest = self.env.ref("salla_connector.partner_salla_guest",
                             raise_if_not_found=False) or Partner
        # Highest id before the call: anything above it was created by it (create_date
        # cannot tell, it is the transaction time for every contact of the same page).
        last = Partner.sudo().with_context(active_test=False).search(
            [], order="id desc", limit=1).id or 0
        partner, _shipping, _notes = self.env["sale.order"].sudo().with_company(
            backend.company_id)._salla_partner(backend, buyer,
                                               new_contact_vals={"user_id": False},
                                               write_existing=False)
        if not partner or partner == guest:
            return Partner
        if partner.id > last:
            counts["contacts_created"] += 1
        return partner

    def _salla_quotation_lines(self, plan):
        """order_line commands for mapping.cart_quotation_plan(): one line per known
        product at Salla's unit price excl. VAT (discount 0, taxes from the product,
        like the order import), and a note line per item Odoo does not know."""
        SaleOrder = self.env["sale.order"]
        Product = self.env["product.product"].sudo().with_context(active_test=False)
        cmds = []
        for line in plan["products"]:
            product = Product.browse(line["product_id"])
            cmds.append((0, 0, SaleOrder._salla_line_vals(
                product, product.display_name, line["quantity"], line["price_unit"])))
        for line in plan["missing"]:
            cmds.append((0, 0, {"display_type": "line_note", "name": _(
                "Not in Odoo, left out of this quotation: %(name)s (SKU %(sku)s), "
                "%(qty)s x %(price)s excl. VAT") % {
                    "name": line["name"] or "?", "sku": line["sku"] or _("none"),
                    "qty": "%g" % line["quantity"],
                    "price": mapping.fmt_money(line["price_unit"])}}))
        return cmds

    def _salla_create_quotation(self, backend, partner, plan):
        """The draft quotation of this cart. Never confirmed and never sent: nothing
        here or later calls action_confirm / action_quotation_send on it."""
        self.ensure_one()
        SaleOrder = self.env["sale.order"].sudo().with_company(backend.company_id) \
            .with_context(**QUIET)
        vals = mapping.cart_quotation_header(
            self.salla_cart_id, backend.company_id.id, backend.warehouse_id.id,
            backend.pricelist_id.id, backend.salesperson_id.id,
            self.cart_created_at or fields.Datetime.now())
        vals.update(partner_id=partner.id, partner_invoice_id=partner.id,
                    partner_shipping_id=partner.id, salla_abandoned_cart_id=self.id,
                    order_line=self._salla_quotation_lines(plan))
        # Studio field (required in the prod form): same value as the order import.
        if "x_studio_channel" in SaleOrder._fields:
            vals["x_studio_channel"] = "B2C"
        so = SaleOrder.create(vals)
        # Invariant, checked on the saved record (a default or compute could have set
        # it): with a website the quotation would enter the website-2 abandoned-cart
        # e-mail/WhatsApp campaigns. Raising rolls this quotation back.
        if so.website_id or any(so[key] for key in mapping.CART_QUOTATION_FORBIDDEN_KEYS
                                if key in so._fields):
            raise UserError("cart quotation got a website or a Salla order field")
        return so

    def _salla_quotation_gone_safe(self, backend, counts, remove_only=False):
        """mapping.cart_gone_quotation_action on this GONE cart's quotation, in its own
        savepoint, counted; never raises. `remove_only`: see _salla_quotation_gone."""
        self.ensure_one()
        try:
            with self.env.cr.savepoint():
                action = self._salla_quotation_gone(remove_only=remove_only)
        except Exception as e:
            counts["q_failed"] += 1
            _logger.warning("Salla backend %s: quotation of abandoned cart %s not "
                            "cancelled/removed (%s)", backend.name, self.salla_cart_id,
                            type(e).__name__)
            return
        if action == "cancel":
            counts["q_cancelled"] += 1
        elif action == "unlink":
            counts["q_removed"] += 1

    def _salla_quotation_gone(self, remove_only=False):
        """Bought (recovered) -> delete the quotation: only the real order remains.
        Not bought -> cancel it. _action_cancel, not action_cancel: no cancel wizard
        and no cancellation e-mail. `remove_only` (the sweep): only the deletion of a
        bought cart's quotation, never a cancel. -> the action taken ("none" when
        skipped)."""
        self.ensure_one()
        quotation = self._salla_quotation()
        action = mapping.cart_gone_quotation_action(quotation.state or "",
                                                   bool(self.recovered_order_id))
        if remove_only and action != "unlink":
            return "none"
        quiet = quotation.with_context(disable_cancel_warning=True, **QUIET)
        if action == "unlink":
            quiet.unlink()
        elif action == "cancel":
            quiet._action_cancel()
        return action

    @api.model
    def _salla_recover_for_order(self, order):
        """Called by the order import with the order it just created. A gone, not yet
        recovered cart of the same customer whose recovery window holds this order is
        recovered now and its (cancelled) quotation deleted. If the customer still has
        an open cart with a quotation, the cart sync runs again in a few minutes: a
        bought cart leaves Salla's list, and only the listing can tell (a buy-now order
        skips the cart, which then stays abandoned). -> number of carts recovered."""
        if not (order.salla_order_id and order.salla_backend_id and order.partner_id) \
                or order.state == "cancel":
            return 0
        # This runs inside the import's (possibly long) batch transaction and writes
        # cart rows: a cart sync touching the same cart meanwhile waits for it and may
        # then fail that one cart with a serialization error. Counted as failed and
        # redone next run (the sweep), accepted rather than slowing either side down.
        Cart = self.sudo().with_context(active_test=False)
        domain = [("backend_id", "=", order.salla_backend_id.id),
                  ("partner_id", "=", order.partner_id.id)]
        recovered = 0
        for cart in Cart.search(domain + [("state", "=", "gone"),
                                          ("recovered_order_id", "=", False),
                                          ("gone_at", "!=", False)]):
            start = mapping.recovery_window_start(
                cart.cart_created_at or None, cart.last_seen_at or None,
                grace_minutes=RECOVERY_GRACE_MINUTES)
            if start and mapping.recovery_match(
                    start, cart.gone_at, [(order.id, order.create_date)],
                    grace_minutes=RECOVERY_GRACE_MINUTES):
                cart.write({"recovered_order_id": order.id})
                cart._salla_quotation_gone()
                recovered += 1
        if Cart.search_count(domain + [("state", "=", "open"),
                                       ("quotation_ids", "!=", False)], limit=1):
            cron = self.env.ref("salla_connector.ir_cron_salla_abandoned_carts",
                                raise_if_not_found=False)
            if cron:
                cron.sudo()._trigger(at=fields.Datetime.now()
                                     + timedelta(minutes=CART_RECHECK_MINUTES))
        return recovered


class SallaAbandonedCartLine(models.Model):
    _name = "salla.abandoned.cart.line"
    _description = "Salla Abandoned Cart Line"
    _order = "cart_id, id"

    cart_id = fields.Many2one("salla.abandoned.cart", required=True, ondelete="cascade",
                              index=True, readonly=True)
    salla_line_id = fields.Char(string="Salla Item ID", readonly=True)
    salla_product_id = fields.Char(string="Salla Product ID", readonly=True)
    sku = fields.Char(string="SKU", readonly=True)
    name = fields.Char(string="Product Name (Salla)", readonly=True)
    product_id = fields.Many2one(
        "product.product", string="Product", readonly=True, index="btree_not_null",
        help="Odoo product with this SKU as internal reference; empty when none.")
    quantity = fields.Float(readonly=True, digits="Product Unit of Measure")
    currency_id = fields.Many2one(related="cart_id.currency_id")
    # A unit net like 33.9130434 (39 incl. VAT): Monetary would round it to 2 decimals.
    price_unit = fields.Float(string="Unit Price (excl. VAT)", readonly=True,
                              digits="Product Price")
    tax_percent = fields.Float(string="VAT %", readonly=True)
    price_total = fields.Monetary(string="Total", readonly=True)
    # Stored copies for line-level reports (by product, by period, open/gone).
    cart_created_at = fields.Datetime(related="cart_id.cart_created_at", store=True,
                                      string="Cart Created")
    state = fields.Selection(related="cart_id.state", store=True, string="Cart State")
    company_id = fields.Many2one(related="cart_id.company_id", store=True)


class SaleOrder(models.Model):
    _inherit = "sale.order"

    # v17.0.5.5.0: draft quotations that mirror Salla abandoned carts.
    salla_abandoned_cart_id = fields.Many2one(
        "salla.abandoned.cart", string="Salla Abandoned Cart", readonly=True, copy=False,
        index="btree_not_null", ondelete="set null")
    # Set at creation and never cleared (the cart link above can be): the marker for
    # filters, reports and Marketing Automation domains to leave these out.
    salla_cart_quotation = fields.Boolean(
        string="Salla Abandoned Cart Quotation", readonly=True, copy=False,
        help="Created by the Salla abandoned carts sync as a copy of a cart. Never sent "
             "or confirmed by Odoo; cancelled if the cart disappears without a purchase, "
             "deleted if it was bought (the real Salla order is imported separately).")
    salla_cart_badge = fields.Char(string="Salla Cart", compute="_compute_salla_cart_badge")

    @api.depends("salla_cart_quotation")
    def _compute_salla_cart_badge(self):
        for order in self:
            order.salla_cart_badge = _("Abandoned cart") if order.salla_cart_quotation \
                else False

    def _salla_cart_recovery_safe(self):
        """Order import hook (_create_from_salla, after the confirmation): the cart
        recovery of salla.abandoned.cart._salla_recover_for_order, in its own savepoint
        with a short lock timeout. Never raises and never delays the import for long:
        a failure is only logged, and the cart sync's sweep catches up later."""
        self.ensure_one()
        cr = self.env.cr
        cr.execute("SHOW lock_timeout")
        previous = cr.fetchone()[0]
        try:
            with cr.savepoint():
                # The cart sync may hold the cart row for a moment (it commits per page).
                cr.execute("SET LOCAL lock_timeout = %s", (RECOVERY_LOCK_TIMEOUT,))
                recovered = self.env["salla.abandoned.cart"]._salla_recover_for_order(self)
            if recovered:
                _logger.info("Salla order %s: %s abandoned cart(s) recovered at import",
                             self.id, recovered)
        except Exception as e:
            _logger.warning("Salla order %s: abandoned cart recovery not checked (%s); the "
                            "cart sync retries", self.id, type(e).__name__)
        finally:
            cr.execute("SET LOCAL lock_timeout = %s", (previous,))


class SallaBackend(models.Model):
    _inherit = "salla.backend"

    def action_sync_abandoned_carts(self):
        """Run the sync for this backend now, as OdooBot like the cron. Rights checked
        here: the view hides the button, but any object method is callable over RPC."""
        self.ensure_one()
        if not self.env.user.has_group("sales_team.group_sale_manager"):
            raise AccessError(_("Only a sales manager can sync Salla abandoned carts."))
        if not self.import_orders:
            raise UserError(_(
                "Salla backend %s is a catalog-only backend (Import Orders off): its "
                "carts are not synced.") % self.name)
        if not self._salla_store_allowed():
            raise UserError(_(
                "This database is neutralized (a copy of production) and this backend's "
                "store is not listed in the system parameter "
                "salla_connector.neutralized_store_ids: not synced."))
        counts = self.env["salla.abandoned.cart"].with_user(SUPERUSER_ID)._salla_sync_backend(
            self.with_user(SUPERUSER_ID))
        msg = _("%(listed)s cart(s) listed: %(created)s new, %(updated)s updated, "
                "%(reopened)s reopened, %(closed)s gone (%(recovered)s recovered), "
                "%(failed)s failed. Quotations: %(q_created)s created, %(q_updated)s "
                "updated, %(q_restored)s restored, %(q_cancelled)s cancelled, "
                "%(q_removed)s removed (bought), %(q_failed)s failed; "
                "%(contacts_created)s new contact(s).") % counts
        if not counts["complete"]:
            msg += _(" Listing incomplete: no cart was closed (see the server log).")
        return self._notify(msg, warning=bool(counts["failed"] or counts["q_failed"])
                            or not counts["complete"])
