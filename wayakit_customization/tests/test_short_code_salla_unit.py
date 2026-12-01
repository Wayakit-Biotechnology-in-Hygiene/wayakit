# -*- coding: utf-8 -*-
"""Standalone self-check for the WhatsApp short code capture (no Odoo needed).

Run:  python3 wayakit_customization/tests/test_short_code_salla_unit.py

Loads models/whatsapp_message_inherit.py with a stubbed ``odoo`` package and
drives ``_wayakit_capture_national_short_code`` with fake records, so the real
decision logic runs: source document lookup (most recent outbound wins),
partner resolution, capture + chatter note, and the confirmation reply that is
skipped ONLY for Salla orders. The outbound send is replaced by a recorder:
nothing is ever sent. Phones, codes and order ids are fake.

The real Odoo version of these scenarios is test_short_code_salla.py.
"""
import os
import re
import sys
import types

# --------------------------------------------------------------- odoo stubs

_odoo = types.ModuleType('odoo')
_api = types.ModuleType('odoo.api')
_models = types.ModuleType('odoo.models')
_tools = types.ModuleType('odoo.tools')
_api.model = lambda f: f
_api.model_create_multi = lambda f: f


class _Model(object):
    pass


_models.Model = _Model
_tools.html2plaintext = lambda html: re.sub(r'<[^>]+>', ' ', html or '')
_odoo.api, _odoo.models, _odoo.tools = _api, _models, _tools
sys.modules.update({'odoo': _odoo, 'odoo.api': _api, 'odoo.models': _models,
                    'odoo.tools': _tools})

sys.path.insert(0, os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'models'))

import whatsapp_message_inherit as wmi  # noqa: E402

# ---------------------------------------------------------------- fakes

ORDER_FIELDS_WITH_SALLA = {'partner_id': 1, 'salla_order_id': 1}
ORDER_FIELDS_NO_SALLA = {'partner_id': 1}


class Partner(object):
    _name = 'res.partner'
    _fields = {'name': 1}

    def __init__(self, name, code=False):
        self.name = name
        self.x_national_short_code = code
        self.notes = []

    def __bool__(self):
        return True

    def sudo(self):
        return self

    def write(self, vals):
        self.__dict__.update(vals)

    def message_post(self, body=None, **kw):
        self.notes.append(str(body))


class Empty(object):
    """Empty recordset stand-in (falsy)."""

    def __bool__(self):
        return False

    def __eq__(self, other):
        return isinstance(other, Empty)


class Order(object):
    _name = 'sale.order'

    def __init__(self, oid, partner, salla_order_id=None, salla_installed=True):
        self.id = oid
        self.partner_id = partner
        self._fields = dict(ORDER_FIELDS_WITH_SALLA if salla_installed
                            else ORDER_FIELDS_NO_SALLA)
        if salla_installed:
            self.salla_order_id = salla_order_id or False
        # else: attribute deliberately absent, like a DB without salla_connector

    def __bool__(self):
        return True

    def exists(self):
        return self


class MailMessage(object):
    def __init__(self, model=False, res_id=False, author=None):
        self.model = model
        self.res_id = res_id
        self.author_id = author or Empty()

    def __bool__(self):
        return True


class Model(object):
    def __init__(self, records=None, search_result=None):
        self.records = records or {}
        self.search_result = search_result

    def browse(self, rid):
        rec = self.records.get(rid)
        return types.SimpleNamespace(exists=lambda: rec if rec is not None else Empty())

    def search(self, domain, limit=None, order=None):
        return self.search_result if self.search_result is not None else Empty()


class Env(dict):
    def __missing__(self, key):
        return Model()


class Msg(wmi.WhatsappMessage):
    """A single whatsapp.message record; also acts as its own recordset."""

    def __init__(self, env, message_type, body, mail_msg, number, outbound=()):
        self.env = env
        self.id = id(self)
        self.message_type = message_type
        self.body = body
        self.mail_message_id = mail_msg
        self.mobile_number_formatted = number
        self._outbound = list(outbound)
        self.sent = []

    def __iter__(self):
        return iter([self])

    def ensure_one(self):
        return self

    def search(self, domain, order=None, limit=None):
        assert ('message_type', '=', 'outbound') in domain
        assert order == 'id desc'
        # newest first, like order='id desc'
        return sorted(self._outbound, key=lambda o: o.id, reverse=True)

    def _wayakit_send_short_code_confirmation(self, short_code):
        self.sent.append(short_code)


class Outbound(object):
    def __init__(self, oid, mail_msg):
        self.id = oid
        self.mail_message_id = mail_msg


NUMBER = '966509990001'
CHANNEL_ID = 7


def _env(orders=(), partner_search=None, channel=None):
    env = Env()
    env['sale.order'] = Model({o.id: o for o in orders})
    env['discuss.channel'] = Model({CHANNEL_ID: channel} if channel else {})
    env['res.partner'] = Model(search_result=partner_search)
    return env


def _inbound(env, body, outbound=(), author=None):
    msg = Msg(env, 'inbound', body,
              MailMessage('discuss.channel', CHANNEL_ID, author), NUMBER, outbound)
    msg._wayakit_capture_national_short_code()
    return msg


def _out_from(oid, order):
    return Outbound(oid, MailMessage('sale.order', order.id))


# ---------------------------------------------------------------- tests

def test_1_website_order_captures_and_replies():
    p = Partner('Fake A')
    order = Order(10, p)  # salla installed, no salla_order_id -> website order
    msg = _inbound(_env([order]), 'My code is JWHB4495 thanks', [_out_from(1, order)])
    assert p.x_national_short_code == 'JWHB4495'
    assert len(p.notes) == 1 and 'JWHB4495' in p.notes[0]
    assert msg.sent == ['JWHB4495']


def test_2_salla_order_captures_note_no_reply():
    p = Partner('Fake B')
    order = Order(11, p, salla_order_id='FAKE-SALLA-1')
    msg = _inbound(_env([order]), 'JWHB4495', [_out_from(1, order)])
    assert p.x_national_short_code == 'JWHB4495'
    assert len(p.notes) == 1 and 'JWHB4495' in p.notes[0]
    assert msg.sent == []


def test_2b_salla_lowercase_in_html_body_no_reply():
    p = Partner('Fake B2')
    order = Order(12, p, salla_order_id='FAKE-SALLA-2')
    msg = _inbound(_env([order]), '<p>Hello</p><p>code: abcd1234</p>', [_out_from(1, order)])
    assert p.x_national_short_code == 'ABCD1234'
    assert msg.sent == []


def test_2c_salla_same_code_again_no_note_no_reply():
    p = Partner('Fake B3', code='JWHB4495')
    order = Order(13, p, salla_order_id='FAKE-SALLA-3')
    msg = _inbound(_env([order]), 'JWHB4495', [_out_from(1, order)])
    assert p.notes == [] and msg.sent == []


def test_2d_most_recent_outbound_salla_wins():
    p = Partner('Fake C')
    web, salla = Order(20, p), Order(21, p, salla_order_id='FAKE-SALLA-4')
    msg = _inbound(_env([web, salla]), 'JWHB4495',
                   [_out_from(1, web), _out_from(2, salla)])
    assert p.x_national_short_code == 'JWHB4495'
    assert msg.sent == []


def test_2e_most_recent_outbound_website_wins():
    p = Partner('Fake D')
    salla, web = Order(30, p, salla_order_id='FAKE-SALLA-5'), Order(31, p)
    msg = _inbound(_env([web, salla]), 'JWHB4495',
                   [_out_from(1, salla), _out_from(2, web)])
    assert msg.sent == ['JWHB4495']


def test_2f_outbound_to_deleted_order_falls_through_to_older_salla():
    # Newest outbound points at an order that no longer exists -> the next one counts.
    p = Partner('Fake E')
    salla = Order(40, p, salla_order_id='FAKE-SALLA-6')
    gone = Outbound(9, MailMessage('sale.order', 999))
    msg = _inbound(_env([salla]), 'JWHB4495', [_out_from(1, salla), gone])
    assert p.x_national_short_code == 'JWHB4495'
    assert msg.sent == []


def test_2g_empty_salla_order_id_is_not_salla():
    p = Partner('Fake F')
    order = Order(41, p, salla_order_id='')
    msg = _inbound(_env([order]), 'JWHB4495', [_out_from(1, order)])
    assert msg.sent == ['JWHB4495']


def test_3_no_source_channel_author_replies():
    p = Partner('Fake G')
    msg = _inbound(_env(), 'JWHB4495', outbound=(), author=p)
    assert p.x_national_short_code == 'JWHB4495'
    assert len(p.notes) == 1
    assert msg.sent == ['JWHB4495']


def test_3b_no_source_phone_fallback_replies():
    p = Partner('Fake H')
    msg = _inbound(_env(partner_search=p), 'JWHB4495', outbound=(), author=None)
    assert p.x_national_short_code == 'JWHB4495'
    assert msg.sent == ['JWHB4495']


def test_3c_outbound_only_from_channel_is_not_a_source():
    # A previous auto-reply lives on discuss.channel: must not count as source.
    p = Partner('Fake I')
    chan_out = Outbound(1, MailMessage('discuss.channel', CHANNEL_ID))
    msg = _inbound(_env(), 'JWHB4495', [chan_out], author=p)
    assert p.x_national_short_code == 'JWHB4495'
    assert msg.sent == ['JWHB4495']


def test_3d_no_partner_at_all_nothing_happens():
    msg = _inbound(_env(), 'JWHB4495', outbound=(), author=None)
    assert msg.sent == []


def test_4_salla_not_installed_replies_without_crash():
    # sale.order has no salla_order_id field nor attribute.
    p = Partner('Fake J')
    order = Order(50, p, salla_installed=False)
    assert not hasattr(order, 'salla_order_id')
    msg = _inbound(_env([order]), 'JWHB4495', [_out_from(1, order)])
    assert p.x_national_short_code == 'JWHB4495'
    assert msg.sent == ['JWHB4495']


def test_is_salla_order_helper():
    f = wmi.WhatsappMessage._wayakit_is_salla_order
    p = Partner('Fake K')
    assert f(None, False) is False
    assert f(None, None) is False
    assert f(None, Empty()) is False
    assert f(None, Order(60, p)) is False
    assert f(None, Order(61, p, salla_installed=False)) is False
    assert f(None, p) is False  # not a sale.order
    assert f(None, Order(62, p, salla_order_id='FAKE-SALLA-7')) is True


def test_outbound_and_no_code_are_ignored():
    p = Partner('Fake L')
    env = _env()
    out = Msg(env, 'outbound', 'We saved ZZZZ9999',
              MailMessage('discuss.channel', CHANNEL_ID, p), NUMBER)
    out._wayakit_capture_national_short_code()
    inb = _inbound(env, 'no code here, only 1234', author=p)
    assert p.x_national_short_code is False and p.notes == []
    assert out.sent == [] and inb.sent == []


def test_resolve_partner_default_arg_looks_up_source():
    p = Partner('Fake M')
    order = Order(70, p, salla_order_id='FAKE-SALLA-8')
    msg = Msg(_env([order]), 'inbound', 'x', MailMessage('discuss.channel', CHANNEL_ID),
              NUMBER, [_out_from(1, order)])
    assert msg._wayakit_resolve_partner() is p
    # False = "already looked up, none": skips 1-2, no author, empty phone search.
    assert msg._wayakit_resolve_partner(False) == Empty()


if __name__ == '__main__':
    for name, fn in sorted(globals().items()):
        if name.startswith('test_'):
            fn()
            print('ok  %s' % name)
    print('all green')
