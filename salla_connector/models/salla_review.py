"""Review rewards: a star review of a Salla order earns ONE coupon per order.

The coupon is created IN SALLA (POST /coupons); the coupon e-mail and WhatsApp go out
from Odoo. Replicates customization #2 (wayakit_customization rating_rating.py) for
Salla orders. The review invitation is NOT sent from here: it reuses the existing
Marketing Automation / WhatsApp automation, configured in the UI.

    webhook review.added -> salla.review.queue (INSERT + trigger, no API)
    cron "Salla: Review Rewards" -> backup poll, GET /reviews/{id}, the order,
        POST /coupons (attempted marker committed first), e-mail + WhatsApp
"""
import logging
import threading
from datetime import timedelta

from markupsafe import Markup

from odoo import api, fields, models, SUPERUSER_ID, _
from odoo.exceptions import AccessError, UserError, ValidationError

from . import mapping
from .salla_backend import PER_PAGE, SECRET_GROUP

_logger = logging.getLogger(__name__)

CRON_XMLID = "salla_connector.ir_cron_salla_review_rewards"
DEFAULT_MAIL_TEMPLATE = "salla_connector.mail_template_salla_review_coupon"
REVIEW_BATCH = 30             # reviews per cron run; the cron re-triggers itself when full
REVIEW_MAX_ATTEMPTS = 10      # Salla errors only; waiting for the order never counts
# Just under the 30 min interval, so the interval run picks a row up again.
REVIEW_RETRY_AFTER = timedelta(minutes=25)
# Backup poll: Salla drops a webhook after 3 retries (~15 min); 3 days back is a wide
# margin. Finished rows are kept well past that window: they are how the poll knows a
# review was already seen.
POLL_LOOKBACK = timedelta(days=3)
POLL_MAX_PAGES = 5
# "Queue Past Reviews" (backfill from Rewards From, e.g. the store launch): 200 pages x
# 60 = 12 000 reviews, far above the store's volume; a WARNING says so if ever reached.
BACKFILL_MAX_PAGES = 200
# Per-backend request left by the button for the cron (ir.config_parameter, value = when
# it was pressed). Not a salla_backend column: the cron that pages the API must never
# write the backend row (token refresh rules above salla_backend._set_token_cache).
BACKFILL_PARAM = "salla_connector.review_backfill_requested.%s"
# Results of a Done row closed only because of the Rewards From window: re-opened by the
# poll / backfill once Rewards From moves earlier and the review falls inside it.
# ALREADY_PROCESSED = a redelivered row of the same review, closed with no API call.
WINDOW_RESULTS = ("not rewarded: before rewards start", "not rewarded: Rewards From not set")
ALREADY_PROCESSED = "already processed"
DONE_ROWS_KEPT = timedelta(days=30)
# A coupon stored but never sent (the sending transaction crashed after the coupon was
# committed) is sent by a later run if this recent; older ones are left to a human.
RESEND_WINDOW = timedelta(days=7)
NOTE_PREFIX = "Salla review reward"
# Session-level Postgres advisory lock key of the review rewards run (any constant
# bigint no other code uses). See _cron_salla_review_rewards.
REVIEW_RUN_LOCK_KEY = 7254110917
# sale.order fields only the cron writes (check in SaleOrder.write); also the only
# column names _salla_review_write interpolates into its UPDATE.
REVIEW_ORDER_FIELDS = ("salla_review_id", "salla_review_coupon_code",
                       "salla_review_coupon_salla_id", "salla_review_coupon_expiry",
                       "salla_review_coupon_state", "salla_review_coupon_attempted",
                       "salla_review_coupon_sent_at", "salla_review_coupon_created_at",
                       "salla_review_coupon_percent")


def _error_text(error, code=""):
    """Short text for a row / note. _request's errors carry Salla's error body
    (truncated), never a token; `code` (a live coupon code Salla's 422 may echo) is
    masked."""
    detail = "%s" % (error.args[0] if getattr(error, "args", None) else type(error).__name__)
    if code:
        detail = detail.replace(code, "***")
    return detail[:250]


class SallaReviewQueue(models.Model):
    """Salla review ids waiting to be checked for a coupon.

    Same reason as salla.order.queue: Salla waits ~30 s per webhook and the reward makes
    2-3 API calls, so the webhook (and the backup poll) only insert here.

    Append-only, no unique key (a webhook never waits on the cron's row lock). Unlike
    the order queue, finished rows are KEPT as "done" for DONE_ROWS_KEPT: they tell the
    backup poll a review was already seen, and close a redelivered webhook of a finished
    review without an API call. Ids only, no customer data."""
    _name = "salla.review.queue"
    _description = "Salla Review Reward Queue"
    _order = "id desc"

    backend_id = fields.Many2one("salla.backend", required=True, ondelete="cascade",
                                 index=True)
    review_id = fields.Char(string="Salla Review ID", required=True, index=True)
    salla_order_id = fields.Char(
        string="Salla Order ID", readonly=True,
        help="From the webhook when it names one, else from the review once read.")
    sale_order_id = fields.Many2one("sale.order", string="Order", readonly=True,
                                    ondelete="set null")
    event = fields.Char(readonly=True, help="review.added (webhook), poll (backup poll), "
                                            "backfill (Queue Past Reviews) or manual.")
    state = fields.Selection(
        [("pending", "Pending"), ("done", "Done"), ("failed", "Failed")],
        default="pending", required=True, index=True,
        help="Pending: retried every ~25 min (order not imported yet, Salla errors). "
             "Done: rewarded, already rewarded, or not eligible (see Result). Failed: "
             "gave up; Retry puts it back (the order keeps its code, never a second "
             "coupon).")
    attempts = fields.Integer(readonly=True)
    last_try = fields.Datetime(readonly=True)
    last_error = fields.Char(string="Result", readonly=True)

    def action_retry(self):
        if not self.env.user.has_group("sales_team.group_sale_manager"):
            raise AccessError(_("Only a sales manager can retry Salla review rewards."))
        # Failed rows only: a "done" row re-run could only re-check a finished review.
        failed = self.filtered(lambda r: r.state == "failed")
        failed.write({"state": "pending", "attempts": 0, "last_try": False})
        if failed:
            self.env.ref(CRON_XMLID).sudo()._trigger()
        return True


class SallaBackend(models.Model):
    _inherit = "salla.backend"

    def _compute_review_queue_count(self):
        Queue = self.env["salla.review.queue"]
        for backend in self:
            backend.review_queue_count = Queue.search_count(
                [("backend_id", "=", backend.id), ("state", "!=", "done")])

    @api.constrains("review_reward_active", "review_coupon_percent", "review_coupon_days",
                    "review_shop_url", "review_rewards_from")
    def _check_review_reward_config(self):
        for backend in self.sudo():
            problems = mapping.review_config_problems(
                backend.review_reward_active, backend.review_coupon_percent,
                backend.review_coupon_days, backend.review_shop_url,
                backend.review_rewards_from)
            if problems:
                raise ValidationError("\n".join(problems))

    @api.constrains("review_coupon_wa_template_id")
    def _check_review_wa_template(self):
        """The admin sees a template Odoo cannot fill when choosing it, not later as a
        "skipped" line on every order. Send time checks it again (variables can change
        after this)."""
        for backend in self.sudo():
            template = backend.review_coupon_wa_template_id
            if not template:
                continue
            free = template.variable_ids.filtered(lambda v: v.field_type == "free_text")
            if template.model != "sale.order":
                raise ValidationError(_("The Coupon WhatsApp template must apply to Sale "
                                        "Order."))
            if free.filtered(lambda v: v.line_type != "body"):
                raise ValidationError(_(
                    "The Coupon WhatsApp template has free-text variables in its header or "
                    "button, which Odoo cannot fill: use a static button URL."))
            missing = mapping.wa_free_texts(
                free.mapped("name"), {1: "name", 2: "code"})[1]
            if missing:
                raise ValidationError(_(
                    "The Coupon WhatsApp template's body free-text variables may only be "
                    "{{1}} (first name) and {{2}} (coupon code); it also has %s.")
                    % ", ".join("{{%s}}" % i for i in missing))

    def _review_alert_users(self):
        """Who hears about review rewards that need a human: Review Alerts, else Notify
        on New Order (whose new-order notifications stay as they are)."""
        self.ensure_one()
        backend = self.sudo()
        return (backend.review_alert_user_ids or backend.notify_user_ids).filtered(
            lambda u: u.active and not u.share)

    def _review_mail_template(self):
        """The backend's coupon e-mail, else the module's (a column added by an upgrade
        cannot default to a record its data file has not loaded yet)."""
        self.ensure_one()
        return self.sudo().review_coupon_mail_template_id or self.env.ref(
            DEFAULT_MAIL_TEMPLATE, raise_if_not_found=False)

    # ------------------------------------------------------------------ cron
    # Transaction rules (above salla_backend._set_token_cache): nothing here writes the
    # salla_backend row, so a token refresh inside _request never meets our lock.
    @api.model
    def _cron_salla_review_rewards(self, limit=REVIEW_BATCH):
        """Backup poll, then the due queue rows, then coupons stored but never sent. One
        transaction per review (commit after each): a coupon Salla created stays
        recorded whatever happens to the next one.

        Private and superuser-only: run over RPC it would create coupons outside the
        ir.cron lock, next to the real cron (the only path meant to create them).

        Never two runs at once: ir.cron's row lock is released by the first commit of a
        "Run Manually" (method_direct_trigger), so a webhook _trigger could start a second
        run beside it, and two runs on the same review could both take the "first POST
        422 -> new code" branch: two coupons. A SESSION-level advisory lock (it survives
        the per-review commits and rollbacks, unlike a transaction lock) is taken here; a
        run that cannot get it returns at once and re-triggers the cron in 5 min.
        Released in `finally` (the pooled connection outlives the cursor); Postgres
        releases it too if the worker dies with its connection."""
        if not self.env.su:
            raise AccessError(_("The Salla review rewards run only as the scheduled action."))
        cr = self.env.cr
        cr.execute("SELECT pg_try_advisory_lock(%s)", (REVIEW_RUN_LOCK_KEY,))
        if not cr.fetchone()[0]:
            # Rows queued after the running batch was read would otherwise wait for the
            # 30 min interval: come back shortly instead.
            _logger.info("Salla review rewards: another run holds the lock, retrying in "
                         "5 min")
            self.env.ref(CRON_XMLID)._trigger(fields.Datetime.now() + timedelta(minutes=5))
            return
        try:
            if not getattr(threading.current_thread(), "testing", False):
                # Fresh snapshot now that we hold the lock: the transaction may have
                # started before the previous run's last commit (REPEATABLE READ) and must
                # not act on what that run already did.
                cr.commit()
            self._review_run(limit)
        finally:
            try:
                cr.execute("SELECT pg_advisory_unlock(%s)", (REVIEW_RUN_LOCK_KEY,),
                           log_exceptions=False)
            except Exception:
                # An aborted transaction refuses every statement: roll it back first.
                cr.rollback()
                cr.execute("SELECT pg_advisory_unlock(%s)", (REVIEW_RUN_LOCK_KEY,))

    @api.model
    def _review_run(self, limit=REVIEW_BATCH):
        """Body of _cron_salla_review_rewards, run under its advisory lock."""
        testing = getattr(threading.current_thread(), "testing", False)
        for backend in self.search([("active", "=", True),
                                    ("review_reward_active", "=", True)]):
            try:
                backend._review_backfill_if_requested(
                    commit=None if testing else self.env.cr.commit)
                if not testing:
                    self.env.cr.commit()
            except Exception:
                _logger.warning("Salla backend %s: review backfill failed, the request "
                                "stays for the next run", backend.name, exc_info=True)
                if testing:
                    raise
                self.env.cr.rollback()
            try:
                backend._review_poll()
                if not testing:
                    self.env.cr.commit()
            except Exception:
                _logger.warning("Salla backend %s: review backup poll failed", backend.name,
                                exc_info=True)
                if testing:
                    raise
                self.env.cr.rollback()
            gave_up = backend._review_process_queue(limit=limit, testing=testing) \
                .pop("_gave_up", [])
            if gave_up:
                try:
                    backend._review_alert_gave_up(gave_up, testing=testing)
                except Exception:
                    _logger.warning("Salla backend %s: give-up alert failed", backend.name,
                                    exc_info=True)
                    if testing:
                        raise
                    self.env.cr.rollback()
            backend._review_resend(testing=testing)
            try:
                backend._review_gc()
                if not testing:
                    self.env.cr.commit()
            except Exception:
                _logger.warning("Salla backend %s: review queue cleanup failed",
                                backend.name, exc_info=True)
                if testing:
                    raise
                self.env.cr.rollback()

    def _review_collect(self, since, max_pages):
        """GET /reviews?type=rating from `since` (naive UTC) -> {review id: order id} of
        the eligible-looking ratings inside the Rewards From window. Read-only on Salla.
        start_date is unverified: the listing also stops on a page older than `since`,
        and at `max_pages` (-> complete False)."""
        self.ensure_one()
        params = {"type": mapping.REVIEW_RATING_TYPE,
                  "start_date": mapping.riyadh_date(since).isoformat()}
        items, page, complete = [], 1, False
        for _i in range(max_pages):
            res = self._request("GET", "/reviews",
                                params=dict(params, page=page, per_page=PER_PAGE))
            batch = res.get("data") if isinstance(res, dict) else None
            if not isinstance(batch, list) or not batch:
                complete = True
                break
            items += [i for i in batch if isinstance(i, dict)]
            if mapping.review_page_is_old(batch, since):
                complete = True
                break
            page = mapping.next_page(res.get("pagination"))
            if not page:
                complete = True
                break
        candidates = {}
        for item in items:
            review = mapping.parse_review(item)
            if not mapping.review_decision(review)[0]:
                continue
            if review["created_at"] and review["created_at"] < since:
                continue
            # Older than Rewards From: never queued (a webhook row of one is closed
            # "before rewards start" by _review_reward_one).
            if not mapping.review_reward_window(review["created_at"],
                                                self.review_rewards_from)[0]:
                continue
            candidates[review["id"]] = review["order_id"]
        return candidates, complete

    def _review_enqueue_unseen(self, candidates, event):
        """Queue the candidate review ids never seen, and re-open the ones closed only
        because of the Rewards From window. -> (new ids, re-opened ids). Safe to repeat.

        Never seen = no queue row of this backend (any state) and no order rewarded by
        it. Re-opened = every row of the review is Done with a WINDOW_RESULTS result (or
        "already processed", its redeliveries), at least one of them a WINDOW_RESULTS,
        and no order rewarded by it: the candidates are inside the CURRENT window, so
        Rewards From was moved earlier since. Its Done rows are replaced by ONE fresh row
        (not set back to pending): a fresh create_date restarts the 7-day wait for the
        order and the 30-day cleanup, and the event says who re-opened it. Every other
        rule applies again when processed. No cron trigger: the cron calling this
        processes the queue right after."""
        self.ensure_one()
        if not candidates:
            return [], []
        rows = self.env["salla.review.queue"].search(
            [("backend_id", "=", self.id), ("review_id", "in", list(candidates))])
        rewarded = set(self.env["sale.order"].search(
            [("salla_review_id", "in", list(candidates))]).mapped("salla_review_id"))
        by_review = {}
        for row in rows:
            by_review.setdefault(row.review_id, []).append(row)
        new, reopened, reopen_rows = [], [], self.env["salla.review.queue"]
        for review_id in candidates:
            if review_id in rewarded:
                continue
            review_rows = by_review.get(review_id)
            if not review_rows:
                new.append(review_id)
                continue
            results = [r.last_error or "" for r in review_rows]
            if all(r.state == "done" for r in review_rows) \
                    and all(res in WINDOW_RESULTS or res == ALREADY_PROCESSED
                            for res in results) \
                    and any(res in WINDOW_RESULTS for res in results):
                reopened.append(review_id)
                for row in review_rows:
                    reopen_rows |= row
        reopen_rows.unlink()
        for review_id in new + reopened:
            self._enqueue_review(review_id, event, order_id=candidates[review_id],
                                 trigger=False)
        return new, reopened

    def _review_poll(self):
        """Backup poll: the last POLL_LOOKBACK of ratings (Salla drops a webhook after 3
        retries)."""
        self.ensure_one()
        candidates, _complete = self._review_collect(
            fields.Datetime.now() - POLL_LOOKBACK, POLL_MAX_PAGES)
        new, reopened = self._review_enqueue_unseen(candidates, "poll")
        if new or reopened:
            _logger.info("Salla backend %s: review poll queued %s new + %s re-opened "
                         "review(s)", self.name, len(new), len(reopened))
        return len(new) + len(reopened)

    def _review_backfill_if_requested(self, commit=None):
        """"Queue Past Reviews": every rating since Rewards From, all pages (bounded by
        BACKFILL_MAX_PAGES), queued as "backfill" if never seen. Runs in the cron, under
        its advisory lock, because the paging calls the API (never in the button's
        request, and never with a write on salla_backend). Safe to press twice: only
        unseen ids are queued.

        The request is cleared after the run unless the button was pressed again
        meanwhile (then the next run pages once more). It is cleared even when the page
        cap cut the listing (WARNING): a cap hit every run must not page 200 pages every
        30 minutes. On an error it stays and the next run retries."""
        self.ensure_one()
        key = BACKFILL_PARAM % self.id
        requested = self.env["ir.config_parameter"].sudo().get_param(key)
        if not requested:
            return 0
        if not self.review_rewards_from:
            self._review_backfill_clear(key, requested)
            return 0
        candidates, complete = self._review_collect(self.review_rewards_from,
                                                    BACKFILL_MAX_PAGES)
        new, reopened = self._review_enqueue_unseen(candidates, "backfill")
        if not complete:
            _logger.warning("Salla backend %s: review backfill stopped at the %s-page cap; "
                            "older reviews since Rewards From were not listed", self.name,
                            BACKFILL_MAX_PAGES)
        _logger.info("Salla backend %s: review backfill since %s queued %s new + %s "
                     "re-opened of %s eligible review(s)", self.name,
                     self.review_rewards_from, len(new), len(reopened), len(candidates))
        if commit:
            # The queued rows are kept whatever the clearing below meets.
            commit()
        self._review_backfill_clear(key, requested)
        return len(new) + len(reopened)

    def _review_backfill_clear(self, key, requested):
        """Delete the request only if it still holds the value this run read. By SQL in
        the snapshot that follows the caller's commit: get_param is ormcached (it would
        always answer the old value), and deleting through the ORM a row the button
        updated meanwhile raises a serialization error that rolled back the whole
        backfill. A re-press changed the value: no row matches, the request stays, the
        next run pages again."""
        self.env.cr.execute("DELETE FROM ir_config_parameter WHERE key = %s AND value = %s",
                            (key, requested))
        self.env.registry.clear_cache()

    def _review_process_queue(self, limit=REVIEW_BATCH, testing=False):
        """Process up to `limit` due REVIEWS (rows grouped by review id), each in its own
        transaction."""
        self.ensure_one()
        Queue = self.env["salla.review.queue"]
        now = fields.Datetime.now()
        rows = Queue.search([
            ("backend_id", "=", self.id), ("state", "=", "pending"),
            "|", ("last_try", "=", False), ("last_try", "<", now - REVIEW_RETRY_AFTER)],
            order="last_try asc nulls first, id", limit=limit * 5)
        groups = {}
        for row in rows:
            if row.review_id in groups or len(groups) < limit:
                groups.setdefault(row.review_id, [])
                groups[row.review_id].append(row.id)
        if not groups:
            return {}
        # A redelivered webhook of a review already finished: closed without an API call.
        done = set(Queue.search([("backend_id", "=", self.id), ("state", "=", "done"),
                                 ("review_id", "in", list(groups))]).mapped("review_id"))
        counters, gave_up = {}, []
        for review_id, row_ids in groups.items():
            try:
                if review_id in done:
                    result = ("done", ALREADY_PROCESSED, None, "")
                else:
                    result = self._review_reward_one(
                        review_id, commit=None if testing else self.env.cr.commit)
                if self._review_bookkeeping(Queue.browse(row_ids), *result):
                    gave_up.append(review_id)
                if not testing:
                    self.env.cr.commit()
                outcome = result[0]
            except Exception:
                _logger.warning("Salla review %s: processing failed, retried next run",
                                review_id, exc_info=True)
                if testing:
                    raise
                self.env.cr.rollback()
                outcome = "rolled_back"
                try:
                    # Count the attempt anyway: a crash that repeats must still give up
                    # after REVIEW_MAX_ATTEMPTS instead of running on every trigger.
                    if self._review_bookkeeping(Queue.browse(row_ids), "error",
                                                "processing crashed (see the server log)",
                                                None, ""):
                        gave_up.append(review_id)
                    self.env.cr.commit()
                except Exception:
                    self.env.cr.rollback()
            counters[outcome] = counters.get(outcome, 0) + 1
        if len(groups) == limit:
            self.env.ref(CRON_XMLID).sudo()._trigger()
        _logger.info("Salla backend %s: review rewards -> %s", self.name, counters)
        counters["_gave_up"] = gave_up
        return counters

    def _review_reward_one(self, review_id, commit=None):
        """One review. -> (outcome, detail, sale.order or None, salla order id)

        outcome: "done" (terminal: rewarded, already rewarded, not eligible) | "wait"
        (order not in Odoo yet / still a quotation) | "error" (retry, counts an attempt)
        | "failed" (Salla refused the coupon, a human must look). GET /reviews/{id} is
        the only source of truth: the webhook body is never trusted."""
        self.ensure_one()
        try:
            res = self._request("GET", "/reviews/%s" % review_id)
        except Exception as e:
            if getattr(e, "http_status", None) == 404:
                return "done", "review not found in Salla (deleted?)", None, ""
            return "error", _error_text(e), None, ""
        review = mapping.parse_review(res)
        eligible, reason = mapping.review_decision(review)
        order_id = review["order_id"] if review else ""
        if not eligible:
            return "done", "not eligible: %s" % reason, None, order_id
        order = self.env["sale.order"].with_context(active_test=False).search(
            [("salla_order_id", "=", order_id), ("salla_backend_id", "=", self.id)], limit=1)
        in_window, reason = mapping.review_reward_window(review["created_at"],
                                                         self.review_rewards_from)
        # An order whose coupon POST was already attempted is finished whatever Rewards
        # From says now: its coupon may exist in Salla (answer lost) and must still be
        # adopted and sent, never left "pending" forever.
        if not in_window and not (order and order.salla_review_coupon_attempted):
            return "done", "not rewarded: %s" % reason, order or None, order_id
        if not order:
            return "wait", "order %s not in Odoo yet" % order_id, None, order_id
        decision = mapping.review_order_decision(order.state, order.salla_status)
        if decision == "never":
            return "done", "order cancelled: no reward", order, order_id
        if decision == "wait":
            return "wait", "order %s is not confirmed yet" % order.name, order, order_id
        outcome, detail = order._salla_review_reward(review, commit=commit)
        return {"created": "done", "adopted": "done", "already": "done",
                "uncertain": "error", "failed": "failed"}[outcome], detail, order, order_id

    def _review_bookkeeping(self, group, outcome, detail, order, order_id):
        """Write the result on the review's rows: the oldest is kept, duplicates go.
        -> True when the review just gave up with no order known (nobody would hear of
        it otherwise: the caller logs and alerts a digest)."""
        group = group.exists()
        if not group:
            return False
        now = fields.Datetime.now()
        keep = group.sorted("id")[0]
        attempts = max(group.mapped("attempts") or [0])
        vals = {"last_try": now, "last_error": (detail or outcome)[:250]}
        if order_id:
            vals["salla_order_id"] = order_id
        if order:
            vals["sale_order_id"] = order.id
        if outcome in ("done", "failed"):
            vals["state"] = outcome
        elif outcome == "wait":
            if mapping.review_wait_expired(min(group.mapped("create_date")), now):
                vals["state"] = "failed"
                vals["last_error"] = ("gave up after %s days: %s" % (
                    mapping.REVIEW_ORDER_WAIT_DAYS, detail))[:250]
                if order:
                    # Known order never confirmed (total mismatch, bank transfer kept as
                    # a quotation...): the customer would silently get no coupon.
                    order._salla_review_wait_alert(mapping.REVIEW_ORDER_WAIT_DAYS)
        else:
            vals["attempts"] = attempts + 1
            if vals["attempts"] >= REVIEW_MAX_ATTEMPTS:
                vals["state"] = "failed"
                if order:
                    order._salla_review_give_up(detail)
        (group - keep).unlink()
        keep.write(vals)
        if vals.get("state") == "failed" and not order:
            _logger.warning("Salla backend %s: review %s gave up with no order in Odoo: %s",
                            self.name, keep.review_id, vals["last_error"])
            return True
        return False

    def _review_alert_gave_up(self, review_ids, testing=False):
        """One Discuss message per notify user and run, listing the reviews that gave up
        with no order (ids only, no customer data). A failed alert never stops the run."""
        self.ensure_one()
        users = self._review_alert_users()
        if not users:
            _logger.warning("Salla backend %s: no Review Alerts / Notify on New Order users, "
                            "nobody alerted about %s review(s) that gave up", self.name,
                            len(review_ids))
            return
        body = Markup("<p>%s</p>") % (_(
            "%(p)s (%(b)s): %(n)s Salla review(s) gave up without a coupon because their "
            "order was never found in Odoo or Salla kept failing: %(ids)s. See Sales > "
            "Configuration > Salla Review Queue (filter Failed); Retry once the cause is "
            "fixed.") % {"p": NOTE_PREFIX, "b": self.name, "n": len(review_ids),
                         "ids": ", ".join(review_ids[:50])})
        Channel = self.env["discuss.channel"].with_user(SUPERUSER_ID)
        for user in users:
            try:
                with self.env.cr.savepoint():
                    Channel.channel_get([user.partner_id.id]).message_post(
                        body=body, message_type="comment", subtype_xmlid="mail.mt_comment")
            except Exception:
                _logger.warning("Salla backend %s: give-up alert to user %s not sent",
                                self.name, user.id, exc_info=True)
        if not testing:
            self.env.cr.commit()

    def _review_resend(self, testing=False):
        """Coupons stored but never sent: the sending transaction crashed after the
        coupon was committed. Sent once more, one transaction each. The 5 min margin
        leaves alone a coupon whose sending is still running in this same cron."""
        self.ensure_one()
        now = fields.Datetime.now()
        orders = self.env["sale.order"].search([
            ("salla_backend_id", "=", self.id), ("salla_review_coupon_state", "=", "created"),
            ("salla_review_coupon_sent_at", "=", False),
            # When the coupon was stored, not write_date: any other write on the order
            # (status webhook, invoice) would move write_date in or out of the window.
            ("salla_review_coupon_created_at", "<", now - timedelta(minutes=5)),
            ("salla_review_coupon_created_at", ">=", now - RESEND_WINDOW)],
            limit=REVIEW_BATCH)
        for order_id in orders.ids:
            try:
                self.env["sale.order"].browse(order_id)._salla_review_send_coupon(
                    commit=None if testing else self.env.cr.commit, resent=True)
                if not testing:
                    self.env.cr.commit()
            except Exception:
                _logger.warning("Salla order %s: review coupon resend failed", order_id,
                                exc_info=True)
                if testing:
                    raise
                self.env.cr.rollback()

    def _review_gc(self):
        self.ensure_one()
        self.env["salla.review.queue"].search([
            ("backend_id", "=", self.id), ("state", "=", "done"),
            ("create_date", "<", fields.Datetime.now() - DONE_ROWS_KEPT)]).unlink()

    # ------------------------------------------------------------------ actions
    def action_view_review_queue(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Salla Review Queue"),
            "res_model": "salla.review.queue",
            "view_mode": "tree,form",
            "domain": [("backend_id", "=", self.id)],
            "context": {"default_backend_id": self.id, "search_default_not_done": 1},
        }

    def action_queue_past_reviews(self):
        """Ask the cron to queue every review since Rewards From (the backup poll only
        looks 3 days back). Only records the request and wakes the cron: the API paging
        runs there, under its lock, so this click never calls Salla nor races a run."""
        self.ensure_one()
        if not self.env.user.has_group(SECRET_GROUP):
            raise AccessError(_("Only an administrator can queue past Salla reviews."))
        backend = self.sudo()
        if not backend.review_reward_active or not backend.review_rewards_from:
            raise UserError(_("Turn Review Rewards on and set Rewards From first: only "
                              "reviews from that moment are queued."))
        self.env["ir.config_parameter"].sudo().set_param(
            BACKFILL_PARAM % self.id, fields.Datetime.to_string(fields.Datetime.now()))
        self.env.ref(CRON_XMLID).sudo()._trigger()
        since = fields.Datetime.context_timestamp(self, backend.review_rewards_from)
        return self._notify(_(
            "Past reviews since %s will be queued by the next Review Rewards run (a minute "
            "or two). Reviews already queued or rewarded are skipped, so pressing it again "
            "is harmless. Follow it in the Review Queue.") % since.strftime("%Y-%m-%d %H:%M"))

    def action_run_review_rewards(self):
        """Wake the cron instead of running here: the cron is the only path that creates
        coupons, so a click can never race it into a second coupon for an order."""
        self.ensure_one()
        if not self.env.user.has_group(SECRET_GROUP):
            raise AccessError(_("Only an administrator can run the Salla review rewards."))
        self.env.ref(CRON_XMLID).sudo()._trigger()
        return self._notify(_("Review rewards queued: they run within a minute or two. "
                              "See the review queue and the orders' chatter."))


class SaleOrder(models.Model):
    _inherit = "sale.order"

    salla_review_id = fields.Char(
        string="Rewarded Salla Review", readonly=True, copy=False, index="btree_not_null",
        help="The Salla review that earned this order its coupon.")
    salla_review_coupon_code = fields.Char(string="Review Coupon Code", readonly=True,
                                           copy=False)
    salla_review_coupon_salla_id = fields.Char(string="Review Coupon Salla ID",
                                               readonly=True, copy=False)
    salla_review_coupon_expiry = fields.Date(string="Review Coupon Expiry", readonly=True,
                                             copy=False)
    salla_review_coupon_state = fields.Selection(
        [("pending", "Pending"), ("created", "Created"), ("failed", "Failed")],
        string="Review Coupon", readonly=True, copy=False,
        help="Pending: the POST to Salla is in flight or its answer was lost; the next "
             "run looks the code up in Salla first. Created: the coupon exists in Salla. "
             "Failed: Salla refused it and the notify users were alerted; Retry on the "
             "review queue row tries again with the same code.")
    salla_review_coupon_attempted = fields.Boolean(
        string="Review Coupon POST Attempted", readonly=True, copy=False,
        help="Committed with the code BEFORE the first POST /coupons. From then on the "
             "order only uses that code: a retry looks it up in Salla first, and Salla "
             "refuses a second coupon with the same code. Never cleared.")
    salla_review_coupon_sent_at = fields.Datetime(
        string="Review Coupon Sent", readonly=True, copy=False,
        help="When the coupon e-mail / WhatsApp went out (set even if a channel failed, "
             "see the chatter).")
    salla_review_coupon_created_at = fields.Datetime(
        string="Review Coupon Stored", readonly=True, copy=False,
        help="When Odoo recorded the coupon (created or found in Salla). A coupon never "
             "sent is re-sent by the cron for 7 days from this.")
    salla_review_coupon_percent = fields.Float(
        string="Review Coupon %", readonly=True, copy=False,
        help="The percentage the coupon really gives (Salla's answer, else what was "
             "sent): the e-mail shows this, not the backend's current setting.")

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self._salla_review_check_write(vals)
        return super().create(vals_list)

    def write(self, vals):
        self._salla_review_check_write(vals)
        return super().write(vals)

    def _salla_review_check_write(self, vals):
        """readonly= is UI-only: over RPC a sales user could clear the state / marker /
        code of a rewarded order and Retry its row into a SECOND coupon, or point the
        code at another store coupon to have it "adopted" and e-mailed. Only the cron
        (superuser) writes these fields."""
        if not self.env.su and any(f in vals for f in REVIEW_ORDER_FIELDS):
            raise AccessError(_("The Salla review coupon fields are written only by the "
                                "Salla review rewards cron."))

    def _salla_review_write(self, vals):
        """Write review fields that carry the coupon code by SQL, log_exceptions=False:
        a failed ORM UPDATE (e.g. a serialization error against another Salla cron on
        the same order) is logged by Odoo as "bad query" WITH the values, i.e. a live
        code. Same reason as the token writes (salla_backend._update_token_row).
        write_date / write_uid are kept current for audit."""
        self.ensure_one()
        cols = [c for c in REVIEW_ORDER_FIELDS if c in vals]   # names from the tuple only
        if not cols:
            return
        self.flush_recordset()
        assignments = ", ".join("%s = %%s" % c for c in cols)
        self.env.cr.execute(
            "UPDATE sale_order SET %s, write_uid = %%s, write_date = (now() at time zone "
            "'UTC') WHERE id = %%s" % assignments,
            [vals[c] if vals[c] not in (False, "") else None for c in cols]
            + [self.env.uid, self.id], log_exceptions=False)
        self.invalidate_recordset(cols + ["write_uid", "write_date"])

    # ------------------------------------------------------------- coupon
    def _salla_review_reward(self, review, commit=None):
        """Create the order's single coupon in Salla. -> (outcome, detail)

        outcome: "created" | "adopted" (a lost earlier POST found in Salla) | "already"
        | "uncertain" (no answer / 5xx: retried, lookup first) | "failed" (refused).

        Anti-duplicate as in the invoice upload (account_move.py): code + attempted
        marker are committed (`commit` = the cron's per-review transaction) right before
        the first POST, and afterwards the order only ever uses that code. The cron's own
        cursor, not a second one: a second cursor writing this row would make the cron's
        later write on it fail with a serialization error (REPEATABLE READ)."""
        self.ensure_one()
        order = self.sudo()
        backend = order.salla_backend_id.sudo()
        if order.salla_review_coupon_state == "created":
            return "already", _("order already has its coupon")
        code = order.salla_review_coupon_code
        reattempt = bool(order.salla_review_coupon_attempted and code)
        # The percent goes with the code: stored before the first POST, reused by every
        # retry and adoption, so a later change of the backend's % never reaches a coupon
        # already in flight (nor its e-mail).
        percent = (reattempt and order.salla_review_coupon_percent) \
            or backend.review_coupon_percent
        try:
            if reattempt:
                listed = backend._request("GET", "/coupons", params={"keyword": code})
                found = mapping.find_coupon(listed, code)
                if found:
                    items = listed.get("data") if isinstance(listed, dict) else listed
                    item = next((i for i in (items if isinstance(items, list) else [items])
                                 if isinstance(i, dict) and mapping.clean_id(i.get("id"))
                                 == found["id"]), {})
                    found["amount"] = mapping.coupon_amount(item)
                    order._salla_review_store(found, code, review, adopted=True, commit=commit)
                    return "adopted", _("coupon found in Salla (earlier answer lost)")
            else:
                code = mapping.new_coupon_code()
                order._salla_review_write({"salla_review_coupon_code": code,
                                           "salla_review_coupon_attempted": True,
                                           "salla_review_coupon_state": "pending",
                                           "salla_review_coupon_percent": percent,
                                           "salla_review_id": review["id"]})
                if commit:
                    commit()
            today = mapping.riyadh_date(fields.Datetime.now())
            review_date = mapping.riyadh_date(review["created_at"]) \
                if review.get("created_at") else None
            start, expiry = mapping.coupon_dates(today, review_date, backend.review_coupon_days)
            payload = mapping.coupon_payload(code, percent, start, expiry)
            try:
                res = backend._request("POST", "/coupons", payload=payload, idempotent=False)
            except UserError as e:
                if not mapping.is_coupon_code_conflict(getattr(e, "http_status", None),
                                                       str(e)):
                    raise
                if reattempt:
                    # Our own earlier POST most likely went through but the lookup does
                    # not show it: never guess, a human checks Salla.
                    return order._salla_review_failed(_(
                        "Salla says the code %s already exists but the lookup does not "
                        "find it. Check the coupons in Salla before retrying.") % code)
                # First POST: a real collision with a coupon that is not ours. Salla
                # refused it (422), so nothing was created: one new code, committed
                # before its POST like the first.
                code = mapping.new_coupon_code()
                payload["code"] = code
                order._salla_review_write({"salla_review_coupon_code": code})
                if commit:
                    commit()
                res = backend._request("POST", "/coupons", payload=payload, idempotent=False)
            result = mapping.coupon_result(res)
            if not result["id"]:
                # Accepted without a readable id: the next run adopts it by code.
                raise UserError(_("Salla answered without a coupon id"))
            result["expiry"] = result["expiry"] or expiry
            result["amount"] = mapping.coupon_amount(res) or payload["amount"]
        except Exception as e:
            if mapping.is_permanent_error(getattr(e, "http_status", None)):
                return order._salla_review_failed(_error_text(e, code))
            _logger.warning("Salla order %s: review coupon not confirmed (%s), looked up "
                            "next run", order.name, type(e).__name__,
                            exc_info=not isinstance(e, UserError))
            return "uncertain", _error_text(e, code)
        order._salla_review_store(result, code, review, adopted=False, commit=commit)
        return "created", _("coupon created in Salla")

    def _salla_review_store(self, result, code, review, adopted, commit=None):
        """Record the coupon and commit it (it exists in Salla now), then send it."""
        self.ensure_one()
        self._salla_review_write({
            "salla_review_coupon_code": result.get("code") or code,
            "salla_review_coupon_salla_id": result["id"],
            "salla_review_coupon_expiry": result.get("expiry") or False,
            "salla_review_coupon_state": "created",
            "salla_review_coupon_attempted": True,
            "salla_review_coupon_created_at": fields.Datetime.now(),
            # Salla's answer, else the percent stored before the POST; the backend's
            # current setting only for an order that never stored one.
            "salla_review_coupon_percent": result.get("amount")
            or self.salla_review_coupon_percent
            or self.salla_backend_id.sudo().review_coupon_percent,
            "salla_review_id": self.salla_review_id or review["id"]})
        if commit:
            commit()
        # Never the code in the server log: it is a live discount until used.
        _logger.info("Salla order %s: review coupon %s in Salla (Salla id %s), review %s",
                     self.name, "adopted" if adopted else "created", result["id"],
                     review["id"])
        self._salla_review_send_coupon(adopted=adopted, commit=commit)

    def _salla_review_failed(self, detail):
        """Salla refused the coupon: state failed + one alert to the notify users."""
        self.ensure_one()
        first = self.salla_review_coupon_state != "failed"
        self.write({"salla_review_coupon_state": "failed"})
        if first:
            body = Markup("<p>%s</p>") % (_(
                "%(p)s: the customer reviewed this order but the coupon could not be "
                "created in Salla: %(d)s. Fix the cause, then use Retry on the review's "
                "row in Sales > Configuration > Salla Review Queue (same code, never a "
                "second coupon).") % {"p": NOTE_PREFIX, "d": detail})
            self._salla_review_notify(body)
        # No detail here: it may name the coupon code (chatter only, never the log).
        _logger.warning("Salla order %s: review coupon refused by Salla, see the order's "
                        "chatter", self.name)
        return "failed", detail

    def _salla_review_wait_alert(self, days):
        """A review of this order waited `days` for it to be confirmed and gave up."""
        self.ensure_one()
        body = Markup("<p>%s</p>") % (_(
            "%(p)s: the customer reviewed this order but it was not confirmed within %(d)s "
            "days, so no coupon was created. Once it is confirmed, use Retry on the "
            "review's row in Sales > Configuration > Salla Review Queue.") % {
            "p": NOTE_PREFIX, "d": days})
        self._salla_review_notify(body)

    def _salla_review_notify(self, body):
        """Internal note on the order pinging the backend's Review Alerts users (Notify
        on New Order when empty): _salla_alert would always ping the new-order users.
        Never raises."""
        self.ensure_one()
        users = self.salla_backend_id._review_alert_users()
        try:
            with self.env.cr.savepoint():
                self.message_post(body=body, partner_ids=users.partner_id.ids,
                                  subtype_xmlid="mail.mt_note")
        except Exception:
            _logger.warning("Salla order %s: review alert not posted", self.name,
                            exc_info=True)

    def _salla_review_give_up(self, detail):
        """The queue ran out of retries on an unconfirmed coupon."""
        self.ensure_one()
        if self.salla_review_coupon_state != "created":
            self._salla_review_failed(_("no confirmed answer from Salla after repeated "
                                        "tries: %s") % detail)

    # ------------------------------------------------------------- sending
    def _salla_review_send_coupon(self, adopted=False, commit=None, resent=False):
        """Coupon e-mail, sent_at, commit, THEN the WhatsApp, then the chatter note and a
        second commit. The WhatsApp is at-most-once:

        - the e-mail is only queued (force_send=False) and sent_at is written right
          after; `commit` (the cron's) makes both durable before anything leaves Odoo;
        - if that sent_at write fails (e.g. a serialization error against another Salla
          cron or a user saving the same order), nothing has gone out yet: the queued
          mail rolls back with it and the resend sweep retries cleanly. This is the only
          way this method raises;
        - the WhatsApp composer sends at once, so it runs only after that commit. A
          worker killed between the two leaves the customer with the e-mail and no
          WhatsApp: accepted, better than a duplicate;
        - the second commit keeps the WhatsApp record and the note even if the queue
          bookkeeping that follows fails."""
        self.ensure_one()
        backend = self.salla_backend_id.sudo()
        mail_note = self._salla_review_send_mail(backend._review_mail_template())
        self._salla_review_write({"salla_review_coupon_sent_at": fields.Datetime.now()})
        if commit:
            commit()
        notes = [mail_note, self._salla_review_send_whatsapp(
            backend.review_coupon_wa_template_id,
            {1: mapping.first_name(self.partner_id.name), 2: self.salla_review_coupon_code})]
        values = {"p": NOTE_PREFIX, "pc": self._salla_review_percent(),
                  "id": self.salla_review_coupon_salla_id,
                  "exp": mapping.fmt_date(self.salla_review_coupon_expiry) or "?"}
        if resent:
            # The resend sweep does not know whether the coupon was created or found:
            # neutral wording rather than a guess.
            head = _("%(p)s: %(pc)s%% coupon (Salla id %(id)s, valid until %(exp)s, single "
                     "use) re-sent: the first sending did not complete.") % values
        else:
            values["how"] = _("found") if adopted else _("created")
            head = _("%(p)s: %(pc)s%% coupon %(how)s in Salla (Salla id %(id)s), valid "
                     "until %(exp)s, single use.") % values
        body = Markup("<p>%s</p><ul>%s</ul>") % (
            head, Markup("").join(Markup("<li>%s</li>") % line for line in notes))
        try:
            with self.env.cr.savepoint():
                self.message_post(body=body, subtype_xmlid="mail.mt_note")
        except Exception:
            _logger.warning("Salla order %s: review note not posted", self.name,
                            exc_info=True)
        if commit:
            commit()

    def _salla_review_send_mail(self, template):
        if not template:
            return _("E-mail: skipped, no template.")
        if not self.partner_id.email:
            return _("E-mail: skipped, the customer has no e-mail.")
        try:
            with self.env.cr.savepoint():
                # email_layout_xmlid=False: the template is the whole branded e-mail, no
                # grey Odoo frame (#2 trap 2.4.4). force_send=False: the mail queue cron
                # sends it, outside this transaction.
                template.sudo().send_mail(self.id, force_send=False, email_layout_xmlid=False)
        except Exception as e:
            _logger.warning("Salla order %s: review e-mail not queued", self.name,
                            exc_info=True)
            return _("E-mail: failed (%s).") % type(e).__name__
        return _("E-mail: queued (%s).") % template.name

    def _salla_review_phone(self):
        """The customer's first number WhatsApp's own formatter accepts, "" if none."""
        for number in (self.partner_id.mobile, self.partner_id.phone):
            if number and self._whatsapp_phone_format(number=number,
                                                      raise_on_format_error=False):
                return number
        return ""

    def _salla_review_send_whatsapp(self, template, values):
        template = template.sudo() if template else template
        if not template:
            return _("WhatsApp: skipped, no template set on the Salla backend.")
        if template.model != self._name or template.status != "approved":
            return _("WhatsApp: skipped, template %s is not an approved Sale Order "
                     "template.") % template.name
        free = template.variable_ids.filtered(lambda v: v.field_type == "free_text")
        other = free.filtered(lambda v: v.line_type != "body")
        if other:
            # Header / button free texts would go out with their demo value: Odoo only
            # fills the body ({{1}} name, {{2}} code). The coupon template's button must
            # be a static URL.
            return _("WhatsApp: skipped, template %(t)s has header/button free-text "
                     "variable(s) Odoo cannot fill (%(v)s); use a static button URL.") % {
                "t": template.name, "v": ", ".join(other.mapped("display_name"))}
        body_vars = free.filtered(lambda v: v.line_type == "body")
        texts, missing = mapping.wa_free_texts(body_vars.mapped("name"), values)
        if missing:
            # Its demo value would reach the customer.
            return _("WhatsApp: skipped, template %(t)s has free-text variable(s) %(v)s "
                     "Odoo cannot fill (only {{1}} first name and {{2}} code).") % {
                "t": template.name, "v": ", ".join("{{%s}}" % i for i in missing)}
        phone = self._salla_review_phone()
        if not phone:
            return _("WhatsApp: skipped, the customer has no usable phone number.")
        try:
            with self.env.cr.savepoint():
                # Savepoint, not just the except: a failed composer compute stays pending
                # and blows up at flush, far from here (#2 whatsapp_send.py).
                composer = self.env["whatsapp.composer"].sudo().with_context(
                    active_model=self._name, active_ids=self.ids).create(dict(
                        {"free_text_%d" % (i + 1): v for i, v in enumerate(texts)},
                        wa_template_id=template.id, phone=phone))
                messages = composer._send_whatsapp_template()
        except Exception as e:
            _logger.warning("Salla order %s: review WhatsApp not sent", self.name,
                            exc_info=True)
            return _("WhatsApp: failed (%s).") % type(e).__name__
        failed = messages.filtered(lambda m: m.state == "error")
        if failed:
            return _("WhatsApp: failed (%s).") % (failed[0].failure_type or "error")
        return _("WhatsApp: sent (%s).") % template.name

    # ------------------------------------------------------------- template helpers
    def _salla_review_percent(self, arabic=False):
        """The coupon's real percentage (stored with it), the backend's only before."""
        self.ensure_one()
        value = mapping.fmt_number(self.salla_review_coupon_percent
                                   or self.salla_backend_id.sudo().review_coupon_percent)
        return mapping.arabic_digits(value) if arabic else value

    def _salla_review_days(self, arabic=False):
        """Days the coupon is still valid when the message is rendered (from today, or
        the day Odoo stored it if later, to its expiry; Riyadh dates): a coupon re-sent
        days later says what is left. The backend's setting if unknown."""
        self.ensure_one()
        days = None
        if self.salla_review_coupon_created_at:
            start = max(mapping.riyadh_date(self.salla_review_coupon_created_at),
                        mapping.riyadh_date(fields.Datetime.now()))
            days = mapping.coupon_days(start, self.salla_review_coupon_expiry)
        value = mapping.fmt_number(days or self.salla_backend_id.sudo().review_coupon_days)
        return mapping.arabic_digits(value) if arabic else value

    def _salla_review_expiry(self, arabic=False):
        self.ensure_one()
        return mapping.fmt_date(self.salla_review_coupon_expiry, arabic=arabic)

    def _salla_review_shop_url(self):
        self.ensure_one()
        return self.salla_backend_id.sudo().review_shop_url or "#"
