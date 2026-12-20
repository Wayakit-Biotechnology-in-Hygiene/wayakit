# Noon + Amazon payments — staging checklist (odoo.sh)

Modules: **Wayakit Noon Orders** 17.0.1.0.0 (new) and **Wayakit Amazon Orders** 17.0.1.4.0.
Staging = branch code + a copy of the prod DB. Company: **KSA** (id 1).
On 2026-12-20 prod had 57 Noon orders "To invoice" (tag "Noon Order KSA", 3,572.72 SAR) and
14 Amazon invoices posted but unpaid (811.80 SAR).

What changes:
- **Noon orders** (tag "Noon Order KSA", confirmed, total > 0, Noon order number in Customer
  Reference) are invoiced automatically within minutes of being confirmed or tagged: one invoice per
  order, journal Customer Invoices, Reference = Noon order number, **posted** and reported to ZATCA
  as a **Simplified Tax Invoice (B2C)**, then **paid** in the journal "Noon Payment Gateway" (NOON).
- **Amazon invoices** created from now on are also **paid** in "Amazon Payment Gateway" (AMZN).
- Payments land in Outstanding Receipts (100003), like Salla. When Amazon/Noon pay out to the bank,
  the bank line is matched with those payments and the difference is booked as **commission** on
  604000 Bank Service Charges (button "Amazon commission" / "Noon commission").
- Old records are handled only by hand: server actions in section B.
- Emergency stop (System Parameters, value `False`): `wayakit_noon_orders.auto_invoice`,
  `…auto_post_invoices`, `…auto_register_payment`; `wayakit_amazon_orders.auto_register_payment`.

> **ZATCA safety in staging.** odoo.sh neutralizes the staging DB and Odoo switches ZATCA to
> **Sandbox**; all scheduled actions are inactive. If the DB is neutralized but ZATCA is still in
> Production mode, neither module posts (draft + note) and therefore no payment is registered.
> Never switch staging to Production mode, never press "Process now" unless G.2 says Sandbox.

## Order of work (staging and prod)
Create the journals of section P **before** upgrading/installing the modules: automatic payment is ON
from the upgrade, and an invoice whose journal is missing gets a note and is not retried by the cron.

## G. Before anything
1. Settings → Technical → System Parameters: `database.is_neutralized` = True.
2. Accounting → Settings → ZATCA: API mode = **Sandbox** on KSA. If Production: STOP, tell IT.
3. Apps: Wayakit Amazon Orders **17.0.1.4.0** (upgraded), Wayakit Noon Orders **17.0.1.0.0**
   (install it: Update Apps List → Install).
4. System Parameters: `wayakit_amazon_orders.auto_pay_since` and `wayakit_noon_orders.auto_invoice_since`
   = upgrade / install time. No `…auto_register_payment` / `…auto_invoice` parameters.
5. Scheduled Actions: "Noon: invoice and pay new Noon orders" exists, hourly (inactive in staging:
   run it with **Run Manually** in the steps below).

## P. Configuration (Claude in Chrome, see CONFIG_STEPS)
1. Accounts 100016 "Amazon Payment Gateway" and 100017 "Noon Payment Gateway" (Bank and Cash).
2. Journals AMZN / NOON (type Bank), default account as above, Outstanding Receipts 100003,
   incoming method Manual. Same set-up as "Salla Payment Gateway".
3. Reconciliation models "Amazon commission" / "Noon commission" (Button to generate counterpart
   entry), 100% → 604000 Bank Service Charges, journals Riyad Bank + Bank Albilad.

## N. Noon
1. **New Noon order** (as Puja does): customer = a person, Customer Reference `TEST-NOON-0001`,
   warehouse Noon, one product line, tag **Noon Order KSA** → Confirm → Settings → Technical →
   Scheduled Actions → "Noon: invoice and pay new Noon orders" → Run Manually.
   - Order: "Fully invoiced". Invoice **Posted**, journal Customer Invoices, Reference
     `TEST-NOON-0001`, total = order total, no extra line.
   - Print: title **Simplified Tax Invoice** + QR. ZATCA document "To send" (nothing sent).
   - Payment state **In Payment**; the payment is in journal **NOON**, memo `TEST-NOON-0001`,
     amount = invoice total, account Outstanding Receipts.
2. **Company buyer**: same as N.1 with a customer of type Company (`TEST-NOON-0002`) → still
   **Simplified**, ZATCA "reporting" (not clearance).
3. **Guards**:
   - Order with the tag but empty Customer Reference (`TEST-NOON-0003`) → no invoice, one note
     "…the Noon order number (Customer Reference) is empty". Run the cron again → no second note.
     Fill the reference → run the cron → invoiced and paid.
   - Remove the tag from the posted invoice's order of N.1, then create a credit note of that
     invoice → the credit note is still **Simplified** (the type is frozen at posting).
   - Order without the tag → never invoiced by the module, no note.
   - The zero-value orders to "Noon Marketplace" (e.g. S02868) are untouched.
4. **Tag added after confirmation**: confirm `TEST-NOON-0004` without tag, then add the tag →
   Run Manually → invoiced and paid.
5. **Journal not found** (do not archive the NOON journal): set parameter
   `wayakit_noon_orders.payment_journal_code` = `XXXX` → new order `TEST-NOON-0005` → invoice posted,
   **Not Paid**, note "…no bank journal with code XXXX…". Delete the parameter afterwards.

## A. Amazon payment
1. Simulated FBA import (temporary server action, as on 2026-12-16: create the order like the
   connector, then `env['amazon.account'].browse(<id>)._generate_stock_moves(order)`), buyer a person
   → invoice Posted, Simplified, payment state **In Payment**, payment in **AMZN**, memo = Amazon
   order number. Delete the temporary action afterwards.

## K. Kill switches (each parameter deleted afterwards)
1. `wayakit_noon_orders.auto_register_payment` = False → Noon invoice posted, Not Paid.
2. `wayakit_noon_orders.auto_post_invoices` = False → Noon invoice Draft, no payment, no ZATCA doc.
3. `wayakit_noon_orders.auto_invoice` = False → Noon order stays "To invoice".
4. `wayakit_amazon_orders.auto_register_payment` = False → Amazon invoice posted, Not Paid.

## B. Old records (by hand; in prod only with Mafer's OK)
Before running in prod: Ismail confirms that none of the 14 Amazon invoices was already settled by
hand outside Odoo's matching (it would be paid twice), and whether a lock date covers their dates
(payments are then dated the day after the lock date).
1. Before: the 57 Noon orders are still "To invoice" after install (the cron ignores older orders);
   the 14 Amazon invoices still Not Paid after the upgrade.
2. Server action "Noon: invoice, post and pay pending Noon orders (all dates)" → Run → notification
   "57 invoices created out of 57 pending Noon orders; 57 payments registered; 0 Noon invoices still
   unpaid" (plus any test orders). Run again → "0 … out of 0".
3. Server action "Amazon: register payment on unpaid Amazon invoices (all dates)" → "14 payments
   registered out of 14 unpaid Amazon invoices" (plus test ones). Run again → "0 … out of 0".

## R. Payout reconciliation (commission)
1. Riyad Bank → new statement line: amount = sum of 3 Noon test payments − 5.00, label "NOON PAYOUT TEST".
2. Reconcile: select the 3 NOON payments (Outstanding Receipts, memo = Noon numbers) → difference 5.00
   → button **Noon commission** → 5.00 on 604000 Bank Service Charges → Validate.
3. The 3 invoices become **Paid**. Same test with an Amazon payout and "Amazon commission".
4. Delete / reset the statement line afterwards.

## Result
(to fill after the staging run)
