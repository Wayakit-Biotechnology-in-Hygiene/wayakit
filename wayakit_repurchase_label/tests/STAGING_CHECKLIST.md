# wayakit_repurchase_label: staging checklist (KSA only)

Every Salla order gets one personal 15% code, printed on a 4x6 label that goes inside the box.
The code lasts 15 days from the order (order date = day 0, last day = day 15). A review left
before it ends adds 3 days to the same code, once, if the label was printed.

How to use this list
- "Do" = what to do. "See" = what must happen. If you see something else, stop and write down the
  step number, the order number (S0xxxx) and a screenshot without the code.
- **[Ops]** = KSA team. **[Mafer]** = needs an administrator. **[Shell]** = odoo.sh shell, Mafer or IT.
- Use only the **demo store** and fake customers. Never write a code, a token, a store number or a
  customer name in the ticket.
- Orders with quantity 1 prove little. Use the quantities given here.
- Staging switches most scheduled actions off. Run them by hand: Settings > Technical > Scheduled
  Actions > open it > Run Manually.
  - "Run the codes action" = **Repurchase Labels: Codes**.
  - "Run the review action" = **Salla: Review Rewards**.
  - If a demo order or a cancellation does not reach Odoo, run the Salla order queue action too.

**Orders to prepare in the demo store.** Every SKU must also exist in Odoo. Use delivery, not
pickup. If an order arrives as a quotation, confirm it by hand in Odoo.

| Order | Products | Used in |
|---|---|---|
| 1 | 3 of a Home product (FP-HOM) and 2 of a Pets product (FP-PET) | B, C, F, H |
| 2, 3 | 3 units of any product | D |
| 4, 5 | 2 units of any product | E |
| 6 | 1 line with 5 baby products (FP-HOM-035 or 036), 2 lines with 2 Home products each | F |
| 7 | 3 Pets and 3 Home, new customer | F |
| 8 | 4 of a product with no category (for example an FP-ACC product), new customer | F |
| 9 | 2 of any product, guest buyer | F |
| 10 to 15 | 2 units of any product. **Print the label** of all of them except 14 | H, I |

**Shell helpers.** Paste once per shell session. They stop by themselves if the database is not a
staging copy, and they never print a code.

```python
from datetime import timedelta
from unittest.mock import patch
from odoo import fields
from odoo.addons.salla_connector.models import mapping
from odoo.addons.salla_connector.models.salla_backend import SallaApiError
P = env["ir.config_parameter"].sudo()
assert P.get_param("database.is_neutralized"), "STOP: this is not a staging copy"
b = env["salla.backend"].sudo().search([]).filtered(lambda x: x._salla_store_allowed())
assert len(b) == 1, "STOP: exactly one backend, the demo one, may call Salla (step 2)"
C, API = env["wk.repurchase.coupon"].sudo(), type(env["salla.backend"])

def so(order):          # so("S0xxxx"): the order
    return env["sale.order"].sudo().search([("name", "=", order)])

def day(n=0):           # today in Riyadh, plus n days
    return mapping.riyadh_date(fields.Datetime.now()) + timedelta(days=n)

def rp(order):          # rp("S0xxxx"): the order and its code, without showing the code
    env.cr.commit(); env.invalidate_all()
    o = so(order); c = o.repurchase_coupon_id
    print(order, o.state, "| Salla:", o.salla_status, o.salla_delivery_method, "| date",
          o.date_order, "| deliveries", o._salla_out_pickings().mapped("state"))
    print("   code:", c.state or "NONE", "| category", c.category_id.name, "| printed date",
          c.expiry, "| valid until", c.effective_expiry, "| first print", c.printed_at)
    print("   attempts", c.attempts, "| next try", c.next_try, "| used in",
          c.redeemed_order_id.name, "| error", c.last_error)
    return c

def run():              # the codes action
    C._cron_repurchase_codes(); env.cr.commit()

def down(self, method, path, **kw):      # Salla does not answer
    raise SallaApiError("fake: Salla is down", 503)

real_request = API._request
def lost(self, method, path, **kw):      # Salla creates the code but its answer is lost
    res = real_request(self, method, path, **kw)
    if method == "POST":
        raise SallaApiError("fake: answer lost", 503)
    return res
```

## A. Install and settings

**Do steps 1 and 2 before anything else. The real store must never be touched from staging.**

1. [Mafer] Do: Settings > Technical > System Parameters, search `database.is_neutralized`.
   See: it exists and is true. If not, this is not a safe copy: **stop**.
2. [Mafer] Do: open the parameter `salla_connector.neutralized_store_ids`, then Sales >
   Configuration > Salla > Backends, and compare with the store number of the **demo** store.
   See: the parameter has only the demo store, and the backend you will use is the demo one. The real
   store is **not** in the parameter. If it is, remove it before going on.
3. [Mafer] Do: Apps > Update Apps List > search `wayakit_repurchase_label` > install.
   See: no error in the build log.
4. [Mafer] Do: open the demo backend > page **Repurchase Label**.
   See: **Repurchase Labels is not ticked.** Orders From empty, Discount % 15, Maximum Discount 0,
   Count From "Purchase date", Valid Days 15, Extra Days for a Review 3, Adds to Offers ticked, Not on
   Sale Products not ticked, Excluded Salla Categories empty.
5. [Mafer] Do: run the codes action while the switch is off.
   See: Shipping Labels > **Repurchase Codes** stays empty. Nothing new in the demo store coupons.
6. [Mafer] Do: look at the scheduled action "Repurchase Labels: Codes". See: active, every 15 minutes.
7. [Mafer] Do: Shipping Labels > Configuration > **Label Categories** and **Label Texts**.
   See: 7 categories (Pets, Cars, Sports, Babies, Pilgrims, Home, Generic), each with an Arabic phrase,
   an English phrase and a drawing. Only Generic has no SKU prefixes. One record of texts, no empty field.
8. [Mafer] Do: tick Repurchase Labels with Orders From and Excluded Salla Categories empty, and save.
   See: the form does not save and says what is missing. Then try each value alone and discard it:
   Discount % 0 and 101, Valid Days 0, Extra Days -1, Maximum Discount -1, Excluded Salla Categories
   `abc`. See: a clear message each time.
9. [Mafer] Do: on **Label Categories**, add the prefix FP-PET to Home and save.
   See: refused, the message names Pets and Home. Discard.
10. [Mafer] Do: in the demo store create a hidden test category with 1 product. Then set: Orders From =
    today 00:00, Excluded Salla Categories = the number of that category, page Review Rewards > Store
    URL = the demo store. Tick **Repurchase Labels**. Save.
    See: it saves. Open it again: Orders From shows the right day **and month** (Odoo may read
    month/day/year).
11. [Mafer] Do: **guard test.** Copy the value of `salla_connector.neutralized_store_ids` to a note,
    empty the parameter, and run the codes action with one new demo order confirmed.
    See: no code is created. The log says "skipped, the database is neutralized". **Put the value back.**
12. [Ops] Do: log in as an Inventory user who is not an administrator. Open Shipping Labels.
    See: button "3. Print repurchase labels (Phomemo 4x6)" and menu Repurchase Codes. The list cannot
    be edited. No Configuration menu.

## B. One code per order

13. [Ops] Do: **the first order gets a code.** Confirm order 1 (3 Home + 2 Pets), run the codes action
    **once**, open Repurchase Codes.
    See: one line for the order, state **Created**, and its coupon is in the demo store. If the line stays
    **Pending** with 0 attempts, or there is no line: **stop here and tell the developer.** A bug of this
    kind passed all the offline tests, and nothing else in this list has a meaning without it.
14. [Ops] Do: open that line. See: category Home, Valid Until = order date + 15 days (the date in Riyadh:
    an order placed after midnight there belongs to the new day).
15. [Mafer] Do: demo store > Marketing > Coupons, open that coupon.
    See: 15%, one use in total, one use per customer, works with offers, the test category excluded, no
    maximum amount, code "WK-" and 5 characters. **Its end date is one day after the date in Odoo**:
    this is on purpose, so that the code works all day on day 15.
16. [Ops] Do: run the codes action two more times. See: still one line and one coupon in Salla.
17. [Mafer] Do: confirm a new demo order that Odoo imports as a sale order by itself, and touch nothing.
    See: its code appears within 15 minutes without anybody running the action.
18. [Ops] Do: make one order with **pickup**, and one with only a service such as WAYAPASS (no delivery
    in Odoo). Confirm both and run the codes action. See: no code for them.
19. [Ops] Do: look at an order placed **before** Orders From. See: no code.
20. [Ops] Do: with Repurchase Labels unticked, confirm a new order and validate its only WH/OUT. Tick it
    again and run the codes action. See: **no code**: the box already left.
21. [Ops] Do: the same with an order of 5 units: deliver 2 and leave 3 in a second WH/OUT (backorder).
    See: it gets a code, because one WH/OUT is still open.
22. [Ops] Do: make an order with only a kit (it has a box), and a KAUST order. See: both get a code.
23. [Mafer] Do: search the build log for `WK-`. See: no code in any line.

## C. Reprint: same code, same date

24. [Ops] Do: print the label of order 1 from the order ("Print repurchase label"), then from the
    delivery (WH/OUT), then from its batch.
    See: three times the same code and the same date. Still one line in Repurchase Codes.
25. [Ops] Do: look at "First Printed". See: date and time of the first print; reprints do not change it.
26. [Mafer] Do: change Discount % to 12.5 and Valid Days to 20, save, reprint order 1, then make a new
    order and print it.
    See: order 1 still says 15% and its old date. The new order says 12.5% and has 20 days, and
    "12.5% off your next order" is not cut. **Put 15 and 15 back.**
27. [Ops] Do: reprint order 1 the next day. See: same code, same date.
28. [Shell] Do: `c = rp("S0xxxx"); d = c.expiry; c.expiry = day(-1); env.cr.commit()`, then print that
    order. See: "code expired", no PDF. Undo it: `c.expiry = d; env.cr.commit()`.

## D. Salla is down

29. [Shell] Do: order 2, confirmed, no code yet (if the action already made it, use a new order):
    ```python
    C._create_for_order(so("S0xxxx")); c = rp("S0xxxx")
    with patch.object(API, "_request", down): c._salla_create()
    c = rp("S0xxxx")
    ```
    See: state pending, attempts 1, next try in 5 minutes.
30. [Ops] Do: with that order in the batch, press buttons **1**, **2** and **3**.
    See: 1 (shipping labels) and 2 (Picking Operations) print as always. 3 prints the labels of the
    other orders, and a yellow message that stays open names this order: "code not created in Salla yet".
31. [Ops] Do: press "Print repurchase label" on that order alone. See: a clear message, no empty PDF.
32. [Shell] Do: Salla is back:
    ```python
    before = c.code; c.next_try = "2000-01-01 00:00:00"; env.cr.commit(); run()
    c = rp("S0xxxx"); print(c.code == before)
    ```
    See: state created, `True` (the same code, not a second one). One coupon in the demo store.
33. [Shell] Do: the answer is lost. Order 3, confirmed, no code yet:
    ```python
    C._create_for_order(so("S0xxxx")); c = rp("S0xxxx")
    with patch.object(API, "_request", lost): c._salla_create()
    before = c.code; c.next_try = "2000-01-01 00:00:00"; env.cr.commit(); run()
    c = rp("S0xxxx"); print(c.code == before)
    ```
    See: created, `True`. The demo store has **one** coupon for this order, not two.
34. [Shell] Do: Salla stays down. A new order, confirmed, no code yet:
    ```python
    C._create_for_order(so("S0xxxx")); c = rp("S0xxxx")
    for i in range(4):
        with patch.object(API, "_request", down): c._salla_create()
        env.cr.commit(); print(c.state, c.attempts, c.next_try)
    ```
    See: next try after about 5, 30 and 120 minutes; the 4th time state **failed** and no next try. The
    order has **one** activity "Repurchase code not confirmed" for each Ops Alerts user. The text does not
    show the code. Keep `before = c.code` for the next step.
35. [Mafer] Do: **Retry.** Repurchase Codes > Failed > press **Retry** on that line, then run the codes
    action. See: state Created. In the same shell, `c = rp("S0xxxx"); print(c.code == before)` says `True`.
    The demo store has one coupon for this order.
36. [Ops] Do: look at a Failed line as a user who is not an administrator. See: no Retry button.
37. [Shell] Do: many orders while Salla is down. No other code is Pending. Three new orders, confirmed:
    `with patch.object(API, "_request", down): run()`, then `rp(...)` of the three.
    See: three lines Pending, but **only one** has attempts 1. The action stops at the first failure and
    does not block the import of paid orders. Later, `run()` makes the ones with 0 attempts.

## E. Cancelled orders

38. [Ops] Do: order 4 has its code. **Before** validating the delivery, cancel it in the demo store,
    wait until Odoo shows it cancelled, run the codes action.
    See: state Cancelled in Repurchase Codes. In the demo store the coupon is **off**. Write down what
    the demo store shows: this Salla call was never tested before.
39. [Ops] Do: print the label of order 4. See: "order cancelled", no PDF.
40. [Ops] Do: order 5 has its code. Validate the delivery first, then cancel the order in the demo store.
    Run the codes action.
    See: the code stays Created and still works in Salla (the customer has the label).
41. [Ops] Do: cancel an order **before** it has a code, then run the codes action.
    See: no coupon for it in the demo store.

## F. Category

42. [Ops] Do: order 6 (5 baby products in one line, 4 Home units in two lines). See: **Babies**. Units
    decide, not the number of lines, and a baby SKU that starts with FP-HOM is not Home.
43. [Ops] Do: order 7 (3 Pets, 3 Home). See: Pets **or** Home, never another one. Print it 3 times: the
    category does not change. With several orders like this, both appear.
44. [Ops] Do: a second order of the customer of order 1, with 4 Pets. See: Pets (in total 6 Pets against
    3 Home). Order 1 keeps Home.
45. [Ops] Do: order 8 (no category). See: Generic; the label has the Home phrase and the Home drawing.
46. [Ops] Do: one order with a pack and one with a kit. Write down the SKU and the category it got.
    See: a pack or kit whose SKU has no prefix of the list counts for nothing.
47. [Ops] Do: order 9 (guest). See: the label says "Thank you" and "شكرًا لك" **without a name**. The
    category comes from this order only, not from other guests.

## G. Printing on the Phomemo

Chrome > Print > Phomemo, paper 4x6, scale 100% (actual size), margins none.

48. [Mafer] Do: **fonts first.** Make the PDF of the same batch (3 orders or more) **10 times** and read the
    Arabic of every page each time.
    See: always the same page: thick, bold and normal Cairo, and no letter missing. On a Mac letters were
    lost at random. If it happens here even once: **stop section G and tell the developer** (plan B is one
    Cairo weight for the whole label).
49. [Ops] Do: prepare a batch with at least 10 orders with a code, all categories if possible. Press
    button 1, then button 3.
    See: a PDF with one page per order, 4x6 upright like the Aramex labels (the drawing lies on its side).
50. [Ops] Do: print the 10 labels.
    See on **every** label:
    - Actual size: 152 x 102 mm. No edge is cut, nothing prints on a second label.
    - Arabic letters are joined and in the right order, from right to left. The date reads day, then month.
    - **Cairo font in ALL its weights**: greeting and % very thick, story bold, small text normal. Compare
      page 1 with every other page: on a Mac the fonts were lost at random. One page with another
      font = failed.
    - "مؤسِّستا": the two small marks are on the letter س, and no letter is on top of another.
    - Drawings are clear, black and white, and the last one on the left matches the category.
    - The order number (S0xxxx) is at the top left.
    - The % is the one of the code. The brand is written WAYAKIT.
51. [Ops] Do: put the labels next to the Aramex labels of the batch. See: **same order**.
52. [Ops] Do: scan the QR of 3 labels with an iPhone and an Android phone. See: it opens the store of the
    Store URL (the demo store in staging).
53. [Ops] Do: read the code of 3 labels to another person. See: no letter is confused.
54. [Mafer] Do: change the name of a test contact (fake names) and print each one. First name in English
    with 9, 10 and 22 letters; in Arabic with 7, 8 and 15 letters; only Arabic; only English; "عبد الله"
    and a family name.
    See: long names print smaller. The two greetings never touch and are not cut. Only Arabic: the English
    line says "Thank you". Only English: the Arabic line says "شكرًا لك". "عبد الله" stays whole.
55. [Mafer] Do: name the test contact `Salla customer 12345` (what Odoo writes when a buyer has no name) and
    print. See: "Thank you" and "شكرًا لك" without a name.
56. [Ops] Do: button 2 after button 3. See: Picking Operations on the normal printer, as before.

## H. Review: 3 more days, no 10% coupon

Needs **Review Rewards on** and its Rewards From before the review. How to leave a review and read the
queue: `salla_connector/tests/STAGING_CHECKLIST.md`, section W. The order needs a code in state Created,
its label **printed** ("First Printed" has a date), and status Shipped or later in Salla.

57. [Ops] Do: order 1 (2 products). Review the **first** product. Run the review action.
    See: Repurchase Codes > Valid Until = printed date **+ 3 days** (order of Dec 20: printed Jan 4, now
    Jan 7). The review queue says "code extended until ...". The order has a note without the code.
58. [Mafer] Do: look at the demo store coupons and at the order > Other Info > Salla review.
    See: **no 10% coupon** was created and no coupon e-mail was sent. The 15% coupon has the **same
    code**, its end date is the new date + 1 day, still 15%, one use, same excluded category.
59. [Ops] Do: print the label again. See: the **old** date (day 15). The printed date never changes.
60. [Ops] Do: **second review** on the same order (second product). Run the review action.
    See: "code already extended by a review". Valid Until does not move.
61. [Shell] Do: **last day.** Order 10: `c = rp("S0xxxx"); c.expiry = day(); env.cr.commit()`. Leave a
    review today and run the review action. See: it counts. Valid Until = today + 3.
62. [Shell] Do: **late review.** Order 11: `c = rp("S0xxxx"); c.expiry = day(-1); env.cr.commit()`. Leave
    a review today and run the review action.
    See: "review left after the code expired". Valid Until does not move and **no** 10% coupon is created.
63. [Ops] Do: **code already used.** First do section I with the code of order 12, then review order 12
    (before step 77).
    See: "code already used, nothing to extend". No 10% coupon.
64. [Ops] Do: **label never printed.** Order 14 has a code but "First Printed" is empty. Review it.
    See: the **10% coupon**, as today. The 15% code keeps its date: this customer never saw it.
65. [Ops] Do: review an order that has **no** repurchase code. See: the 10% coupon, as today.
66. [Mafer] Do: set Extra Days for a Review to 0 and review order 13. See: the 10% coupon; the 15% code
    does not change. **Put 3 back.**
67. [Mafer] Do: open the orders of 57, 62 and 63 > Other Info > Salla review. See: the Salla review number
    is filled in, so the review campaigns stop asking that customer.

## I. Redeemed code

The demo checkout may be closed, and orders typed in the Salla panel do not use up a coupon. Try
68 first; if it is not possible, do 69.

68. [Shell] Do: paste `salla_connector/tests/staging_api_orders.py`, then make a demo order of 3 units
    **with the code of order 12**: `c = rp("S0xxxx")`, `create_order([("<SKU>", 3)], coupon=c.code,
    branch_id=<id>, customer_id=<id>)`. Wait for the import.
    See: the new order has a negative line with the code in its name. Repurchase Codes, order 12: **Used
    in Order** = the new order. Write down whether Salla counts one use.
69. [Shell] Do: on a new test quotation add by hand a line with price -45 and this name: "كوبون خصم" and
    the code of order 12. Confirm it. Then `C._link_redemption(so("S0xxxx")); env.cr.commit()`.
    See: same as 68. This does **not** prove what a real Salla order looks like: that is step 83.
70. [Ops] Do: open the line of order 12. See: Sales Brought = total of the new order with VAT; Discount
    Given = the discount with VAT; Days to Repurchase = days between the two orders.
71. [Ops] Do: import an order paid with a **10% review coupon** (WK and 8 characters, no hyphen).
    See: it is not linked to any repurchase code.
72. [Ops] Do: import a second order with the code of order 12 (as in 68 or 69). See: Used in Order does
    not change: the first order counts.
73. [Ops] Do: **the order that used the code is cancelled.** Link an order to the code of order 15, cancel that
    order, then review order 15. See: the review adds 3 days, because the code was not really used.
74. [Ops] Do: after that, import another order with the code of order 15. See: Used in Order = this last one,
    and Sales Brought is its total. Write down whether Salla itself accepts the code again.

## J. Report totals

75. [Ops] Do: Repurchase Codes, use the filters Printed, Used, Expired Unused, Failed; group by Category,
    Week, Status. See: each number matches what you did in B to I. Count by hand once.
76. [Ops] Do: open the pivot. See: Count, Sales Brought, Discount Given, Days to Repurchase. The average of
    days uses only the codes that were used.
77. [Ops] Do: cancel the order that used the code of order 12, then refresh.
    See: Sales Brought, Discount Given and Days go to 0, and it is no longer under Used.
78. [Shell] Do: **uses counted by Salla.** On a created code that nobody used:
    `c = rp("S0xxxx"); c.expiry = day(-3); env.cr.commit(); run(); c = rp("S0xxxx"); print(c.salla_uses, c.usage_checked)`
    See: `0 True`. If the log says "coupon statistics not readable, keys ...", copy the **key names** for
    the developer.
79. [Ops] Do: open the same list from Sales > Reporting > Repurchase Codes. See: the same lines.

## K. Before switching on in production

Nothing here is done without Mafer's OK. Install with the switch **off**, then:

80. **Review campaigns first.** Today they ask for the review on day 14 and promise a 10% coupon. With this
    module on, those customers get 3 more days on their 15% code, **not** a 10% coupon. Change the day
    (day 7) and the text of the e-mails and the WhatsApp **before** ticking Repurchase Labels.
81. **Only customers who got a label.** In Marketing Automation, the day 7 and day 12 messages filter on orders
    whose repurchase code was **printed**: Repurchase Codes > First Printed is set
    (`repurchase_coupon_ids.printed_at`). See: an order with a printed label is in the audience; order 14
    (never printed) and an order without a code are not. They must not read about a code they never saw.
82. **Is the box there before day 7?** Salla never says that Aramex delivered. Ops gives the real delivery
    dates of 20 to 30 orders. If many arrive after day 7, Mafer decides before the start.
83. **One real redemption test in the real store, approved by Mafer first.** One code, one small order.
    See: 15% is right; it adds to the store's offer; no discount on WAYAPASS and kits; a second use is
    refused; it still works on the last printed day; Odoo links the order (Used in Order). Also with a
    real code: a review of an order with a printed label moves the end date and does not reset the use count.
84. **Texts.** Dalal approved the Arabic (2026-12-29). Any change after that goes back to her. An **area
    lead** approves every customer text: label, new review e-mails, WhatsApp. One question is open for Dalal
    or Luisa: the Pilgrims phrase says Hajj and Umrah in Arabic, but only Umrah in English.
85. **Excluded category.** Mafer checks that the hidden category in the real store has **all** WAYAPASS and
    **all** kits, and types its number in Excluded Salla Categories.
86. **Printing.** Section G passed on the real Phomemo, and Mafer saw a photo of the 10 labels.
87. **People.** Ops Alerts users are set on the backend. Ops knows: button 3 after button 1, one label in
    each box. An order in the yellow message can still ship: the shipping labels never wait for the code.
    An administrator knows the Retry button for Failed codes.
88. **Orders From** = the moment of the start. Save, open again, check day and month. Older orders get no
    code.
89. First day: look at Repurchase Codes every few hours. See: no Failed, one line per order that ships, no
    code in the log.
90. **To stop:** untick Repurchase Labels. See: no new codes. The codes already printed keep working.

## Not proven until steps 68 and 83

- Salla's answer when a coupon is switched off, gets a new end date, or is asked for its uses.
- Whether Salla counts the last day in full (that is why it gets one day more than the label).
- The name of the discount line in a real order paid with the code.
