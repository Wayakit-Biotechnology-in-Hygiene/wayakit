# -*- coding: utf-8 -*-
"""Odoo test: the customer's address changes after the import (v17.0.5.3.0).

Run (local throwaway DB only, never a copy of prod):
  cd odoo-17.0 && ~/miniconda3/envs/odoo17/bin/python odoo-bin -c ../odoo.conf \
      -d cw_test -u salla_connector --test-enable \
      --test-tags /salla_connector --stop-after-init

No HTTP: Odoo's test case blocks outbound requests, and the only Salla call reached
(_fetch_order, queue path) is patched. Nothing is sent over WhatsApp. Every name,
phone, street and short code below is FAKE.

post_install: the short code field (x_national_short_code) comes from
wayakit_customization, which may load after this module. Without it the code
assertions are skipped, the rest still runs.
"""
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged

from odoo.addons.salla_connector.models import mapping


def _ship_to(**over):
    """A queue row's ship_to (mapping.SHIP_TO_KEYS, string values)."""
    st = {"name": "Fake Receiver", "city": "FakeCity", "district": "Fake District",
          "address_line": "1234 Fake Line 1", "postal_code": "12345",
          "short_address": "ABCD1234"}
    st.update(over)
    return {k: v for k, v in st.items() if v is not None}


def _fp(ship_to):
    """The fingerprint the import stores for this ship_to."""
    return mapping.address_fingerprint(
        mapping.buyer(mapping.with_ship_to({}, ship_to))["address"])


@tagged("post_install", "-at_install")
class TestSallaAddressUpdate(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Partner = cls.env["res.partner"]
        cls.SO = cls.env["sale.order"]
        cls.has_code = "x_national_short_code" in cls.Partner._fields
        cls.sa = cls.env.ref("base.sa")
        cls.admin = cls.env.ref("base.user_admin")
        cls.backend = cls.env["salla.backend"].create({
            "name": "Fake Salla (address tests)",
            "company_id": cls.env.company.id,
            "import_orders": True,
            "ops_alert_user_ids": [(6, 0, cls.admin.ids)],
            "notify_user_ids": [(6, 0, cls.admin.ids)],
        })
        cls.product = cls.env["product.product"].create({
            "name": "Fake Detergent 1L", "type": "consu", "list_price": 20.0,
            "taxes_id": [(5, 0, 0)]})
        cls.guest = cls.env.ref("salla_connector.partner_salla_guest")
        cls._seq = 0

    # ------------------------------------------------------------------ helpers
    def _partner(self, name="Fake Buyer", **vals):
        base = {"name": name, "country_id": self.sa.id, "phone": "+966500000101",
                "mobile": "+966500000101", "email": "fake.buyer@example.invalid",
                "street": "1 Old Fake Street", "city": "OldCity", "zip": "11111"}
        base.update(vals)
        if not self.has_code:
            base.pop("x_national_short_code", None)
        return self.Partner.create(base)

    def _order(self, partner, ship=None, ship_to=None, fingerprint=None, confirm=True,
               method="shipping", qty=3, discount=10.0):
        type(self)._seq += 1
        vals = {
            "partner_id": partner.id, "partner_invoice_id": partner.id,
            "partner_shipping_id": (ship or partner).id,
            "salla_backend_id": self.backend.id,
            "salla_order_id": "FAKE-ADDR-%06d" % self._seq,
            "salla_delivery_method": method or False,
            # multi-unit + discount: never validate with qty 1 / discount 0
            "order_line": [(0, 0, {"product_id": self.product.id, "product_uom_qty": qty,
                                   "price_unit": 20.0, "discount": discount})],
        }
        if fingerprint is not None:
            vals["salla_ship_to_fingerprint"] = fingerprint or False
        elif ship_to is not None:
            vals["salla_ship_to_fingerprint"] = _fp(ship_to)
        so = self.SO.create(vals)
        if confirm:
            so.action_confirm()
        return so

    def _age(self, order, minutes):
        self.env.cr.execute("UPDATE sale_order SET create_date = %s WHERE id = %s",
                            (fields.Datetime.now() - timedelta(minutes=minutes), order.id))
        order.invalidate_recordset(["create_date"])

    def _ship(self, order):
        picking = order._salla_out_pickings()
        self.assertTrue(picking, "the confirmed order must have a delivery")
        for move in picking.move_ids:
            move.quantity = move.product_uom_qty
            move.picked = True
        picking.button_validate()
        self.assertEqual(set(picking.mapped("state")), {"done"})
        return picking

    def _activities(self, order):
        return self.env["mail.activity"].search([("res_model", "=", "sale.order"),
                                                 ("res_id", "=", order.id)])

    def _code(self, partner):
        return partner.x_national_short_code if self.has_code else False

    def _last_note(self, order):
        return order.message_ids.sorted("id", reverse=True)[:1]

    # ------------------------------------------------ not shipped, in place
    def test_01_in_place_when_contact_used_only_by_this_order(self):
        old = _ship_to(address_line="1 Old Fake Street", city="OldCity",
                       postal_code="11111", short_address="")
        buyer = self._partner("Fake Solo Buyer", street="1 Old Fake Street", city="OldCity")
        so = self._order(buyer, ship_to=old)
        self._age(so, 3)   # order.updated ~minutes after the import: no Ops activity
        picking = so._salla_out_pickings()
        total = so.amount_total
        new = _ship_to(address_line="77 New Fake Road", city="NewCity",
                       district="New District", postal_code="22222",
                       short_address="wxyz 9876", phone="+966500000999")
        self.assertEqual(so._salla_apply_ship_to(new), "updated")
        self.assertEqual(so.partner_shipping_id, buyer, "in place: same contact")
        self.assertEqual(so.partner_id, buyer)
        self.assertEqual(buyer.street, "77 New Fake Road")
        self.assertEqual(buyer.city, "NewCity")
        self.assertEqual(buyer.street2, "New District")
        self.assertEqual(buyer.zip, "22222")
        self.assertEqual(buyer.country_id, self.sa)
        if self.has_code:
            self.assertEqual(buyer.x_national_short_code, "WXYZ9876")
        # The customer's identity is never touched; receiver phone only in the note.
        self.assertEqual(buyer.name, "Fake Solo Buyer")
        self.assertEqual(buyer.phone, "+966500000101")
        self.assertEqual(buyer.mobile, "+966500000101")
        self.assertEqual(buyer.email, "fake.buyer@example.invalid")
        self.assertEqual(picking.partner_id, buyer)
        self.assertEqual(so.salla_ship_to_fingerprint, _fp(new))
        self.assertAlmostEqual(so.amount_total, total)
        note = self._last_note(so)
        self.assertIn("NewCity", note.body)
        self.assertIn("OldCity", note.body)
        self.assertIn("+966500000999", note.body)          # receiver phone, note only
        self.assertEqual(note.subtype_id, self.env.ref("mail.mt_note"))
        self.assertFalse(self._activities(so), "within 15 min: no Ops activity")

    # ------------------------------------------------ not shipped, shared contact
    def test_02_shared_contact_moves_to_new_delivery_child(self):
        old = _ship_to(address_line="1 Old Fake Street", city="OldCity",
                       postal_code="11111", short_address="QRST1111")
        buyer = self._partner("Fake Repeat Buyer", x_national_short_code="QRST1111")
        other = self._order(buyer, ship_to=old)                       # earlier order
        fpos = self.env["account.fiscal.position"].create({"name": "Fake FP"})
        so = self._order(buyer, ship_to=old, confirm=False)
        so.fiscal_position_id = fpos
        so.action_confirm()
        picking = so._salla_out_pickings()
        # A warning that already existed on the delivery must survive.
        picking.activity_schedule("mail.mail_activity_data_warning", note="Fake pre-existing",
                                  user_id=self.admin.id)
        total = so.amount_total
        before_children = buyer.child_ids
        new = _ship_to(address_line="77 New Fake Road", city="NewCity",
                       short_address="WXYZ9876", phone="+966500000999")
        self.assertEqual(so._salla_apply_ship_to(new), "moved")
        child = so.partner_shipping_id
        self.assertNotEqual(child, buyer)
        self.assertEqual(child.parent_id, buyer)
        self.assertEqual(child.type, "delivery")
        self.assertEqual((child.street, child.city), ("77 New Fake Road", "NewCity"))
        self.assertEqual(self._code(child), "WXYZ9876" if self.has_code else False)
        self.assertEqual(child.phone, "+966500000999")      # receiver phone on the child
        # The shared contact and the other order are untouched.
        self.assertEqual((buyer.street, buyer.city), ("1 Old Fake Street", "OldCity"))
        self.assertEqual(self._code(buyer), "QRST1111" if self.has_code else False)
        self.assertEqual(other.partner_shipping_id, buyer)
        self.assertEqual(other._salla_out_pickings().partner_id, buyer)
        # Customer, open delivery, VAT.
        self.assertEqual(so.partner_id, buyer)
        self.assertEqual(so.partner_invoice_id, buyer)
        self.assertEqual(picking.partner_id, child)
        self.assertEqual(so.fiscal_position_id, fpos)
        self.assertAlmostEqual(so.amount_total, total)
        warnings = self.env["mail.activity"].search([
            ("res_model", "=", "stock.picking"), ("res_id", "=", picking.id),
            ("activity_type_id", "=", self.env.ref("mail.mail_activity_data_warning").id)])
        self.assertEqual(warnings.mapped("note"), ["<p>Fake pre-existing</p>"],
                         "only the sale_stock warning created by this move is removed")
        self.assertEqual(len(buyer.child_ids - before_children), 1)

    def test_03_shared_contact_reuses_exact_child_only(self):
        buyer = self._partner("Fake Repeat Buyer 2")
        self._order(buyer, fingerprint="")                            # makes it shared
        exact = self.Partner.create({
            "name": "Fake Receiver", "type": "delivery", "parent_id": buyer.id,
            "street": "77 New Fake Road", "street2": "Fake District", "city": "NewCity",
            "zip": "12345", "country_id": self.sa.id,
            **({"x_national_short_code": "WXYZ9876"} if self.has_code else {})})
        near = self.Partner.create({   # same street + city, different short code
            "name": "Fake Receiver", "type": "delivery", "parent_id": buyer.id,
            "street": "77 New Fake Road", "street2": "Fake District", "city": "NewCity",
            "zip": "12345", "country_id": self.sa.id,
            **({"x_national_short_code": "QRST1111"} if self.has_code else {})})
        old = _ship_to(address_line="1 Old Fake Street", city="OldCity", short_address="")
        so = self._order(buyer, ship_to=old)
        new = _ship_to(address_line="77 New Fake Road", city="NewCity",
                       short_address="WXYZ9876")
        self.assertEqual(so._salla_apply_ship_to(new), "moved")
        if self.has_code:
            self.assertEqual(so.partner_shipping_id, exact)
            self.assertEqual(near.x_national_short_code, "QRST1111", "never rewritten")
        self.assertEqual(len(buyer.child_ids), 2, "no duplicate child")

    # ------------------------------------------------------------ shipped
    def test_04_shipped_order_untouched_child_saved_activity(self):
        old = _ship_to(address_line="1 Old Fake Street", city="OldCity")
        buyer = self._partner("Fake Shipped Buyer", x_national_short_code="ABCD1234")
        so = self._order(buyer, ship_to=old)
        picking = self._ship(so)
        self._age(so, 2)        # even within the quiet window: shipped always alerts
        new = _ship_to(address_line="77 New Fake Road", city="NewCity",
                       short_address="WXYZ9876")
        self.assertEqual(so._salla_apply_ship_to(new), "shipped")
        self.assertEqual(so.partner_shipping_id, buyer)
        self.assertEqual(picking.partner_id, buyer)
        self.assertEqual((buyer.street, buyer.city), ("1 Old Fake Street", "OldCity"))
        child = buyer.child_ids.filtered(lambda p: p.type == "delivery")
        self.assertEqual(len(child), 1)
        self.assertEqual((child.street, child.city), ("77 New Fake Road", "NewCity"))
        acts = self._activities(so)
        self.assertEqual(len(acts), 1)
        self.assertEqual(acts.user_id, self.admin)
        self.assertIn("after shipping", acts.summary)
        self.assertIn("old address", acts.note)
        self.assertEqual(so.salla_ship_to_fingerprint, _fp(new))
        # The same address again: nothing more.
        self.assertEqual(so._salla_apply_ship_to(new), "unchanged")
        self.assertEqual(len(self._activities(so)), 1)

    # ------------------------------------------------------- nothing to do
    def test_05_same_fingerprint_changes_nothing(self):
        st = _ship_to()
        buyer = self._partner("Fake Same Buyer", street="1234 Fake Line 1", city="FakeCity")
        so = self._order(buyer, ship_to=st)
        n_msgs = len(so.message_ids)
        # Status-only order.updated resends the very same address, retyped.
        again = _ship_to(city=" fakecity ", address_line="1234  FAKE line 1")
        self.assertEqual(so._salla_apply_ship_to(again), "unchanged")
        self.assertEqual(len(so.message_ids), n_msgs)
        self.assertEqual((buyer.street, buyer.city), ("1234 Fake Line 1", "FakeCity"))

    def test_06_emptier_incoming_never_replaces(self):
        st = _ship_to()
        # The contact holds exactly what Salla sent at import.
        buyer = self._partner("Fake Full Buyer", street="1234 Fake Line 1",
                              street2="Fake District", city="FakeCity", zip="12345",
                              x_national_short_code="ABCD1234")
        so = self._order(buyer, ship_to=st)
        fp = so.salla_ship_to_fingerprint
        for emptier in (_ship_to(address_line=None), _ship_to(city=None),
                        {"name": "Fake Receiver", "city": "FakeCity"}):
            self.assertEqual(so._salla_apply_ship_to(emptier), "incomplete")
        self.assertEqual(so.salla_ship_to_fingerprint, fp)
        self.assertEqual((buyer.street, buyer.city), ("1234 Fake Line 1", "FakeCity"))
        self.assertEqual(self._code(buyer), "ABCD1234" if self.has_code else False)
        # Salla drops only the short code: Odoo's stays (never blank a field).
        self.assertEqual(so._salla_apply_ship_to(_ship_to(short_address=None)), "same")
        self.assertEqual(self._code(buyer), "ABCD1234" if self.has_code else False)

    def test_07_manual_fix_survives_resend(self):
        st = _ship_to()
        buyer = self._partner("Fake Fixed Buyer", street="1234 Fake Line 1",
                              city="FakeCity", x_national_short_code="ABCD1234")
        so = self._order(buyer, ship_to=st)
        # Ops fixes the street and code by hand after a phone call.
        buyer.write({"street": "1234 Fake Line 1, gate 3",
                     **({"x_national_short_code": "ABCE1234"} if self.has_code else {})})
        for _i in range(2):  # order.updated (status changes) resend the same address
            self.assertEqual(so._salla_apply_ship_to(_ship_to()), "unchanged")
        self.assertEqual(buyer.street, "1234 Fake Line 1, gate 3")
        self.assertEqual(self._code(buyer), "ABCE1234" if self.has_code else False)
        # Only a real change in Salla replaces it.
        self.assertEqual(so._salla_apply_ship_to(
            _ship_to(address_line="9 Moved Fake Street", city="MovedCity")), "updated")
        self.assertEqual(buyer.street, "9 Moved Fake Street")

    # --------------------------------------------------------------- legacy
    def test_08_legacy_fill_only(self):
        """Legacy order, contact with a street but no code: only filled, and only when
        Salla's street + city are the SAME place (retyped is the same)."""
        if not self.has_code:
            self.skipTest("needs x_national_short_code (wayakit_customization)")
        buyer = self._partner("Fake Legacy Buyer", street="1234 FAKE line 1",
                              city="fakecity", zip=False)
        so = self._order(buyer, fingerprint="")
        new = _ship_to()
        self.assertEqual(so._salla_apply_ship_to(new), "updated")
        # Odoo's own spelling stays, the empty fields are filled.
        self.assertEqual((buyer.street, buyer.city), ("1234 FAKE line 1", "fakecity"))
        self.assertEqual(buyer.x_national_short_code, "ABCD1234")
        self.assertEqual(buyer.zip, "12345")
        self.assertEqual(buyer.street2, "Fake District")
        self.assertEqual(so.salla_ship_to_fingerprint, _fp(new))

    def test_08b_legacy_other_street_differs_writes_nothing(self):
        """Round 3: legacy order, hand-typed street, no code, Salla sends ANOTHER street:
        nothing written (Salla's code next to Odoo's street would pair two buildings),
        fingerprint stored, note "Odoo X, Salla Y" + Ops activity (confirmed)."""
        if not self.has_code:
            self.skipTest("needs x_national_short_code (wayakit_customization)")
        buyer = self._partner("Fake Legacy Differs", street="5 Hand Typed Fake St",
                              city="HandCity", zip=False)
        so = self._order(buyer, fingerprint="")
        self._age(so, 3)        # inside the quiet window: the activity is not time-based
        picking = so._salla_out_pickings()
        new = _ship_to()
        self.assertEqual(so._salla_apply_ship_to(new), "differs")
        buyer.invalidate_recordset()
        self.assertEqual((buyer.street, buyer.city), ("5 Hand Typed Fake St", "HandCity"))
        self.assertFalse(buyer.x_national_short_code)
        self.assertFalse(buyer.zip)
        self.assertEqual(so.partner_shipping_id, buyer)
        self.assertEqual(picking.partner_id, buyer)
        self.assertEqual(len(buyer.child_ids), 0, "no delivery child either")
        self.assertEqual(so.salla_ship_to_fingerprint, _fp(new))
        acts = self._activities(so)
        self.assertEqual(len(acts), 1)
        self.assertEqual(acts.user_id, self.admin)
        self.assertIn("differs", acts.summary)
        self.assertIn("HandCity", acts.note)
        self.assertIn("FakeCity", acts.note)
        self.assertIn("ABCD1234", acts.note)
        # Resent (status-only order.updated): nothing more.
        self.assertEqual(so._salla_apply_ship_to(_ship_to()), "unchanged")
        self.assertEqual(len(self._activities(so)), 1)
        # Quotation: Ops are alerted too (it may be confirmed and shipped later).
        buyer2 = self._partner("Fake Legacy Differs Quote", street="5 Hand Typed Fake St",
                               city="HandCity")
        so2 = self._order(buyer2, fingerprint="", confirm=False)
        self.assertEqual(so2._salla_apply_ship_to(_ship_to()), "differs")
        self.assertEqual(len(self._activities(so2)), 1)
        self.assertEqual(buyer2.street, "5 Hand Typed Fake St")
        # Cancelled: nothing compared, written or alerted.
        buyer3 = self._partner("Fake Legacy Differs Cancel", street="5 Hand Typed Fake St",
                               city="HandCity")
        so3 = self._order(buyer3, fingerprint="", confirm=False)
        so3._action_cancel()
        self.assertEqual(so3.state, "cancel")
        self.assertEqual(so3._salla_apply_ship_to(_ship_to()), "cancelled")
        self.assertFalse(self._activities(so3))
        self.assertFalse(so3.salla_ship_to_fingerprint)
        self.assertEqual(buyer3.street, "5 Hand Typed Fake St")

    def test_09_legacy_complete_other_place_differs(self):
        """Legacy order, contact complete (street + code) at ANOTHER place than Salla's:
        nothing written (could be a hand fix) but never silent: note + Ops activity
        (2026-12-03, was a silent baseline that let Ops type the old address)."""
        buyer = self._partner("Fake Legacy Complete", street="5 Hand Typed Fake St",
                              city="HandCity", x_national_short_code="QRST5678")
        so = self._order(buyer, fingerprint="")
        self.assertEqual(so._salla_apply_ship_to(_ship_to()), "differs")
        self.assertEqual((buyer.street, buyer.city, buyer.x_national_short_code if
                          self.has_code else "QRST5678"),
                         ("5 Hand Typed Fake St", "HandCity", "QRST5678"))
        self.assertEqual(so.salla_ship_to_fingerprint, _fp(_ship_to()))
        self.assertTrue(self._activities(so), "Ops must be told")
        # The same order.updated again (a status echo): unchanged, no second activity.
        n_acts = len(self._activities(so))
        self.assertEqual(so._salla_apply_ship_to(_ship_to()), "unchanged")
        self.assertEqual(len(self._activities(so)), n_acts)

    def test_09b_legacy_complete_same_place_baseline(self):
        """Legacy order whose contact already IS Salla's place (same street, city and
        code, other spelling): silent baseline, nothing written."""
        buyer = self._partner("Fake Legacy Same", street=" 1234 FAKE line 1",
                              city="fakecity", x_national_short_code="ABCD1234")
        so = self._order(buyer, fingerprint="")
        n_msgs = len(so.message_ids)
        self.assertEqual(so._salla_apply_ship_to(_ship_to()), "baseline")
        self.assertEqual((buyer.street, buyer.city), (" 1234 FAKE line 1", "fakecity"))
        self.assertEqual(so.salla_ship_to_fingerprint, _fp(_ship_to()))
        self.assertEqual(len(so.message_ids), n_msgs)
        self.assertFalse(self._activities(so))

    def test_10_legacy_shipped_only_baseline_no_alert(self):
        buyer = self._partner("Fake Legacy Shipped", street=False, city="OldCity")
        so = self._order(buyer, fingerprint="")
        self._ship(so)
        self._age(so, 600)
        self.assertEqual(so._salla_apply_ship_to(_ship_to()), "baseline")
        self.assertFalse(buyer.street)
        self.assertFalse(self._activities(so))

    def test_11_legacy_no_street_full_apply(self):
        buyer = self._partner("Fake Legacy Empty", street=False, city="CustomerCity",
                              zip=False)
        so = self._order(buyer, fingerprint="")
        self.assertEqual(so._salla_apply_ship_to(_ship_to()), "updated")
        self.assertEqual((buyer.street, buyer.city), ("1234 Fake Line 1", "FakeCity"))

    # -------------------------------------------------------- short code
    def test_12_invalid_short_code_no_crash(self):
        if not self.has_code:
            self.skipTest("needs x_national_short_code (wayakit_customization)")
        # The constraint really raises: that is what must never kill the update.
        with self.assertRaises(ValidationError):
            self._partner("Fake Bad Code", x_national_short_code="AB12")
        buyer = self._partner("Fake Code Buyer", x_national_short_code="ABCD1234")
        so = self._order(buyer, ship_to=_ship_to(address_line="1 Old Fake Street",
                                                 city="OldCity"))
        bad = _ship_to(address_line="77 New Fake Road", city="NewCity",
                       short_address="AB-12")
        self.assertEqual(so._salla_apply_ship_to(bad), "updated")
        self.assertEqual(buyer.street, "77 New Fake Road")
        self.assertEqual(buyer.x_national_short_code, "ABCD1234", "Odoo's code kept")
        body = self._last_note(so).body
        self.assertIn("not valid", body)
        self.assertIn("AB-12", body)
        # Odoo had no code: still no crash, code stays empty.
        buyer2 = self._partner("Fake Code Buyer 2")
        so2 = self._order(buyer2, ship_to=_ship_to(address_line="1 Old Fake Street",
                                                   city="OldCity", short_address=""))
        self.assertEqual(so2._salla_apply_ship_to(bad), "updated")
        self.assertFalse(buyer2.x_national_short_code)

    # -------------------------------------------------------- Ops activity
    def test_13_activity_only_after_quiet_window(self):
        old = _ship_to(address_line="1 Old Fake Street", city="OldCity")
        new = _ship_to(address_line="77 New Fake Road", city="NewCity")
        cases = ((10, True, 0), (16, True, 1), (120, False, 0))
        for minutes, confirm, expected in cases:
            buyer = self._partner("Fake Window Buyer %s" % minutes)
            so = self._order(buyer, ship_to=old, confirm=confirm)
            self._age(so, minutes)
            self.assertEqual(so._salla_apply_ship_to(new), "updated")
            acts = self._activities(so)
            self.assertEqual(len(acts), expected, (minutes, confirm))
            if expected:
                self.assertEqual(acts.user_id, self.admin)
                self.assertIn("Aramex", acts.note)

    # -------------------------------------------- nothing for these orders
    def test_14_cancelled_and_pickup_ignored(self):
        buyer = self._partner("Fake Cancelled Buyer")
        so = self._order(buyer, ship_to=_ship_to(address_line="1 Old Fake Street"))
        so._action_cancel()
        self.assertEqual(so._salla_apply_ship_to(_ship_to(address_line="9 X St")),
                         "cancelled")
        buyer2 = self._partner("Fake Pickup Buyer")
        so2 = self._order(buyer2, fingerprint="", method="pickup")
        self.assertEqual(so2._salla_apply_ship_to(_ship_to()), "pickup")
        self.assertEqual(buyer2.street, "1 Old Fake Street")

    # -------------------------------------------------------- guest contact
    def test_15_guest_is_never_edited(self):
        guest_before = (self.guest.street, self.guest.city)
        so = self._order(self.guest, ship_to=_ship_to(address_line="1 Old Fake Street",
                                                      city="OldCity", short_address=""))
        new = _ship_to(address_line="77 New Fake Road", city="NewCity")
        self.assertEqual(so._salla_apply_ship_to(new), "moved")
        self.assertEqual((self.guest.street, self.guest.city), guest_before)
        self.assertEqual(so.partner_id, self.guest)
        self.assertEqual(so.partner_shipping_id.parent_id, self.guest)
        self.assertEqual(so.partner_shipping_id.street, "77 New Fake Road")

    # ----------------------------------------------------------- safe wrapper
    def test_16_safe_wrapper_never_raises(self):
        buyer = self._partner("Fake Failing Buyer")
        so = self._order(buyer, ship_to=_ship_to(address_line="1 Old Fake Street"))
        with patch.object(type(so), "_salla_apply_ship_to",
                          side_effect=ValueError("fake failure")):
            self.assertEqual(so._salla_apply_ship_to_safe(_ship_to()), "failed")
        self.assertIn("could not apply", self._last_note(so).body)
        self.assertEqual(so._salla_apply_ship_to_safe({}), "none")
        self.assertEqual(so.state, "sale")

    # ------------------------------------------------------------- queue path
    def _detail(self, so, status="in_progress"):
        return {"id": so.salla_order_id, "reference_id": "7000%s" % so.id,
                "status": {"slug": status, "name": status}}

    def test_17_queue_order_updated_applies_then_deletes_row(self):
        buyer = self._partner("Fake Queue Buyer", street=False)
        so = self._order(buyer, ship_to=_ship_to(address_line=None, short_address=""))
        new = _ship_to()
        self.backend._enqueue_order(so.salla_order_id, "order.updated", new)
        Queue = self.env["salla.order.queue"]
        dom = [("backend_id", "=", self.backend.id),
               ("salla_order_id", "=", so.salla_order_id)]
        with patch.object(type(self.backend), "_fetch_order",
                          return_value=self._detail(so)) as fetch:
            counters = self.backend._process_order_queue()
        self.assertEqual(counters, {"known": 1})
        fetch.assert_called_once()
        self.assertEqual(buyer.street, "1234 Fake Line 1")
        self.assertEqual(so.salla_status, "in_progress")
        self.assertFalse(Queue.search(dom), "row (with its PII) deleted")

    def test_18_queue_api_down_rolls_back_and_retries(self):
        buyer = self._partner("Fake Retry Buyer", street=False)
        so = self._order(buyer, ship_to=_ship_to(address_line=None, short_address=""))
        self.backend._enqueue_order(so.salla_order_id, "order.updated", _ship_to())
        Queue = self.env["salla.order.queue"]
        dom = [("backend_id", "=", self.backend.id),
               ("salla_order_id", "=", so.salla_order_id)]
        with patch.object(type(self.backend), "_fetch_order",
                          side_effect=UserError("Fake Salla API down")):
            self.assertEqual(self.backend._process_order_queue(), {"error": 1})
        buyer.invalidate_recordset()
        self.assertFalse(buyer.street, "rolled back with the failed sync")
        row = Queue.search(dom)
        self.assertEqual(len(row), 1)
        self.assertTrue(row.ship_to_json, "address kept on the row for the retry")
        row.sudo().write({"last_try": False})
        with patch.object(type(self.backend), "_fetch_order",
                          return_value=self._detail(so)):
            self.assertEqual(self.backend._process_order_queue(), {"known": 1})
        self.assertEqual(buyer.street, "1234 Fake Line 1")

    def test_19_address_failure_does_not_block_status(self):
        buyer = self._partner("Fake Status Buyer")
        so = self._order(buyer, ship_to=_ship_to(address_line="1 Old Fake Street"))
        self.backend._enqueue_order(so.salla_order_id, "order.updated",
                                    _ship_to(address_line="9 New Fake St"))
        with patch.object(type(so), "_salla_apply_ship_to",
                          side_effect=ValueError("fake failure")), \
                patch.object(type(self.backend), "_fetch_order",
                             return_value=self._detail(so, "delivering")):
            self.assertEqual(self.backend._process_order_queue(), {"known": 1})
        self.assertEqual(so.salla_status, "delivering")

    def test_20_reconcile_summary_path_does_not_touch_address(self):
        buyer = self._partner("Fake Summary Buyer", street=False)
        so = self._order(buyer, ship_to=_ship_to(address_line=None, short_address=""))
        self.backend._enqueue_order(so.salla_order_id, "order.updated", _ship_to())
        outcome, _c, _d = self.backend._sync_order(so.salla_order_id,
                                                   summary=self._detail(so))
        self.assertEqual(outcome, "known")
        self.assertFalse(buyer.street)

    # ------------------------------------------------------ incomplete safety net
    def test_21_incomplete_address_alerted_once(self):
        if not self.has_code:
            self.skipTest("needs x_national_short_code (wayakit_customization)")
        make = self._partner
        no_code = self._order(make("Fake NoCode", x_national_short_code=False),
                              fingerprint="")
        no_street = self._order(make("Fake NoStreet", street=False,
                                     x_national_short_code="ABCD1234"), fingerprint="")
        unknown_method = self._order(make("Fake NoMethod"), fingerprint="", method=None)
        complete = self._order(make("Fake Complete", x_national_short_code="ABCD1234"),
                               fingerprint="")
        too_new = self._order(make("Fake TooNew"), fingerprint="")
        too_old = self._order(make("Fake TooOld"), fingerprint="")
        pickup = self._order(make("Fake Pickup"), fingerprint="", method="pickup")
        quotation = self._order(make("Fake Quote"), fingerprint="", confirm=False)
        shipped = self._order(make("Fake Shipped"), fingerprint="")
        self._ship(shipped)
        for so in (no_code, no_street, unknown_method, complete, pickup, quotation,
                   shipped):
            self._age(so, 45)
        self._age(too_new, 10)
        self._age(too_old, 15 * 24 * 60)
        SO = self.SO.with_company(self.backend.company_id)
        self.assertEqual(SO._salla_alert_incomplete_addresses(self.backend), 3)
        for so in (no_code, no_street, unknown_method):
            acts = self._activities(so)
            self.assertEqual(len(acts), 1, so.partner_id.name)
            self.assertIn("incomplete", acts.summary)
            self.assertTrue(so.salla_address_alerted)
        self.assertIn("national short code", self._activities(no_code).note)
        self.assertIn("street", self._activities(no_street).note)
        for so in (complete, too_new, too_old, pickup, quotation, shipped):
            self.assertFalse(self._activities(so), so.partner_id.name)
            self.assertFalse(so.salla_address_alerted)
        # Second run: nobody twice.
        self.assertEqual(SO._salla_alert_incomplete_addresses(self.backend), 0)
        # Batch bound.
        for i in range(3):
            self._age(self._order(make("Fake Batch %s" % i), fingerprint=""), 45)
        self.assertEqual(SO._salla_alert_incomplete_addresses(self.backend, limit=2), 2)
        self.assertEqual(SO._salla_alert_incomplete_addresses(self.backend, limit=2), 1)

    # =============================================================== round 2
    # Import without an address ("none" marker), import conflict note, kept short code
    # alert, company / parent contacts counted as shared.

    def _import(self, ship_to, mobile="500000731", cust_id="9900731", qty=3):
        """Run the real import (_create_from_salla) for a fake order whose queued
        ship_to is `ship_to`. No HTTP: the API detail is built here."""
        type(self)._seq += 1
        if not self.backend.warehouse_id:
            self.backend.warehouse_id = self.env["stock.warehouse"].search(
                [("company_id", "=", self.backend.company_id.id)], limit=1)
        if not self.backend.pricelist_id:
            self.backend.pricelist_id = self.env["product.pricelist"].search([], limit=1)
        oid = "FAKE-IMP-%06d" % self._seq
        total = 20.0 * qty
        raw = {"id": oid, "reference_id": "7100%04d" % self._seq,
               "status": {"slug": "under_review"}, "payment_method": "credit_card",
               "delivery_method": "shipping",
               "amounts": {"total": {"amount": total, "currency": "SAR"}},
               "customer": {"id": cust_id, "first_name": "Fake", "last_name": "Importer",
                            "mobile": mobile, "mobile_code": "+966",
                            "email": "fake.importer.%s@example.invalid" % cust_id}}
        order = mapping.normalize_order(raw)
        plan = {"products": [{"sku": "FAKE-SKU-ADDR", "name": "Fake Detergent 1L",
                              "quantity": qty, "price_unit": 20.0, "line_id": "FL-%s" % oid}],
                "extras": [], "extras_basis": "none", "expected_total": total,
                "salla_total": total, "tolerance": 0.05, "vat_rate": 15.0,
                "odoo_vat_rate": 15.0, "cod_not_charged": 0.0}
        buyer = mapping.buyer(mapping.with_ship_to(raw, ship_to))
        so = self.SO.with_company(self.backend.company_id)._create_from_salla(
            self.backend, order, plan, {"FAKE-SKU-ADDR": self.product}, buyer=buyer)
        self.assertTrue(so, "import must create the order")
        return so

    def test_22_import_without_address_stores_marker_then_applies(self):
        """Reviewer blocker 2. Repeat customer (contact used by an earlier order, old
        street + code), Salla's order.created had no address. The full address that
        arrives next must be applied, not taken as a legacy baseline."""
        if not self.has_code:
            self.skipTest("needs x_national_short_code (wayakit_customization)")
        buyer = self._partner("Fake Repeat Importer", phone="+966500000731",
                              mobile="+966500000731", street="1 Old Fake Street",
                              street2="Old District", city="OldCity", zip="11111",
                              x_national_short_code="QRST1111",
                              email="fake.importer.9900731@example.invalid")
        earlier = self._order(buyer, fingerprint="")
        so = self._import({})
        self.assertEqual(so.partner_id, buyer)
        self.assertEqual(so.partner_shipping_id, buyer)
        self.assertEqual(so.salla_ship_to_fingerprint, mapping.NO_ADDRESS_FINGERPRINT)
        self.assertNotEqual(so.salla_ship_to_fingerprint, False)
        new = _ship_to(phone="+966500000999")
        self.assertEqual(so._salla_apply_ship_to(new), "moved", "not 'baseline'")
        child = so.partner_shipping_id
        self.assertEqual(child.parent_id, buyer)
        self.assertEqual((child.street, child.city, child.zip),
                         ("1234 Fake Line 1", "FakeCity", "12345"))
        self.assertEqual(child.x_national_short_code, "ABCD1234")
        # the shared contact and the earlier order keep the old address
        self.assertEqual((buyer.street, buyer.x_national_short_code),
                         ("1 Old Fake Street", "QRST1111"))
        self.assertEqual(earlier.partner_shipping_id, buyer)
        self.assertEqual(so.salla_ship_to_fingerprint, _fp(new))

    def test_23_import_without_address_not_shared_updates_in_place(self):
        if not self.has_code:
            self.skipTest("needs x_national_short_code (wayakit_customization)")
        buyer = self._partner("Fake Solo Importer", phone="+966500000732",
                              mobile="+966500000732", street="1 Old Fake Street",
                              city="OldCity", x_national_short_code="QRST1111",
                              email="fake.importer.9900732@example.invalid")
        so = self._import({}, mobile="500000732", cust_id="9900732")
        self.assertEqual(so.salla_ship_to_fingerprint, mapping.NO_ADDRESS_FINGERPRINT)
        self.assertEqual(so._salla_apply_ship_to(_ship_to()), "updated")
        self.assertEqual(so.partner_shipping_id, buyer)
        self.assertEqual((buyer.street, buyer.city, buyer.x_national_short_code),
                         ("1234 Fake Line 1", "FakeCity", "ABCD1234"))
        # identity untouched
        self.assertEqual(buyer.name, "Fake Solo Importer")
        self.assertEqual(buyer.mobile, "+966500000732")

    def test_24_import_with_address_stores_its_fingerprint(self):
        so = self._import(_ship_to(), mobile="500000733", cust_id="9900733")
        self.assertEqual(so.salla_ship_to_fingerprint, _fp(_ship_to()))
        self.assertEqual(so.partner_shipping_id.street, "1234 Fake Line 1")
        # Status-only order.updated right after: nothing.
        n_msgs = len(so.message_ids)
        self.assertEqual(so._salla_apply_ship_to(_ship_to()), "unchanged")
        self.assertEqual(len(so.message_ids), n_msgs)

    def test_25_import_conflict_note_when_reused_contact_keeps_other_code(self):
        if not self.has_code:
            self.skipTest("needs x_national_short_code (wayakit_customization)")
        buyer = self._partner("Fake Conflict Importer", phone="+966500000734",
                              mobile="+966500000734", street="1234 Fake Line 1",
                              street2="Fake District", city="FakeCity", zip="12345",
                              x_national_short_code="QRST1111",
                              email="fake.importer.9900734@example.invalid")
        so = self._import(_ship_to(), mobile="500000734", cust_id="9900734")
        self.assertEqual(so.partner_shipping_id, buyer)
        self.assertEqual(buyer.x_national_short_code, "QRST1111", "import only fills empty")
        notes = so.message_ids.filtered(lambda m: "differs from the one Salla sent"
                                        in (m.body or ""))
        self.assertEqual(len(notes), 1)
        self.assertIn("QRST1111", notes.body)
        self.assertIn("ABCD1234", notes.body)
        self.assertEqual(notes.subtype_id, self.env.ref("mail.mt_note"))
        self.assertNotIn("1 Old Fake Street", notes.body)
        # Only the differing key is listed (street/city equal -> not in the note).
        self.assertNotIn("Street:", notes.body)

    def test_26_import_no_conflict_note_when_contact_matches(self):
        buyer = self._partner("Fake Match Importer", phone="+966500000735",
                              mobile="+966500000735", street="1234 Fake Line 1",
                              street2="Fake District", city=" fakecity ", zip="12345",
                              x_national_short_code="ABCD1234",
                              email="fake.importer.9900735@example.invalid")
        so = self._import(_ship_to(), mobile="500000735", cust_id="9900735")
        self.assertEqual(so.partner_shipping_id, buyer)
        self.assertFalse(so.message_ids.filtered(
            lambda m: "differs from the one Salla sent" in (m.body or "")))

    def test_27_import_conflict_note_failure_never_blocks_import(self):
        with patch.object(mapping, "address_conflicts", side_effect=ValueError("fake")):
            so = self._import(_ship_to(), mobile="500000736", cust_id="9900736")
        self.assertTrue(so.exists())
        self.assertEqual(so.salla_ship_to_fingerprint, _fp(_ship_to()))

    def test_28_kept_short_code_alerts_inside_quiet_window(self):
        """Customer moved, Salla sent no code: Odoo keeps the OLD building's code next to
        the new street. The incomplete-address cron never sees it (code not empty), so
        Ops get an activity at once, even 3 minutes after the import."""
        if not self.has_code:
            self.skipTest("needs x_national_short_code (wayakit_customization)")
        buyer = self._partner("Fake Kept Code", x_national_short_code="ABCD1234")
        so = self._order(buyer, ship_to=_ship_to(address_line="1 Old Fake Street",
                                                 city="OldCity"))
        self._age(so, 3)
        new = _ship_to(address_line="77 New Fake Road", city="NewCity", short_address="")
        self.assertEqual(so._salla_apply_ship_to(new), "updated")
        self.assertEqual(buyer.x_national_short_code, "ABCD1234")
        acts = self._activities(so)
        self.assertEqual(len(acts), 1)
        self.assertEqual(acts.user_id, self.admin)
        self.assertIn("previous value was kept", acts.note)
        self.assertIn("National short code", acts.note)

    def test_29_same_place_without_code_no_activity_inside_window(self):
        """Same street + city, Salla only changed the postal code and sent no code: the
        kept code is still the right building -> note only, no activity."""
        if not self.has_code:
            self.skipTest("needs x_national_short_code (wayakit_customization)")
        buyer = self._partner("Fake Same Place", street="1234 Fake Line 1",
                              street2="Fake District", city="FakeCity", zip="12345",
                              x_national_short_code="ABCD1234")
        so = self._order(buyer, ship_to=_ship_to())
        self._age(so, 3)
        self.assertEqual(so._salla_apply_ship_to(_ship_to(postal_code="12399",
                                                          short_address="")), "updated")
        self.assertEqual((buyer.zip, buyer.x_national_short_code), ("12399", "ABCD1234"))
        self.assertFalse(self._activities(so))
        self.assertNotIn("was kept", self._last_note(so).body)

    def test_30_invalid_code_and_new_street_one_sentence(self):
        if not self.has_code:
            self.skipTest("needs x_national_short_code (wayakit_customization)")
        buyer = self._partner("Fake Invalid Moved", x_national_short_code="ABCD1234")
        so = self._order(buyer, ship_to=_ship_to(address_line="1 Old Fake Street",
                                                 city="OldCity"))
        self._age(so, 3)
        bad = _ship_to(address_line="77 New Fake Road", city="NewCity",
                       short_address="AB-12")
        self.assertEqual(so._salla_apply_ship_to(bad), "updated")
        body = self._last_note(so).body
        self.assertIn("not valid", body)
        self.assertIn("previous code was kept", body)
        self.assertNotIn("Salla sent no", body, "misleading 'sent no code' text")
        self.assertEqual(len(self._activities(so)), 1, "kept code -> Ops activity")

    def test_31_company_contact_is_shared(self):
        company = self._partner("Fake Company Buyer", is_company=True)
        so = self._order(company, ship_to=_ship_to(address_line="1 Old Fake Street",
                                                   city="OldCity"))
        new = _ship_to(address_line="77 New Fake Road", city="NewCity")
        self.assertEqual(so._salla_apply_ship_to(new), "moved")
        self.assertEqual((company.street, company.city), ("1 Old Fake Street", "OldCity"))
        self.assertEqual(so.partner_shipping_id.parent_id, company)
        self.assertEqual(so.partner_shipping_id.street, "77 New Fake Road")
        self.assertEqual(so.partner_id, company)

    def test_32_parent_of_contacts_is_shared_delivery_child_is_not(self):
        parent = self._partner("Fake Parent Buyer")
        person = self.Partner.create({"name": "Fake Colleague", "type": "contact",
                                      "parent_id": parent.id})
        self.assertEqual(person.street, "1 Old Fake Street", "address synced from parent")
        so = self._order(parent, ship_to=_ship_to(address_line="1 Old Fake Street",
                                                  city="OldCity"))
        new = _ship_to(address_line="77 New Fake Road", city="NewCity")
        self.assertEqual(so._salla_apply_ship_to(new), "moved")
        self.assertEqual(parent.street, "1 Old Fake Street")
        self.assertEqual(person.street, "1 Old Fake Street", "colleague not moved")
        # A contact whose only child is a DELIVERY address is not shared: in place.
        solo = self._partner("Fake Solo With Delivery")
        other_addr = self.Partner.create({"name": "Fake Other Addr", "type": "delivery",
                                          "parent_id": solo.id, "street": "5 Other Fake St",
                                          "city": "OtherCity"})
        so2 = self._order(solo, ship_to=_ship_to(address_line="1 Old Fake Street",
                                                 city="OldCity"))
        self.assertEqual(so2._salla_apply_ship_to(new), "updated")
        self.assertEqual(solo.street, "77 New Fake Road")
        self.assertEqual(other_addr.street, "5 Other Fake St")

    # =============================================================== round 3
    # A NEW delivery address holds only Salla's values (no old code / zip carried
    # over); hand-edited orders imported without an address are protected.

    def test_33_moved_without_code_does_not_copy_old_code(self):
        """Reviewer blocker round 3. Shared contact (repeat customer) with the HOME code;
        the customer switches to an office address without a code. The new child must
        NOT get the home code (the next order would reuse it by street + city and ship
        to the wrong building). Note says so; the incomplete-address cron alerts."""
        if not self.has_code:
            self.skipTest("needs x_national_short_code (wayakit_customization)")
        home = _ship_to(address_line="1 Old Fake Street", city="OldCity",
                        postal_code="11111", district="Old District",
                        short_address="QRST1111")
        buyer = self._partner("Fake Office Mover", street="1 Old Fake Street",
                              street2="Old District", x_national_short_code="QRST1111")
        earlier = self._order(buyer, ship_to=home)
        so = self._order(buyer, ship_to=home, qty=4, discount=15.0)
        self._age(so, 3)
        picking = so._salla_out_pickings()
        office = _ship_to(address_line="9 Office Fake Tower", city="NewCity",
                          district=None, postal_code=None, short_address="")
        self.assertEqual(so._salla_apply_ship_to(office), "moved")
        child = so.partner_shipping_id
        self.assertEqual(child.parent_id, buyer)
        self.assertEqual((child.street, child.city), ("9 Office Fake Tower", "NewCity"))
        self.assertFalse(child.x_national_short_code, "home code NOT copied")
        self.assertFalse(child.zip, "home zip NOT copied")
        self.assertFalse(child.street2, "home district NOT copied")
        self.assertEqual(picking.partner_id, child)
        # Home contact and the earlier order untouched.
        self.assertEqual((buyer.street, buyer.x_national_short_code, buyer.zip),
                         ("1 Old Fake Street", "QRST1111", "11111"))
        self.assertEqual(earlier.partner_shipping_id, buyer)
        body = self._last_note(so).body
        self.assertIn("was not copied", body)
        self.assertIn("National short code", body)
        self.assertNotIn("previous value was kept", body)
        self.assertIn("QRST1111", body)           # old -> new listed
        # Developer's choice: no immediate activity inside the window, the cron does it.
        self.assertFalse(self._activities(so))
        self._age(so, 45)
        SO = self.SO.with_company(self.backend.company_id)
        SO._salla_alert_incomplete_addresses(self.backend)
        acts = self._activities(so)
        self.assertEqual(len(acts), 1)
        self.assertIn("national short code", acts.note)
        # A later change with the same office but a code: the child is not shared
        # (only this order uses it) -> edited in place, code added.
        self.assertEqual(so._salla_apply_ship_to(
            dict(office, short_address="WXYZ9876")), "updated")
        self.assertEqual(child.x_national_short_code, "WXYZ9876")

    def test_34_moved_reuses_child_by_full_match_only(self):
        """The office child created without a code is reused by an exact match (same
        street, city, no code), never matched to a child that holds a code."""
        buyer = self._partner("Fake Reuse Mover", x_national_short_code="QRST1111")
        self._order(buyer, fingerprint="")                     # makes it shared
        office = _ship_to(address_line="9 Office Fake Tower", city="NewCity",
                          district=None, postal_code=None, short_address="")
        first = self._order(buyer, ship_to=_ship_to(address_line="1 Old Fake Street",
                                                    city="OldCity"))
        self.assertEqual(first._salla_apply_ship_to(office), "moved")
        child = first.partner_shipping_id
        second = self._order(buyer, ship_to=_ship_to(address_line="1 Old Fake Street",
                                                     city="OldCity"))
        self.assertEqual(second._salla_apply_ship_to(office), "moved")
        self.assertEqual(second.partner_shipping_id, child, "exact match reused")
        self.assertEqual(len(buyer.child_ids.filtered(lambda c: c.type == "delivery")), 1)
        self.assertEqual(self._code(child), False)

    def test_35_shipped_saved_address_does_not_copy_old_code(self):
        if not self.has_code:
            self.skipTest("needs x_national_short_code (wayakit_customization)")
        buyer = self._partner("Fake Shipped Mover", x_national_short_code="QRST1111")
        so = self._order(buyer, ship_to=_ship_to(address_line="1 Old Fake Street",
                                                 city="OldCity", short_address="QRST1111"))
        picking = self._ship(so)
        self._age(so, 2)
        new = _ship_to(address_line="77 New Fake Road", city="NewCity", postal_code=None,
                       district=None, short_address="")
        self.assertEqual(so._salla_apply_ship_to(new), "shipped")
        self.assertEqual(so.partner_shipping_id, buyer)
        self.assertEqual(picking.partner_id, buyer)
        child = buyer.child_ids.filtered(lambda p: p.type == "delivery")
        self.assertEqual(len(child), 1)
        self.assertEqual(child.street, "77 New Fake Road")
        self.assertFalse(child.x_national_short_code)
        self.assertFalse(child.zip)
        self.assertEqual(buyer.x_national_short_code, "QRST1111")
        acts = self._activities(so)
        self.assertEqual(len(acts), 1)
        self.assertIn("was not copied", acts.note)

    def test_36_none_import_hand_edited_is_protected(self):
        """Round 3 should-fix 2. Imported WITHOUT an address ("none"), then Ops typed the
        address by hand on the delivery contact: Salla echoing another address must not
        overwrite it: differs (note + activity) when it is another place, a silent
        baseline only when it is the same place."""
        if not self.has_code:
            self.skipTest("needs x_national_short_code (wayakit_customization)")
        none = mapping.NO_ADDRESS_FINGERPRINT
        buyer = self._partner("Fake Hand Edited", street=False, city=False)
        so = self._order(buyer, fingerprint=none)
        self._age(so, 20)                         # import 20 min ago
        buyer.write({"street": "5 Hand Typed Fake St", "city": "HandCity",
                     "x_national_short_code": "QRST5678"})   # Ops, after the import
        self.assertTrue(so._salla_address_hand_edited(so.partner_shipping_id))
        # Hand address at another place: never overwritten, never silent.
        self.assertEqual(so._salla_apply_ship_to(_ship_to()), "differs")
        self.assertEqual((buyer.street, buyer.city, buyer.x_national_short_code),
                         ("5 Hand Typed Fake St", "HandCity", "QRST5678"))
        self.assertEqual(so.salla_ship_to_fingerprint, _fp(_ship_to()))
        self.assertTrue(self._activities(so))
        # Hand address that IS Salla's place -> silent baseline.
        buyer3 = self._partner("Fake Hand Edited 3", street=False, city=False)
        so3 = self._order(buyer3, fingerprint=none)
        self._age(so3, 20)
        buyer3.write({"street": "1234 Fake Line 1", "city": "FakeCity",
                      "x_national_short_code": "ABCD1234"})
        self.assertEqual(so3._salla_apply_ship_to(_ship_to()), "baseline")
        self.assertFalse(self._activities(so3))
        # Same, hand street without a code -> differs (note + activity), nothing written.
        buyer2 = self._partner("Fake Hand Edited 2", street=False, city=False)
        so2 = self._order(buyer2, fingerprint=none)
        self._age(so2, 20)
        buyer2.write({"street": "5 Hand Typed Fake St", "city": "HandCity"})
        self.assertEqual(so2._salla_apply_ship_to(_ship_to()), "differs")
        self.assertEqual(buyer2.street, "5 Hand Typed Fake St")
        self.assertFalse(buyer2.x_national_short_code)
        self.assertEqual(len(self._activities(so2)), 1)

    def test_37_none_import_not_edited_still_applies(self):
        """Control for test_36: the import's own writes happen in the import transaction
        (same cr.now()), so they do not count as a hand edit: Salla's address applies."""
        if not self.has_code:
            self.skipTest("needs x_national_short_code (wayakit_customization)")
        buyer = self._partner("Fake Not Edited", street="1 Old Fake Street",
                              city="OldCity", x_national_short_code="QRST1111")
        so = self._order(buyer, fingerprint=mapping.NO_ADDRESS_FINGERPRINT)
        self.assertFalse(so._salla_address_hand_edited(so.partner_shipping_id))
        self.assertEqual(so._salla_apply_ship_to(_ship_to()), "updated")
        self.assertEqual((buyer.street, buyer.x_national_short_code),
                         ("1234 Fake Line 1", "ABCD1234"))
        # A real fingerprint (not "none") is never "hand edited", whatever the dates.
        so2 = self._order(self._partner("Fake FP Order"), ship_to=_ship_to(
            address_line="1 Old Fake Street", city="OldCity"))
        self._age(so2, 20)
        so2.partner_shipping_id.write({"street2": "Fake gate 3"})
        self.assertFalse(so2._salla_address_hand_edited(so2.partner_shipping_id))

    def test_38_none_import_hand_edited_shipped_no_alert(self):
        """Protected + shipped -> baseline: no useless delivery child, no activity."""
        none = mapping.NO_ADDRESS_FINGERPRINT
        buyer = self._partner("Fake Hand Shipped", street=False, city=False)
        so = self._order(buyer, fingerprint=none)
        self._ship(so)
        self._age(so, 60)
        buyer.write({"street": "5 Hand Typed Fake St", "city": "HandCity"})
        self.assertEqual(so._salla_apply_ship_to(_ship_to()), "baseline")
        self.assertFalse(buyer.child_ids)
        self.assertFalse(self._activities(so))
        self.assertEqual(buyer.street, "5 Hand Typed Fake St")
