# wayakit_name_latin — staging checklist (odoo.sh)

Company: **KSA** (Advanced Solutions for Detergents LLC). Staging = branch code + a copy of
the prod DB: the cron state set here is lost on the next build. The system parameters are
created by hand **in prod** (so every staging build has them); the module does not create
them (it would clash with the hand-made keys) and falls back to the same defaults in code.

Before you start: the `anthropic` package must be installed in the build. Check the build log
for `anthropic` from `requirements.txt`. If it is missing, the module refuses to install
(`external_dependencies`).

## A. Install

1. Apps → Update Apps List → install **Wayakit Latin Names**. It must install without errors.
   - If the install fails on `report_saleorder_document_name_latin` or on a view, Studio
     changed that view in prod: write down the error and stop here.
2. Settings → Technical → System Parameters: these came from prod:
   `wayakit_name_latin.model` = `claude-opus-5-5`, `.effort` = `low`, `.batch_size` = `25`,
   `.max_batches` = `10`, `.max_attempts` = `3`, `.scope` = `salla`, `.fallbacks` = `1`.
3. `wayakit_name_latin.api_key` exists and is not `PENDIENTE` (Mafer sets the real value in
   prod from the password manager; it is never in git).
4. Settings → Technical → Scheduled Actions → "Wayakit: Latin names for Arabic contacts
   (Claude API)": it is **inactive** after install. Leave it inactive for now.

## B. First run, by hand

1. Contacts → filter "Latin name missing" + search a few Salla customers with Arabic names.
   Write down 3 ids.
2. Scheduled action → **Run Manually**.
3. Logs (odoo.sh → Logs → odoo.log): one line
   `wayakit_name_latin: N batches, M contacts filled, K without a usable answer`.
   No names in the log, only counts.
4. The 3 contacts now show **Name (Latin letters)** filled, "typed by hand" off.
   Check the spelling with someone who reads Arabic (e.g. محمد → Mohammed).
5. Run again: the filled contacts are not sent again (count goes down).

## C. Hand correction always wins

1. On one filled contact, change the Latin name by hand → save. "Latin name typed by hand"
   appears ticked.
2. Run the scheduled action → the hand value stays.
3. Change the contact's **Arabic name** → the hand value still stays (correction wins).
4. Clear the Latin name on a contact → save → "typed by hand" off. Run → it is generated
   again.
5. On a contact with an AUTOMATIC Latin name, change the Arabic name → the Latin name is
   emptied; next run fills it for the new name.
6. From a sale order: edit "Customer (Latin letters)" on the order → the contact gets that
   value and "typed by hand" is ticked.

## D. Sale order

1. Open a Salla order of an Arabic-named customer: "Customer (Latin letters)" under the
   customer; "Delivery contact (Latin letters)" only when the delivery contact is another
   contact.
2. Print → Quotation / Order: "Name (Latin): …" under the customer's address. When the
   delivery contact has a Latin name, that one is printed; else the customer's.

## E. Salla import triggers the run

1. Activate the scheduled action (staging only).
2. Import a Salla order of a new customer with an Arabic name (re-import from the queue, or
   a test order).
3. Within a minute or two (no need to wait 30 min) the contact has its Latin name: the
   import added a trigger. The order import itself must succeed even with a wrong API key
   (try once with a wrong key: order imported, log shows "API key rejected").

## F. Errors do not burn attempts

1. Set `wayakit_name_latin.model` to `claude-does-not-exist` → run → log "API error HTTP 404"
   (an unknown model is a 404, not a 400); contacts keep `Latin name attempts` at 0. Put the model back.
2. Empty `api_key` → run → log "system parameter … is empty", nothing else.

## G. Optional: cheaper model

Set `wayakit_name_latin.model` = `claude-haiku-5-5` and repeat B on a few contacts; compare
the spelling with Opus 5.5.

## Result 2026-12-14 (staging maintest-44027223, build b7498ee)

A, B, C, D, F: OK. E: trigger OK (Arabic rename → cron ran within a minute); the real Salla
import path was not exercised. G not run. 27 contacts filled with Opus 5.5 (e.g. فاطمه احمد →
Fatimah Ahmed, بسمه المعلم → Basmah Almualem). Fix found on the way: odoo.sh's old `brotli`
breaks httpx2 decoding → the client asks for gzip (`b7498ee`).

## Clean up

Deactivate the scheduled action in staging when done (staging DB is thrown away on the next
build anyway).
