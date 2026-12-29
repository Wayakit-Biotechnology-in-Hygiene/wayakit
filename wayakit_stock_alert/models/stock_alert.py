import logging
from collections import defaultdict
from datetime import timedelta

from odoo import _, api, fields, models, tools

from . import logic

_logger = logging.getLogger(__name__)

TEST_EMAIL_PARAM = "wayakit_stock_alert.test_email"
ACTIVITY_TYPE = "mail.mail_activity_data_todo"


class WkStockAlert(models.Model):
    _name = "wk.stock.alert"
    _description = "Low Stock Alert"
    _inherit = ["mail.thread", "mail.activity.mixin"]

    name = fields.Char(required=True)
    company_id = fields.Many2one("res.company", required=True, readonly=True)
    warehouse_id = fields.Many2one(
        "stock.warehouse", required=True, domain="[('company_id', '=', company_id)]",
        help="On hand = the main stock location of this warehouse with all its racks.")
    user_ids = fields.Many2many(
        "res.users", string="Recipients", domain="[('share', '=', False)]",
        help="Each one gets the e-mail and one To-Do. Empty = nothing is sent.")
    line_ids = fields.One2many("wk.stock.alert.line", "alert_id", readonly=True)
    recent_count = fields.Integer("Low and Sold in 90 Days", readonly=True)
    other_count = fields.Integer("Low without Recent Sales", readonly=True)
    refreshed_at = fields.Datetime("List Updated On", readonly=True)
    last_sent_date = fields.Date("Last Alert Sent", readonly=True)
    preview_html = fields.Html("E-mail Preview", compute="_compute_preview_html", sanitize=False)

    _sql_constraints = [
        ("company_uniq", "unique(company_id)", "There is already a low stock alert for this company."),
    ]

    @api.model
    def _wk_create_ksa_record(self):
        """The only alert: company KSA (base.main_company, id 1). Mexico has none."""
        company = self.env.ref("base.main_company")
        if self.search_count([("company_id", "=", company.id)]):
            return
        Warehouse = self.env["stock.warehouse"]
        domain = [("company_id", "=", company.id)]
        warehouse = Warehouse.search(domain + [("code", "=", "WH")], limit=1) \
            or Warehouse.search(domain, limit=1)
        if not warehouse:
            _logger.warning("Low stock alert: company %s has no warehouse", company.id)
            return
        self.create({
            "name": "WAYAKIT KSA Low Stock",
            "company_id": company.id,
            "warehouse_id": warehouse.id,
        })

    # ------------------------------------------------------------------ data
    def _wk_rows(self):
        """One dict per product with an automatic reordering rule in the warehouse."""
        self.ensure_one()
        company = self.company_id
        stock_location = self.warehouse_id.lot_stock_id
        env = self.with_company(company).with_context(
            allowed_company_ids=company.ids, lang="en_US", active_test=True).sudo().env
        rules = env["stock.warehouse.orderpoint"].search([
            ("company_id", "=", company.id),
            ("trigger", "=", "auto"),
            ("product_min_qty", ">", 0),
            ("location_id", "child_of", stock_location.id),
            ("product_id.active", "=", True),
        ])
        minimum = defaultdict(float)
        for rule in rules:
            minimum[rule.product_id.id] += rule.product_min_qty
        products = env["product.product"].browse(minimum).with_context(location=stock_location.id)
        since = fields.Datetime.now() - timedelta(days=logic.SALES_DAYS)
        sold = self._wk_sum(env["sale.order.line"], [
            ("company_id", "=", company.id),
            ("state", "in", ("sale", "done")),
            ("order_id.date_order", ">=", since),
            ("product_id", "in", products.ids),
        ], "product_uom", "product_uom_qty")
        open_mo = self._wk_sum(env["mrp.production"], [
            ("company_id", "=", company.id),
            ("state", "not in", ("done", "cancel")),
            ("product_id", "in", products.ids),
        ], "product_uom_id", "product_qty")
        return [{
            "product_id": product.id,
            "name": product.with_context(display_default_code=False).display_name,
            "sku": product.default_code or "",
            # qty_available, not the forecast: open MOs count in the forecast and hide the shortage.
            "on_hand": product.qty_available,
            "minimum": minimum[product.id],
            "sold": sold[product.id],
            "open_mo": open_mo[product.id],
            "rounding": product.uom_id.rounding,
        } for product in products]

    @api.model
    def _wk_sum(self, model, domain, uom_field, qty_field):
        """-> {product id: quantity in the product's own unit}"""
        totals = defaultdict(float)
        for product, uom, qty in model._read_group(
                domain, ["product_id", uom_field], ["%s:sum" % qty_field]):
            totals[product.id] += uom._compute_quantity(
                qty, product.uom_id, round=False, raise_if_failure=False) if uom else qty
        return totals

    def _wk_refresh(self):
        self.ensure_one()
        rows = logic.low_rows(self._wk_rows())
        recent = sum(r["recent"] for r in rows)
        self.sudo().line_ids.unlink()
        self.sudo().write({
            "line_ids": [(0, 0, {
                "sequence": index,
                "product_id": r["product_id"],
                "name": r["name"],
                "sku": r["sku"],
                "on_hand": r["on_hand"],
                "minimum": r["minimum"],
                "sold_qty": r["sold"],
                "open_mo_qty": r["open_mo"],
                "recent": r["recent"],
                "negative": r["negative"],
            }) for index, r in enumerate(rows)],
            "recent_count": recent,
            "other_count": len(rows) - recent,
            "refreshed_at": fields.Datetime.now(),
        })

    def action_refresh(self):
        """Button "Update List": sends nothing."""
        for alert in self:
            alert._wk_refresh()

    def action_open_lines(self):
        self.ensure_one()
        return self.env["ir.actions.act_window"]._for_xml_id("wayakit_stock_alert.action_stock_alert_line")

    # ---------------------------------------------------------------- e-mail
    @api.depends("line_ids", "refreshed_at")
    def _compute_preview_html(self):
        for alert in self:
            alert.preview_html = alert._wk_body() if alert.refreshed_at else False

    def _wk_list_url(self):
        action = self.env.ref("wayakit_stock_alert.action_stock_alert_line")
        return "%s/web#action=%s&model=wk.stock.alert.line&view_type=list&cids=%s" % (
            self.get_base_url(), action.id, self.company_id.id)

    def _wk_body(self):
        self.ensure_one()
        today = logic.riyadh_date(self.refreshed_at or fields.Datetime.now())
        return self.env["ir.qweb"].sudo()._render("wayakit_stock_alert.low_stock_email", {
            "lines": self.line_ids.filtered("recent"),
            "other_count": self.other_count,
            "title": logic.summary(self.recent_count),
            "date": today.strftime("%A, %d %B %Y"),
            "days": logic.SALES_DAYS,
            "fmt": logic.fmt_qty,
            "url": self._wk_list_url(),
        }, lang="en_US", minimal_qcontext=True)

    def _wk_send_email(self, email_to):
        self.ensure_one()
        self.env["mail.mail"].sudo().create({
            "subject": "WAYAKIT KSA | %s" % logic.summary(self.recent_count),
            "body_html": self._wk_body(),
            "email_from": self.company_id.email_formatted or self.env.user.email_formatted,
            "email_to": email_to,
            "auto_delete": False,
        })
        # Otherwise it waits up to one interval of the mail queue.
        queue = self.env.ref("mail.ir_cron_mail_scheduler_action", raise_if_not_found=False)
        if queue:
            queue.sudo()._trigger()

    # -------------------------------------------------------------- activity
    def _wk_activities(self):
        self.ensure_one()
        return self.env["mail.activity"].sudo().search([
            ("res_model", "=", self._name), ("res_id", "=", self.id),
            ("activity_type_id", "=", self.env.ref(ACTIVITY_TYPE).id),
            ("automated", "=", True),
        ])

    def _wk_update_activities(self, today):
        """Exactly one To-Do per recipient, moved to today. Marked as done -> a new one the next
        working day if products are still low. Nothing low (or not a recipient) -> removed."""
        self.ensure_one()
        existing = self._wk_activities()
        users = self.user_ids.filtered("active") if self.recent_count else self.env["res.users"]
        keep = self.env["mail.activity"]
        text = logic.summary(self.recent_count)
        for user in users:
            activity = existing.filtered(lambda a: a.user_id == user)[:1]
            try:
                with self.env.cr.savepoint():
                    if activity:
                        activity.write({"summary": text, "date_deadline": today})
                    else:
                        # quick_update: no "assigned to you" e-mail on top of the alert's own.
                        activity = self.sudo().with_context(
                            mail_activity_quick_update=True).activity_schedule(
                            ACTIVITY_TYPE, date_deadline=today, user_id=user.id, summary=text,
                            note=_("Products below their minimum that were sold recently. "
                                   "Open this record to see the list."))
                keep |= activity
            except Exception:
                _logger.warning("Low stock alert: activity for user %s failed", user.id, exc_info=True)
        (existing - keep).unlink()

    # ------------------------------------------------------------------ cron
    @api.model
    def _cron_low_stock_alert(self):
        today = logic.riyadh_date(fields.Datetime.now())
        if not logic.is_workday(today):
            return
        for alert in self.sudo().search([]):
            alert._wk_run(today)

    def _wk_run(self, today):
        self.ensure_one()
        ICP = self.env["ir.config_parameter"].sudo()
        if ICP.get_param("database.is_neutralized"):
            # Staging copy: the real recipients come along with the data. Never write to them.
            self._wk_refresh()
            test_email = tools.email_normalize(ICP.get_param(TEST_EMAIL_PARAM) or "")
            if test_email and self.recent_count:
                self._wk_send_email(test_email)
            return
        if not self.user_ids or self.last_sent_date == today:
            return
        self._wk_refresh()
        self._wk_update_activities(today)
        if not self.recent_count:
            return
        for user in self.user_ids.filtered("active"):
            if user.email_normalized:
                self._wk_send_email(user.email_normalized)
            else:
                _logger.warning("Low stock alert: user %s has no valid e-mail", user.id)
        self.last_sent_date = today


class WkStockAlertLine(models.Model):
    _name = "wk.stock.alert.line"
    _description = "Low Stock Product"
    _order = "sequence, id"

    alert_id = fields.Many2one("wk.stock.alert", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="alert_id.company_id", store=True)
    refreshed_at = fields.Datetime(related="alert_id.refreshed_at", string="Updated On")
    sequence = fields.Integer()
    product_id = fields.Many2one("product.product", "Product Record", required=True, ondelete="cascade")
    name = fields.Char("Product", readonly=True)
    sku = fields.Char("SKU", readonly=True)
    on_hand = fields.Float("On Hand", digits="Product Unit of Measure", readonly=True)
    minimum = fields.Float("Minimum", digits="Product Unit of Measure", readonly=True)
    sold_qty = fields.Float("Sold (90 Days)", digits="Product Unit of Measure", readonly=True)
    open_mo_qty = fields.Float("In Open MOs", digits="Product Unit of Measure", readonly=True)
    recent = fields.Boolean("Sold in 90 Days", readonly=True)
    negative = fields.Boolean("Negative Stock", readonly=True)
