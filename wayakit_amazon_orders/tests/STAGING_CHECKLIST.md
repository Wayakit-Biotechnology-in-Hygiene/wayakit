# wayakit_amazon_orders — staging checklist (odoo.sh)

Staging = this branch's code + a copy of the prod DB. Company: **KSA** (id 1).
At the time of writing prod had 13 Amazon orders, all FBA, all "To invoice", none invoiced.

## A. Install
1. Apps → Update Apps List → install **Wayakit Amazon Orders**.
2. Install must finish without errors (it depends only on `sale_amazon`, which is installed).

## B. "Amazon order" tag
1. Sales → Orders → filter **Amazon orders**: every order shows the tag **Amazon order** (post_init_hook).
   Count = number of orders with an Amazon reference (13 at the time of writing).
2. Non-Amazon orders (Salla, website, manual) do **not** have the tag.
3. New orders: Amazon → account → **Sync orders** (or wait for the hourly cron). If a new order
   arrives, it has the tag. If none arrive, duplicate check: Settings → Technical → Server Actions →
   "Amazon: tag existing Amazon orders" → Run → notification "0 orders tagged (N in total)".
4. Column **Amazon ref.** visible in the orders list (optional column, no debug mode needed).

## C. One-click invoices (draft)
1. Filter **Amazon orders to invoice** → select 2 orders → Action → **Create Amazon invoices**.
2. Expected: green notification "2 invoices created (draft)." and the list of the 2 invoices opens.
3. Each invoice: one per order (not merged even if same buyer), state **Draft**,
   Reference = Amazon order number (e.g. 407-…), Source = S0xxxx, product lines + the shipping line ("Envío de Amazon"),
   amounts = order total.
4. On the order: invoice status becomes "Fully invoiced"; delivery count / stock unchanged
   (no new picking, no new stock move — compare Inventory → Moves Analysis before/after).
5. Select a mix (1 Amazon to invoice + 1 already invoiced + 1 non-Amazon) → action →
   "1 invoices created … 2 selected orders skipped".
6. As a user **without** Invoicing rights: the action does not appear in the Action menu.

## D. Optional — posted invoices (only if Accounting decides so)
1. Settings → Technical → System Parameters → create `wayakit_amazon_orders.auto_post_invoices` = `True`.
2. Repeat C.1: notification says "(posted)".
3. **Check ZATCA**: if the KSA sales journal sends invoices to ZATCA, posting sends them. Verify on
   one invoice in staging before enabling this in prod. Delete the parameter afterwards in staging.

## E. Connector not affected
1. Amazon → account → Sync orders: no error in the log; orders still import.
2. Odoo.sh logs: no "Could not add the Amazon order tag" lines.
