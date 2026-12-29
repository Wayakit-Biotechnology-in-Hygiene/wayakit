"""One discount code per Salla order, for the label that goes inside the box.

    order confirmed -> cron trigger only (never an API call inside the import)
    cron "Repurchase Labels: Codes" -> the missing records, POST /coupons (code + attempted
        committed first), cancelled orders, uses of the expired codes
    button 3 -> prints what is already here: no API call, never a new code
    review of the order -> the same code lasts longer (sale_order.py)
"""
import base64
import logging
import threading
from datetime import timedelta

from babel.dates import format_date
from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import SQL, file_open
from odoo.addons.salla_connector.models import mapping
from odoo.addons.salla_connector.models.salla_backend import SECRET_GROUP
from odoo.addons.salla_connector.models.salla_review import _error_text
from odoo.addons.wayakit_name_latin.models.latin_logic import has_arabic

from . import logic
from .repurchase_text import COPY_FIELDS

_logger = logging.getLogger(__name__)

CRON_XMLID = "wayakit_repurchase_label.ir_cron_repurchase_codes"
REPORT_XMLID = "wayakit_repurchase_label.action_report_repurchase_label"
RUN_BATCH = 30                # records per step and run; the cron re-triggers itself when full
# Session-level Postgres advisory lock of the run (any constant bigint no other code uses).
RUN_LOCK_KEY = 7254110918
CANCEL_STATUSES = list(mapping.CANCEL_STATUSES)
STATIC = "wayakit_repurchase_label/static/"
LABEL_FONTS = (("400", "Cairo-Regular.ttf"), ("600", "Cairo-SemiBold.ttf"),
               ("700", "Cairo-Bold.ttf"), ("900", "Cairo-Black.ttf"))


def _data_uri(content, mimetype):
    """Embedded in the page, never fetched by wkhtmltopdf over HTTP."""
    return "data:%s;base64,%s" % (mimetype, base64.b64encode(content).decode())


class RepurchaseCoupon(models.Model):
    _name = "wk.repurchase.coupon"
    _description = "Repurchase Code"
    _order = "id desc"
    # Never the code: display names end up in logs and error messages.
    _rec_name = "order_id"

    order_id = fields.Many2one("sale.order", string="Order", required=True, readonly=True,
                               ondelete="cascade")
    backend_id = fields.Many2one(related="order_id.salla_backend_id", store=True, index=True)
    company_id = fields.Many2one(related="order_id.company_id", store=True, index=True)
    partner_id = fields.Many2one(related="order_id.partner_id", store=True)
    currency_id = fields.Many2one(related="order_id.currency_id", store=True)
    code = fields.Char(readonly=True, copy=False)
    salla_coupon_id = fields.Char(string="Salla Coupon ID", readonly=True, copy=False)
    percent = fields.Float(string="Discount %", readonly=True)
    # The body of POST /coupons without the code: a PUT must repeat it whole, and with what
    # this customer was given, not with settings changed since.
    salla_terms = fields.Json(readonly=True, copy=False)
    expiry = fields.Date(string="Printed Expiry", readonly=True,
                         help="Last day of the code as printed on the label. Never changes.")
    extended_expiry = fields.Date(
        readonly=True, copy=False,
        help="Last day of the code after the customer left a review (once per order).")
    effective_expiry = fields.Date(string="Valid Until", compute="_compute_effective_expiry",
                                   store=True)
    category_id = fields.Many2one("wk.repurchase.category", string="Category", readonly=True,
                                  ondelete="restrict")
    state = fields.Selection(
        [("pending", "Pending"), ("created", "Created"), ("failed", "Failed"),
         ("cancelled", "Cancelled")],
        default="pending", required=True, readonly=True, index=True,
        help="Pending: not in Salla yet, or its answer was lost and the next run looks the "
             "code up. Created: the code works. Failed: Salla never confirmed it and Ops "
             "were alerted; an administrator can press Retry. Cancelled: the order was "
             "cancelled before shipping.")
    attempted = fields.Boolean(
        readonly=True, copy=False,
        help="Committed with the code BEFORE the first POST /coupons: from then on a retry "
             "looks this code up in Salla first, never a second code.")
    # default=0 is needed: without it the column is NULL and ("attempts", "=", 0) finds nothing.
    attempts = fields.Integer(default=0, readonly=True, copy=False)
    next_try = fields.Datetime(readonly=True, copy=False,
                               help="Empty after a failed attempt = Odoo gave up.")
    last_error = fields.Char(readonly=True, copy=False)
    printed_at = fields.Datetime(string="First Printed", readonly=True, copy=False)
    redeemed_order_id = fields.Many2one(
        "sale.order", string="Used in Order", readonly=True, copy=False,
        ondelete="set null", index="btree_not_null")
    # All three are 0 when the order that used the code was cancelled: it is not a sale.
    redeemed_amount = fields.Monetary(
        string="Sales Brought", compute="_compute_redemption", store=True,
        help="Total, VAT included, of the order that used the code.")
    redeemed_discount = fields.Monetary(
        string="Discount Given", compute="_compute_redemption", store=True,
        help="VAT included.")
    days_to_repurchase = fields.Integer(
        string="Days to Repurchase", compute="_compute_redemption", store=True,
        group_operator="avg", help="Average over the codes used.")
    salla_uses = fields.Integer(
        string="Uses in Salla", default=0, readonly=True, copy=False,
        help="Asked once, after the code expired, when no order in Odoo used it.")
    usage_checked = fields.Boolean(readonly=True, copy=False)

    _sql_constraints = [
        ("order_uniq", "unique(order_id)", "This order already has its repurchase code."),
        ("code_uniq", "unique(code)", "This repurchase code already exists."),
    ]

    @api.depends("expiry", "extended_expiry")
    def _compute_effective_expiry(self):
        for coupon in self:
            coupon.effective_expiry = coupon.extended_expiry or coupon.expiry

    @api.depends("redeemed_order_id.state", "redeemed_order_id.amount_total",
                 "redeemed_order_id.date_order", "order_id.date_order")
    def _compute_redemption(self):
        for coupon in self:
            sale = coupon.redeemed_order_id
            if not sale or sale.state == "cancel":
                coupon.redeemed_amount = coupon.redeemed_discount = 0.0
                coupon.days_to_repurchase = 0
                continue
            lines = sale.order_line.filtered(
                lambda l: l.price_unit < 0 and coupon.code in logic.find_codes([l.name]))
            coupon.redeemed_amount = sale.amount_total
            coupon.redeemed_discount = -sum(lines.mapped("price_total"))
            coupon.days_to_repurchase = (
                mapping.riyadh_date(sale.date_order)
                - mapping.riyadh_date(coupon.order_id.date_order)).days

    def _read_group_select(self, aggregate_spec, query):
        # The average must skip the codes nobody used: they are stored as 0 days.
        sql, fnames = super()._read_group_select(aggregate_spec, query)
        if aggregate_spec == "days_to_repurchase:avg":
            sql = SQL("%s FILTER (WHERE %s > 0)", sql,
                      SQL.identifier(self._table, "redeemed_amount"))
            fnames = fnames + ["redeemed_amount"]
        return sql, fnames

    # ------------------------------------------------------------------ cron
    # Nothing here writes the salla_backend row (token rules, salla_backend._set_token_cache).
    @api.model
    def _cron_repurchase_codes(self):
        """Private, superuser-only and under a session advisory lock, for the reasons given
        in _cron_salla_review_rewards: two runs at once could both take the "code taken ->
        new code" branch and leave one order with two codes."""
        if not self.env.su:
            raise AccessError(_("The repurchase codes run only as the scheduled action."))
        cr = self.env.cr
        cr.execute("SELECT pg_try_advisory_lock(%s)", (RUN_LOCK_KEY,))
        if not cr.fetchone()[0]:
            self.env.ref(CRON_XMLID)._trigger(fields.Datetime.now() + timedelta(minutes=5))
            return
        try:
            # Fresh snapshot now that we hold the lock (REPEATABLE READ).
            self._commit()
            for backend in self.env["salla.backend"].search([("rp_active", "=", True)]):
                if backend._salla_store_allowed():
                    self.with_company(backend.company_id)._run_backend(backend)
        finally:
            try:
                cr.execute("SELECT pg_advisory_unlock(%s)", (RUN_LOCK_KEY,),
                           log_exceptions=False)
            except Exception:  # noqa: BLE001
                # An aborted transaction refuses every statement: roll it back first.
                cr.rollback()
                cr.execute("SELECT pg_advisory_unlock(%s)", (RUN_LOCK_KEY,))

    @api.model
    def _commit(self):
        if not getattr(threading.current_thread(), "testing", False):
            self.env.cr.commit()

    @api.model
    def _run_backend(self, backend):
        now = fields.Datetime.now()
        # Codes whose last day is before this one no longer work in Salla, margin of
        # logic.salla_expiry included.
        live_from = mapping.riyadh_date(now) - timedelta(days=logic.SALLA_EXTRA_DAYS)
        due = [("backend_id", "=", backend.id),
               "|", ("attempts", "=", 0), ("next_try", "<=", now)]

        orders = self._orders_without_code(backend)
        self._each(orders, lambda o: self._create_for_order(o) and None)

        # Before the codes are created: a cancelled order must not get one. A code that
        # already expired needs no call.
        cancelled = self.search(due + [
            ("state", "in", ("pending", "created")), ("redeemed_order_id", "=", False),
            ("effective_expiry", ">=", live_from),
            "|", ("order_id.state", "=", "cancel"),
            ("order_id.salla_status", "in", CANCEL_STATUSES)])
        self._each(cancelled, lambda c: c._cancel_unshipped())

        pending = self.search(due + [
            ("state", "=", "pending"), ("order_id.state", "=", "sale"),
            ("order_id.salla_status", "not in", CANCEL_STATUSES)],
            order="id", limit=RUN_BATCH)
        store_ok = self._each(pending, lambda c: c._salla_create())

        expired = self.search(due + [
            ("state", "=", "created"), ("usage_checked", "=", False),
            ("redeemed_order_id", "=", False), ("effective_expiry", "<", live_from)],
            order="id", limit=RUN_BATCH)
        store_ok = self._each(expired, lambda c: c._check_usage()) and store_ok

        # Not while the store fails: the 15 min interval is enough then.
        if store_ok and RUN_BATCH in (len(orders), len(pending), len(expired)):
            self.env.ref(CRON_XMLID)._trigger()

    @api.model
    def _each(self, records, func):
        """One transaction per record: what Salla already did stays recorded whatever
        happens to the next one. `func` returns True when the store itself is failing: the
        rest waits for the next run instead of holding the cron worker one timeout after
        another (the import of paid orders needs it). -> False if stopped."""
        for record in records:
            try:
                stop = func(record)
                self._commit()
                if stop:
                    return False
            except Exception as e:  # noqa: BLE001
                # The type only: a database error can quote the code.
                _logger.warning("Repurchase labels: %s %s failed, retried next run (%s)",
                                record._name, record.id, type(e).__name__)
                if getattr(threading.current_thread(), "testing", False):
                    raise
                self.env.cr.rollback()
        return True

    # ------------------------------------------------------------------ records
    @api.model
    def _orders_without_code(self, backend):
        """Orders that go in a box and have no record yet. Read from the deliveries still
        open: an order with only a WAYAPASS has none, and a box that already left cannot
        carry a label."""
        return self.env["stock.picking"].search([
            ("picking_type_code", "=", "outgoing"), ("return_id", "=", False),
            ("state", "not in", ("cancel", "done")),
            ("sale_id.salla_backend_id", "=", backend.id), ("sale_id.state", "=", "sale"),
            ("sale_id.date_order", ">=", backend.rp_from),
            ("sale_id.salla_delivery_method", "!=", mapping.PICKUP_METHOD),
            ("sale_id.salla_status", "not in", CANCEL_STATUSES),
            ("sale_id.repurchase_coupon_ids", "=", False),
        ], order="id", limit=RUN_BATCH).sale_id

    @api.model
    def _create_for_order(self, order):
        backend = order.salla_backend_id
        return self.create({
            "order_id": order.id,
            "percent": backend.rp_percent,
            "category_id": self._category_for(order).id,
            "expiry": logic.expiry_date(
                mapping.riyadh_date(order.date_order),
                mapping.riyadh_date(fields.Datetime.now()),
                backend.rp_date_base, backend.rp_delivery_days, backend.rp_valid_days),
        })

    @api.model
    def _category_for(self, order):
        """What the customer bought most, over all their confirmed orders."""
        lines = order.order_line
        if order.partner_id != self._shared_guest():
            lines = self.env["sale.order.line"].search([
                ("order_id.partner_id", "=", order.partner_id.id),
                ("company_id", "=", order.company_id.id), ("state", "=", "sale"),
                ("product_id", "!=", False)])
        Category = self.env["wk.repurchase.category"]
        found = logic.most_bought(
            [(line.product_id.default_code, line.product_uom_qty) for line in lines],
            Category._prefixes())
        return Category.browse(found) if found else Category._generic()

    @api.model
    def _shared_guest(self):
        """The contact every guest buyer shares: its history and its name are nobody's."""
        return self.env.ref("salla_connector.partner_salla_guest",
                            raise_if_not_found=False) or self.env["res.partner"]

    # ------------------------------------------------------------------ Salla
    def _new_terms(self):
        backend = self.backend_id
        terms = mapping.coupon_payload("", self.percent,
                                       mapping.riyadh_date(fields.Datetime.now()),
                                       logic.salla_expiry(self.expiry))
        terms.pop("code")
        terms.update(logic.coupon_extras(
            backend.rp_apply_with_offers, backend.rp_exclude_sale_products,
            logic.parse_ids(backend.rp_excluded_category_ids)[0], backend.rp_max_amount))
        return terms

    def _salla_update(self, last_day, **changes):
        """PUT /coupons/{id} with the whole coupon, valid through `last_day`. UNVERIFIED with
        a real coupon: that it keeps the use count, takes a start_date in the past and needs
        no other field."""
        body = dict(self.salla_terms, code=self.code,
                    expiry_date=logic.salla_expiry(last_day).isoformat())
        body.update(changes)
        self.backend_id._request("PUT", "/coupons/%s" % self.salla_coupon_id, payload=body)

    def _salla_disable(self):
        """UNVERIFIED: the call that disables a coupon. Alone here so that only this changes
        if Salla wants another one."""
        self._salla_update(self.effective_expiry, status="inactive")

    def _reserve_code(self):
        """A new code, committed with the "attempted" mark before Salla sees it. By SQL with
        log_exceptions=False, as _salla_review_write: Odoo logs a failed ORM UPDATE with
        its values, i.e. a live code."""
        cr = self.env.cr
        while True:
            code = logic.new_code(mapping.COUPON_CODE_ALPHABET)
            cr.execute("SELECT 1 FROM wk_repurchase_coupon WHERE code = %s", (code,),
                       log_exceptions=False)
            if not cr.fetchone():
                break
        self.flush_recordset()
        cr.execute(
            "UPDATE wk_repurchase_coupon SET code = %s, attempted = TRUE, write_uid = %s, "
            "write_date = (now() at time zone 'UTC') WHERE id = %s",
            (code, self.env.uid, self.id), log_exceptions=False)
        self.invalidate_recordset(["code", "attempted", "write_uid", "write_date"])
        self._commit()
        return code

    def _salla_create(self):
        """Create the code in Salla. Same anti-duplicate rule as _salla_review_reward: a
        code Salla may already have is looked up and adopted, never replaced."""
        self.ensure_one()
        backend, code, retry = self.backend_id, self.code, self.attempted
        try:
            found = None
            if retry:
                found = mapping.find_coupon(
                    backend._request("GET", "/coupons", params={"keyword": code}), code)
            if not found:
                self.salla_terms = self._new_terms()
                if not retry:
                    code = self._reserve_code()
                try:
                    res = backend._request("POST", "/coupons", idempotent=False,
                                           payload=dict(self.salla_terms, code=code))
                except UserError as e:
                    if retry or not mapping.is_coupon_code_conflict(
                            getattr(e, "http_status", None), str(e)):
                        # On a retry the code may be ours: a human checks it in Salla.
                        raise
                    # First POST: another coupon of the store has this code and Salla
                    # created nothing. One new code.
                    code = self._reserve_code()
                    res = backend._request("POST", "/coupons", idempotent=False,
                                           payload=dict(self.salla_terms, code=code))
                found = mapping.coupon_result(res)
                if not found["id"]:
                    # Accepted without a readable id: the next run finds it by its code.
                    raise UserError(_("Salla answered without a coupon id"))
        except Exception as e:  # noqa: BLE001
            if self._retry_or_give_up(e):
                self.state = "failed"
                self._ops_alert(_("Repurchase code not confirmed"), _(
                    "Repurchase labels: Salla did not confirm this order's code, so it has "
                    "no label for the box. The shipping labels are not affected. Once the "
                    "cause is fixed, an administrator can press Retry in Shipping Labels > "
                    "Repurchase Codes. Error: %s") % self.last_error)
            return logic.store_trouble(getattr(e, "http_status", None))
        self.write({"salla_coupon_id": found["id"], "state": "created", "attempts": 0,
                    "next_try": False, "last_error": False})
        _logger.info("Repurchase labels: code of %s is in Salla (Salla id %s)",
                     self.order_id.name, found["id"])

    def _retry_or_give_up(self, error):
        """Count the failure and plan the next try (5 / 30 / 120 min). -> True = gave up."""
        attempts, status = self.attempts + 1, getattr(error, "http_status", None)
        next_try = mapping.push_next_try(
            attempts, fields.Datetime.now(),
            mapping.is_permanent_error(status) and not logic.store_trouble(status))
        self.write({"attempts": attempts, "next_try": next_try or False,
                    "last_error": _error_text(error, self.code or "")})
        _logger.warning("Repurchase labels: Salla call for %s failed (%s, attempt %s, %s)",
                        self.order_id.name, type(error).__name__, attempts,
                        "will retry" if next_try else "gave up")
        return not next_try

    def _ops_alert(self, summary, body):
        try:
            with self.env.cr.savepoint():
                self.order_id._salla_ops_alert(summary, body)
        except Exception as e:  # noqa: BLE001
            _logger.warning("Repurchase labels: alert for %s not created (%s)",
                            self.order_id.name, type(e).__name__)

    def _cancel_unshipped(self):
        """The order was cancelled. Shipped: the customer holds the label, the code stays."""
        self.ensure_one()
        if "done" in self.order_id._salla_out_pickings().mapped("state"):
            return
        # Only a created code was ever printable: nobody knows any other.
        if self.state == "created":
            try:
                self._salla_disable()
            except Exception as e:  # noqa: BLE001
                if self._retry_or_give_up(e):
                    self._ops_alert(_("Repurchase code not disabled"), _(
                        "Repurchase labels: the order was cancelled before shipping but its "
                        "code is still active in Salla. Disable the coupon with Salla id "
                        "%(id)s by hand and throw away its label. Error: %(e)s") % {
                            "id": self.salla_coupon_id, "e": self.last_error})
                return logic.store_trouble(getattr(e, "http_status", None))
        self.write({"state": "cancelled", "attempts": 0, "next_try": False,
                    "last_error": False})

    def _check_usage(self):
        """Asked once: the code may have been used in an order Odoo could not link."""
        self.ensure_one()
        try:
            res = self.backend_id._request(
                "GET", "/coupons/statistics/%s" % self.salla_coupon_id)
        except Exception as e:  # noqa: BLE001
            self._retry_or_give_up(e)
            return logic.store_trouble(getattr(e, "http_status", None))
        uses = logic.usage_count(res)
        if uses is None:
            _logger.warning("Repurchase labels: coupon statistics not readable, keys %s",
                            mapping.payload_keys(res))
            # Attempts without a next try: not asked again, and not shown as "0 uses".
            self.write({"attempts": 1, "next_try": False,
                        "last_error": _("Salla's statistics could not be read")})
            return
        self.write({"salla_uses": uses, "usage_checked": True, "attempts": 0,
                    "next_try": False, "last_error": False})

    def action_retry(self):
        """Failed codes, once the cause is fixed: the next run looks the SAME code up in
        Salla first and creates it only if it is not there."""
        if not self.env.user.has_group(SECRET_GROUP):
            raise AccessError(_("Only an administrator can retry a repurchase code."))
        self.sudo().filtered(lambda c: c.state == "failed").write(
            {"state": "pending", "attempts": 0, "next_try": False, "last_error": False})
        self.env.ref(CRON_XMLID).sudo()._trigger()

    def _is_redeemed(self):
        """Used in an order that still stands."""
        return bool(self.redeemed_order_id) and self.redeemed_order_id.state != "cancel"

    # ------------------------------------------------------------------ review
    def _extend_for_review(self, review, commit=None):
        """A review of the order: the SAME code lasts rp_review_extra_days more. ->
        (outcome, detail) as _salla_review_reward. The printed date never changes."""
        self.ensure_one()
        order, backend = self.order_id, self.backend_id
        if not order.salla_review_id:
            # Whatever comes next, this customer did leave a review: the campaigns must stop
            # asking. Committed now so that the order is not locked during the API call.
            order._salla_review_write({"salla_review_id": review["id"]})
            if commit:
                commit()
        today = mapping.riyadh_date(fields.Datetime.now())
        written = review.get("created_at")
        new_expiry = logic.extension(
            self.expiry, mapping.riyadh_date(written) if written else today, today,
            backend.rp_review_extra_days, extended=self.extended_expiry,
            redeemed=self._is_redeemed())
        if isinstance(new_expiry, str):
            return "already", new_expiry
        if not backend._salla_store_allowed():
            return "uncertain", "this database may not call the store"
        try:
            # An absolute date: sent again after a lost answer, it changes nothing.
            self._salla_update(new_expiry)
        except Exception as e:  # noqa: BLE001
            detail = _error_text(e, self.code)
            if mapping.is_permanent_error(getattr(e, "http_status", None)):
                return self._extension_failed(detail)
            _logger.warning("Repurchase labels: extension of %s not confirmed (%s), sent "
                            "again next run", order.name, type(e).__name__)
            return "uncertain", detail
        # Through the ORM: an automated action on this field can tell the customer.
        self.write({"extended_expiry": new_expiry})
        if commit:
            commit()
        dates = {"new": mapping.fmt_date(new_expiry), "old": mapping.fmt_date(self.expiry)}
        try:
            with self.env.cr.savepoint():
                order.message_post(body=_(
                    "Repurchase label: the customer left a review, so this order's code now "
                    "lasts until %(new)s (its label shows %(old)s).") % dates,
                    subtype_xmlid="mail.mt_note")
        except Exception as e:  # noqa: BLE001
            _logger.warning("Repurchase labels: note on %s not posted (%s)", order.name,
                            type(e).__name__)
        return "created", "code extended until %s" % dates["new"]

    def _extension_failed(self, detail):
        """Salla refused the extension or never confirmed it: a human has to look."""
        self.ensure_one()
        self.order_id._salla_review_notify(Markup("<p>%s</p>") % (_(
            "Repurchase label: the customer reviewed this order but its code (Salla coupon "
            "id %(id)s) could not be extended: %(d)s. Fix the cause, then use Retry on the "
            "review's row in Sales > Configuration > Salla Review Queue.") % {
                "id": self.salla_coupon_id, "d": detail}))
        _logger.warning("Repurchase labels: extension of %s failed, see the order's chatter",
                        self.order_id.name)
        return "failed", detail

    # ------------------------------------------------------------------ redemption
    @api.model
    def _link_redemption(self, order):
        """`order` was just imported: if one of our codes paid part of it, link them. Only
        the first order that uses a code counts, unless that one was cancelled."""
        codes = logic.find_codes(
            order.order_line.filtered(lambda l: l.price_unit < 0).mapped("name"))
        if not codes:
            return
        # SQL: a failed ORM search is logged with the code.
        self.flush_model(["redeemed_order_id"])
        self.env["sale.order"].flush_model(["state"])
        self.env.cr.execute(
            "SELECT c.id FROM wk_repurchase_coupon c "
            "LEFT JOIN sale_order used ON used.id = c.redeemed_order_id "
            "WHERE c.code IN %s AND c.order_id != %s "
            "AND (used.id IS NULL OR used.state = 'cancel') ORDER BY c.id LIMIT 1",
            (tuple(codes), order.id), log_exceptions=False)
        row = self.env.cr.fetchone()
        if row:
            self.browse(row[0]).write({"redeemed_order_id": order.id})

    # ------------------------------------------------------------------ printing
    @api.model
    def _action_print(self, orders):
        """The labels of `orders`, in their order, one each. Orders without a printable
        label never stop the others: a warning names them."""
        today = mapping.riyadh_date(fields.Datetime.now())
        by_order = {c.order_id.id: c
                    for c in self.sudo().search([("order_id", "in", orders.ids)])}
        coupons, left_out = self.sudo().browse(), []
        for order in orders:
            coupon = by_order.get(order.id, self.browse())
            problem = logic.print_problem(coupon.state, coupon.expiry,
                                          order.sudo()._rp_cancelled(), today)
            if problem:
                left_out.append("%s (%s)" % (order.name, problem))
            else:
                coupons |= coupon
        if not coupons:
            raise UserError(_("No repurchase label to print: %s.")
                            % (", ".join(left_out) or _("no Salla order here")))
        coupons.filtered(lambda c: not c.printed_at).write(
            {"printed_at": fields.Datetime.now()})
        # config=False: this label has no company layout to set up first.
        action = self.env.ref(REPORT_XMLID).report_action(coupons.ids, config=False)
        if not left_out:
            return action
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "warning",
                "sticky": True,
                "title": _("Orders without a repurchase label"),
                "message": _("%(n)s label(s) in the PDF. Not printed: %(orders)s.") % {
                    "n": len(coupons), "orders": ", ".join(left_out)},
                "next": action,
            },
        }

    @api.model
    def _label_assets(self):
        """{"logo": data URI, "fonts": [(CSS family, data URI)]}: read once per PDF. Each
        weight is its own family (Cairo400, 600, 700, 900), used with font-weight: normal."""
        with file_open(STATIC + "src/img/logo_wayakit.png", "rb") as f:
            assets = {"logo": _data_uri(f.read(), "image/png"), "fonts": []}
        for weight, name in LABEL_FONTS:
            try:
                with file_open(STATIC + "fonts/" + name, "rb") as f:
                    font = f.read()
            except FileNotFoundError:
                continue                     # the system font prints instead
            # The four files call themselves "Cairo" inside and wkhtmltopdf picks fonts by
            # that name: loaded together, every weight printed as one. Renamed in memory,
            # same length so that no offset of the file moves.
            font = font.replace("Cairo".encode("utf-16-be"),
                                ("Cai" + weight[:2]).encode("utf-16-be"))
            assets["fonts"].append(("Cairo" + weight, _data_uri(font, "font/ttf")))
        return assets

    def _label_data(self):
        """Everything one label prints. The template only reads this dict."""
        self.ensure_one()
        # Before sudo: the report's URL takes any id, and a code is worth money.
        self.check_access_rights("read")
        self.check_access_rule("read")
        coupon = self.sudo()
        # The report's URL skips the buttons: never on paper a code that does not work.
        problem = logic.print_problem(coupon.state, coupon.expiry,
                                      coupon.order_id._rp_cancelled(),
                                      mapping.riyadh_date(fields.Datetime.now()))
        if problem:
            raise UserError("%s: %s." % (coupon.order_id.name, problem))
        partner, category = coupon.partner_id, coupon.category_id
        name_ar, name_en = [logic.paper_name(mapping.first_name(n)) for n in logic.label_names(
            partner.name, partner.name_latin, has_arabic(partner.name),
            shared=partner == self._shared_guest())]
        copy = coupon.env["wk.repurchase.text"].search([], limit=1)
        percent = mapping.fmt_number(coupon.percent)
        shop_url = coupon.backend_id.review_shop_url
        data = {fname: copy[fname] or "" for fname in COPY_FIELDS}
        if name_ar:
            data["greeting_ar"] = logic.fill(copy.greeting_name_ar, name=name_ar)
        if name_en:
            data["greeting_en"] = logic.fill(copy.greeting_name_en, name=name_en)
        data.update({
            "phrase_ar": category.phrase_ar or "",
            "phrase_en": category.phrase_en or "",
            "percent": percent,
            "offer_en": logic.fill(copy.offer_en, percent=percent),
            "code": coupon.code,
            # Western digits in both languages, as in the approved design.
            "expiry_ar": logic.fill(copy.expiry_ar, date=format_date(
                coupon.expiry, "d MMMM", locale="ar_SA")),
            "expiry_en": logic.fill(copy.expiry_en, date=format_date(
                coupon.expiry, "d MMM", locale="en")),
            "order_name": coupon.order_id.name,
            "scene": _data_uri(base64.b64decode(category.drawing), "image/png")
            if category.drawing else "",
            "qr": _data_uri(self.env["ir.actions.report"].barcode(
                "QR", shop_url, width=300, height=300, quiet=0), "image/png")
            if shop_url else "",
        })
        return {key: logic.print_marks(value) for key, value in data.items()}
