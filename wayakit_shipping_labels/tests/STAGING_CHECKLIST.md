# wayakit_shipping_labels — staging checklist (mainTest)

Needs salla_connector >= 17.0.6.3.0 in the same build. Company: KSA. Staging DB is a copy of prod:
before step 1, archive the cron "Shipping Labels: Download Waybills" if you don't want it to run on
copied prod orders (it downloads only PDFs from cdn.salla.sa; harmless, but noisy).

## A. Install
1. Apps → update list → install "Wayakit Shipping Labels". No error in update.log.
2. Home screen shows the "Shipping Labels" icon for an Inventory user; not for a user without Inventory.
3. Settings → Technical → Scheduled Actions: "Shipping Labels: Download Waybills", every 15 min.
3a. System parameter `wayakit_shipping_labels.from_date` = install time minus 3 days. Older orders
    never appear in "To print". BEFORE installing in prod, count (MCP, read-only) the open Salla WH/OUT
    of orders from the last 3 days: that is the first batch.

## B. Waybill link and download (demo store order)
4. In the demo store, take an imported order to Completed (or press Push Status to Salla after the
   invoice is uploaded). Wait for the `order.updated` webhook.
5. odoo.sh log: line `label shape: [...]` for that order. Write down the shape here: ________
   (it must be one `shipment_label_url` reads: string, {url|link|pdf}, or a list of those).
6. Order (as admin, debug): `Waybill PDF Link (Salla)` filled, host cdn.salla.sa.
   If empty but the shape shows a link on another host → STOP, report the host (allow-list).
7. Run the cron by hand → Other Info → Shipping: "Aramex Waybill (PDF)" set; open it: 4x6 waybill.
8. Log: `waybill of Sxxxx downloaded (N bytes)`; no URL in any log line.
9. Re-issue the waybill in Salla (cancel + new) → new number → old attachment gone, new one downloaded.
9a. Same, but after its labels were printed: the delivery is back in "To print" and Ops Alerts users
    get an activity "Aramex waybill re-issued after printing".

## C. Shipping Labels screen
10. Open the icon as an Inventory user (not admin): counts Ready / KAUST / Waiting; lists match.
11. An order without waybill yet is under "Waiting for waybill", not "To print".
12. A KAUST order (city Towal / Thuwal, or ZIP 23955) is counted under KAUST and listed in "To print".
13. Pickup orders and orders cancelled in Salla do not appear.

## D. Printing
14. "1. Print labels": one PDF opens. Order: oldest order first. For each delivery: our label, then
    the Aramex waybill; KAUST: our label only. Every page 4x6 (check page size in the PDF viewer).
15. Our label: order number, Salla #, date, barcode = WH/OUT name (default), Box __ of __, SKUs,
    English product names, total items; KAUST band on KAUST orders; long orders show "+N more".
16. The printed deliveries leave "To print"; a batch LBL/2026/000N appears in Recent batches.
17. "2. Print Picking Operations": Letter PDF, same deliveries, same order, with "Name (Latin)" when
    the order has one. The standard Print → Picking Operations (A4) does NOT show "Name (Latin)".
18. Batches menu → Reprint labels / Reprint Picking Ops: same PDFs again; nothing changes state.
19. Two browsers pressing "1." at the same time: the second gets "just printed by someone else"
    (or an empty batch is never created).
20. WH/OUT form → "Print shipping labels": labels of that delivery only (extra box). Same from the
    order form. A delivery without waybill (not KAUST) → clear error.

## E. Physical (Ops, packing laptop)
21. Chrome → Print → Phomemo 241BT, paper 4x6, scale 100% / actual size, margins none.
22. Scan our barcode and the Aramex barcode with the Odoo app (barcode to use: Andrea).
23. Picking Operations → office printer (network), Letter.

## F. Failure paths
24. Set a fake (allowed-host) link that returns 404 on a test order → 4 tries (5/30/120 min), then
    an activity "Waybill PDF not downloaded" for Ops Alerts users; the order leaves no error in log
    other than the warning with the exception type.
25. "Retry waybill download" on the order resets and downloads again (hidden on KAUST orders).
26. After the 4 tries gave up: "Print shipping labels" on the delivery prints our label alone and
    leaves a chatter note; a delivery still downloading gives an error naming it.
