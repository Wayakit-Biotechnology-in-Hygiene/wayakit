from datetime import datetime
from unittest.mock import patch

from odoo import fields
from odoo.tests import TransactionCase, tagged

SUNDAY = datetime(2026, 12, 27, 5, 0)
MONDAY = datetime(2026, 12, 28, 5, 0)
FRIDAY = datetime(2027, 1, 1, 5, 0)


@tagged("post_install", "-at_install")
class TestStockAlert(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.ref("base.main_company")
        cls.env.user.company_ids |= cls.company
        cls.env.user.company_id = cls.company
        cls.alert = cls.env["wk.stock.alert"].search([("company_id", "=", cls.company.id)])
        cls.stock = cls.alert.warehouse_id.lot_stock_id
        cls.rack = cls.env["stock.location"].create({"name": "Rack T", "location_id": cls.stock.id})
        cls.user = cls.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Test Operations", "login": "ops.test", "email": "ops@example.com",
            "company_id": cls.company.id, "company_ids": [(6, 0, cls.company.ids)],
            "groups_id": [(4, cls.env.ref("stock.group_stock_user").id)],
        })
        cls.env["ir.config_parameter"].set_param("database.is_neutralized", False)
        cls.customer = cls.env["res.partner"].create({"name": "Customer"})
        cls.low = cls._product("T-LOW", minimum=3, sold=4)

    @classmethod
    def _product(cls, sku, minimum=2, sold=0, on_hand=(), location=None, company=None, trigger="auto"):
        company = company or cls.company
        product = cls.env["product.product"].create({
            "name": "Product %s" % sku, "default_code": sku, "type": "product"})
        location = location or cls.stock
        cls.env["stock.warehouse.orderpoint"].with_company(company).create({
            "product_id": product.id, "location_id": location.id, "company_id": company.id,
            "product_min_qty": minimum, "product_max_qty": minimum, "trigger": trigger})
        for place, qty in on_hand:
            cls.env["stock.quant"]._update_available_quantity(product, place, qty)
        if sold:
            order = cls.env["sale.order"].create({
                "partner_id": cls.customer.id, "company_id": cls.company.id,
                "order_line": [(0, 0, {"product_id": product.id, "product_uom_qty": sold})]})
            order.write({"state": "sale", "date_order": fields.Datetime.now()})
        return product

    def _run(self, now=SUNDAY):
        with patch.object(fields.Datetime, "now", staticmethod(lambda *a: now)):
            self.env["wk.stock.alert"]._cron_low_stock_alert()

    def _mails(self):
        return self.env["mail.mail"].search([("subject", "like", "WAYAKIT KSA | Low stock")])

    def _line(self, product):
        return self.alert.line_ids.filtered(lambda l: l.product_id == product)

    def test_install_is_off(self):
        self.assertEqual(len(self.env["wk.stock.alert"].search([])), 1)
        self.assertEqual(self.alert.warehouse_id.code, "WH")
        self.assertFalse(self.alert.user_ids)
        self.assertFalse(self.env.ref("wayakit_stock_alert.ir_cron_low_stock_alert").active)
        self._run()
        self.assertFalse(self._mails())

    def test_open_mo_does_not_hide_shortage(self):
        self.env["mrp.production"].create({
            "product_id": self.low.id, "product_qty": 10, "product_uom_id": self.low.uom_id.id,
        }).action_confirm()
        self.low.invalidate_recordset()
        self.assertGreater(self.low.virtual_available, 3)
        self.alert.action_refresh()
        line = self._line(self.low)
        self.assertEqual((line.on_hand, line.minimum, line.sold_qty, line.open_mo_qty), (0, 3, 4, 10))

    def test_whole_stock_not_only_rack(self):
        product = self._product("T-RACK", sold=1, location=self.rack,
                                on_hand=[(self.rack, 92), (self.stock, -143)])
        self.alert.action_refresh()
        self.assertEqual(self._line(product).on_hand, -51)
        self.assertTrue(self._line(product).negative)
        self.assertIn("Check the count", self.alert.preview_html)

    def test_who_is_listed(self):
        at_min = self._product("T-ATMIN", sold=1, on_hand=[(self.stock, 2)])
        unsold = self._product("T-UNSOLD")
        manual = self._product("T-MANUAL", sold=1, trigger="manual")
        self.alert.action_refresh()
        self.assertFalse(self._line(at_min))
        self.assertFalse(self._line(manual))
        self.assertFalse(self._line(unsold).recent)
        self.assertNotIn("T-UNSOLD", self.alert.preview_html)
        self.assertIn("T-LOW", self.alert.preview_html)

    def test_other_company_never_listed(self):
        mexico = self.env["res.company"].create({"name": "Mexico T"})
        self.env.user.company_ids |= mexico
        warehouse = self.env["stock.warehouse"].search([("company_id", "=", mexico.id)], limit=1)
        product = self._product("T-MX", sold=1, location=warehouse.lot_stock_id, company=mexico)
        self.alert.with_context(allowed_company_ids=[mexico.id, self.company.id]).action_refresh()
        self.assertFalse(self._line(product))
        self.assertTrue(self._line(self.low))

    def test_once_a_day_one_activity(self):
        self.alert.user_ids = self.user
        # Only our mail: Odoo's own "assigned to you" e-mail must not go out.
        with patch.object(type(self.env["mail.activity"]), "action_notify") as notify:
            self._run()
            self._run()
        notify.assert_not_called()
        self.assertEqual(len(self._mails()), 1)
        self.assertEqual(self._mails().email_to, "ops@example.com")
        activity = self.alert._wk_activities()
        self.assertEqual((len(activity), activity.user_id), (1, self.user))
        self._run(MONDAY)
        self.assertEqual(len(self._mails()), 2)
        self.assertEqual(self.alert._wk_activities(), activity)
        self.assertEqual(activity.date_deadline, MONDAY.date())
        activity.action_feedback()
        self.alert.last_sent_date = False
        self._run(MONDAY)
        self.assertEqual(len(self.alert._wk_activities()), 1)

    def test_weekend(self):
        self.alert.user_ids = self.user
        self._run(FRIDAY)
        self.assertFalse(self._mails())

    def test_nothing_low(self):
        self.alert.user_ids = self.user
        self._run()
        self.env["stock.warehouse.orderpoint"].search([]).write({"product_min_qty": 0})
        self._run(MONDAY)
        self.assertEqual(len(self._mails()), 1)
        self.assertFalse(self.alert._wk_activities())

    def test_neutralized(self):
        self.alert.user_ids = self.user
        ICP = self.env["ir.config_parameter"]
        ICP.set_param("database.is_neutralized", True)
        self._run()
        self.assertFalse(self._mails())
        self.assertFalse(self.alert._wk_activities())
        ICP.set_param("wayakit_stock_alert.test_email", "test@example.com")
        self._run()
        self.assertEqual(self._mails().mapped("email_to"), ["test@example.com"])
        self.assertFalse(self.alert._wk_activities())

    def test_stock_user_reads_list(self):
        self.alert.action_refresh()
        lines = self.env["wk.stock.alert.line"].with_user(self.user).search([])
        self.assertIn("T-LOW", lines.mapped("sku"))
        self.assertTrue(self.alert.with_user(self.user).preview_html)
