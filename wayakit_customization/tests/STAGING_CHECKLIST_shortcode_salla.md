# Staging checklist: WhatsApp short code, no auto-reply for Salla orders (v1.0.53)

Change: an inbound WhatsApp with a National Address short code (e.g. `JWHB4495`) is still
stored on the customer (+ chatter note), but the automatic "We saved your short code"
reply is **skipped when the conversation comes from a Salla order** (`salla_order_id` set).
Website/other orders and conversations without a source document still get the reply.
Company: **KSA** (short codes are Saudi only).

Pure logic, no Odoo: `python3 wayakit_customization/tests/test_short_code_salla_unit.py`
(expects `all green`).

Why a shell script and not the UI: staging is a neutralized copy of prod, so its WhatsApp
account has a dummy token and Meta delivers real replies to **prod**, never to staging. An
inbound message cannot be produced by texting the number. The script below creates fake
records, replaces the outbound send with a recorder (nothing is sent) and **rolls
everything back** at the end, so the staging DB is left untouched. It creates no users.

## Steps

1. After the `mainTest` push, wait for the staging build to go green. Apps > search
   `wayakit_cutomization` (sic): version **17.0.1.0.53** / `1.0.53`. If it still shows
   1.0.52, click Upgrade (staging DB is not refreshed by a push).
2. Regression in the UI: open any KSA customer that already has a "National Address Short
   Code": the field still shows on the contact and on its sale orders. Do not edit it.
3. odoo.sh > the staging build > **Shell** tab, run `odoo-bin shell`, paste the script
   below, then press Enter twice.
4. Expected output (ids will differ):
   ```
   salla_order_id field present: True
   case1 website order -> code JWHB4495 note 1 replies ['JWHB4495']
   case2 salla order   -> code QQQQ1111 note 1 replies []
   case3 no source     -> code ABCD1234 note 1 replies ['ABCD1234']
   case4 no salla fld  -> code WXYZ5678 note 1 replies ['WXYZ5678']
   ROLLED BACK
   ```
   Any other line = fail: copy the full output to the lead. If the first line says `False`,
   salla_connector is not installed on staging: case 2 is then not meaningful (report it).
5. Make sure the last line is `ROLLED BACK`. If the script stopped with an error before
   that, type `env.cr.rollback()` and Enter before leaving the shell.

```python
from unittest.mock import patch
WA = env['whatsapp.message']
calls = []
def rec(self, code):
    calls.append(code)
P = env['res.partner'].create({'name': 'ZZ Staging Shortcode Test (fake)'})
CH = env['discuss.channel'].create({'name': 'ZZ staging shortcode (fake)'})
print('salla_order_id field present:', 'salla_order_id' in env['sale.order']._fields)

def outbound(order, num):
    mm = env['mail.message'].create({'model': 'sale.order', 'res_id': order.id, 'body': 'fake', 'message_type': 'whatsapp_message'})
    WA.create({'message_type': 'outbound', 'mail_message_id': mm.id, 'mobile_number': '+' + num, 'mobile_number_formatted': num, 'state': 'sent'})

def inbound(body, num, author=None):
    mm = env['mail.message'].create({'model': 'discuss.channel', 'res_id': CH.id, 'body': body, 'message_type': 'whatsapp_message', 'author_id': author.id if author else False})
    calls.clear()
    with patch.object(type(WA), '_wayakit_send_short_code_confirmation', rec):
        WA.create({'message_type': 'inbound', 'mail_message_id': mm.id, 'mobile_number': '+' + num, 'mobile_number_formatted': num, 'state': 'received'})
    return list(calls)

def notes(code):
    return env['mail.message'].search_count([('model', '=', 'res.partner'), ('res_id', '=', P.id), ('body', 'ilike', code)])

try:
    o1 = env['sale.order'].create({'partner_id': P.id})
    outbound(o1, '966500000901')
    r = inbound('My code is JWHB4495', '966500000901')
    print('case1 website order -> code', P.x_national_short_code, 'note', notes('JWHB4495'), 'replies', r)
    o2 = env['sale.order'].create({'partner_id': P.id})
    if 'salla_order_id' in o2._fields:
        o2.write({'salla_order_id': 'ZZ-FAKE-SALLA-0001'})
    outbound(o2, '966500000902')
    r = inbound('QQQQ1111', '966500000902')
    print('case2 salla order   -> code', P.x_national_short_code, 'note', notes('QQQQ1111'), 'replies', r)
    r = inbound('abcd1234', '966500000903', author=P)
    print('case3 no source     -> code', P.x_national_short_code, 'note', notes('ABCD1234'), 'replies', r)
    flds = type(env['sale.order'])._fields
    with patch.dict(flds):
        flds.pop('salla_order_id', None)
        r = inbound('WXYZ5678', '966500000902')  # same number as the Salla order
    print('case4 no salla fld  -> code', P.x_national_short_code, 'note', notes('WXYZ5678'), 'replies', r)
finally:
    env.cr.rollback()
    print('ROLLED BACK')
```

## After go-live (prod, read-only)

6. When a real Salla customer next replies with a short code, check the customer's chatter:
   the "short code captured via WhatsApp" note is there, and the WhatsApp conversation has
   **no** bilingual "We saved your National Address short code" reply after it. For a
   website-order customer the reply must still appear. Check only; do not edit records.
