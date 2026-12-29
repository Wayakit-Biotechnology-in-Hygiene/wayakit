import logging
import threading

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


class SallaAbandonedCart(models.Model):
    """Read-only reporting copy of Salla's abandoned carts (v17.0.5.4.0).

    Nothing goes back to Salla and no contact is created or written: the customer is
    linked only when a contact already carries the cart's Salla customer id. Name,
    phone, e-mail and the checkout link (a payment link) are never stored."""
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
        help="Only when an existing contact carries this Salla customer id. Contacts are "
             "never created from carts.")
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
                  "closed": 0, "recovered": 0, "complete": False}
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
            carts = [c for c in (mapping.normalize_abandoned_cart(i) for i in batch) if c]
            if len(carts) != len(batch):
                _logger.warning("Salla backend %s: %s cart(s) without id skipped",
                                backend.name, len(batch) - len(carts))
            if carts:
                counts["listed"] += len(carts)
                seen.update(c["id"] for c in carts)
                self._salla_upsert_carts(backend, carts, now, counts)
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
        _logger.info("Salla backend %s: abandoned carts -> %s listed, %s created, %s "
                     "updated, %s reopened, %s closed, %s recovered, %s failed%s",
                     backend.name, counts["listed"], counts["created"], counts["updated"],
                     counts["reopened"], counts["closed"], counts["recovered"],
                     counts["failed"], "" if complete else " (listing incomplete)")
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
        found -= self.env["sale.order"]._salla_not_buyers(backend, found)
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
    def _salla_upsert_carts(self, backend, carts, now, counts):
        """Create or refresh the carts of one listing page. Each cart in its own
        savepoint; an error is logged with the Salla cart id only (not personal data)."""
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
        for cart in carts:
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
                    if partner:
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
                        Cart.create(vals)
                        counts["created"] += 1
                        continue
                    if record.state == "gone":
                        # Back in the list: it was not bought after all.
                        vals.update(state="open", gone_at=False, recovered_order_id=False)
                        counts["reopened"] += 1
                    if record._salla_current_line_keys(digits) != sorted(
                            mapping.cart_line_key(l, digits) for l in cart["lines"]):
                        vals["line_ids"] = [(5, 0, 0)] + lines
                    record.write(vals)
                    counts["updated"] += 1
            except Exception as e:
                counts["failed"] += 1
                _logger.warning("Salla backend %s: abandoned cart %s not stored (%s)",
                                backend.name, cart["id"], type(e).__name__, exc_info=True)

    @api.model
    def _salla_close_carts(self, backend, seen, now, counts):
        """Open carts missing from a COMPLETE listing -> gone, then the recovery guess
        (mapping.recovery_match) against that customer's Salla orders of this backend."""
        Cart = self.sudo().with_context(active_test=False)
        open_carts = Cart.search([("backend_id", "=", backend.id), ("state", "=", "open")])
        gone_ids = mapping.carts_to_close(seen, open_carts.mapped("salla_cart_id"), True)
        Order = self.env["sale.order"].sudo().with_context(active_test=False)
        for cart in open_carts.filtered(lambda c: c.salla_cart_id in gone_ids):
            try:
                with self.env.cr.savepoint():
                    vals = {"state": "gone", "gone_at": now}
                    # last_seen_at still holds the previous sighting: the cart was not
                    # in this listing. An order before it did not empty the cart.
                    start = mapping.recovery_window_start(
                        cart.cart_created_at or None, cart.last_seen_at or None,
                        grace_minutes=RECOVERY_GRACE_MINUTES)
                    if cart.partner_id and start:
                        # create_date = import time, minutes after the checkout;
                        # date_order is rewritten when the order is confirmed.
                        orders = Order.search([
                            ("salla_backend_id", "=", backend.id),
                            ("salla_order_id", "!=", False),
                            ("partner_id", "=", cart.partner_id.id),
                            ("state", "!=", "cancel"),
                            ("create_date", ">=", start)])
                        match = mapping.recovery_match(
                            start, now, [(o.id, o.create_date) for o in orders],
                            grace_minutes=RECOVERY_GRACE_MINUTES)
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
                "%(failed)s failed.") % counts
        if not counts["complete"]:
            msg += _(" Listing incomplete: no cart was closed (see the server log).")
        return self._notify(msg, warning=bool(counts["failed"]) or not counts["complete"])
