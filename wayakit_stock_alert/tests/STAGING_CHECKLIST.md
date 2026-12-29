# wayakit_stock_alert: staging checklist

Staging is a neutralized copy of production. The module then ignores the recipients: it writes only
to `wayakit_stock_alert.test_email` (empty = no e-mail) and creates no activity. Never put
Ghanimah's address in that parameter.

- **A. Install.** Install the module by hand. Inventory → Configuration → Low Stock Alert has one
  record: company KSA, warehouse Wayakit KSA (WH), no recipients. The scheduled action "Low Stock
  Alert: e-mail and activity (KSA)" exists and is off.
- **B. Lock.** Settings → Technical → System Parameters: `database.is_neutralized` = True. If it is
  missing or False, STOP: do not add recipients or run the action.
- **C. List.** Open the record → "Update List (Sends Nothing)". About 65 sold and 128 not sold on
  2026-12-29. No e-mail in Settings → Technical → Emails.
- **D. Five products.** Compare On Hand with Inventory → Reporting → Stock (location WH/Stock), the
  minimum with its reordering rule and Sold with the sales orders. Include FP-PET-00701 (negative).
- **E. No product from Mexico**, CATA, NOON or Amazon stock.
- **F. No test address.** Parameter empty, run the scheduled action by hand: no e-mail, no activity.
- **G. Test address.** Set `wayakit_stock_alert.test_email` to the address that Mafer gives, run it
  again: exactly one e-mail, to that address only. On Friday and Saturday (Riyadh) it does nothing.
  If staging blocks outgoing mail, read it in Settings → Technical → Emails.
- **H. Link** "Open the full list in Odoo" opens the list with an Inventory user.
- **I. Clean up.** Delete the test parameter.

## Production (only with Mafer's OK)

1. Install by hand. Still off and without recipients.
2. "Update List (Sends Nothing)" and read the preview.
3. Ideally after the physical count of FP-PET-00701, 00601, 01201 and 00801 (negative stock).
4. Recipient: internal user ghanimah@wayakit.com (id 65), not the portal user of the same name (id 113).
5. Scheduled action: set Next Execution Date to the next working day at 8:00 Riyadh (05:00 UTC),
   then switch it on. A past date sends at once.
