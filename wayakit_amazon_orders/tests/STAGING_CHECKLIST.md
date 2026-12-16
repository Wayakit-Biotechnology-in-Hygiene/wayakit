# wayakit_amazon_orders — staging checklist (odoo.sh)

Staging = branch code + a copy of the prod DB. Company: **KSA** (id 1).
On 2026-12-16 prod had 14 Amazon orders (S02995–S03007, S03073), all FBA, all "To invoice", none invoiced.

## v17.0.1.3.0 — automatic invoice ON (decision 2026-12-16, Ismail)

What changes:
- An Amazon order creates its invoice automatically as soon as it is imported, **posted** and
  reported to ZATCA as a **Simplified Tax Invoice (B2C)**, even if Amazon marks the buyer address
  as "Commercial".
- Amount = what the customer paid (products + shipping + gift wrap − promotions, as on the order).
  Amazon's commission is NOT deducted and has no line of its own.
- Journal = the normal **Customer Invoices** journal, normal receivable account (no Amazon journal).
- Switches are now ON by default. Emergency stop: system parameter
  `wayakit_amazon_orders.auto_invoice` = `False` (no invoices) or
  `wayakit_amazon_orders.auto_post_invoices` = `False` (invoices stay in draft).
- On upgrade, the old switch values are removed and `auto_invoice_since` is reset to the upgrade
  time: orders imported before the upgrade are NOT invoiced automatically (only by hand, section D).

> **ZATCA safety in staging (two locks):**
> 1. odoo.sh neutralizes the staging DB: `database.is_neutralized` = True and Odoo's ZATCA module
>    switches the company to **Sandbox** mode. All scheduled actions (Amazon sync, ZATCA sending,
>    our safety net) are **inactive** in staging.
> 2. New in this version: if the DB is neutralized but the company is still in ZATCA **Production**
>    mode, the module does NOT post: the invoice stays in draft and the order gets a note
>    "left in draft because this is a copy of production…".
> Never switch staging to Production mode, and never press "Process now" on a ZATCA document
> before checking 1.

### G. Before anything (staging)
1. Settings → Technical → System Parameters: `database.is_neutralized` = True.
2. Accounting → Settings → ZATCA: API mode = **Sandbox** (NOT Production). If it says Production,
   STOP and tell IT.
3. Apps: **Wayakit Amazon Orders** version 17.0.1.3.0 (upgrade it if the build did not).
4. System Parameters: `wayakit_amazon_orders.auto_invoice` and `…auto_post_invoices` do NOT exist;
   `…auto_invoice_since` = upgrade time.

### H. New Amazon order → posted simplified invoice
Staging has no Amazon sync (inactive cron, and it must not be run from staging). Simulate the
import like on 2026-12-14: temporary server action on Sales Order (code) that creates an FBA
order the way the connector does, then calls `env['amazon.account'].browse(<account id>)._generate_stock_moves(order)`.
Delete the temporary action afterwards.
1. The order: tag "Amazon Order KSA", invoice status "Fully invoiced".
2. Its invoice: state **Posted**, journal **Customer Invoices**, Reference = Amazon order number,
   Source = S0xxxx, total = order total (no commission line, no extra line).
3. Print the invoice: title **Simplified Tax Invoice**.
4. Partner of the order switched to **Company** (simulates an Amazon "Commercial" address) → the
   invoice is still Simplified (step 3) and the ZATCA document is "reporting", not "clearance".
5. ZATCA tab of the invoice: document "To send" (nothing sent: the sending cron is inactive). Only
   if G.2 = Sandbox you may press "Process now": it goes to the ZATCA **sandbox** (401 expected,
   staging has no sandbox onboarding, same as 2026-12-14).

### I. Lock 2 (staging only, optional)
Do NOT change the company to Production (it cannot be undone). The lock is checked in code review:
`sale_order._wk_zatca_prod_blocked`.

### J. Kill switches
1. Parameter `wayakit_amazon_orders.auto_post_invoices` = `False` → new simulated order: invoice in
   **Draft**. Delete the parameter afterwards.
2. Parameter `wayakit_amazon_orders.auto_invoice` = `False` → new simulated order: no invoice,
   status "To invoice". Delete the parameter afterwards.

### K. Orders imported before the upgrade
1. The 14 existing Amazon orders are still "To invoice" after the upgrade (cron does not touch them).
2. Server action "Amazon: invoice pending Amazon orders (all dates)" now **posts** the invoices.
   In prod run it only after Ismail decides about the old orders (late ZATCA reporting).

### Result 2026-12-16 (staging maintest-44027223, mainTest 3e816fa / 92d3f3f)
The staging build was updated in place: the DB still holds the 2026-12-14 test data (the old Amazon
orders are already invoiced there), so **K.1 cannot be checked on this DB**.
- **G OK**: `database.is_neutralized` = true; ZATCA API mode **Sandbox** on all companies (KSA id 1
  included); module 17.0.1.3.0 installed; `auto_invoice` / `auto_post_invoices` absent;
  `auto_invoice_since` = 2026-12-16 13:31:42 UTC. Amazon sync and "EDI: Perform web services
  operations" scheduled actions inactive; "Amazon: invoice new Amazon orders (safety net)" active.
- **H OK** (simulated import with a temporary server action copying the lines of S03007, deleted after):
  - TEST-WK-0004, person buyer → S03073 → **INV/2026/12/0260 Posted**.
  - TEST-WK-0005, company buyer → S03074 → **INV/2026/12/0261 Posted**.
  - Both: tag Amazon Order KSA, Fully invoiced, journal Customer Invoices, receivable 120010,
    Reference = Amazon number, Source = S0xxxx, total 38.65 = order total. Lines = product +
    Amazon shipping with 100% discount (free shipping, as on the real order); no commission line.
  - PDF title **Simplified Tax Invoice** with QR for both (company buyer included).
  - ZATCA document "To send", nothing sent ("Process now" not pressed).
  - TEST-WK-0002 / 0003 (S03071 / S03072, INV/2026/12/0258 / 0259, 42.65) are a bad test copy (the
    shipping discount was not copied): ignore them.
- **I OK** (no data changed): on this neutralized DB `_wk_zatca_prod_blocked` = False for the real
  KSA company (Sandbox) and **True** for an in-memory company in Production mode → posting blocked.
- **J OK**: `auto_post_invoices` = False → TEST-WK-0006 S03075, invoice **Draft** 38.65, no ZATCA
  document. `auto_invoice` = False → TEST-WK-0007 S03076, no invoice, "To invoice" (the safety-net
  cron invoices it on its next run once the switch is removed). Both parameters deleted afterwards.
- **K.1 OK**: TEST-WK-0008 (S03077) imported with `auto_invoice` = False and dated 2026-12-15 (before
  `auto_invoice_since`); safety-net cron run → S03077 NOT invoiced, while S03076 (after the upgrade)
  was invoiced and posted (INV/2026/12/0262, 38.65).
- **K.2 OK**: server action "Amazon: invoice pending Amazon orders (all dates)" → "1 invoices created
  out of 1" → S03077 **INV/2026/12/0263 Posted**, Customer Invoices, 38.65. Second run → "0 … out of 0".
- **H.5 (Process now, Sandbox checked first)**: INV/2026/12/0260 not sent: Odoo stops before calling
  ZATCA, "Cannot post invoice while chain head (INV/2026/12/0257) has not been posted" (0257 = the
  2026-12-14 test, rejected with 401 because staging has no sandbox onboarding). Staging limitation,
  not a module issue.
- Test partners left in staging: "TEST WK Amazon Person", "TEST WK Amazon Commercial".
- Still unproven: acceptance by ZATCA (staging has no sandbox onboarding).

---

## History (v17.0.1.2.x, switches OFF by default)

## 0. Switches (v17.0.1.2.0)
- `wayakit_amazon_orders.auto_invoice` = `True` → automatic invoice on import + hourly cron. Missing/other → NO
  automatic invoice (only tags; the manual "all dates" server action still works).
- `wayakit_amazon_orders.auto_post_invoices` = `True` → those invoices are posted (ZATCA). Missing → draft.
- Sections C and E need `auto_invoice = True` first.

## A. Install
1. Apps → Update Apps List → install **Wayakit Amazon Orders**. No errors.
2. Settings → Technical → System Parameters: `wayakit_amazon_orders.auto_invoice_since` = install time.
3. Settings → Technical → Scheduled Actions: "Amazon: invoice new Amazon orders (safety net)", active, hourly.

## B. Tag "Amazon Order KSA"
1. Sales → Orders → filter **Amazon orders**: all of them carry **Amazon Order KSA** (13 on 2026-12-14).
2. Salla / website / manual orders do NOT carry it.
3. Column **Amazon ref.** visible without debug mode.

## C. Automatic invoice on import (draft, default)
1. Amazon → account → **Sync orders** (or wait for the hourly cron). Needs a new FBA order in Amazon
   since the last prod sync; if none, go to D for the same code path.
2. The new order: tag Amazon Order KSA, invoice status "Fully invoiced", 1 invoice in **Draft**,
   Reference = Amazon order number, Source = S0xxxx, lines = products + "Envío de Amazon", total = order total.
3. Stock unchanged by the invoice (Inventory → Moves Analysis: only the connector's Amazon → Customers move).
4. The old orders (created before install) are NOT invoiced by the cron.

## D. Old orders, by hand
1. Settings → Technical → Server Actions → "Amazon: invoice pending Amazon orders (all dates)" → Run.
2. Notification "13 invoices created out of 13 pending Amazon orders." One draft invoice per order
   (never merged, even same buyer). Run it again → "0 … out of 0".

## E. Posting (only after Ismail's OK, and only with ZATCA in sandbox in staging)
1. Company ZATCA mode → sandbox. Create parameter `wayakit_amazon_orders.auto_post_invoices` = `True`.
2. New Amazon order (C.1) or a reset-to-draft one via D → invoice **Posted**, simplified (B2C) invoice,
   accepted by the ZATCA sandbox.
3. If an invoice cannot be posted: note on the order "could not be posted", invoice stays draft,
   the order import is not affected.

## F. Connector not affected
1. Amazon → Sync orders: orders still import, no traceback in the odoo.sh log.

## Result 2026-12-14 (staging maintest-44027223, mainTest 4dbff43)
- Company ZATCA mode in staging: **sandbox** (checked before posting anything).
- **A OK**: Update Apps List → install 17.0.1.1.0 without errors; `auto_invoice_since` = install time;
  cron "Amazon: invoice new Amazon orders (safety net)" active, hourly. No Action-menu binding.
- **B OK**: tag "Amazon Order KSA" (crm.tag 41) on 13/13 Amazon orders, 0 non-Amazon orders tagged.
  The 13 old orders were NOT invoiced by the install/cron (correct).
- **D OK**: server action "invoice pending … (all dates)" → "13 invoices created out of 13"; one draft
  invoice per order (32842–32854, journal Customer Invoices), ref = Amazon number, origin = S0xxxx,
  totals = order totals; still 13 stock moves (invoice adds none). Second run → "0 out of 0".
- **C + E OK (simulated import, Amazon sync NOT run from staging)**: temporary server action created
  an FBA order like the connector (`create` + `amazon.account._generate_stock_moves`) with
  `auto_post_invoices=True` → S03066 tagged, move done from "Amazon", invoice **INV/2026/12/0257 posted**,
  ref TEST-WK-0001. Parameter set back to False, temporary action deleted.
- ZATCA sandbox send of INV/2026/12/0257: Odoo used the **reporting** endpoint (simplified/B2C, not
  clearance) → 401 Unauthorized: the staging journal has no sandbox onboarding (CSID). Not a module issue;
  acceptance by ZATCA of an Amazon buyer invoice still unproven.
- Note for Ismail: line taxes come from the connector (product line tax 20, shipping line tax 19 with
  total 0 on the order). VAT treatment (Marketplace Facilitator Tax) still to decide.
