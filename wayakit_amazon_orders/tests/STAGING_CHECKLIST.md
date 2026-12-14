# wayakit_amazon_orders — staging checklist (odoo.sh)

Staging = mainTest code + a copy of the prod DB. Company: **KSA** (id 1).
On 2026-12-14 prod had 13 Amazon orders (S02995–S03007), all FBA, all "To invoice", none invoiced.

> **ZATCA:** the staging DB is a copy of prod, so its ZATCA configuration is the PRODUCTION one.
> Do NOT set `wayakit_amazon_orders.auto_post_invoices = True` in staging unless the company's
> ZATCA mode has first been switched to sandbox (same rule as Salla checklist R).
> Without that parameter invoices stay in **draft**: nothing is reported.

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
3. Force an error (e.g. archive the sales journal's sequence is NOT acceptable — instead use a
   product with no income account): note on the order "could not be posted", invoice stays draft.

## F. Connector not affected
1. Amazon → Sync orders: orders still import, no traceback in the odoo.sh log.
