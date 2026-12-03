# -*- coding: utf-8 -*-
"""Odoo test: sale.order.x_national_short_code follows the DELIVERY address (1.0.57).

Run (local throwaway DB only):
  cd odoo-17.0 && ~/miniconda3/envs/odoo17/bin/python odoo-bin -c ../odoo.conf \
      -d cw_test -u wayakit_customization --test-enable \
      --test-tags /wayakit_customization --stop-after-init

The WhatsApp confirmation send is patched: nothing reaches WhatsApp. Every name,
phone and short code is FAKE. Does not need salla_connector.
"""
from unittest.mock import patch

from odoo.tests import Form, TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestDeliveryShortCode(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Partner = cls.env['res.partner']
        cls.customer = Partner.create({'name': 'Fake Code Customer',
                                       'phone': '+966500000301',
                                       'x_national_short_code': 'AAAA1111'})
        cls.child = Partner.create({'name': 'Fake Code Receiver', 'type': 'delivery',
                                    'parent_id': cls.customer.id,
                                    'street': '9 Fake Delivery St',
                                    'x_national_short_code': 'BBBB2222'})
        cls.child_no_code = Partner.create({'name': 'Fake Receiver No Code',
                                            'type': 'delivery',
                                            'parent_id': cls.customer.id,
                                            'street': '10 Fake Delivery St'})
        cls.bare = Partner.create({'name': 'Fake No Code Customer'})
        cls.product = cls.env['product.product'].create({'name': 'Fake Soap', 'type': 'consu',
                                                         'list_price': 5.0})

    def _order(self, partner, ship=None):
        return self.env['sale.order'].create({
            'partner_id': partner.id,
            'partner_shipping_id': (ship or partner).id,
            'order_line': [(0, 0, {'product_id': self.product.id, 'product_uom_qty': 3,
                                   'discount': 10.0})],
        })

    # ------------------------------------------------------------- compute
    def test_compute_delivery_code_only(self):
        """The delivery address's code only (Mafer, 2026-12-03): a delivery address
        without one shows EMPTY, never the customer's (another building)."""
        self.assertEqual(self._order(self.customer, self.child).x_national_short_code,
                         'BBBB2222', 'the delivery address code')
        self.assertEqual(self._order(self.customer).x_national_short_code, 'AAAA1111',
                         'ships to the customer: the customer is the delivery address')
        self.assertFalse(self._order(self.customer, self.child_no_code).x_national_short_code,
                         "no fallback to the customer's code")
        self.assertFalse(self._order(self.bare).x_national_short_code)

    def test_compute_follows_delivery_change(self):
        order = self._order(self.customer, self.child)
        self.child.x_national_short_code = 'CCCC3333'
        self.assertEqual(order.x_national_short_code, 'CCCC3333')
        order.partner_shipping_id = self.customer
        self.assertEqual(order.x_national_short_code, 'AAAA1111')
        order.partner_shipping_id = self.child_no_code
        self.assertFalse(order.x_national_short_code)

    # ------------------------------------------------------------- inverse
    def test_inverse_writes_delivery_address(self):
        order = self._order(self.customer, self.child)
        order.x_national_short_code = 'dddd4444'
        self.assertEqual(self.child.x_national_short_code, 'DDDD4444')
        self.assertEqual(self.customer.x_national_short_code, 'AAAA1111', 'customer untouched')
        order.invalidate_recordset(['x_national_short_code'])   # what the next read shows
        self.assertEqual(order.x_national_short_code, 'DDDD4444')

    def test_inverse_on_child_without_code(self):
        order = self._order(self.customer, self.child_no_code)
        order.x_national_short_code = 'EEEE5555'
        self.assertEqual(self.child_no_code.x_national_short_code, 'EEEE5555')
        self.assertEqual(self.customer.x_national_short_code, 'AAAA1111')

    def test_inverse_clear_empties_delivery_only(self):
        order = self._order(self.customer, self.child)
        order.x_national_short_code = False
        self.assertFalse(self.child.x_national_short_code)
        self.assertEqual(self.customer.x_national_short_code, 'AAAA1111')
        order.invalidate_recordset(['x_national_short_code'])
        self.assertFalse(order.x_national_short_code, "no fallback to the customer's code")

    def test_form_change_delivery_does_not_copy_customer_code(self):
        """Picking a delivery address WITHOUT a code in the form must not stamp the
        customer's code onto it on save: that code belongs to another place."""
        order = self._order(self.customer, self.child)
        with Form(order) as form:
            form.partner_shipping_id = self.child_no_code
            self.assertFalse(form.x_national_short_code, "customer's code shown")
        self.assertEqual(order.partner_shipping_id, self.child_no_code)
        self.assertFalse(self.child_no_code.x_national_short_code,
                         "customer's code copied onto the new delivery address")
        self.assertEqual(self.child.x_national_short_code, 'BBBB2222')

    def test_form_new_order_delivery_without_code(self):
        with Form(self.env['sale.order']) as form:
            form.partner_id = self.customer
            form.partner_shipping_id = self.child_no_code
            with form.order_line.new() as line:
                line.product_id = self.product
                line.product_uom_qty = 3
        self.assertFalse(self.child_no_code.x_national_short_code,
                         "customer's code copied onto the delivery address")
        self.assertEqual(self.customer.x_national_short_code, 'AAAA1111')

    def test_form_typed_code_for_delivery_without_code_is_saved(self):
        """A code the user TYPES for a delivery address without one is saved there,
        even when it equals the customer's own code."""
        order = self._order(self.customer, self.child)
        with Form(order) as form:
            form.partner_shipping_id = self.child_no_code
            form.x_national_short_code = 'aaaa1111'
        self.assertEqual(self.child_no_code.x_national_short_code, 'AAAA1111')
        self.assertEqual(self.customer.x_national_short_code, 'AAAA1111', 'customer untouched')

    def test_form_switch_to_delivery_with_code_shows_it(self):
        order = self._order(self.customer, self.child_no_code)
        with Form(order) as form:
            self.assertFalse(form.x_national_short_code)
            form.partner_shipping_id = self.child
            self.assertEqual(form.x_national_short_code, 'BBBB2222')
        self.assertEqual(self.child.x_national_short_code, 'BBBB2222')
        self.assertEqual(self.customer.x_national_short_code, 'AAAA1111')
        self.assertFalse(self.child_no_code.x_national_short_code)

    # -------------------------------------------------------------- search
    def test_search(self):
        SO = self.env['sale.order']
        on_child = self._order(self.customer, self.child)
        on_customer = self._order(self.customer)
        on_child_no_code = self._order(self.customer, self.child_no_code)
        none = self._order(self.bare)
        mine = on_child | on_customer | on_child_no_code | none

        def found(domain):
            return SO.search(domain + [('id', 'in', mine.ids)])

        self.assertEqual(found([('x_national_short_code', '=', 'BBBB2222')]), on_child)
        self.assertEqual(found([('x_national_short_code', '=', 'AAAA1111')]), on_customer)
        self.assertEqual(found([('x_national_short_code', 'ilike', 'bbbb')]), on_child)
        self.assertEqual(found([('x_national_short_code', '=', False)]),
                         on_child_no_code | none)
        self.assertEqual(found([('x_national_short_code', '!=', False)]),
                         on_child | on_customer)
        self.assertEqual(found([('x_national_short_code', '!=', 'AAAA1111')]),
                         on_child | on_child_no_code | none)
        self.assertEqual(found([('x_national_short_code', 'in', ['BBBB2222', 'AAAA1111'])]),
                         on_child | on_customer)

    # ------------------------------------------------------ WhatsApp capture
    def test_whatsapp_capture_writes_delivery_address(self):
        number = '966500000777'
        order = self._order(self.customer, self.child)
        mail_out = self.env['mail.message'].create({
            'model': 'sale.order', 'res_id': order.id, 'body': 'Fake template body',
            'message_type': 'whatsapp_message'})
        WaMessage = self.env['whatsapp.message']
        WaMessage.create({'message_type': 'outbound', 'mail_message_id': mail_out.id,
                          'mobile_number': '+' + number,
                          'mobile_number_formatted': number, 'state': 'sent'})
        channel = self.env['discuss.channel'].create({'name': 'Fake code channel'})
        mail_in = self.env['mail.message'].create({
            'model': 'discuss.channel', 'res_id': channel.id,
            'body': '<p>my code is ffff6666</p>', 'message_type': 'whatsapp_message'})
        with patch.object(type(WaMessage), '_wayakit_send_short_code_confirmation',
                          autospec=True) as send:
            WaMessage.create({'message_type': 'inbound', 'mail_message_id': mail_in.id,
                              'mobile_number': '+' + number,
                              'mobile_number_formatted': number, 'state': 'received'})
        self.assertEqual(self.child.x_national_short_code, 'FFFF6666')
        self.assertEqual(self.customer.x_national_short_code, 'AAAA1111', 'customer untouched')
        self.assertEqual(order.x_national_short_code, 'FFFF6666')
        is_salla = 'salla_order_id' in order._fields and order.salla_order_id
        self.assertEqual(send.call_count, 0 if is_salla else 1)

    def test_whatsapp_capture_order_shipping_to_customer_writes_customer(self):
        """~95% of website orders: delivery address == customer. No visible change."""
        number = '966500000779'
        customer = self.env['res.partner'].create({'name': 'Fake Same Ship Customer',
                                                   'phone': '+' + number})
        order = self._order(customer)
        mail_out = self.env['mail.message'].create({
            'model': 'sale.order', 'res_id': order.id, 'body': 'Fake template body',
            'message_type': 'whatsapp_message'})
        WaMessage = self.env['whatsapp.message']
        WaMessage.create({'message_type': 'outbound', 'mail_message_id': mail_out.id,
                          'mobile_number': '+' + number,
                          'mobile_number_formatted': number, 'state': 'sent'})
        channel = self.env['discuss.channel'].create({'name': 'Fake code channel 3'})
        mail_in = self.env['mail.message'].create({
            'model': 'discuss.channel', 'res_id': channel.id,
            'body': '<p>JJJJ9999</p>', 'message_type': 'whatsapp_message'})
        with patch.object(type(WaMessage), '_wayakit_send_short_code_confirmation',
                          autospec=True):
            WaMessage.create({'message_type': 'inbound', 'mail_message_id': mail_in.id,
                              'mobile_number': '+' + number,
                              'mobile_number_formatted': number, 'state': 'received'})
        self.assertEqual(customer.x_national_short_code, 'JJJJ9999')
        self.assertEqual(order.x_national_short_code, 'JJJJ9999')
        self.assertFalse(self.child.x_national_short_code == 'JJJJ9999')

    def test_whatsapp_capture_without_order_writes_resolved_partner(self):
        """No source document: the author (phone fallback) gets it, as before."""
        channel = self.env['discuss.channel'].create({'name': 'Fake code channel 2'})
        mail_in = self.env['mail.message'].create({
            'model': 'discuss.channel', 'res_id': channel.id, 'body': 'GGGG7777',
            'message_type': 'whatsapp_message', 'author_id': self.bare.id})
        WaMessage = self.env['whatsapp.message']
        with patch.object(type(WaMessage), '_wayakit_send_short_code_confirmation',
                          autospec=True):
            WaMessage.create({'message_type': 'inbound', 'mail_message_id': mail_in.id,
                              'mobile_number': '+966500000778',
                              'mobile_number_formatted': '966500000778',
                              'state': 'received'})
        self.assertEqual(self.bare.x_national_short_code, 'GGGG7777')

    # ------------------------------------------- round 3: note on the source order
    def _capture(self, order, number, body, channel_name):
        """Outbound WhatsApp from `order` to `number`, then an inbound reply `body`."""
        mail_out = self.env['mail.message'].create({
            'model': 'sale.order', 'res_id': order.id, 'body': 'Fake template body',
            'message_type': 'whatsapp_message'})
        WaMessage = self.env['whatsapp.message']
        WaMessage.create({'message_type': 'outbound', 'mail_message_id': mail_out.id,
                          'mobile_number': '+' + number,
                          'mobile_number_formatted': number, 'state': 'sent'})
        channel = self.env['discuss.channel'].create({'name': channel_name})
        mail_in = self.env['mail.message'].create({
            'model': 'discuss.channel', 'res_id': channel.id, 'body': body,
            'message_type': 'whatsapp_message'})
        with patch.object(type(WaMessage), '_wayakit_send_short_code_confirmation',
                          autospec=True):
            WaMessage.create({'message_type': 'inbound', 'mail_message_id': mail_in.id,
                              'mobile_number': '+' + number,
                              'mobile_number_formatted': number, 'state': 'received'})

    def _code_notes(self, order):
        return order.message_ids.filtered(
            lambda m: 'received via WhatsApp' in (m.body or ''))

    def test_whatsapp_capture_notes_the_order(self):
        """The order the code came from gets an internal note naming the address that
        took it; the same code again changes nothing and adds no second note."""
        order = self._order(self.customer, self.child)
        self._capture(order, '966500000781', '<p>code kkkk1234 thanks</p>', 'Fake note ch')
        self.assertEqual(self.child.x_national_short_code, 'KKKK1234')
        notes = self._code_notes(order)
        self.assertEqual(len(notes), 1)
        self.assertIn('KKKK1234', notes.body)
        self.assertIn(self.child.display_name, notes.body)
        self.assertEqual(notes.subtype_id, self.env.ref('mail.mt_note'))
        # Same code again: no write, no new note.
        self._capture(order, '966500000781', '<p>KKKK1234</p>', 'Fake note ch 2')
        self.assertEqual(len(self._code_notes(order)), 1)
        # A corrected code: new note with the new value (latest wins).
        self._capture(order, '966500000781', '<p>LLLL5678</p>', 'Fake note ch 3')
        self.assertEqual(self.child.x_national_short_code, 'LLLL5678')
        self.assertEqual(len(self._code_notes(order)), 2)

    def test_whatsapp_capture_note_failure_keeps_code(self):
        """Best effort: a failing note never undoes the captured code."""
        order = self._order(self.customer, self.child_no_code)
        SaleOrder = type(self.env['sale.order'])
        real_post = SaleOrder.message_post

        def boom(rec, *args, **kwargs):
            if 'received via WhatsApp' in str(kwargs.get('body', '')):
                raise ValueError('fake note failure')
            return real_post(rec, *args, **kwargs)

        with patch.object(SaleOrder, 'message_post', autospec=True, side_effect=boom):
            self._capture(order, '966500000782', '<p>MMMM4321</p>', 'Fake note ch 4')
        self.assertEqual(self.child_no_code.x_national_short_code, 'MMMM4321')
        self.assertEqual(order.x_national_short_code, 'MMMM4321')
        self.assertFalse(self._code_notes(order))
