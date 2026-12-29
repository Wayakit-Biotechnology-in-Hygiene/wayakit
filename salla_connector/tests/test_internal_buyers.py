# -*- coding: utf-8 -*-
"""Odoo test: Team Members Who Buy (v17.0.6.4.0).

Run like test_address_update.py (local throwaway DB only). No HTTP. Every name, phone
and id below is FAKE.
"""
from odoo.tests import TransactionCase, new_test_user, tagged

PHONE = "+966500000123"


@tagged("post_install", "-at_install")
class TestInternalBuyers(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.backend = cls.env["salla.backend"].create({
            "name": "Fake Salla", "company_id": cls.env.company.id})
        cls.founder = new_test_user(
            cls.env, login="fake_founder", groups="base.group_user").partner_id
        cls.founder.write({"phone": PHONE, "mobile": PHONE, "email": "founder@example.com"})
        cls.SO = cls.env["sale.order"]

    def _buyer(self, **over):
        return dict({"ref": "990001", "phone": PHONE, "email": "founder@example.com",
                     "name": "Fake Founder", "address": {}}, **over)

    def test_unlisted_user_never_the_customer(self):
        partner = self.SO._salla_partner(self.backend, self._buyer())[0]
        self.assertNotEqual(partner, self.founder)

    def test_listed_by_phone_then_by_id(self):
        self.backend.internal_buyer_ids = self.founder
        before = self.env["res.partner"].search_count([])
        self.assertEqual(self.SO._salla_partner(self.backend, self._buyer())[0], self.founder)
        self.assertEqual(self.founder.salla_customer_id, "990001")
        # Found again by the saved Salla id; as a guest (no id) by phone or by e-mail
        # alone; and with another Salla account, whose id does not replace the saved one.
        self.assertEqual(self.SO._salla_partner(self.backend, self._buyer())[0], self.founder)
        self.assertEqual(self.SO._salla_partner(
            self.backend, self._buyer(ref="", phone=""))[0], self.founder)
        self.assertEqual(self.SO._salla_partner(
            self.backend, self._buyer(ref="", email=""))[0], self.founder)
        self.assertEqual(self.SO._salla_partner(
            self.backend, self._buyer(ref="990002"))[0], self.founder)
        self.assertEqual(self.founder.salla_customer_id, "990001")
        self.assertEqual(self.env["res.partner"].search_count([]), before)

    def test_listing_one_does_not_open_the_others(self):
        self.backend.internal_buyer_ids = self.founder
        other = new_test_user(
            self.env, login="fake_colleague", groups="base.group_user").partner_id
        self.assertEqual(self.SO._salla_not_buyers(self.backend, self.founder | other), other)
        # Still never edited in place for an address change.
        self.assertIn(self.founder, self.SO._salla_internal_partners(self.founder))

    def test_merge_keeps_the_link(self):
        """The planned clean-up: the duplicate holding the Salla id goes into the
        founder's contact, which must then be the customer of the next order."""
        self.backend.internal_buyer_ids = self.founder
        dup = self.env["res.partner"].create({
            "name": "Fake Founder", "phone": PHONE, "email": "other@example.com",
            "salla_customer_id": "990001"})
        self.assertEqual(self.SO._salla_partner(self.backend, self._buyer())[0], dup)
        self.env["base.partner.merge.automatic.wizard"].create({})._merge(
            (dup | self.founder).ids, self.founder)
        self.env.invalidate_all()
        self.assertFalse(dup.exists())
        self.assertEqual(self.founder.salla_customer_id, "990001")
        self.assertIn(self.founder, self.backend.internal_buyer_ids)
        self.assertEqual(self.SO._salla_partner(self.backend, self._buyer())[0], self.founder)
