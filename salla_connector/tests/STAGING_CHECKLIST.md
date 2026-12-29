# salla_connector: staging checklist (odoo.sh `mainTest` build): F1 (A-I), F2a (J-N), F2b (O), F2a post-meeting (P), F3 (Q), F5 (R), F8 (S), option images spike (T), photo per size (U), delivery contact phone/email (V), review rewards (W), guest customer id (X), address changed after the import (Y), order attribution and abandoned carts (Z), Completed in Salla issues the Aramex waybill and the tracking number in the Shipped SMS (AB), upload as soon as ZATCA accepts (AC), Salla orders always ship with Aramex (AD)

Manual run by a human on the odoo.sh staging build. There is no local Odoo.
Run the standalone suite first: `python3 salla_connector/tests/test_mapping.py` must end in `all passed`.

Never paste real tokens, secrets or customer data into the ticket, this file or a chat.
Everything below uses shell placeholders; export them in your own terminal only.

```sh
export WEBHOOK_URL="https://<maintest-build-host>/sl/webhook"   # changes on EVERY rebuild, re-check it
export WEBHOOK_SECRET="<webhook secret of the Salla app, from the Partners Portal>"
export STORE_ID="<Salla Store ID shown on the backend after step 7>"
export UA="Mozilla/5.0 (X11; Linux x86_64) SallaStagingCheck"    # curl's own UA is blocked by Cloudflare on the prod zone
sig() { printf '%s' "$1" | openssl dgst -sha256 -hmac "$WEBHOOK_SECRET" | sed 's/^.* //'; }
post() {  # post '<body>' [signature]  -> prints the answer body + HTTP code
  # Explicit array, not ${2:+-H "..."}: zsh (macOS default) does not word-split that,
  # curl gets one mangled argument and every signed request falsely answers 401.
  local h=(-H 'Content-Type: application/json')
  [ -n "$2" ] && h+=(-H "X-Salla-Signature: $2")
  curl -sS -w ' | HTTP %{http_code} in %{time_total}s\n' -A "$UA" -X POST "$WEBHOOK_URL" \
    "${h[@]}" --data-binary "$1"
}
```
Always `--data-binary` (plain `-d` strips newlines and changes the bytes you signed).

Odoo shell helpers (odoo.sh web shell -> `odoo-bin shell`). They print fingerprints, never token values:
```python
import hashlib, threading
from odoo import api, SUPERUSER_ID
from odoo.modules.registry import Registry
BID = 1          # <- the salla.backend id
reg = Registry(env.cr.dbname)
fp = lambda v: hashlib.sha256((v or "").encode()).hexdigest()[:8] if v else "EMPTY"
def current():   # committed DB state, read on a fresh cursor
    with reg.cursor() as cr:
        b = api.Environment(cr, SUPERUSER_ID, {})["salla.backend"].browse(BID)
        return b.access_token, b.refresh_token, b.token_expires_at
```

Reading the answers: **403 + HTML ("Attention Required") = Cloudflare**, the request never
reached Odoo. **401 / 400 / 405 / 200 / 500 with a short text body = Odoo** (405 = right path,
GET instead of POST). 404 = wrong path or the module is not installed on that build.

## A. Install / upgrade

1. The odoo.sh build of `mainTest` is green and `salla_connector` **installs** (fresh) and then **upgrades** (next build) with no errors in the build log. The install itself validates the form view that declares `store_id` and `client_id` twice (see step 29).
2. Settings > Technical > Scheduled Actions: **"Salla: Refresh Tokens"** exists (xmlid `salla_connector.ir_cron_salla_refresh_tokens`), active, every **1 day**, code `model.cron_refresh_tokens()`.
3. **Access rights.** Use a user who is a sale manager but **not** an admin (Settings > Administration):
   - In the form: **Salla Store ID**, **Client ID** and **Access Token Expires** are shown **read-only**, once each. **Base URL**, **Token URL**, Client Secret, Webhook Secret, access/refresh token and **Log Full Webhook Payloads** are **not shown**. **Refresh Token Now** is not shown.
   - The UI is not the guard, the server is. In the shell (rolls back, changes nothing):
     ```python
     from odoo.exceptions import AccessError, ValidationError
     mgr = env["res.users"].browse(UID)   # UID = the non-admin sale manager
     B = env["salla.backend"].with_user(mgr).browse(BID)
     for vals in ({"store_id": "1"}, {"client_id": "FAKE_CLIENT"},
                  {"token_expires_at": "2000-01-01 00:00:00"},
                  {"base_url": "https://evil.example/admin/v2"},
                  {"token_url": "https://evil.example/oauth2/token"},
                  {"log_payloads": True}):
         try:
             B.write(vals); print("NOT BLOCKED", vals)
         except AccessError as e:
             print("AccessError OK", list(vals))
     try:
         B.action_refresh_token(); print("NOT BLOCKED refresh")
     except AccessError:
         print("AccessError OK refresh")
     env.cr.rollback()
     ```
     Expected: every line `AccessError OK`. Any `NOT BLOCKED` is a bug.
   - As **admin**, a non-Salla URL is rejected by the constraint (shell, then rollback):
     ```python
     A = env["salla.backend"].browse(BID)
     for vals in ({"token_url": "https://evil.example/oauth2/token"},
                  {"base_url": "http://api.salla.dev/admin/v2"},
                  {"base_url": "https://api.salla.dev:8443/admin/v2"},
                  {"token_url": "https://user:pw@accounts.salla.sa/oauth2/token"}):
         try:
             A.write(vals); A.flush_recordset(); print("NOT BLOCKED", vals)
         except ValidationError:
             print("ValidationError OK", vals)
         env.cr.rollback()
     ```
     Same in the UI: editing Token URL to `https://evil.example/oauth2/token` and saving shows the red *must be an https URL on a Salla host*.
   - A plain salesman: can open the backend, cannot save anything.

## B. Configure the backend and authorize (Easy Mode)

4. Create a backend as admin (company KSA, id 1): Client ID, Client Secret and Webhook Secret of the **demo store** Private App. **Type the demo store's Salla Store ID by hand now, before installing the app** (Partners Portal > demo store). Only an `app.store.authorize` can bind an empty Store ID, and it takes the *first* unbound backend; typing it removes the guesswork. (Left empty, step 7 still binds it, which is the fallback, not the plan.) Base URL / Token URL keep their defaults. `Webhook URL` shows `web.base.url` + `/sl/webhook`; correct it to this build if `web.base.url` points elsewhere.
5. **Log Full Webhook Payloads** is **off** by default. Leave it off for now.
6. In the Partners Portal, set the app's webhook URL to `$WEBHOOK_URL` of **this** build. The build hostname changes on every rebuild; prefer the stable branch domain if there is one.
7. Install the app on the Salla **demo store**. Within seconds `app.store.authorize` must arrive and the backend must show: **Salla Store ID** filled, **Access Token Expires** ~14 days ahead (UTC), **Granted Scopes** filled (readonly), and (as admin) access/refresh token set (masked).
   - Log: `Salla webhook app.store.authorize (store …), payload keys: [...]` (keys only, **no token values**, confirm it) and `authorized for store …`.
   - Nothing arrived: look for the controller line in the log. No line at all = URL/Cloudflare; 401 = the Webhook Secret on the backend differs from the Portal's.
8. **Test Connection** -> green `Connection OK: store <name> (<id>)`. A warning `the token belongs to store X … bound to store Y` means the Store ID on the backend is wrong. Red 401 = token; 403 + HTML = Cloudflare.

## C. Check Product SKUs (demo store, 4 products)

Prepare in the demo store:
| Salla product | SKU | Odoo state |
|---|---|---|
| P1 | an existing `default_code`, e.g. `FP-TEST-00001` | active product |
| P2 | `FP-TEST-00002` | product **archived** in Odoo |
| P3 | `FP-TEST-99999` | does **not** exist in Odoo |
| P4 with 2 variants | variant SKUs `FP-TEST-00003` (exists) and `FP-TEST-99998` (does not) | |

9. **Check Product SKUs** -> warning `N of M Salla SKUs need attention`: `FP-TEST-00002 (…) — ARCHIVED in Odoo`, `FP-TEST-99999 (…) — not in Odoo`, `FP-TEST-99998 (…) — not in Odoo`. P1 and `FP-TEST-00003` must **not** be listed. If `FP-TEST-99998` is missing, variants are not read (log: `variants not readable`).
10. M (total) matches the SKUs actually in the demo store, and the log has the full list (`Salla SKU check: … issues of …`). A product with no SKU at all shows as `— no SKU on Salla`. No `stopped at the 200-page cap` warning and no `asked for products page X, got Y` warning.

## D. Webhook trust boundary (curl)

11. No signature -> **401** `unauthorized`:
    `post '{"event":"order.created","merchant":1,"data":{}}'`
12. Bad signature -> **401**:
    `post '{"event":"order.created","merchant":1,"data":{}}' 0000000000000000000000000000000000000000000000000000000000000000`
13. Signed **empty** body -> **200** `ok:0`, fast (well under Salla's ~30 s):
    `post '' "$(sig '')"`
14. Signed **broken JSON** -> **400** `bad json`; the log says `unparseable body (N bytes)` and does NOT print the body:
    `B='{"event":"order.created",'; post "$B" "$(sig "$B")"`
15. Signed JSON that is **not an object** -> **400**:
    `B='[1,2,3]'; post "$B" "$(sig "$B")"`
16. Signed **valid** event for this store -> **200** `ok:ignored:app.settings.updated`; log line is `payload keys: [...]` only (log_payloads off):
    `B='{"event":"app.settings.updated","merchant":'"$STORE_ID"',"created_at":"2026-10-15 10:00:00","data":{"customer":{"first_name":"Fake","email":"fake@example.invalid"},"status":"ok"}}'; post "$B" "$(sig "$B")"`
17. **log_payloads on** (admin), resend step 16 -> the log now shows the full body with `"first_name": "***"`, `"email": "***"` and `"status": "ok"` readable. Resend a signed authorize (step 21's body) -> still **keys only**, never the body. Turn log_payloads **off** again.
18. Event for a store **no backend is bound to** (every backend already bound) -> **200** `ok:0` + WARNING `matches no backend allowed to take it; ignored`:
    `B='{"event":"app.settings.updated","merchant":1999999999,"data":{}}'; post "$B" "$(sig "$B")"`
19. Signature is over the **raw bytes**: step 16-style signature on the same JSON re-spaced -> **401**:
    ```sh
    B='{"event":"app.settings.updated","merchant":'"$STORE_ID"',"data":{}}'; S=$(sig "$B")
    B2='{"event": "app.settings.updated", "merchant": '"$STORE_ID"', "data": {}}'
    post "$B2" "$S"
    ```
20. Forged `app.store.authorize` (fake tokens, signed with a **wrong** secret) -> **401**, tokens and expiry unchanged (`current()` fingerprints identical before/after):
    ```sh
    B='{"event":"app.store.authorize","merchant":'"$STORE_ID"',"data":{"access_token":"FAKE_ACCESS_TOKEN","refresh_token":"FAKE_REFRESH_TOKEN","expires":1209600}}'
    post "$B" "$(printf '%s' "$B" | openssl dgst -sha256 -hmac 'not-the-secret' | sed 's/^.* //')"
    ```

## E. Token refresh

21. **Authorize without refresh_token must NOT blank the stored one.** Note `fp()` of the refresh token from `current()`, then:
    ```sh
    B='{"event":"app.store.authorize","merchant":'"$STORE_ID"',"data":{"access_token":"FAKE_ACCESS_TOKEN_NO_REFRESH"}}'
    post "$B" "$(sig "$B")"      # -> 200 ok:authorized
    ```
    Expected: refresh token **still set, same fingerprint**; Granted Scopes and Store ID unchanged; Access Token Expires ~**14 days ahead** (assumed); log WARNINGs `authorize carried no refresh token` and `authorize gave no readable expiry; assuming 14 days`.
    Now the access token is fake with a future expiry, so the **proactive** refresh does NOT fire (expiry is 14 days out): **Test Connection** -> Salla answers 401 -> exactly **one** refresh with the stored refresh token -> retry -> **green**. Log: exactly one `access token refreshed` line. With the expiry 14 days out the proactive path cannot fire (margin is 1 day), so that line can only come from the 401 -> refresh -> retry path. (There is no dedicated log line for the 401 retry; if you see two refresh lines, or none, report it.) If it ends red with `no refresh token`, the stored one was blanked: bug.
    Also: signed authorize with `"data":{}` -> **200** `ok:authorize:unparsed`, nothing changed.
22. Forced expiry (**admin only**: the field is read-only for everyone else and a non-admin write raises AccessError, step 3): set **Access Token Expires** to a past date (or < 1 day ahead), save, click **Test Connection** -> green; expiry ~14 days ahead; refresh fingerprint **changed** (single-use); one log line `access token refreshed, expires … UTC`.
23. Cron: as admin, put the expiry inside 1 day again, Scheduled Actions > "Salla: Refresh Tokens" > **Run Manually** -> same result as 22. Run it again at once -> **no** second refresh line. **Refresh Token Now** (admin) asks for confirmation, then shows `Token valid until … UTC`.
24. **Two simultaneous refreshes** (the single-use refresh token must never be sent twice). With the helpers loaded:
    ```python
    def go(n, stale, out):
        with reg.cursor() as cr:
            b = api.Environment(cr, SUPERUSER_ID, {})["salla.backend"].browse(BID)
            try:
                r = b._refresh_token(stale_access_token=stale, force=True)
                out[n] = ("ok", fp(r["refresh_token"]), r["token_expires_at"])
            except Exception as e:
                out[n] = ("raised", type(e).__name__, str(e)[:200])

    def race(use_stale):
        acc, ref, exp = current()
        print("before: refresh", fp(ref), "expires", exp)
        out = {}
        ts = [threading.Thread(target=go, args=(i, acc if use_stale else None, out)) for i in range(2)]
        [t.start() for t in ts]; [t.join() for t in ts]
        print("threads:", out)
        acc, ref, exp = current()
        print("after:  refresh", fp(ref), "expires", exp)

    race(use_stale=True)    # A: what two "Refresh Token Now" clicks do
    race(use_stale=False)   # B: two blind forced refreshes
    ```
    Expected:
    - **A**: exactly **one** `access token refreshed` log line. The other thread hits the lock (NOWAIT, retries every 3 s), sees the access token already changed and returns the new tokens **without** calling Salla. Both threads `ok`, same fingerprint.
    - **B**: **two** refresh lines, at least ~3 s apart (serialized by the lock), the second using the refresh token the first one just saved. Both `ok`; final fingerprint differs from "before". Neither `raised`.
    - Afterwards **Test Connection** is green. A red 401 / "Reinstall the app" here means a spent refresh token was resent: **bug, report it** (and the app must be reinstalled on the demo store).
    - `raised UserError … kept the token refresh lock for over 18 s` is acceptable only if Salla's token endpoint was slower than ~15 s; note it.
25. A second 401 right after a refresh must show the red `Salla answered 401 on <path> even with a freshly refreshed token. Either the app lacks the scope this endpoint needs ... or the store revoked the app (reinstall it).`, not loop (step 72 reproduces it on purpose with a missing scope) (only observable if Salla really rejects the fresh token; do not force it).

## F. Rate limiting (429)

26. Not forceable on the demo store without hammering it; do not try. On any real 429 in the log, check the wait honoured `Retry-After` (seconds or HTTP-date) or `X-RateLimit-Reset`, never exceeded 30 s, and after 3 attempts raised `Salla request … failed after 3 attempts: HTTP 429`. The arithmetic is covered by `test_retry_delay_*`.

## G. Odoo 17 assumptions nobody has executed yet

These four are API calls that only a real Odoo 17 can confirm. A wrong one shows up as a
`TypeError` / `AttributeError` / `ProgrammingError` in the log, usually as a 500 on the webhook.

27. **`cr.execute(..., log_exceptions=False)`** (token UPDATE, the lock SELECTs). Steps 7 and 22 already run it on success: no `unexpected keyword argument 'log_exceptions'` anywhere in the log. The point of the flag is checked in step 30: the failed query must **not** be logged with its parameters.
28. **`env.cache.set(record, field, value)`** (`_set_token_cache`): the caller's transaction must see the new tokens without re-reading its old snapshot. In the shell:
    ```python
    b = env["salla.backend"].browse(BID)
    before = fp(b.refresh_token)
    r = b._refresh_token(force=True)
    print("cache:", fp(b.refresh_token), "returned:", fp(r["refresh_token"]),
          "db:", fp(current()[1]), "before:", before)
    env.cr.rollback()
    print("db after rollback:", fp(current()[1]))
    ```
    Expected: cache == returned == db != before, and **db after rollback is still the new one** (the refresh committed on its own cursor; the rollback of the caller does not undo it, and nothing was written back from the cache).
29. **Duplicated `store_id` / `client_id` with `groups="!base.group_system"`** in the form: the install/upgrade passes view validation (step 1); as admin each field appears **once, editable**; as the non-admin sale manager each appears **once, read-only** (step 3). Showing twice, or not at all, is a bug.
30. **`SET LOCAL lock_timeout`** (an authorize/revoke write waits at most 12 s per attempt, 2 attempts on fresh cursors). Hold the row lock from the shell for **longer than 25 s**, then send a signed authorize with a fake token:
    ```python
    env.cr.execute("SELECT id FROM salla_backend WHERE id = %s FOR UPDATE", (BID,))
    # leave the shell open, do NOT commit; run the curl below now, roll back after it answers
    ```
    ```sh
    B='{"event":"app.store.authorize","merchant":'"$STORE_ID"',"data":{"access_token":"FAKE_ACCESS_TOKEN_LOCKTEST","refresh_token":"FAKE_REFRESH_TOKEN_LOCKTEST","expires":1209600}}'
    post "$B" "$(sig "$B")"
    ```
    Then `env.cr.rollback()` in the shell. Expected: one INFO `token row busy, retrying the write on a fresh cursor`, then the curl answers **500** `error` after **~24 s** (2 x 12 s; not instantly, not hanging until the rollback). The log has `processing failed` with a lock-timeout error, **`grep LOCKTEST` on the log finds nothing** (step 27: no query parameters logged), and `current()` fingerprints are unchanged. If the curl instead hangs until the rollback and then answers `ok:authorized`, `lock_timeout` was ignored: bug, and the stored refresh token is now the fake one; reinstall the app on the demo store.
    Variant: release the lock (`env.cr.rollback()`) **within ~10 s** of the curl -> **200** `ok:authorized` (the waiting write simply gets the lock, or retries once on a fresh cursor).
31. **Authorize colliding with a refresh** must be retried, **not** answered 500. Start a forced refresh and send a signed authorize while it is in flight (the refresh holds the row lock for the token POST):
    ```python
    out = {}
    t = threading.Thread(target=go, args=(0, None, out)); t.start()   # go() from step 24
    # within ~1 s, run the curl below in your terminal; then:
    t.join(); print(out, "refresh now:", fp(current()[1]))
    ```
    ```sh
    B='{"event":"app.store.authorize","merchant":'"$STORE_ID"',"data":{"access_token":"FAKE_ACCESS_TOKEN_COLLIDE","expires":1209600}}'
    post "$B" "$(sig "$B")"
    ```
    Expected: the curl answers **200** `ok:authorized` (possibly after waiting for the refresh), log may show `token row busy, retrying the write on a fresh cursor`, **no 500**. The refresh thread is `ok`. The refresh token is the one the refresh just obtained (the authorize carried none, so it did not blank it). The access token is now the fake one: **Test Connection** -> 401 -> one refresh -> **green** (same as step 21).

## H. Optional, destructive (last)

32. A signed `app.uninstalled` for `$STORE_ID` (or uninstalling the app from the demo store) -> **200** `ok:revoked`, access/refresh token and expiry cleared, WARNING `tokens cleared`. The app must then be reinstalled (back to step 7).
    Also: a signed `app.uninstalled` with **no** `merchant`, or with a merchant no backend is bound to -> **200** `ok:0`, nothing cleared.

## I. Before production (not F1 sign-off, but in this order)

33. Cloudflare Skip rule for `/sl/webhook` on `ksasystem.wayakit.com` exists **before** the prod URL is set in the app, **without** a method filter (see CLAUDE.md §11, Trendyol).
34. Create the prod backend and **type the prod Store ID by hand BEFORE installing the app on the real store and BEFORE pointing the app's webhook URL at prod**. The app's webhook secret is shared by the demo and real stores, and an `app.store.authorize` may bind the first **unbound** backend: if the prod backend is still unbound when the demo store re-authorizes, the demo tokens land on it. Once both backends are bound, an authorize can only reach the backend whose Store ID matches exactly (`test_pick_backend`).
35a. **Prod backend Website stays EMPTY** (decided 2026-10-18). Since v17.0.2.1.2 a new backend has no default website; do not set one by hand. With website 2 set, `whatsapp_website_sale` + automation 4 sent WhatsApp template 7 twice and Salla orders mixed with web sales. Customer messages come from Salla; Odoo only sends the invoice email.
35. Prod gets its own app installation and a fresh secret where possible; stage tokens never go to prod. An uninstall/revoke from the **demo** store must never touch a backend bound to another store: revoke only acts on an **exact** store match, never falls back to an unbound backend and never acts without a merchant (`pick_backend`, covered by `test_pick_backend_revoke`). Repeat step 32's "foreign merchant" curl against prod once both backends exist: prod tokens unchanged.

---

# salla_connector F2a: orders Salla -> Odoo (no payments, minimal customer)

Version `17.0.2.0.0`. Out of scope: payment registration, and the full customer
(phone/email dedup, national short address) = F2b. Run the standalone suite first, then
sections A-B above on the **new** build. F1 steps C-I only need repeating if F1 code changed.

How F2a works, in one line per piece (names from the code; check them in the UI):
- Webhook `order.created` / `order.updated` / `order.status.updated` -> one row in
  **`salla.order.queue`** (append-only: one row **per delivery**, no unique key, so
  duplicate rows for one order are expected and harmless) + `_trigger()` of the queue
  cron **"Salla: Process Order Queue"** (`ir_cron_salla_order_queue`), answer `ok:queued`.
  The webhook never calls Salla's API. Backend buttons: **Process Order Queue** and the
  **Queued Orders** smart button (the queue list = the to-do list).
- Queue cron: fetches the order + its items (Order Items endpoint), creates the
  `sale.order`, **deletes** the rows it read for that order (grouped by order, each order
  once per run). A missing SKU keeps one row `pending`; it is due again only **25 min**
  after its last try (button **Retry** on the row makes it due at once); repeated errors
  turn it `failed`. A row inserted while the cron works on that order survives and is
  processed on the next run.
- **"Salla: Reconcile Orders"** (every 30 min, button **Import Orders Now**): lists orders from `Orders Synced Until`
  (`last_order_sync`, UTC) minus a 6 h overlap, imports what is missing, and **holds** the
  cursor at the oldest order it could not import.
- `sale.order.salla_order_id` is SQL-unique (`sale_order_salla_order_uniq`).

## J. Rebuild preparation (every push to `mainTest` = a new build with a clean prod DB copy)

36. Build green; `salla_connector` installs/upgrades to **17.0.2.0.0** with no errors in the build log.
37. Redo F1 steps 4-8 on this build: create the backend (company **KSA, id 1**, warehouse **WH**), type the demo Store ID by hand, **update the Webhook URL in the Partners Portal** to this build's `$WEBHOOK_URL` (the build number changed), **reinstall the app on the demo store**, Test Connection green.
38. Backend, F2a fields: **Website** stays **EMPTY** (since v17.0.2.1.2 a new backend comes with no website, decided 2026-10-18; an existing backend keeps what it has: clear it by hand on staging), **Pricelist** in SAR, **Shipping Product**, **COD Fee Product** and **Discount Product** set, each of **Product Type = Service** with Customer Taxes = the **15 % sales tax, price-excluded** (Included in Price unchecked on the tax; a price-included tax would make every extra line 15 % short), **Notify on New Order** = your own user (empty = silent, only a WARNING), **Auto Confirm** on. Leave **Log Full Webhook Payloads** on only for steps 40-41, then off. A missing Shipping/COD/Discount product or pricelist does not import a wrong order: the queue row keeps `last_error` *backend has no shipping_product_id* (etc.) until it is set; check that once by leaving the COD product empty for step 45, then set it and press **Retry** on the queue row (Process Order Queue alone does not retry it before 25 min).
39. Scheduled Actions: **"Salla: Process Order Queue"** and **"Salla: Reconcile Orders"** exist, active, every **30 minutes**, code `model.cron_process_order_queue()` / `model.cron_reconcile_orders()`, next to "Salla: Refresh Tokens". The backend form shows the **Queued Orders** smart button. Sales > Orders: filters **Salla Orders** and **Salla Total Mismatch** exist.

Extra shell helpers (after the F1 ones). They print ids, states and amounts only:
```python
def orders(salla_id):   # every Odoo order for one Salla order id: must be 0 or 1
    with reg.cursor() as cr:
        e = api.Environment(cr, SUPERUSER_ID, {})
        rs = e["sale.order"].with_context(active_test=False).search(
            [("salla_order_id", "=", str(salla_id))])
        return [(o.id, o.name, o.state, o.amount_untaxed, o.amount_tax, o.amount_total,
                 o.salla_total, o.salla_total_mismatch, o.salla_status) for o in rs]
def lines(salla_id):
    o = env["sale.order"].search([("salla_order_id", "=", str(salla_id))])
    return [(l.product_id.default_code, l.product_uom_qty, l.price_unit, l.discount,
             l.tax_id.mapped("amount"), l.price_subtotal, l.price_total, l.salla_line_id)
            for l in o.order_line]
def queue():
    with reg.cursor() as cr:
        e = api.Environment(cr, SUPERUSER_ID, {})
        return [(q.salla_order_id, q.event, q.state, q.attempts, q.last_error)
                for q in e["salla.order.queue"].search([])]
def cursor():
    return current_backend_field("last_order_sync")
def current_backend_field(name):
    with reg.cursor() as cr:
        return api.Environment(cr, SUPERUSER_ID, {})["salla.backend"].browse(BID)[name]
```
Never paste the customer name, phone or address of a demo order into the ticket: only Salla order ids, amounts and SKUs.

**Demo store preparation** (fake data only, demo store `461067869`): products whose SKU equals an existing Odoo `default_code` (P1, P2, both active), one whose SKU matches an **archived** Odoo product (P4), one SKU that does **not** exist in Odoo (P3, e.g. `FP-TEST-99999`), a **20 %** coupon (`TEST20`), a paid shipping option with a known fee, free shipping (option or threshold), and Cash on Delivery enabled **with a COD fee**. Write down whether the demo store shows prices **including** VAT 15 % (Settings > Taxes): it decides what "unit price" means in step 41. **Never test with quantity 1** and never a coupon of 0.

For every order below, write down from the Salla dashboard: order id, reference, status, each line's qty and unit price, discount, shipping, COD fee, VAT and **total**. The Odoo `amount_total` must equal that Salla total to the halala (0.01 SAR), possibly through a "Rounding adjustment (Salla total)" line.

## K. Import, amounts and lines (the 7 mandatory cases)

40. **Webhook path, fast answer.** Place an order in the demo store. The `order.created` webhook answers **200 `ok:queued` in well under 1 s** (controller log line; the Portal's webhook log shows the delivery). The controller does **not** call Salla's API: the log shows the order queued, and the import lines come from the queue cron a few seconds later (`queue()` is empty again afterwards). With log_payloads on, the body is logged with `"first_name": "***"`, `"email": "***"`, `"mobile": "***"` and any `notes`/`note`/`gift_message` as `"***"`. Compare the real field names with `mapping.py` (`normalize_order`, `normalize_items`, `webhook_order_id`, `order_status`, `salla_date`) and write every mismatch in the ticket: this is the "validate against a real payload" step. Turn log_payloads off after the first 2-3 orders.
41. **Case 1 - 3 units of one product.** Order **3 x P1**. `lines()`: one product line, qty **3**, `price_unit` = Salla **unit** price net of VAT (unit / 1.15 if the store shows VAT-inclusive prices), **not** the line total and not 3x it; `discount` 0; tax 15. `amount_total` == Salla total. Also: `salla_order_id`, `salla_reference`, `salla_status`, `salla_total` filled; company **KSA (1)**; warehouse **WH**; website **id 2**; `x_studio_channel` = `B2C` if that Studio field exists on this DB (if it does not, no error). Customer: a partner with the Salla customer's name, country **Saudi Arabia**, `salla_customer_id` set, **no phone, no email, no address**.
42. **Case 2 - coupon 20 %.** Order **2 x P1 + 3 x P2** with coupon `TEST20`. Product lines at their full unit price (net, `discount` 0), plus **one separate discount line** (Discount Product, negative, = 20 % of the eligible goods net of VAT, taxed 15 %). `amount_total` == Salla total. The coupon is not folded into `price_unit` and not counted twice (order-level and item-level discount are the same money).
43. **Case 3a - paid shipping.** Order **3 x P1** with the paid option. A shipping line (Shipping Product) whose VAT-inclusive total equals Salla's shipping fee; `amount_total` == Salla total. Note in the ticket which reading the log says won (`Extras read as gross/net` appears only on a mismatch; otherwise compare the line with the Salla VAT breakdown).
44. **Case 3b - free shipping.** Order **3 x P1** with free shipping: **no** shipping line; `amount_total` == Salla total.
45. **Case 4 - COD.** Order **4 x P2** with Cash on Delivery: a **COD line** (COD Fee Product) whose VAT-inclusive total equals Salla's COD fee, plus the shipping line if any; `amount_total` == Salla total (a 0.01 "Rounding adjustment (Salla total)" line is acceptable and expected for some fees: `mapping.py` predicts a 10.00 COD fee as 8.6956522 net -> subtotal 8.70 + VAT 1.31 = **10.01**; write down what Odoo really shows on the COD line, 10.01 or 10.00, because it decides whether that rounding line is right). No payment registered (out of scope). A COD order in **under_review** is **confirmed** (COD accepted = prepare it); see step 63 for the bank-transfer counterpart.
46. **Total mismatch policy.** If Odoo cannot reach Salla's total within rounding: the order **exists** (never lost), stays a **quotation**, `salla_total_mismatch` is ticked, the chatter has an internal note *"Salla: the total does not match — Odoo total X vs Salla total Y (difference Z) ..."* that reaches the notify users, and the log a WARNING. To see it on purpose: give the Shipping Product **no tax** (staging only), import an order with paid shipping, then restore the tax. Fix the lines, then confirm by hand: confirmation works. **Abandoned cart check:** the flagged quotation carries website 2 and a customer, so while it sits as a draft it must not be picked up as an abandoned cart: it must not appear under Website > eCommerce > Abandoned Carts, and no "you left items in your cart" email is queued for it (Settings > Technical > Emails). Report it to the lead if it does.
47. **Case 5 - resend the same signed webhook: no second order.** Use the Salla order id of step 41 (`ORDER_ID`). Resend `order.created` twice with the same bytes and signature, then an `order.updated`, then an `order.status.updated` carrying an **older** timestamp and an older status (out of order):
    ```sh
    export ORDER_ID="<salla order id from step 41>"
    B='{"event":"order.created","merchant":'"$STORE_ID"',"created_at":"2026-10-18 10:00:00","data":{"id":'"$ORDER_ID"'}}'
    S=$(sig "$B"); post "$B" "$S"; post "$B" "$S"          # same bytes, same signature, twice
    B2='{"event":"order.updated","merchant":'"$STORE_ID"',"created_at":"2026-10-18 10:00:05","data":{"id":'"$ORDER_ID"'}}'
    post "$B2" "$(sig "$B2")"
    B3='{"event":"order.status.updated","merchant":'"$STORE_ID"',"created_at":"2026-10-18 09:00:00","data":{"id":1,"order":{"id":'"$ORDER_ID"'},"status":{"slug":"payment_pending"}}}'
    post "$B3" "$(sig "$B3")"                              # older, arrives last; data.id is NOT the order id
    ```
    Each answers **200** fast. After the queue cron ran: `orders(ORDER_ID)` returns **exactly one** order (same name as in step 41), no second "New Salla order" notice, `salla_status` is the **current** Salla status (re-read from the API, not the stale `payment_pending` of B3), the order is **not** cancelled or un-confirmed, and after the run no **pending** row is left for `ORDER_ID` in `queue()` (several rows may exist **while** waiting: one per delivery, by design). Log: already imported, no traceback.
48. **Concurrent identical webhooks: no 500.** Fire the same signed body 5 times **in parallel** (plain INSERTs, one row each, nothing to conflict on):
    ```sh
    for i in 1 2 3 4 5; do post "$B" "$S" & done; wait
    ```
    Every answer **200**, none 500, no `IntegrityError`/`duplicate key` traceback in the log. Up to 5 queue rows for that order while it waits (expected); after the queue run they are **all** gone and there is still exactly **one** order.
49. **Race webhook vs cron, and the SQL constraint itself.** Place a new order (**3 x P2**) and, within a few seconds of the webhook, run the reconcile cron manually (Run Manually). Exactly **one** order. If both workers collided, the log of the loser has an Odoo **ERROR `bad query`** line for the `sale_order` INSERT (`duplicate key value violates unique constraint "sale_order_salla_order_uniq"`) followed by the INFO `imported concurrently by another worker`: that ERROR is **expected** (Odoo logs the failed query before the savepoint catches it). Check that this line carries **no PII** (no customer name, phone or email in the logged parameters) and that nothing else failed: no 500, no `processing failed`, no second order. Then in the shell (rolls back, creates nothing):
    ```python
    import psycopg2
    o = env["sale.order"].search([("salla_order_id", "!=", False)], limit=1)
    try:
        with env.cr.savepoint():
            o.copy({"salla_order_id": o.salla_order_id}); env.cr.flush()
        print("NOT BLOCKED: duplicate salla_order_id accepted")
    except psycopg2.IntegrityError as e:
        print("UNIQUE OK", e.diag.constraint_name)    # sale_order_salla_order_uniq
    env.cr.rollback()
    ```
50. **Case 6 - lost webhook: the cron imports it.** Simulate Salla giving up after its 3 retries: in the Partners Portal set the webhook URL to a dead path for a moment (e.g. `$WEBHOOK_URL-off`), place an order of **3 x P1 + 2 x P2**, put the real `$WEBHOOK_URL` back. No Odoo order and no queue row (`orders(<id>)` = `[]`, `queue()` = `[]`). Press **Import Orders Now** on the backend (or Run Manually on "Salla: Reconcile Orders", or wait <= 30 min): the order is imported with the checks of step 41; the log has the run breakdown and the new cursor. Run it again at once: **nothing** created (all already imported). Variant without the Portal: place the order, then delete its queue row in the shell **before** the queue cron runs (`env["salla.order.queue"].search([("salla_order_id","=","<id>")]).unlink(); env.cr.commit()`), then run the reconcile cron.
51. **Case 7 - unknown SKU: whole order skipped, cursor held, imported later.** Note `cursor()`. Order **2 x P1 + 3 x P3** (`FP-TEST-99999`, not in Odoo). After the queue cron: **no** Odoo order, not even a partial one (`orders(<id>)` = `[]`); the queue row stays **`pending`** with a `last_error` naming `FP-TEST-99999`; log WARNING. Press **Import Orders Now**: the notification is a **warning** listing `FP-TEST-99999`, its *Cursor:* is that order's creation time (UTC), not now; still no order; after the commit `cursor()` is **not** past that order's creation time (held). Now create a product with `default_code` `FP-TEST-99999` (Sales tax 15 %) **on staging only** (it disappears with the next build) and press **Retry** on its queue row (Process Order Queue alone waits the 25 min): the order is imported with **both** lines, the queue row is gone, and the next reconcile run moves `cursor()` forward.
52. **Archived product still matches.** Order **3 x P4** (SKU of an **archived** Odoo product): imported, the line uses the archived product, no "missing SKU". If an active and an archived product share the same `default_code`, the **active** one is used.
53. **Archived partner reused, not duplicated.** Archive the partner created in step 41 (Contacts > Archive), then place a second order with the **same** Salla customer (**3 x P1**): the new order uses the **same, archived** partner (same id; `env["res.partner"].with_context(active_test=False).search_count([("salla_customer_id","=","<ref>")])` == **1**). Any name/country typed by hand on it is not overwritten. Unarchive it afterwards. An order with **no** Salla customer id goes to the shared guest contact (`salla_connector.partner_salla_guest`), never one contact per order.
54. **Order Items endpoint.** In the log of steps 41/42 the import fetched the items for the order (one extra GET per order), not an `expanded` order. Line count and quantities in Odoo == the Salla dashboard.
55. **Status filter.** An order left in **payment_pending** (bank transfer, not paid): not imported (no order), and it holds the cursor for up to 7 days. Mark it paid in Salla: the status webhook (or the next reconcile run) imports it and confirms it. A **cancelled** order is never imported; cancelling an **already imported** order posts one internal note *"Salla: the order is now "canceled"..."* and changes nothing else (resend its status webhook: no second note).

## L. Confirmation, notice and side effects

56. **New-order notice.** For each imported order, the notify users get one Inbox message *New Salla order ...* with **product - ordered - available**; a line ordering more than P1's free stock in WH shows *must be manufactured* and the order says *stock is short*. Shipping/COD/discount lines are not listed.
57. **Safe confirmation.** Paid statuses end in state **sale**. Force a confirm failure on staging only (e.g. a temporary automated action on `sale.order` that raises on state = sale, or as the dev suggests), import an order: it **exists**, stays a **quotation** (the savepoint rolled the confirmation back), and the chatter says *automatic confirmation failed ... (nothing was lost)*. The note must match the **real** state: never "left as quotation" on a confirmed order. Remove the forcing rule. **Auto Confirm** off: everything lands as a quotation.
58. **WhatsApp / automations on confirm (Mafer, UI).** Before the first import on each build: Settings > Technical > WhatsApp Templates, template **«Sale Order»**, and Settings > Technical > Automation Rules, **automation 1**: write down the model, trigger and **domain** (does it filter on website, team, partner phone, state?). Then, for every confirmed order of section K, check the chatter and the WhatsApp channel list: what was sent and to whom. Expected: **nothing sent and no error**, because the F2a partner has no phone. Anything sent, queued or failing goes to the lead **before** anything is disabled (do not switch off templates or rules yourself). Also check no customer email went out (Settings > Technical > Emails, filter on the order).
59. **Logs are clean.** Search the build log for the demo customer's name, phone and email: they appear only inside a log_payloads dump, masked as `***`. No token and no secret anywhere.
60. Turn **Log Full Webhook Payloads** off again.

## M. F2a round 2 (review findings)

61. **Missing-SKU pile does not loop the cron.** Create **at least 31** demo orders (each **3 x P3**, unknown SKU), or insert fake queue rows in the shell on staging only:
    ```python
    B = env["salla.backend"].browse(BID)
    for i in range(31):
        B._enqueue_order("FAKE-%05d" % i, "manual")
    env.cr.commit()
    ```
    (fake ids: each one ends as `error` *order not readable from the API*, which also retries; real P3 orders end as `missing_sku`.) Press **Process Order Queue** once, then watch Scheduled Actions > "Salla: Process Order Queue" (*Last Execution Date*) and the log for 5 minutes: at most **one** extra triggered run (the batch of 30 was full), then **quiet**; no run every few seconds, no line `order queue -> ...` repeating for the same rows. Each row's `last_try` is set, and the rows are retried again only **~25 min** later (next cron run after that). The fake rows end `failed` after 10 attempts; delete them afterwards (`env["salla.order.queue"].search([("salla_order_id","=like","FAKE-%")]).unlink(); env.cr.commit()`).
62. **Webhook in the middle of processing.** Order **3 x P1** with a slow import (e.g. right after step 61's batch, so the queue cron is busy), and change its status in Salla while the queue cron runs. The status webhook answers **200** at once (no waiting on the cron), adds a **new** row, and that row is processed on the **next** run (triggered automatically): the order ends with the **latest** Salla status, one order, no pending row left.
63. **under_review: card/BNPL confirmed, bank transfer held (v17.0.2.1.2).** Two orders of **3 x P2**, both left in **under_review** (Pending review): one paid by **card** (or Apple Pay / Tabby / Tamara, whichever the demo store offers) and, only if the demo store still lets you enable it, one by **bank transfer** (receipt uploaded, not yet approved by the merchant). COD is no longer offered (meeting 2026-10-18): do not test it. Card / BNPL: **confirmed** (state **sale**), delivery created, **no** "not confirmed" note. Bank transfer: imported as a **quotation**, no delivery created, with the internal note *Salla: status "under_review" with payment method "<method>" (bank transfer): not confirmed until the transfer is verified. The order was left as a quotation; confirm it by hand once the payment is checked.* Check that `<method>` is the **real** method of the payload (e.g. `bank`, as shown in the log_payloads dump of that order), not `unknown`; also write down the **exact** payment-method slug Salla sends for the card / Apple Pay / Tabby / Tamara order (e.g. `credit_card`, `apple_pay`, `tabby`, `tamara`, `mada`) and send it to the dev: an unexpected slug is still confirmed, but the bank-transfer guard only knows `bank` / `bank_transfer`, so a bank transfer arriving under another slug would be **confirmed unpaid**: report that as a blocker. Approve the bank transfer in Salla (status moves to in_progress / processing): the order is then confirmed by the status webhook or the next reconcile run. **Orders already imported before this deploy** and sitting as quotations in under_review are **not** re-confirmed by the upgrade (the import only acts when the Salla status **changes**): list them (`env["sale.order"].search([("salla_order_id","!=",False),("state","=","draft")]).mapped("name")`, names only) and either confirm them by hand once ops checked they are paid, or let them confirm when Salla moves them to in_progress.
64. **Loyalty / coupons on the customer and guest partner (Mafer, UI).** After the confirmed orders of section K, open the Salla customer partner and the **Salla Guest Customer**: no Odoo loyalty points, eWallet credit or gift-card/coupon programs were credited or consumed by these imports (Sales > Products > Discount & Loyalty: the program histories show no lines for these orders), and no reward line was added to any Salla order on confirmation (otherwise step 57's "total changed during confirmation" note appears). The Salla coupon `TEST20` must exist only as the discount line, never as an Odoo coupon code. Anything credited goes to the lead.
65. **VAT rate in the payload is not 15 %.** In the demo store, temporarily set the VAT to **0 %** (Settings > Taxes, or a tax-exempt product/customer) and place an order of **3 x P1**; restore 15 % right after. With log_payloads on, confirm the order's `tax.percent` (if Salla still sends 15, note it and skip). Expected, by case:
    - **A real rate other than 15 (`0`, `5`)**: the order is **imported** as a **quotation**, `salla_total_mismatch` ticked, log WARNING *Salla VAT 0% vs Odoo 15%, left as quotation*, and the internal note to the notify users *Salla: the order carries VAT 0% but Odoo applies 15% (Odoo total X vs Salla total Y). The order was NOT confirmed: check the tax settings of the Salla store and correct the order before confirming it.* No rounding line is added. It must **not** stay in the queue as an `error` row, not be retried every 25 min, and not end `failed`.
    - **A fraction (`0.15`) or an out-of-range value (`45`)**: `vat_rate()` reads it as 15 %, the log has only the WARNING *unexpected tax percent in the payload, using 15%*, and the order is **imported normally** (totals reconcile, confirmed if its status allows). These two cannot be produced from the store settings; they are covered by `test_vat_rate` / `test_normalize_order_vat_suspect_and_default`. Only check it if a real payload ever shows such a value.
    Delete the test quotation afterwards.

## N. F2a fix round 1 (staging findings 2026-10-18)

66. **Status webhook BEFORE created + missing SKU: the queue run does not crash, the rows stay pending, the other orders of the batch are imported.** This is the exact staging crash (`MissingError: salla.order.queue(<id>,) deleted` in `_queue_bookkeeping`, which rolled back the whole batch and left the queue undrained). Needs: one Salla order with an SKU not in Odoo (`MISS_ID`, e.g. **3 x P3**, case 7) and one normal order not yet in Odoo (`GOOD_ID`, **3 x P1**, placed with the webhook URL dead as in step 50, or its queue row deleted before the cron ran). Then in the shell, two rows for `MISS_ID` with the **status** row first (the real order of arrival), plus `GOOD_ID`:
    ```python
    MISS_ID, GOOD_ID = "<missing-sku order id>", "<normal order id>"
    B = env["salla.backend"].browse(BID)
    B._enqueue_order(MISS_ID, "order.status.updated")
    B._enqueue_order(MISS_ID, "order.created")
    B._enqueue_order(GOOD_ID, "order.created")
    env.cr.commit()
    queue()                                   # 2 rows MISS_ID + 1 row GOOD_ID, all pending
    B.with_user(1)._process_order_queue()     # must return counters, NO traceback
    env.cr.commit()
    queue()
    orders(GOOD_ID), orders(MISS_ID)
    ```
    Expected: the call returns e.g. `{'missing_sku': 1, 'created': 1}` with no exception; `queue()` shows **exactly one** row for `MISS_ID`, state `pending`, `attempts` **not** increased (a missing SKU never counts as an attempt), `last_error` naming the missing SKU, `last_try` set; **no** row left for `GOOD_ID`; `orders(GOOD_ID)` has **one** order, `orders(MISS_ID)` is `[]`. Run `B.with_user(1)._process_order_queue()` again at once: `MISS_ID` is **not** retried (not due for 25 min), nothing changes. Then press **Retry** on the `MISS_ID` row and run Process Order Queue: still exactly one row, still pending, no traceback.
67. **Same with an error outcome (attempts read before the duplicate is deleted).** Two fake rows for one id that the API cannot read, the **newer** one carrying the higher count (so reading only the kept row after the unlink would lose it):
    ```python
    B._enqueue_order("FAKE-DUP-1", "order.status.updated")
    B._enqueue_order("FAKE-DUP-1", "order.created")
    Q = env["salla.order.queue"].search([("salla_order_id", "=", "FAKE-DUP-1")], order="id")
    Q[-1].attempts = 3
    env.cr.commit()
    keep_id = Q[0].id
    B.with_user(1)._process_order_queue(); env.cr.commit()
    [(q.id, q.state, q.attempts) for q in env["salla.order.queue"].search(
        [("salla_order_id", "=", "FAKE-DUP-1")])]
    ```
    No traceback; exactly **one** row left, id == `keep_id` (the lowest), state `pending`, `attempts` = **4** (max of the group, 3, + 1). `attempts` = 1 means the count was read from the kept row only: report it to the dev. Delete it afterwards (`env["salla.order.queue"].search([("salla_order_id","=","FAKE-DUP-1")]).unlink(); env.cr.commit()`).
68. **A bookkeeping failure costs only its own order.** Staging shell only (the patch lives in this shell process and is gone when it exits). Queue `MISS_ID` (or a `FAKE-` id) and `GOOD_ID`-style normal order again (a new **3 x P2** order with its queue row in place), then make the bookkeeping raise for one order:
    ```python
    cls = type(env["salla.backend"])
    orig = cls._queue_bookkeeping
    def boom(self, order_id, group, outcome, detail):
        if order_id == MISS_ID:
            raise RuntimeError("forced bookkeeping failure (test)")
        return orig(self, order_id, group, outcome, detail)
    cls._queue_bookkeeping = boom
    B._enqueue_order(MISS_ID, "manual"); B._enqueue_order("<new 3 x P2 order id>", "manual")
    env.cr.commit()
    B.with_user(1)._process_order_queue(); env.cr.commit()
    cls._queue_bookkeeping = orig
    ```
    Expected: no traceback out of `_process_order_queue`; the log has a **WARNING** *Salla order `MISS_ID`: queue bookkeeping failed (outcome missing_sku), rows left as they were; retried next run* with the `RuntimeError: forced bookkeeping failure (test)` traceback under it; the 3 x P2 order **is imported** and its queue row is gone; `MISS_ID`'s rows are unchanged (still pending). Then run Process Order Queue normally: back to step 66's end state.
69. **COD fee present but not charged by Salla (real case: API-created order).** `create_order([("FP-ACC-00004", 3)], payment="cod", cod_fee=10, branch_id=BR)` with `tests/staging_api_orders.py`. Write down Salla's `sub_total`, `cash_on_delivery`, `tax` and `total`: in the staging finding the total was `sub_total x 1.15` (COD **not** included). Expected in Odoo: **no** COD line, `amount_total` == Salla total (no `salla_total_mismatch`, confirmed since COD + under_review), and an internal note in the chatter saying the COD fee was **dropped** because Salla did not charge it (with the fee amount, 2 decimals). Counterpart: a **dashboard** order with a COD fee that Salla **does** include in the total (step 45) still gets its COD line, and **no** "dropped" note.
70. **Customer IP and user agent masked.** With **Log Full Webhook Payloads** on, place one order and look at the dump: `source_details.ip` and `source_details["user-agent"]` (and `user_agent`, if present) are `"***"`; `amounts.shipping_cost`, `shipping` keys that are not PII, `description` and the item `sku`/`quantity` stay readable. Turn log_payloads off again.
71. **Amounts in notes have 2 decimals.** In every Salla chatter note/log line with money from steps 46, 57, 65 and 69 (total mismatch, rounding adjustment, COD dropped, VAT), amounts read like `370.09`, never `370.09000000000003`.
72. **401 for a missing scope: the message names it.** `show_branches()` from `tests/staging_api_orders.py` (the app has no `branches.read` scope). Expected: one forced refresh (log), then the error *Salla answered 401 on /branches even with a freshly refreshed token. Either the app lacks the scope this endpoint needs (add it to the app in the Salla Partners Portal, then reinstall the app on the store), or the store revoked the app (reinstall it).* Exactly **one** refresh for the call (no loop, no second refresh in the log). Test Connection right after is still **green** (the refresh did not break the token).

## O. F2b: real customer and national address (v17.0.2.1.0, fix round 1 = v17.0.2.1.1)

**Fix round 1 (staging 2026-10-18, order 819051611 = S02372):** `GET /orders/{id}` is Salla's *light* format since 2026-09-01: **no** `shipping`, **no** `shipments`, `receiver` null, and `GET /shipments` needs the `shipping.read` scope the Partners Portal does not offer our app. The shipping address therefore comes **only** in the webhook body (`order.created` / `order.updated`), at `data.shipments[0].ship_to`. The webhook stores just that address on the queue row (`ship_to_json`, admin-only, deleted with the row after import); an order imported **without** its webhook (reconcile / Import Orders Now) gets no address and, if it is a shipping order, a note. `data.shipments[0].ship_from` is the **merchant's** origin and is never used.

Order of work: O.1 (preparation, then the one dashboard order that validates the field names) **before** anything else, because the shipping-address field names have never been seen in a real payload. Everything here is on the KSA company (id 1) and the demo store `461067869`. **Every amount test still uses quantity >= 2** (most use 3); a coupon is never 0.

PII rule for this section: the only real phone/email used is **Mafer's own**, on the demo test customer, so the WhatsApp step reaches nobody else. Never paste it, the national address or the short code into the ticket or a chat: write "matches / does not match", and use the masked helper below.

Extra shell helpers (after the J ones). They print **masked** contact data (`+96650*****67`, `m***@***`), never the full values:
```python
import re
mask_phone = lambda v: (v[:6] + "*" * max(len(v) - 8, 0) + v[-2:]) if v else "EMPTY"
mask_mail = lambda v: (v[0] + "***@***") if v else "EMPTY"
def P(ids):            # partner facts, active or archived
    rs = env["res.partner"].with_context(active_test=False).browse(ids)
    return [dict(id=p.id, active=p.active, company=p.company_id.id or None,
                 parent=p.parent_id.id or None, type=p.type, salla=p.salla_customer_id or None,
                 phone=mask_phone(p.phone), mobile=mask_phone(p.mobile),
                 phone_e164=bool(re.fullmatch(r"\+9665\d{8}", p.phone or "")),
                 mobile_e164=bool(re.fullmatch(r"\+9665\d{8}", p.mobile or "")),
                 email=mask_mail(p.email), country=p.country_id.code,
                 street=bool(p.street), city=bool(p.city), zip=bool(p.zip),
                 short_code_ok=bool(re.fullmatch(r"[A-Z]{4}\d{4}", p.x_national_short_code or "")),
                 short_code_set=bool(p.x_national_short_code)) for p in rs]
def order_partners(salla_id):   # customer / invoice / shipping partner of the imported order
    o = env["sale.order"].search([("salla_order_id", "=", str(salla_id))])
    return dict(order=o.name, partner=o.partner_id.id, invoice=o.partner_invoice_id.id,
                shipping=o.partner_shipping_id.id, fpos=o.fiscal_position_id.name,
                total=o.amount_total, salla_total=o.salla_total)
def by_ref(ref):       # every partner (archived too) carrying one Salla customer id: must be 1
    return env["res.partner"].with_context(active_test=False).search(
        [("salla_customer_id", "=", str(ref))]).ids
GUEST = env.ref("salla_connector.partner_salla_guest")
```

### O.1 Preparation and the real-payload check

73. Build green; `salla_connector` upgrades to **17.0.2.1.1** with no error in the build log (the new queue field `ship_to_json` needs the module upgrade: Apps > Salla Connector > Upgrade if the build did not do it). Redo step 37 (backend, Webhook URL in the Partners Portal, reinstall the app, Test Connection green). Run `python3 salla_connector/tests/test_mapping.py` locally first: it ends in `all passed`.
74. **Guest contact has no contact data (before any import).** `P(GUEST.ids)`: `phone`, `mobile`, `email` are all `EMPTY`, no street, no short code. Write it down: step 86 checks it is still so at the end.
75. **Mafer, demo store (Salla dashboard):** open the demo test customer and put **your own** mobile and **your own** email on it (nobody else's: step 94 sends a real WhatsApp to that number). Write down only *how* the dashboard shows the mobile (with `+966`? leading `0`? a separate country-code box?), not the number.
76. Backend: turn **Log Full Webhook Payloads** ON.
76b. **Staging is a copy of PROD: is your phone/email already on a contact?** Before step 77, in the shell (prints ids and masked facts only; type the values in your own shell, never in the ticket):
    ```python
    B = env["salla.backend"].browse(BID)
    MY_PHONE, MY_MAIL = "<your mobile in +9665... form>", "<your email, lower case>"
    by_phone = env["sale.order"]._salla_match_ids(B, phone=MY_PHONE)
    by_mail = env["sale.order"]._salla_match_ids(B, email=MY_MAIL)
    internal = env["sale.order"]._salla_internal_partners(
        env["res.partner"].with_context(active_test=False).browse(by_phone + by_mail)).ids
    print(by_phone, by_mail, internal); P(by_phone + by_mail)
    ```
    Ids listed in `internal` (your user's partner, a company partner) are never picked: ignore them. If **any other** id is listed, step 81 will **reuse** that existing contact (filling only its empty fields) instead of creating a new one, and steps 81-85 will not show what they describe. Either use a second email/mobile of yours that matches nothing (re-run until both lists hold only `internal` ids), or write down those ids and read step 81 as "reuse of that contact, only empty fields filled".
76c. **Pause the queue cron** (so step 77's queue row can be seen before it is imported): Settings > Technical > Scheduled Actions > **"Salla: Process Order Queue"** > untick **Active**, save. Webhooks still answer 200 and add rows; nothing imports them until it is active again. Do not leave it paused past step 77b.
77. **One dashboard order WITH shipping and a national address.** In the Salla dashboard, create an order for that customer: **3 x P1**, delivery = a **paid shipping** option (not pickup), a full KSA national address including a valid **short address / short code** (format `ABCD1234`: 4 letters + 4 digits; use a made-up one, e.g. `RRRD2929`, not a real home), building number, additional number, street, district, postal code, city. Write down the Salla order id (`ORD_SHIP`) and total.
77a. **The queue row carries the address while pending (keys only, never values).** With the queue cron still paused, in the shell:
    ```python
    import json
    rows = env["salla.order.queue"].sudo().search([("salla_order_id", "=", "<ORD_SHIP>")], order="id")
    for q in rows:
        d = json.loads(q.ship_to_json) if q.ship_to_json else None
        print(q.id, q.event, q.state, "ship_to_json:", sorted(d) if isinstance(d, dict) else d)
    ```
    Expected: at least one `order.created` (and maybe `order.updated`) row whose `ship_to_json` key list is **only** address keys (a subset of `name, address_line, address_line_two, street_number, building_number, additional_number, district, block, subblock, city, postal_code, short_address, ...` as the dev documented; since 17.0.5.1.2 also the receiver's `phone` and `email`, see section V): **no** `customer`, `amounts`, `items`, `total`, `payment_method`, `ship_from` or anything else of the order body. A `order.status.updated` row has `ship_to_json` empty/None. Do not print `q.ship_to_json` itself.
    **Field access (server side, rolls back):** with the non-admin sale manager of step 3,
    ```python
    from odoo.exceptions import AccessError
    mgr = env["res.users"].browse(UID)
    Q = env["salla.order.queue"].with_user(mgr)
    print("ship_to_json" in Q.fields_get())              # False
    try:
        Q.search([("salla_order_id", "=", "<ORD_SHIP>")]).read(["ship_to_json"]); print("NOT BLOCKED")
    except AccessError:
        print("AccessError OK")
    env.cr.rollback()
    ```
    Expected: `False`, then `AccessError OK` (or no row visible at all to that user). The queue's form/list view as that user does not show the field. `NOT BLOCKED` -> PII exposed, report to the dev.
77b. **Re-activate the queue cron** (tick Active), then press **Process Order Queue** on the backend. After it ran: `env["salla.order.queue"].sudo().search([("salla_order_id", "=", "<ORD_SHIP>")])` is **empty** (the rows, and with them the stored address, are deleted after the import), and `orders(<ORD_SHIP>)` has one order. Continue with step 81 for the contact checks.
78. **Validate the field names in the log (the "validate against real payload" step for F2b).** In the build log find the masked dump of `ORD_SHIP`'s **webhook body** (the `GET /orders/{id}` detail has no address since Salla's light format, so do not expect it there). Known real paths (staging 2026-10-18): `data.shipments[0].ship_to.{type, name, email, phone, country, country_id, country_code, region.{id, name, code}, city, city_id, district, address_line, address_line_two, street_number, block, subblock, short_address, building_number, additional_number, postal_code, latitude, longitude, branch_id}`; `data.shipments[0].ship_from.{same keys}` (merchant origin); `data.shipping.{id, company, receiver.{name, email, phone}, shipper, pickup_address, address, branch_id}`; `data.customer.{id, full_name, first_name, last_name, mobile, mobile_code, email, city, country, country_code, location}`; `data.delivery_method` = `shipping`. Write in the ticket, by **key path only** (values are `***`):
    - any key of `ship_to` that is **new** or **missing** compared with the list above, and whether `shipments` holds more than one entry on this order.
    - `ship_to.type` (this one is not PII: write its value, e.g. `address`/`customer`) and `ship_from.type`.
    - `customer.mobile` and `customer.mobile_code`: present? Does the masked value show `***` for both (the format is still unknown from the log, see step 79).
    Compare every path with `mapping.py` (`shipping_address()` and the webhook address-extraction helper) and write each mismatch to the dev. **Masking check:** in that same dump, under **both** `ship_to` and `ship_from` and `shipping.receiver`, every one of `name`, `email`, `phone`, `city`, `district`, `address_line`, `address_line_two`, `street_number`, `block`, `subblock`, `short_address`, `building_number`, `additional_number`, `postal_code`, `latitude`, `longitude`, `region.name`, and `shipping.address` / `shipping.pickup_address` (whole or each key), plus `customer.{full_name, first_name, last_name, mobile, mobile_code, email, city, location}` shows `***`. Any value in clear -> stop, report it to the lead (PII leak), do not paste it.
79. **Phone format, without logging it.** In the shell, read the order detail once and print only the **shape** of the phone (digits replaced by `9`):
    ```python
    d = (B._request("GET", "/orders/%s" % "<ORD_SHIP>") or {}).get("data") or {}
    c = d.get("customer") or {}
    shape = lambda v: re.sub(r"\d", "9", str(v)) if v not in (None, "") else v
    print(shape(c.get("mobile_code")), shape(c.get("mobile")))
    ```
    (`B = env["salla.backend"].browse(BID)`.) Write the two shapes in the ticket, e.g. `+999 999999999` or `None 0599999999`. That is the real Salla format: tell the dev if `test_e164_*` does not cover it.
80. Backend: turn **Log Full Webhook Payloads** OFF again. Look at the log for 1 min after one more webhook: no new dump.

### O.2 First order and reuse

81. **First order creates a full contact.** After the queue cron imported `ORD_SHIP`: `order_partners(ORD_SHIP)` and `P([<partner>])`. Expected: a partner with the Salla name, `salla` = the Salla customer id, country **SA** (even though the payload `customer.country_code` may say something else: a real test payload said `MX`), the **same** E.164 number on **both** `phone` and `mobile` (`phone_e164` and `mobile_e164` True: template 7 reads `partner_id.phone`, the other sale.order templates `partner_id.mobile`), email set (trimmed, lower case), `short_code_ok` True. A **new** contact carries the order's address **on itself** (street, street2 = district/block, city, zip, short code), read from the **webhook's** `shipments[0].ship_to` (staging before the fix: contact reused and email filled, but **no** street/zip/short code: that is the bug this round fixes; `street`, `city`, `zip`, `short_code_ok` must all be True now). The address is the **receiver's** (`ship_to`), not Wayakit's warehouse (`ship_from`): open the contact and check the street/city are the ones typed in step 77, not the demo store's origin address: `shipping` == `partner` in `order_partners()`, no delivery child (`env["res.partner"].search([("parent_id","=",<partner>)])` is empty). `by_ref(<customer id>)` has **exactly one** id. `amount_total` == `salla_total` == Salla's total; fiscal position as on any KSA website order (compare with a recent website order: same name, or both empty).
82. **Second order reuses it (by Salla customer id).** Same customer, dashboard order **3 x P2** with shipping. Same partner id on the new order, `by_ref()` still one id, no delivery child created (same street + city as the contact's own address, compared ignoring case/spaces), totals equal. Then a third order **3 x P1** shipped to a **different** address: a **delivery** child (`type` delivery, `parent` = the customer, country SA) is created and set as `partner_shipping_id`; the customer's own address is unchanged. A fourth order **3 x P2** to that same different address **reuses** that child (no second child).
83. **Reuse by phone and by email (no Salla id match).** On staging only, clear the `salla_customer_id` of the partner from step 81 (`env["res.partner"].browse(<id>).salla_customer_id = False; env.cr.commit()`), then place a **new** order **3 x P1** for the same customer. Expected: the **same** partner is found (by phone), its `salla_customer_id` is written back (it was empty), no new partner. Then clear its `salla_customer_id` **and** its phone/mobile, place another **3 x P2** order: found by **email** (try it with the email typed in a different case / with a trailing space on the Odoo contact, e.g. `Fake.Name@Example.Invalid `: still found). Each time: `by_ref()` == one id, totals equal. Since phone **and** mobile were both empty, the email-matched import writes the number back on **both** (allowed: only empty fields are filled).
84. **Phone spelt differently is the same customer.** On the Odoo partner of step 81, **before each format**: clear `salla_customer_id` (the previous import wrote it back, and a match by Salla id proves nothing here), clear `mobile` (otherwise the E.164 value left there matches and the format in `phone` is never exercised), and type the format into `phone`. Then a new demo order **3 x P1** (or `B._enqueue_order("<new order id>", "manual")` + Process Order Queue: a manual row carries no address, so a **shipping** order queued that way also gets the step-91d "did not send the shipping address" note; expected, not a failure). Do one extra round the other way round: format in `mobile`, `phone` empty. Expected every time: the **same** partner is reused, no new partner, and **no** ambiguity note. Formats: `0 50 123 4567`-style (leading 0, spaces), `00966...`, `+966 5...` with spaces, `5...` (9 digits, no prefix). The Ops-typed spelling is **not** rewritten to E.164 (a found contact with a phone keeps it as typed; check `P()` shows the same masked value as before). Put the original E.164 value back at the end.
85. **A contact typed by hand by Ops keeps its data.** Create a contact by hand (fake data: name `Ops Test Contact`, your own phone as on the Salla customer, street `Ops Street 1`, city `Ops City`, zip `11111`, email `ops.test@example.invalid` **different** from the Salla one, short code `OPST1111`, a note in Internal Notes, country SA). Make sure no partner carries the Salla customer id (clear it on the step-81 partner and archive that partner, or use a second demo customer with your phone). Import a new order **3 x P1** with shipping to a **different** address and short code. Expected: the hand-made contact is reused (by phone); its name, email, phone, street, city, zip, short code and notes are **unchanged**; `salla_customer_id` was empty so it is now filled; `mobile` stays **empty** (the number is only written when phone **and** mobile are both empty, so a contact never carries two different numbers). The order's `partner_shipping_id` is a new **delivery** child with the Salla address and the new short code; the parent's typed address is **not** replaced. Chatter of the order: no error. If you took the clear-and-archive route, the archived step-81 partner still holds your phone/mobile, so **two** contacts match: the **active** Ops contact wins, and the chatter has the note *Salla: 2 contacts match this customer's mobile number; the order uses Ops Test Contact (id ...)*. That note is expected here, not a failure.
86. **Guest customer never matched, never written.** Place an order whose customer has **no** Salla id (if the dashboard can't, skip; the standalone tests cover it) and, separately, create a fake partner with your phone (step 85) while `GUEST` still has none. Expected: `P(GUEST.ids)` still has `phone`, `mobile`, `email` `EMPTY` (same as step 74), no address, no short code; a guest order **with** a shipping address ships to a **delivery child of the guest** (the guest itself stays empty); no order of a real customer ever lands on `GUEST` because of a phone/email match.
86b. **An employee's own contact is never the customer.** With your own phone/email on the demo customer (step 75), check after step 81 that `order_partners(ORD_SHIP)["partner"]` is **not** your user's partner (`env.user.partner_id.id`, and the partner of any other internal user with that phone) and that your user's partner got **no** `salla_customer_id`, address or short code. Expected: a **new** customer contact was created instead (internal users' partners, archived users included, a `res.company` partner, and any contact whose commercial partner is a `res.company` partner, are never candidates). The same holds if `ORD_SHIP`'s email equals your user's email. If it did: stop, report to the dev (dedup matched an internal user), and clear those fields by hand on staging.
87. **Archived and other-company partners.** (a) Archive the step-81 partner (Salla id intact), import **3 x P1**: same archived partner reused, nothing new (as step 53). Unarchive. (b) Clear its Salla id and set its **company** to Mexico (staging only), import **3 x P2**: it is **not** matched (a new KSA/no-company partner is created instead, or another KSA match); a partner with **no** company would be. Put the company back.
88. **Ambiguous phone/email match is deterministic + noted.** Two partners (fake names `Dup A`, `Dup B`), same phone (yours), **no** Salla id on either, both KSA. Import **3 x P1** for that customer. Expected: the partner picked is the one the dev's documented rule names (CLAUDE.md F2b section, e.g. lowest id), the order chatter has an internal note *Salla: 2 contacts match this customer's mobile number; the order uses <name> (id <id>). If they are the same person, merge them.* (no phone in the note). The dev's rule (`mapping.pick_partner`): contacts already linked to **another** Salla id and delivery/invoice/other addresses are never picked; then active first, top-level (no parent) first, **lowest id**. So here: the lower id of `Dup A` / `Dup B`. Import a second order **3 x P2**: the **same** one is picked again (now by Salla id). Archive the two fakes afterwards.

### O.3 National address and the short code

89. **Invalid short code: order imported + note.** Dashboard order **3 x P1** with shipping and a short address that breaks `^[A-Z]{4}\d{4}$` (e.g. `RRR29299`, or 3 letters / 5 digits; whatever the dashboard accepts). Expected: the order **exists** (no queue `error` row, no `ValidationError` in the log), confirmed per its status, the short code is **not** written on any partner (`short_code_set` stays as before), and the order chatter has an internal note *Salla: the National Address short code "<code>" is not valid (4 letters + 4 digits, e.g. RRRD2929), so it was not saved...* that also reaches the notify users (it is an alert). It quotes only the short code (cut to at most 32 characters), never the rest of the address. Totals equal. If the dashboard only accepts valid codes, forge it in the shell instead (creates nothing: everything is rolled back):
    ```python
    from odoo.addons.salla_connector.models import mapping
    b = env["salla.backend"].search([("store_id", "=", "461067869")], limit=1)
    buyer = mapping.buyer({"customer": {"id": "FAKE-F2B-89", "first_name": "Fake", "last_name": "Buyer",
                                        "mobile": "500000001", "mobile_code": "+966"},
                           "shipments": [{"ship_to": {"street_number": "Fake St", "city": "Riyadh", "short_address": "rrr 2929x"}}]})
    print(buyer["address"]["short_code_state"])                       # invalid
    p, ship, notes = env["sale.order"]._salla_partner(b, buyer)
    print(p.id, p.salla_customer_id, p.x_national_short_code, p.phone == p.mobile == "+966500000001", ship, notes)
    env.cr.rollback()
    ```
    Expected: `x_national_short_code` False, `True` for phone == mobile, `ship` empty (`res.partner()`), `notes` holds exactly one `("alert", ...short code...)`, and **no** `ValidationError`.
90. **Lower case / spaces short code is normalized, not rejected.** If the dashboard lets you type `rrrd 2929` (lower case, a space): the partner ends with `RRRD2929` (`short_code_ok` True), no "invalid" note.
91. **Existing short code typed by Ops is kept.** On the step-85 contact (short code `OPST1111`), import an order with a different valid short code: the contact still says `OPST1111` (only empty fields are filled; on a delivery child the child gets the new one, the parent keeps `OPST1111`).
91b. **Pickup first, shipping later: the address goes on the contact.** A **new** demo customer (second email/mobile of yours, or fake values with no WhatsApp expectation): first order **3 x P1** as **pickup**. The contact gets the city only (from `customer.city`), no street, no short code, no delivery child. Then a **shipped** order **3 x P2** for the same customer, in the **same city**, with a valid short code. Expected: street, zip and short code are written **on the contact itself** (a city alone does not count as "has an address"), and **no** delivery child is created. If a delivery child appears instead, report it to the dev (`mapping.address_fillable`: a contact with only the same city, or nothing, takes the address). Counter-check: a shipped order to a **different** city on a city-only contact does create a delivery child and leaves the contact's city alone.
91c. **An archived delivery child is not reused.** On the step-82 customer, archive its delivery child, then a new order **3 x P1** to that **same** different address. Expected: a **new**, active delivery child is created and used as `partner_shipping_id`; the archived child stays archived and unchanged. Report it to the dev if the archived child is reused or unarchived.
91d. **Lost webhook, shipping order: imported without address + note.** Pause the queue cron (step 76c). Dashboard order **3 x P2** with **paid shipping** and a valid short code (`ORD_LOST`). Delete its queue rows **before** anything imports them: `env["salla.order.queue"].sudo().search([("salla_order_id", "=", "<ORD_LOST>")]).unlink(); env.cr.commit()`. Re-activate the queue cron, then press **Import Orders Now**. Expected: the order **is** imported (`orders(<ORD_LOST>)` one order, totals equal, confirmed per its status, no queue `error` row); **no** address was written by this import (on a new contact: `street`, `zip`, `short_code_set` False; on a reused one: unchanged), no delivery child created for it; the order chatter has the internal note *Salla did not send the shipping address for this order (imported without its webhook): add it by hand before shipping.* and it **reaches the notify users** (alert). The note holds no address, phone or email.
91e. **Lost webhook, pickup order: no note.** Same as 91d with a **pickup** order **3 x P1** (`ORD_LOST_PICKUP`). Expected: imported, **no** "did not send the shipping address" note, no address written (only `city` from `customer.city` if it was empty, as before).
91f. **order.updated after the order is in Odoo: nothing changes (accepted in F2b).** On `ORD_LOST` (already imported without address), change something in the Salla dashboard that fires `order.updated` (e.g. the order's internal note or status). Expected: the webhook answers 200, the queue row is processed and deleted, the existing order and its partner stay as they were (no address added, no duplicate order, no traceback). Updating the address of an already-imported order is **not** built in F2b: if the address **does** appear, write it down (not a failure), if anything else changes report it to the dev.
91g. **Newest webhook wins.** Pause the queue cron. Dashboard order **3 x P1** with shipping to address A (`ORD_EDIT`); before re-activating the cron, edit the order's shipping address in Salla to a **different** street/city B (fires `order.updated`). Step 77a's snippet shows two rows with `ship_to_json`. Re-activate the cron, Process Order Queue. Expected: one order; the address used (contact or delivery child) is **B**, the newest row's; no row left. If the dashboard does not allow editing the address, skip and write so. Known limit (write it down if seen, not a failure): "newest" is the newest **row** (`max(id)` with an address), so a late Salla **retry** of the original `order.created` (address A) arriving **after** the `order.updated` (B) would make A win.
91g2. **Missing SKU keeps the address until the SKU exists.** Pause the queue cron. Dashboard order **2 x P1 + 3 x P3** (`FP-TEST-99999`, not in Odoo) with paid shipping and a valid short code (`ORD_SKU`); if possible also fire an `order.updated` on it (e.g. change its internal note) so there are 2 rows. Re-activate the cron, Process Order Queue. Expected: no Odoo order; `queue()` shows **one** `ORD_SKU` row, `pending`, `last_error` naming the SKU; step 77a's snippet shows that one row **still has** `ship_to_json` with the address keys (the newer duplicate's address was moved onto the kept row before deleting it). Create `FP-TEST-99999` on staging (as step 51), **Retry** the row: the order is imported **with** the address on the contact/delivery child, **no** "did not send the shipping address" note, the row is gone. Variant: instead of Retry, press **Import Orders Now** while the row still waits: the reconcile import also uses the queued address (same expectations).
91g3. **payment_pending keeps ONE queue row with the address until it is paid.** Dashboard order **3 x P2** paid by **bank transfer** (no receipt approved yet, so Salla reports it `payment_pending`) with **paid shipping** and a valid short code (`ORD_PEND`). After the queue run (Process Order Queue): `orders(<ORD_PEND>)` is `[]`; `queue()` shows **exactly one** `ORD_PEND` row, state `pending`, `last_error` `payment_pending`, `attempts` not increased; step 77a's snippet (admin shell, keys only) shows that row **has** `ship_to_json` with the address keys. If several webhooks arrived, the kept row is the newest one that carries an address. Run Process Order Queue again at once: nothing changes (the row is re-checked only every **~25 min**). Then mark it **paid** in Salla (approve the transfer). Either let the status webhook arrive, or pause the queue cron for that moment, delete only the **new** status row (`env["salla.order.queue"].sudo().search([("salla_order_id","=","<ORD_PEND>"),("ship_to_json","=",False)]).unlink(); env.cr.commit()`), re-activate it and wait for the ~25 min recheck. Expected: the order is imported **with** street/city/zip/short code on the contact or delivery child, **without** the "did not send the shipping address" alert, and **no** `ORD_PEND` row is left.
    **Negative check:** (a) a second bank-transfer order with shipping (`ORD_PEND_X`), **cancelled** in Salla before it is paid: after the next queue run its rows are **deleted** and none is left (`queue()` has no `ORD_PEND_X`), no order is created. (b) A payment_pending order **older than 7 days** (an old pending demo order, re-queued with `B._enqueue_order("<old id>", "manual")` + Process Order Queue): its rows are deleted, none left. Never leave a held row with an address behind on staging: delete leftovers at the end of the section.
91h. **Log clean of the stored address.** With **Log Full Webhook Payloads** OFF, search the build log for the period of steps 77-91g for the street, district, postal code, building number and short code you typed: they appear **nowhere** (neither from the webhook, the queue, the import nor a traceback). The log may show `ship_to_json` as a field name or a key list, never its values.
92. **Address does not change the money.** For steps 81, 82, 85 and 89: `amount_total` == Salla total to the halala, fiscal position the same as an F2a order of section K, taxes 15 % on every line, and no `salla_total_mismatch`. A delivery child with country SA must not switch the fiscal position.

### O.4 WhatsApp on confirmation (Mafer, UI)

93. **Before any import of this section** (repeat of step 58): Settings > Technical > Automation Rules, the automation that uses WhatsApp template 7 «Sale Order» (automation 4): model, trigger, **domain**, and which phone it uses (`partner_id.phone` for template 7; other sale.order templates use `partner_id.mobile`). Website 2: Settings > Website > *WhatsApp Template* set or empty. Write it down. Since v17.0.2.1.2 Salla orders carry **no** website (the backend Website stays empty), so website 2's template must **not** fire on them: see step 101.
94. **Confirm an order whose customer has a phone: no failure.** Order of step 81 (or 82), paid status: state **sale**, **no** "automatic confirmation failed" note. Chatter / WhatsApp: the confirmation message went to **your** phone (check your WhatsApp) in state sent/delivered, or, if the template/automation is off on this DB, nothing was sent and **no** error. A `whatsapp.message` in error state `phone_invalid` on an order whose partner has a phone is a **bug** (the phone was written in a format WhatsApp rejects): report to the dev with the masked shape from step 79.
95. **Unusable phone is not written.** On staging only, change the demo customer's mobile in Salla to something unusable (e.g. `12345`, or a landline-like `011...` if the dashboard accepts it), and import **3 x P1** for a **new** demo customer with that number (or clear phone/mobile on the step-81 partner first). Expected: the partner's `phone`/`mobile` stay **EMPTY**, the order chatter has an internal note *Salla: the customer's phone number is not a valid Saudi mobile, so it was not saved on the contact...* (a plain note, not an alert), the order **confirms** (state sale), no "confirmation failed" note. Put your mobile back in Salla.
96. **Logs clean.** Build log search for your phone (last 4 digits), your email, the short code, the street and the postal code: they appear **nowhere** except, while log_payloads was on, as `***`. No ambiguous-match / invalid-phone / invalid-short-code log line contains the value itself.
97. Clean-up: remove your own phone and email from the demo test customer in Salla if you don't want future test orders to WhatsApp you; archive `Ops Test Contact`, `Dup A`, `Dup B`; **Log Full Webhook Payloads** off.

## P. F2a post-meeting changes (v17.0.2.1.2, meeting with Salla 2026-10-18)

Decisions: payments **only** Apple Pay, Tabby, Tamara and credit/debit cards (every order arrives fully paid, no COD, no bank transfer); customer messages come from Salla, Odoo only sends the invoice email; shipping is Aramex via Salla's default integration (label printed in Salla). Code changes: `under_review` is confirmed unless the payment method is a bank transfer (`mapping.should_confirm`, covered by `test_status_filter` and `test_should_confirm_under_review_vs_bank_transfer`); a new backend has **no** default website. Run the standalone suite first: it must end in `all passed`.

98. Build green; `salla_connector` upgrades to **17.0.2.1.2** with no error in the build log. Redo step 37 (Webhook URL in the Partners Portal for this build, reinstall the app on the demo store, Test Connection green).
99. **New backend has no website.** Shell or UI on staging: `env["salla.backend"].new({"name": "Fake Default Check"}).website_id` is empty (`website()` / falsy), or open Salla > Backends > New and check the **Website** field is empty and its help says to leave it empty. Discard it (never save a second backend bound to the demo store).
100. **Existing backend not changed by the upgrade.** The staging backend (a copy of prod, or the one re-created in step 37 before the upgrade) keeps whatever **Website** it had before the upgrade: the upgrade does not clear it. Then **clear it by hand** on staging (Website empty) for the steps below.
101. **Order without website.** With Website empty, import one **3 x P1** order paid by **card** in status **completed** (or in_progress), with a **non-zero coupon** (e.g. `TEST20`) and paid shipping. Expected: `env["sale.order"].search([("salla_order_id","=","<id>")]).website_id` is **empty**; the order is **not** in Website > Orders / eCommerce reporting; state **sale**; `amount_total` == Salla total; **no** "abandoned cart" mail, and on confirmation WhatsApp template 7 «Sale Order» is sent **at most once** (by automation 4 if its domain matches; never twice, never by `whatsapp_website_sale`). Check Settings > Technical > Emails / the chatter: no customer email except the invoice email if an invoice is posted.
102. **under_review paid by card / BNPL.** Re-run step 63 on this build (card or Tabby/Tamara under review -> confirmed; bank transfer if still available -> quotation with the bank-transfer note). Write down the payment-method slug of each order.
103. **payment_pending still not imported.** A demo order left in **payment_pending** (e.g. a Tabby/Tamara checkout abandoned before paying, if the demo store can produce one): not imported, held in the queue as in step 91g3. Completing the payment imports and confirms it. A **cancelled** order is never imported (step 55).

# salla_connector F3: order status Odoo -> Salla, and cancellations

Version `17.0.3.0.0`. Decided with Ops 2026-10-21: validating the **WH/OUT by hand** puts the
order in **shipped** in Salla; a failed push never undoes the validation, it alerts Ops (activity);
a Salla cancellation before shipping cancels the order and its WH/OUT, after shipping it only
alerts Ops. No lock on delivery. Out of scope: shipments/tracking, stock (F4), invoices/refunds (F5).
Run the standalone suite first (`python3 salla_connector/tests/test_mapping.py` -> `all passed`;
the F3 decisions are `test_ship_push_*`, `test_cancel_action_*`, `test_push_next_try_bounded`,
`test_is_permanent_error`, `test_order_cancelled_is_queued`).

Pieces (names from the code; check them in the UI):
- `sale.order`: `salla_push_pending` ("shipped" while waiting), `salla_push_attempts`,
  `salla_push_next_try`, `salla_push_error`, `salla_push_alerted` (one-shot), existing
  `salla_pushed_status` (set to `shipped` on 201) and `salla_alerted_status` (first cancel status handled).
- `salla.backend`: **Ops Alerts** (`ops_alert_user_ids`, empty -> falls back to Notify users) and
  **Send Status SMS** (`send_status_sms`, default on).
- Cron **"Salla: Push Order Status"** (`salla_connector.ir_cron_salla_push_status`, 30 min backup,
  `_trigger()`ed when a WH/OUT is validated or cancelled). Retries after 5 / 30 / 120 min, then
  gives up and alerts once. A 4xx (except 408/425/429) gives up at once.
- Button **Push Status to Salla** (`action_salla_push_status`) on the sale order header: hidden when state != sale or `salla_pushed_status == "shipped"`. Writes nothing before the call; on failure keeps `pending`, stores the error, sets attempts = 4 and `next_try` empty, shows a sticky warning, creates **no** activity (the person who clicked sees it).
- Sales filter **Salla Push Failed** (`salla_push_failed`) = `salla_push_pending` set AND `salla_push_next_try` empty (retries exhausted, or the button failed).

Extra shell helpers (after the F1/F2a ones). Ids, states and statuses only, never customer data:
```python
def push(salla_id):   # committed state of the push fields
    with reg.cursor() as cr:
        o = api.Environment(cr, SUPERUSER_ID, {})["sale.order"].search(
            [("salla_order_id", "=", str(salla_id))])
        return dict(name=o.name, state=o.state, salla_status=o.salla_status,
                    pending=o.salla_push_pending, pushed=o.salla_pushed_status,
                    attempts=o.salla_push_attempts, next_try=o.salla_push_next_try,
                    error=o.salla_push_error, alerted=o.salla_push_alerted,
                    alerted_status=o.salla_alerted_status)
def picks(salla_id):  # every picking of the order: (name, type, state)
    o = env["sale.order"].search([("salla_order_id", "=", str(salla_id))])
    return [(p.name, p.picking_type_code, p.state) for p in o.picking_ids]
def acts(salla_id):   # open activities on the order: (summary, user login)
    o = env["sale.order"].search([("salla_order_id", "=", str(salla_id))])
    return [(a.summary, a.user_id.login) for a in o.activity_ids]
def run_push():       # run the push cron now, as the scheduler would
    env.ref("salla_connector.ir_cron_salla_push_status").method_direct_trigger()
    env.cr.commit()
```
Read the Salla side with `GET /orders/{id}` (dashboard or `tests/staging_api_orders.py`): only `status.slug`.

Replay a cancel webhook by hand (zsh and bash; uses `sig`/`post` from the top of this file). The
queue re-reads the order from Salla, so this only re-delivers: the real status comes from Salla.
```sh
export ORDER_ID="<Salla order id of the demo order under test>"
cancel_body() { printf '{"event":"order.cancelled","merchant":%s,"data":{"id":%s}}' "$STORE_ID" "$ORDER_ID"; }
B="$(cancel_body)"; post "$B" "$(sig "$B")"        # expect: ok:queued | HTTP 200
B="$(cancel_body)"; post "$B" "$(sig "$B")"        # same body again: also ok:queued (one more queue row, harmless)
```

## Q. F3: shipped push and cancellations (v17.0.3.0.0)

### Q.1 Build and configuration
104. Build green; `salla_connector` upgrades to **17.0.3.0.0** with no error in the build log. Redo step 37 (Webhook URL in the Partners Portal for this build, reinstall the app on the demo store, Test Connection green).
105. Backend form: **Ops Alerts** and **Send Status SMS** visible with help text. Set **Ops Alerts** = your own user only on staging (never ghanimah / the Ops account on a staging DB: activities would notify real people). **Send Status SMS** = **off** on staging (no SMS to the demo customer). Scheduled Actions: **"Salla: Push Order Status"** exists, active, every 30 min, model sale.order.
106. Leave **Ops Alerts** empty once, and check in step 111 that the activity goes to the **Notify on New Order** users instead (fallback). Then set it back to your user.

### Q.2 WH/OUT validated -> shipped in Salla
107. Import a new demo order **3 x P1** with a **non-zero coupon**, paid (card) in **under_review** or **in_progress**; it confirms (state sale) and has one WH/OUT. `push(ORDER_ID)`: pending empty, pushed empty.
108. Validate the WH/OUT **by hand** (quantities done = 3). The validation finishes normally (no error dialog, no wait on Salla). Right after: `push(ORDER_ID)["pending"] == "shipped"`. Within ~1 min (cron triggered) or after `run_push()`: `pushed == "shipped"`, `pending` empty, `attempts == 0`, `error` empty, **no** activity. Salla: `GET /orders/{id}` -> `status.slug == "shipped"`; the dashboard shows it shipped. The build log line for the push shows the order id and HTTP 201 only (no token, no customer data).
109. Salla answers with `order.status.updated`: `salla_status` becomes `shipped`, **no** second push (`run_push()` again: nothing sent, `pushed` still `shipped`), no new chatter message, no loop of webhooks in the log.
110. **Status already ahead.** In the Salla dashboard set another imported demo order (3 x P2) to **delivering** (or delivered/completed) **before** validating its WH/OUT; wait for the webhook (`salla_status` updated). Validate the WH/OUT: `run_push()` sends **nothing** (Salla stays at delivering, not moved back to shipped), the order is marked as handled (`pending` empty), no activity. If the button is still visible, pressing it shows *nothing to push, Salla already at delivering*.

### Q.3 Push failure -> activity, validation kept, retry works
111. **Break the push on staging only:** backend **Base URL** = `https://api.salla.dev/admin/v2/fake-broken` (same host, so the constraint accepts it; every API call answers 404). Import (before breaking it) and confirm a new **3 x P1** order, then break the URL and validate its WH/OUT. Expected: the WH/OUT stays **done** (never rolled back), the order stays **sale**; after `run_push()`: `attempts >= 1`, `error` shows the HTTP code (no token, no URL query), and since 404 is permanent `alerted == True` and `pending == "shipped"` at once. One activity **"Salla: status push failed"** per Ops Alerts user (or per Notify user with Ops Alerts empty, step 106) + an `_salla_alert` note. The order appears under the **Salla Push Failed** filter (`pending` set, `next_try` empty). While the URL is still broken, press **Push Status to Salla** once: sticky warning *Salla refused or did not answer: ...*, `attempts == 4`, `next_try` empty, still **one** activity per user (the button adds none).
112. **Alert only once.** `run_push()` twice more and wait for the 30 min cron once: still exactly **one** activity per user (`acts(ORDER_ID)`), no new note.
113. **Transient failure retries** (optional, if you can cut the network or get a 5xx): `attempts` grows, `next_try` moves 5 -> 30 -> 120 min, and the alert comes only after the 4th failure. If it cannot be reproduced on staging, write "not run" in the ticket: the timing is covered by `test_push_next_try_bounded`.
114. **Retry.** Restore **Base URL** = `https://api.salla.dev/admin/v2` (exactly; Test Connection green). On the order press **Push Status to Salla**: a notification says it was pushed, `pushed == "shipped"`, `pending` empty, `error` empty, Salla shows **shipped**. The button disappears once pushed. Mark the activity done by hand. Check a **salesman** user can press it and a portal/no-sales user cannot see it.

114a. **Safety net for an unmarked order (`_salla_sweep_unmarked`).** At the start of every run, the push cron marks orders that are in state sale, have an outgoing picking done in the last **2 days**, and have neither `pending` nor `pushed` set. Validating a WH/OUT triggers the cron within seconds. So first **archive** the scheduled action "Salla: Push Order Status" (Active off), then take a new **3 x P1** order, validate its WH/OUT, and clear the mark in the shell: `o = env["sale.order"].search([("salla_order_id","=",ORDER_ID)]); o.write({"salla_push_pending": False}); env.cr.commit()`. Then `run_push()` (it runs even with the action archived). Expected: in that run, `pending` is set again by the sweep and then pushed: `pushed == "shipped"`, Salla shows **shipped**. `run_push()` again: nothing is sent. **Set the scheduled action Active again.**
114b. **First F3 build: older orders get swept.** Right after the upgrade of step 104, before validating anything, run `push(<id>)` on every Salla order whose WH/OUT was validated in the last 2 days (if any). The first cron run pushes **shipped** for those unless Salla is already at/after shipped or cancelled. On staging the backend points to the demo store, so this only touches demo orders. Write down which ones were pushed. **Before production go-live (Mafer):** the same sweep runs on the first production run, and the real customer may get a status SMS if Send Status SMS is on. Check beforehand which Salla orders in production have a WH/OUT done in the last 2 days and are not yet shipped in Salla.

### Q.4 Backorder: no push until the last picking
115. Import a new **3 x P1** order (P1 with stock, or set quantities by hand). On the WH/OUT set done = **2** of 3, validate, **Create Backorder**. Expected: `pending` empty or the decision `wait` (nothing sent), `run_push()` sends nothing, Salla still in its previous status. `picks(ORDER_ID)` shows one `done` + one open WH/OUT. Pressing **Push Status to Salla** here shows *not every delivery validated* and sends nothing.
116. Validate the backorder (the last unit). Now the push runs once: Salla **shipped**, `pushed == "shipped"`.
117. Variant: a backorder that is **cancelled** instead of validated (`done` + `cancel`): the push runs (something did ship). An order whose only WH/OUT is cancelled: never pushed.
118. A **return** (WH/IN or Return of a done WH/OUT) on the order of step 116: nothing is pushed, `pushed` unchanged (returns are ignored).

### Q.5 Cancellation in Salla
119. **Cancel before shipping.** Import + confirm a new **3 x P2** order (WH/OUT ready, not validated, **no invoice**). Cancel it in the Salla dashboard. Within ~1 min (`order.cancelled` and/or `order.status.updated` queued, then processed): the sale order is **cancel**, its WH/OUT is **cancel** (`picks(ORDER_ID)`), `alerted_status` is set, a chatter note pings the Notify users, **no** activity. Variant: on a BB/BC/CC-style order whose internal **pick/pack** picking is already done and that has a manufacturing order, the note also says *Already picked/packed (names): put that stock back* and *Check the related manufacturing orders*; on the plain order of this step neither line appears. The order never asks for a wizard (no "Cancel order?" dialog left pending).
120. **Repeated webhook, nothing duplicated.** Run the two replay `post` lines above with that `ORDER_ID`, then let the queue process (or press **Process Order Queue**). Expected: no new note, no activity, no error on the queue rows, no new order, state still cancel. Replaying the same cancel body hours later (after the order was re-read) also changes nothing.
121. **Cancel after shipping.** Take the order of step 108 (WH/OUT done, Salla shipped). Cancel it in Salla (if the dashboard does not allow cancelling a shipped order, use **restoring**/return, or write "not possible on Salla" in the ticket). Expected: the sale order stays **sale**, the WH/OUT stays **done**, one activity **"Salla: cancelled after shipping"** per Ops Alerts user + alert note. Replay the webhook (step 120 commands): still **one** activity.
121a. **Ops alert user without Sales rights (reviewer BLOCKER 1).** On staging only, create a fake internal user `Fake Stock Only` (login `fake.stock.only@example.invalid`, Inventory = User, Sales = **no access**, no other Sales group), add it to **Ops Alerts** next to your own user, and keep **Notify on New Order** = your own user. Repeat step 121 on a new shipped **3 x P1** order (WH/OUT done, Salla shipped, then cancel/restoring in Salla). Expected:
    - The queue row ends **done**, not in error. The order stays **sale** and the WH/OUT stays **done**.
    - `Fake Stock Only` gets the **inbox ping**: the alert note pings the Notify users **and** the Ops Alerts users. Log in as that user or check Discuss > Inbox.
    - The **"Salla: cancelled after shipping"** activity: dev expects Odoo 17 to create it for `Fake Stock Only` even without read access to sale orders. Write down which case happened:
      - (a) `acts(ORDER_ID)` lists it for `Fake Stock Only` and for your own user. Log in as `Fake Stock Only` and open Activities: note whether the user can open the order or gets an access error.
      - (b) It could not be assigned to `Fake Stock Only`, so it went to the **Notify users**. The order chatter has a note naming `Fake Stock Only` (a name only, no email or phone).
    - Either way: no activity has an empty user, and nothing goes in the queue row's error.
    - Replay the cancel webhook (step 120 commands): still one activity per user, no second note.
    - Archive `Fake Stock Only` afterwards.
121b. **Access of the real Ops accounts (read-only, on production, by Mafer in the UI; no change).** Settings > Users: open **ghanimah** and the **general Operations account**, and write down in the ticket for each one whether it has a Sales right that can read sale orders (Sales > *User: Own Documents Only* or higher). Answer yes/no only, no other user data. If either one has no Sales right, step 121a's fallback is what will happen in production. Mafer and the Ops lead decide whether to grant the right or keep the fallback before go-live. Claude does not change users.
122. **Partial shipment + cancel:** order with one WH/OUT done and a backorder open (step 115 before step 116), cancelled in Salla: treated as shipped (activity only, nothing cancelled automatically, the open backorder stays for Ops).
123. **Posted invoice, not shipped** (staging only, **never** post in the production INV journal; on staging the DB is a copy and ZATCA must be neutralized: check the journal shows no live ZATCA submission before posting, else skip and write "not run"): order with a posted invoice and an open WH/OUT, cancelled in Salla -> nothing cancelled, activity **"Salla: cancelled, invoice posted"**.
124. **Auto-cancel failure** (optional): if any cancel raises (e.g. a WH/OUT locked by another module), the order stays as it was, activity **"Salla: automatic cancellation failed"**, and the queue row is not stuck in error.
125. **Delivered / completed do nothing else.** Set the step-108 order to **delivered** then **completed** in Salla: only `salla_status` changes; the order is **not** locked (lines still editable by a salesman), no push, no activity.
126. Clean-up: backend **Base URL** back to the default (step 114), **Ops Alerts** = what prod will use is set **on production by Mafer**, not here; **Log Full Webhook Payloads** off. Record in the ticket: Salla order ids, statuses and HTTP codes only.

## R. F5: invoices, payments, credit notes, upload to Salla (v17.0.4.0.0)

**STAGING ONLY.** Never post a test invoice or credit note on the production database: every posting in INV is reported to ZATCA and cannot be undone. Never put a move's access token, a full PDF URL, customer data or a journal's bank details in the ticket or a chat. The helpers below print status codes and field values only, never the URL or the token.

Odoo shell helpers (paste after the ones at the top of this file; `BID` = the backend id):
```python
import requests
from odoo.addons.salla_connector.models import mapping
UA = "Mozilla/5.0 (X11; Linux x86_64) SallaStagingCheck"
b = env["salla.backend"].browse(BID)
ORDER_ID = "<Salla order id of the demo order under test>"   # set again for each order
def so(salla_id):
    return env["sale.order"].search([("salla_order_id", "=", str(salla_id))])
def moves(salla_id):  # committed state of the order's invoices / credit notes
    with reg.cursor() as cr:
        o = api.Environment(cr, SUPERUSER_ID, {})["sale.order"].search(
            [("salla_order_id", "=", str(salla_id))])
        ms = o.invoice_ids | o.invoice_ids.reversal_move_id
        return [dict(id=m.id, name=m.name, type=m.move_type, state=m.state,
                     edi=m.edi_state, total=m.amount_total, pay=m.payment_state,
                     up=m.salla_upload_state, sid=m.salla_invoice_id,
                     attempts=m.salla_upload_attempts, next_try=m.salla_upload_next_try,
                     err=m.salla_upload_error, alerted=m.salla_upload_alerted,
                     pay_alerted=m.salla_payment_alerted, posted_marker=m.salla_upload_posted)
                for m in ms.sorted("id")]
def pays(salla_id):   # payments on the order's invoices: (journal, amount, memo)
    inv = so(salla_id).invoice_ids.filtered(lambda m: m.move_type == "out_invoice")
    return [(p.journal_id.name, p.amount, p.ref) for p in inv._get_reconciled_payments()]
def acts_move(move_id):
    m = env["account.move"].browse(move_id)
    return [(a.summary, a.user_id.login) for a in m.activity_ids]
def run_inv():        # run the invoice/upload cron now, as the scheduler would
    env.ref("salla_connector.ir_cron_salla_invoices").method_direct_trigger()
    env.cr.commit()
def salla_docs(salla_id):   # what Salla holds for the order: (id, slug, invoice_number, date)
    res = b._request("GET", "/orders/invoices", params={"order_id": int(salla_id)}) or {}
    return [(d.get("id"), d.get("slug"), d.get("invoice_number"), d.get("date"))
            for d in (res.get("data") or []) if isinstance(d, dict)]
def pdf_check(move_id, token=None, mid=None, name=None):
    """GET the public PDF route from the server itself. Prints HTTP code, content type and
    the first bytes only (never the URL or the token)."""
    m = env["account.move"].browse(move_id)
    url = mapping.invoice_pdf_url(b._public_base_url(), mid or m.id,
                                  m.access_token if token is None else token,
                                  m.name if name is None else name)
    if not url:
        return "no URL (empty base / id / token)"
    r = requests.get(url, timeout=90, headers={"User-Agent": UA}, allow_redirects=False)
    return r.status_code, r.headers.get("Content-Type"), r.content[:5]
```

### R.1 Build, ZATCA safety and configuration
127. Build green; `salla_connector` upgrades to **17.0.4.0.0** with no error in the build log. Redo step 37 (Webhook URL in the Partners Portal for this build, reinstall the app on the demo store, Test Connection green). Check that the backend **Webhook URL** is the public **https** URL of this build: invoice PDF URLs are built from it.
128. **ZATCA safety gate. Do this before ANY posting in this section.** In the shell: `env.company.l10n_sa_api_mode` and `env["res.company"].browse(1).l10n_sa_api_mode` must both be **`sandbox`** (odoo.sh neutralization sets it). If either one is `prod` or `preprod`, **STOP**: post nothing and write "R not run: ZATCA not neutralized" in the ticket.
129. Accounting > Configuration > Journals (staging, by hand): create three **Bank** journals, **Salla Payments**, **Tabby** and **Tamara**, for company 1 (codes e.g. `SLP`, `TBY`, `TMR`). Each one needs an incoming payment method (the default "Manual" is enough).
130. Backend form, new groups **Invoices / Upload to Salla / Payments**. Every field shows its help text. Expected defaults:
    - **Invoice Confirmed Orders** **off** (default since review round 1).
    - **Invoice Journal** = the KSA sales journal **INV**.
    - **Invoice Orders Confirmed From** = about the creation/upgrade time.
    - **Upload Invoices to Salla** on.
    - **Require ZATCA Acceptance Before Upload** on. Its help says it **must stay on in production**.

    Before turning it on, check once that with it **off** nothing is invoiced: import one **3 x P1** order, it confirms, `moves(ORDER_ID)` is empty after `run_inv()`. If you cancel it in Salla now (nothing shipped, no invoice) it is simply cancelled as in F3. Then turn **Invoice Confirmed Orders** **on**: with it off, R.2-R.6 do not apply, and a cancellation with a posted invoice only gives the F3 Ops alert **"Salla: cancelled, invoice posted"**.
    Set the three payment journals and **Accounting Alerts** = your own user only (never Ismail, ghanimah or Hiba on staging). Then turn **Require ZATCA Acceptance Before Upload** **off** (staging cannot get ZATCA acceptance). Leave **Payment Method Mapping** empty.
131. Settings > Technical > Scheduled Actions: **"Salla: Invoices and Upload"** exists, is active, runs every 30 min on model account.move.
132. Salla demo dashboard: invoicing mode is still **Custom** (if it says "Salla", Salla issues its own invoice on shipping and the test is meaningless).

### R.2 Confirmed order -> invoice posted + payment in the right journal
Use **fresh** demo orders in this section: older demo orders may hold test uploads from 2026-10-22.
133. Import a new demo order **3 x P1** with a **non-zero coupon** (e.g. TEST20) and paid shipping. It confirms (state sale). Within ~1 min, `moves(ORDER_ID)` shows exactly **one** `out_invoice`, state **posted**, in **INV**, with `total` == the Salla total to the cent (compare with `GET /orders/{id}` `amounts.total`). The invoice lines are 3 x P1 + discount + shipping, the same as the order. If it is **draft** instead: read the activity (**"Salla: invoice left in draft"** = total differs; **"Salla: invoice not posted"** = posting refused, e.g. ZATCA checks; no invoice at all: **"Salla: invoice not created"** / **"Salla: nothing to invoice"** on the order, which then shows **Salla Auto-Invoice Failed**). Write down which one happened and the order id, then continue with step 134 on another order.
134. **Payment.** API orders on the demo store are COD (`tests/staging_api_orders.py`), and COD never registers a payment: expect an activity **"Salla: payment not registered"** saying the method `cod` is not mapped, `pay_alerted == True`, invoice still `not_paid`. Then simulate a card order on that same invoice, in the shell:
    `o = so(ORDER_ID); o.salla_payment_method = "mada"; inv = o.invoice_ids[:1]; inv.salla_payment_alerted = False; env.cr.commit(); run_inv()`
    Expected:
    - `pays(ORDER_ID)` -> one payment in **Salla Payments** for the full total, memo = the Salla reference (`o.salla_reference`).
    - Invoice `pay` = `in_payment` or `paid`.
    - Run `run_inv()` again: still **one** payment.

    Repeat on two more fresh orders with `"tabby_installment"` -> **Tabby** journal and `"Tamara-Installment"` -> **Tamara** journal. If the demo store can take a real card/Apple Pay test payment, prefer one real one and write down the slug Salla sent (`o.salla_payment_method`) in the ticket.
135. **Unknown method + mapping.** Same simulation with `"stc_pay"`: no payment, one **"Salla: payment not registered"** activity, `run_inv()` twice -> still one activity. Then backend **Payment Method Mapping** = `stc_pay = salla_payments`, reset `inv.salla_payment_alerted = False; env.cr.commit(); run_inv()` -> payment in **Salla Payments**. Last, write `bank_transfer = salla_payments` in the mapping and simulate `"bank_transfer"` on another order: still **no** payment (COD and transfers are never mapped). Clear the mapping afterwards.
136. **No invoice email (reviewer (d)).** On the invoice of step 133:
    - The chatter has no "Invoice sent" / email message.
    - Shell: `env["mail.mail"].search_count([("model","=","account.move"),("res_id","=",<invoice id>)])` == 0.
    - `env["mail.message"].search_count([("model","=","account.move"),("res_id","=",<invoice id>),("message_type","=","email")])` == 0.

    Same 0 for the sale order (`model = "sale.order"`). Write down only the counts.
137. **Total mismatch never invoiced.** An order that came in as a quotation with **Salla Total Mismatch** (any from section K/N; else write "not run"): confirm it by hand, then `run_inv()`. Expected: **no** invoice (`moves()` empty), no activity. Accounting invoices it by hand if wanted: once posted, that invoice is uploaded like any other.
138. **Confirmed by hand later -> invoiced by the cron sweep.** A Salla quotation **without** mismatch (e.g. a bank transfer kept as a quotation, step P; if none can be produced write "not run"): confirm it by hand. Within ~1 min or after `run_inv()`: one posted invoice as in step 133. An order confirmed **before** "Invoice Orders Confirmed From", or more than 14 days ago, is never invoiced by the cron.

### R.3 Upload to Salla ("Require ZATCA" off on staging)
139. **Under review -> in_progress -> upload.** Use the invoice of step 133 (the order still **under_review** in Salla; if it already moved, use a new order and leave it in under_review). After `run_inv()` (or ~1 min after posting):
    - The **order** chatter has the note *order set to "in_progress" in Salla so the invoice can be uploaded*.
    - `GET /orders/{id}` -> `status.slug == "in_progress"`.
    - `moves()` shows the invoice with `up == "done"`, `sid` set, `posted_marker == True`, `attempts == 0`, `err` empty.
    - The invoice chatter has *uploaded to Salla as tax_invoice (Salla id ...)*.
    - `salla_docs(ORDER_ID)` lists exactly **one** entry with slug 1 and that id.
    - In the Salla dashboard, the order shows the invoice. Open the **Salla Invoice File** link on the invoice (Salla's CDN copy): it is Odoo's invoice PDF with the right number and total. Write down whether the **ZATCA QR** is visible (on staging it may be missing or a placeholder: the journal's production CSID is neutralized). A rendering error instead of a PDF is a bug: report it to the developer.
140. **Never moves Salla backwards.** Take an order already **shipped** or **delivering** in Salla (from section Q, with an invoice posted now via step 138, or invoice it by hand). After the upload, Salla's status is unchanged (no in_progress note on the order). Credit notes never change the Salla status.
141. **Repeated cron, never a second upload.** `run_inv()` three times, then wait for one scheduled run. Expected:
    - `salla_docs(ORDER_ID)` still shows **one** tax invoice.
    - `sid` is unchanged and there are no new chatter notes.
    - The **Upload Invoice to Salla** button is hidden on the uploaded invoice. If you call it from the shell (`env["account.move"].browse(<id>).action_salla_upload_invoice()`), it raises *Already uploaded to Salla*.
142. **Button vs cron race (reviewer (c)). Run this after step 148,** on its `failed` invoice with the Webhook URL already restored (instead of step 149's single press): press **Upload Invoice to Salla** and run `run_inv()` in the shell at the same moment. Expected: `salla_docs()` lists **one** tax invoice from Odoo (the button only queues; the cron is the only uploader).
143. **Public PDF URL (`/sl/invoice/...`, reviewer).** In the shell, on the invoice of step 133 (`MID = <its id>`), with `OTHER = <id of another posted Salla invoice>`. All three bad cases must look identical (same 404, nothing about which check failed), and the build log must never contain the token.
    - `pdf_check(MID)` -> `(200, 'application/pdf', b'%PDF-')`.
    - `pdf_check(MID, token="0" * 36)` -> `404` (wrong but well-formed token).
    - `pdf_check(MID, token=env["account.move"].browse(OTHER).access_token)` -> `404` (another move's valid token).
    - `pdf_check(MID, mid=999999999)` -> `404` (unknown move).
    - `pdf_check(MID, name="anything")` -> `200` (the file name is cosmetic).
    - A posted invoice that is **not** from a Salla order (e.g. a website or manual one, staging only): `pdf_check(<its id>)` -> `404`, even with its own token. A **draft** Salla invoice -> `404`.
    - In zsh, only a status check from your own machine: `curl -sS -o /dev/null -w '%{http_code}\n' -A "$UA" "$BUILD_URL/sl/invoice/1/fake-token/x.pdf"` -> `404`, where `export BUILD_URL="https://<maintest-build-host>"`. Do **not** put a real token on the command line.
    - After the 200 call: `env["ir.attachment"].search_count([("res_model","=","account.move"),("res_id","=",MID)])` is the same before and after (a GET must not create attachments; write down both counts).

### R.4 Cancellation and credit notes
144. **Cancel before shipping, invoice already uploaded.** A new **3 x P2** order: imported, confirmed, invoiced and uploaded (as steps 133 and 139), WH/OUT ready but **not** validated. Cancel it in the Salla dashboard. Within ~1 min:
    - `moves()` shows one `out_refund` **posted** that reverses the invoice in full (same total). Its reference/reason says *Order ... cancelled on Salla (canceled)*.
    - The sale order is **cancel** and its WH/OUT is **cancel** (`picks(ORDER_ID)`).
    - One activity **"Salla: refund to make by hand"** for your user, naming the payment method.
    - After `run_inv()`, the credit note has `up == "done"` and `sid` set. `salla_docs()` = one slug 1 + one slug 2.
    - Salla's status stays **canceled** (not moved to in_progress).
145. **Repeated cancel webhook (reviewer (b)).** Replay the cancel twice (commands at the top of section Q, same `ORDER_ID`), process the queue and run `run_inv()`. Expected: still **one** credit note, one "refund to make by hand" activity, `salla_docs()` unchanged, no queue error.
146. **Cancel before the invoice was uploaded (reviewer (a)).** A new **3 x P1** order. Before it is uploaded, archive **"Salla: Invoices and Upload"** (Active off) so the invoice stays `up == "pending"`. Cancel the order in Salla and let the queue process it. Then set the cron **Active again** and `run_inv()`. Expected:
    - Exactly **one** credit note, posted; order and WH/OUT **cancel**.
    - The invoice ends `up == "skipped"` with the note *is not uploaded to Salla: nothing the customer needs there*. The credit note also ends `skipped`.
    - `salla_docs()` is **empty**.
    - No activity **"Salla: upload on hold"**, nothing left `pending`.

    Optionally (shell, write down the HTTP code + Salla's message only), check what Salla answers to an invoice POST on a cancelled order: `b._request("POST", "/orders/invoices", payload={"order_id": int(ORDER_ID), "type": "tax_invoice", "data_type": "url", "url": "https://pdfobject.com/pdf/sample.pdf"})`. If it answers 200, that order now has a sample document: do not reuse it.
146a. **Accounting already has a DRAFT credit note (reviewer NIT 3).** Use a new **3 x P1** order, invoiced and uploaded, WH/OUT not validated. Accounting opens **Reverse** on the invoice and leaves the credit note in **draft**. Then cancel the order in Salla and let the queue process. Expected:
    - Odoo creates **no** second credit note: `moves()` shows the invoice plus only the draft credit note, still **draft** and untouched.
    - The order stays **sale** and its WH/OUT stays open (not cancelled).
    - There is one Ops activity **"Salla: cancelled, invoice posted"**.
    - Replaying the webhook (step 145 commands) adds no second activity.
147. **Cancel after shipping: unchanged F3 behaviour.** An invoiced order with its WH/OUT **done**, cancelled in Salla:
    - The order stays **sale**, there is **no** credit note, and the activity is **"Salla: cancelled after shipping"** (Ops).
    - Then Accounting makes the return's credit note **by hand**: Reverse the invoice with a reason, partial (e.g. 2 of the 3 units) or full, and post it. Expected: it is queued (`up == "pending"`) and uploaded as **credit_note** after `run_inv()` (`salla_docs()` gains a slug 2).
    - Repeat with a **second** partial credit note on the same invoice: both credit notes end with **different** `sid`s.

### R.5 Failure, one alert, button retries
148. **Bad public URL (Salla cannot read the PDF).** Backend **Webhook URL** = `https://example.invalid/sl/webhook` (staging only; Salla's webhooks keep going to the URL registered in the Partners Portal). Post the invoice of a new order (or press the button on a pending one) and `run_inv()`. Expected:
    - Salla answers 422 (`url`), which is permanent, so on the first failure: `up == "failed"`, `attempts == 1`, `err` shows the HTTP code / Salla's field message, `alerted == True`. If `err` or the activity quotes the URL, the token part must show `***`. Check this in the UI; never copy the URL into the ticket.
    - One activity **"Salla: invoice upload failed"** for your user.
    - The invoice appears under the **Salla Upload Failed** filter.
    - `run_inv()` twice more: still **one** activity, no new note.
149. **Retry.** Restore **Webhook URL** = this build's public URL. Press **Upload Invoice to Salla** on the failed invoice: a notification says it was queued. Within ~1-2 min (or `run_inv()`): `up == "done"`, `sid` set, `err` empty, `salla_docs()` lists **one** tax invoice (no duplicate from the failed attempt, which Salla refused). The button disappears. Mark the activity done by hand. Check that a user **without** Accounting > Invoicing rights does not see the button, and that calling it as that user raises *Only Accounting can upload*.
150. **Transient failure** (optional): with backend **Base URL** = `https://api.salla.dev/admin/v2/fake-broken` (404, permanent) the alert comes at once. A real 5xx/network retry (5 -> 30 -> 120 min, alert after the 4th failure) usually cannot be produced on staging: write "not run". Timing is covered by `test_push_next_try_bounded`. Restore the Base URL exactly.
151. **ZATCA required (staging check of the gate only, nothing is uploaded).** Turn **Require ZATCA Acceptance Before Upload** back **on** and post a new order's invoice. Expected: the upload does **not** run. `up == "pending"` and `edi` == `to_send` or with an error. After `run_inv()` there is one activity **"Salla: upload on hold"**, and `salla_docs()` is empty. Turn it **off** again only if more uploads are needed, then leave it **on** at the end of this section.
152. Clean-up and record:
    - Backend Webhook URL and Base URL back to the build defaults.
    - **Accounting Alerts** stays your user on staging; production users (Ismail / Accounting) are set **on production by Mafer**.
    - **Require ZATCA Acceptance Before Upload** is **on**.
    - **Log Full Webhook Payloads** is off.
    - Record in the ticket: Salla order ids, Odoo move names, statuses, HTTP codes, the payment slugs seen, and whether the QR showed in Salla's copy (step 139). No tokens, URLs with tokens, customer data or bank details.
153. **Before production go-live (Mafer, F7, no code):**
    - Extend the Cloudflare Skip rule to `/sl/invoice/` (path starts with) next to `/sl/webhook`, **before** the first upload. Salla's PDF fetch must reach Odoo: a 403 HTML answer means Cloudflare blocked it, and Salla would answer 422 "url does not point to a valid PDF".
    - Create the three journals and set them on the production backend.
    - Keep **Require ZATCA Acceptance Before Upload** on.
    - Check **Invoice Orders Confirmed From** = the cut-over time, so no older order gets invoiced in INV.

### R.6 Reviewer blockers (run after R.1-R.5, staging only)
154. **Lost answer, no duplicate POST (BLOCKER 1).** In the odoo.sh shell (this patch lives only in that shell process; `run_inv()` runs in the same process):
    ```python
    import requests as _rq
    from odoo import fields
    _real = _rq.request
    CALLS = []
    def _flaky(method, url, *a, **kw):
        resp = _real(method, url, *a, **kw)          # Salla really receives it
        if method.upper() == "POST" and url.rstrip("/").endswith("/orders/invoices"):
            CALLS.append(resp.status_code)
            if len(CALLS) == 1:
                raise _rq.ReadTimeout("staging fake timeout after Salla accepted")
        return resp
    _rq.request = _flaky
    ```
    1. Import + confirm a new **3 x P1** order with "Require ZATCA" off. Keep the cron archived until the invoice is posted, then `run_inv()` **once**. Expected:
       - `CALLS` has exactly **one** entry: the invoice POST is never resent within one call.
       - `moves()`: the invoice has `up == "pending"`, `attempts == 1`, `posted_marker == True`, `sid` empty.
       - `salla_docs(ORDER_ID)` already shows **one** slug-1 entry, the one Salla created.
    2. Make it due: `m = env["account.move"].browse(<id>); m.salla_upload_next_try = fields.Datetime.now(); env.cr.commit(); run_inv()`. Expected:
       - `CALLS` still has **one** entry: no new POST.
       - The invoice is `up == "done"` and `sid` = the id from `salla_docs()`.
       - The chatter has *was already on Salla (Salla id ..., an earlier upload whose answer was lost); not uploaded again*.
       - `salla_docs()` lists exactly **one** tax invoice.
    3. Restore: `_rq.request = _real`. Exit the shell afterwards.
155. **Invoicing never undoes the import (BLOCKER 2).**
    - **Variant A** (needs an order whose payment method maps to a journal, e.g. a real demo card payment). Point **Salla Payments Journal** to a staging bank journal whose incoming payment methods were removed. Import the paid order. Expected:
      - The sale order is created and **confirmed**, and the invoice is **posted**.
      - There is one activity **"Salla: payment not registered"** (no incoming payment method).
      - The queue row is **gone**: not failed, no retry, no error.
    - **Variant B** (always possible). Settings > Technical > Automation Rules (staging only; it disappears on the next build anyway): create a rule on **Journal Entry**, trigger **On creation**, filter Journal = INV, action **Execute Code** `raise UserError("staging fake invoice failure")`. Import a new **3 x P1** order with a coupon. Expected:
      - The sale order is created and **confirmed**.
      - There is no invoice, and the order shows **Salla Auto-Invoice Failed**.
      - There is one activity **"Salla: invoice not created"** with the fake message. If the failure escapes that path, the order instead has the note *automatic invoicing failed unexpectedly*: also acceptable, as long as the order stays confirmed. Write down which one happened.
      - The queue row is **gone** and the order is not imported twice.
      - `run_inv()` twice: no new invoice attempt, no second activity.
    - **Delete the automation rule** right after, and restore the Salla Payments Journal.

## S. F8: product upload (v17.0.5.0.0; option/value English v17.0.5.0.2)

**DEMO STORE ONLY (`461067869`).** Nothing in this section touches the real store: the real
run (second backend, `Import Orders` off, spec `claude-docs/14-product-upload.md` §1) comes
only after S.1-S.10 pass and the spike findings are settled, and only through S.11 (backend
created with Import Orders off and checked **before** the app is installed on the real store). The uploader never deletes and never
publishes; every product it creates stays **hidden**. Every handle, SKU and barcode below is
fake (`stg-f8-*` / `STG-F8-*`). Never put marketing copy with claims on hold, ingredient
names, costs, tokens or customer data in the test sheet, the ticket or a chat.

Run the standalone suite first: `python3 salla_connector/tests/test_mapping.py` must end in
`all passed` (F8 tests: `test_read_*`, `test_parse_*`, `test_upload_*`, `test_text_to_html`,
`test_flagged_claims_*`, `test_product_payload_*`, `test_translation_*`,
`test_option_en_writes_lang_ar_translations_only`, `test_option_en_keys_from_spike_run4`,
`test_option_translation_payloads_*`, `test_option_english_names_*`, `test_detail_option_name`,
`test_english_kept`, `test_image_size_*`, `test_norm_label`,
`test_match_variants_*`, `test_variant_payload_*`, `test_images_to_attach`,
`test_detail_helpers`, `test_create_weight_*`). 274 tests on 2026-11-10 (v17.0.5.0.2).

**Rules after the spike of 2026-11-10** (`claude-docs/14-product-upload.md` §7):
- Salla publishes a product **by itself** when a variant gets stock (hidden/out -> `sale`).
  The uploader puts back to hidden only a product it **created** in the run or that was
  **hidden before** the run; any other existing product's status is never written (a change
  Salla made is only reported). The uploader only ever POSTs `hidden`.
- Option / value English names (v17.0.5.0.2, spike run 4 with English **enabled**): written
  ONLY as `PUT /products/options/{id}` and `PUT /products/options/values/{id}` with lang
  **`ar`** and body `{"name": <Salla's current Arabic name>, "translations": {"en":
  {"option_name" | "option_details_name": <EN>}}}`. Never a lang `en` PUT there (it wrote
  over the Arabic), never `values` / price / quantity in that body, never `translations.en.name`
  (Salla ignores it). The first option and the first value of each run are read back in
  Arabic (moved -> restored, error, no more option English in the run) and in English (not
  shown -> *Salla did not keep the English option names; enter them by hand*). Names left
  out (English empty, equal to the Arabic, different English on rows of one value, option or
  value not found / found twice in Salla) get *English option/value names must be entered by
  hand in Salla: <reason>*.
- English product texts are read back with lang `en`; if Salla does not show them, the run
  warns *Salla did not keep the English (check that English is enabled in the store's
  languages)...* once and stops EN writes for the rest of the run.
- Image sizes come from a header parser (PNG / JPEG / WebP), not Pillow: Pillow on odoo.sh
  cannot open WebP. **Convert WebP to JPEG** is refused on a server without Pillow WebP.

**Weight is required on create** (observed on the demo store 2026-11-10: `POST /products`
without `weight` -> 422 `{"message":"alert.invalid_fields","fields":{"weight":[...]}}`). A NEW
handle needs a weight on at least one row; an existing product (update / images) does not.

Odoo shell helpers (paste after the ones at the top of this file; `BID` = the DEMO backend id).
They print ids, statuses and numbers only:
```python
from odoo.addons.salla_connector.models import mapping
b = env["salla.backend"].browse(BID)
assert b.store_id == "461067869", "S runs on the demo backend only"
def sl(pid):        # one Salla product: status, parent sku, images, variants
    d = (b._request("GET", "/products/%s" % pid) or {}).get("data") or {}
    return dict(id=d.get("id"), sku=d.get("sku"), status=mapping.detail_status(d),
                price=mapping.money(d.get("price")), images=len(mapping.detail_images(d)),
                variants=[(v.get("id"), v.get("sku"), mapping.money(v.get("price")),
                           mapping.money(v.get("sale_price")), v.get("stock_quantity"),
                           v.get("weight"), v.get("barcode")) for v in d.get("skus") or []])
def sl_names(pid):  # name as Salla shows it in AR and in EN
    return [((b._request("GET", "/products/%s" % pid, lang=lang) or {}).get("data") or {})
            .get("name") for lang in ("ar", "en")]
def sl_tr(pid):     # the `translations` object (keys + names only), if Salla returns one
    d = (b._request("GET", "/products/%s" % pid, lang="en",
                    params={"with": "translations"}) or {}).get("data") or {}
    tr = d.get("translations")
    return {k: (v.get("name") if isinstance(v, dict) else v) for k, v in tr.items()} \
        if isinstance(tr, dict) else tr
def sl_options(pid):  # option / value names as Salla shows them in Arabic
    d = (b._request("GET", "/products/%s" % pid, lang="ar") or {}).get("data") or {}
    return [(o.get("name"), [v.get("name") for v in o.get("values") or []])
            for o in d.get("options") or []]
def sl_options_en(pid):  # names with lang en + translations.en of each option / value
    d = (b._request("GET", "/products/%s" % pid, lang="ar",
                    params={"with": "translations"}) or {}).get("data") or {}
    e = (b._request("GET", "/products/%s" % pid, lang="en") or {}).get("data") or {}
    en = {str(x.get("id")): x.get("name") for o in e.get("options") or []
          for x in [o] + list(o.get("values") or [])}
    def tr(x, key):
        t = x.get("translations") if isinstance(x.get("translations"), dict) else {}
        return (t.get("en") or {}).get(key) if isinstance(t.get("en"), dict) else None
    return [(o.get("id"), o.get("name"), en.get(str(o.get("id"))), tr(o, "option_name"),
             [(v.get("id"), v.get("name"), en.get(str(v.get("id"))),
               tr(v, "option_details_name")) for v in o.get("values") or []])
            for o in d.get("options") or []]
def sl_spy(w, handles, mode):  # run the wizard, return the Salla calls (method, path, lang)
    B = type(w.backend_id); req = B._request; calls = []
    def spy(self, method, path, *a, **k):
        calls.append((method, path, k.get("lang"))); return req(self, method, path, *a, **k)
    B._request = spy
    try:
        w.handles = handles; w.mode = mode; w.action_run(); env.cr.commit()
    finally:
        B._request = req
    return calls
def opt_calls(calls):  # only the option / value calls
    return [c for c in calls if "/options" in c[1]]
def sl_find(keyword="STG-F8"):   # every Salla product whose SKUs match: duplicates show here
    res = b._request("GET", "/products", params={"keyword": keyword}) or {}
    return [(p.get("id"), mapping.detail_status(p), mapping.product_skus(p))
            for p in res.get("data") or [] if isinstance(p, dict)]
def last_wiz():
    return env["salla.product.upload"].search([], order="id desc", limit=1)
```

### S.1 Build and dependencies
156. Build green; `salla_connector` upgrades to **17.0.5.0.1** with no error or warning about the module in the build log. Redo step 37 (Webhook URL in the Partners Portal for this build, reinstall the app on the demo store, Test Connection green). Expected in the UI:
    - Menu **Sales > Configuration > Salla > Upload Products** (admin and sale manager).
    - Button **Upload Products** on the backend form: it opens the wizard with the backend already set.
    - The wizard shows Master Sheet, Images ZIP, Mode (**Dry Run** by default), Step (**Everything** by default), Only Handles, Blocked Phrases (pre-filled with the 10 SAL-92 phrases, one per line), Convert WebP to JPEG (off), and the buttons **Run**, **Download Template**, Close.
157. **openpyxl is not required.** `__manifest__.py` `external_dependencies` lists only `requests`. In the shell, write down `import importlib.util; importlib.util.find_spec("openpyxl") is not None` (either answer is fine: the reader is stdlib-only, and step 166 must read a real Excel file either way). Also write down Pillow and its WebP support with the same probe the wizard uses: `import PIL; from PIL import Image, WebPImagePlugin; PIL.__version__, "WEBP" in Image.OPEN and "WEBP" in Image.SAVE`. **Do not use `features.check("webp")`**: it only says libwebp is compiled in, and odoo.sh may report True there while `img.save(buf, "WEBP")` fails with `KeyError 'WEBP'` (spike 2026-11-10), because Odoo's `Image.preinit()` skips the WebP plugin; importing `WebPImagePlugin` registers it. If the import itself fails, write down the error: that is WebP False. WebP False: **Convert WebP to JPEG** must be refused (step 169b) and WebP sizes still checked by the header parser (step 169a). WebP True: write it down; 169b then expects a normal run (and the spike's `6 Pillow WebP support on this server` must say True too).

### S.2 Catalog-only guard (`Import Orders`)
158. Backend form: **Import Orders** is visible, **on** by default, with its help text (*Off = catalog-only backend: ...*). As a **sale manager who is not admin**: the field is read-only, and in the shell `b.with_user(<that user id>).write({"import_orders": False})` raises **AccessError**. Nothing changes.
159. As admin, turn **Import Orders off** on the demo backend. Expected:
    - The header buttons **Import Orders Now** and **Process Order Queue** disappear.
    - In the shell, `b.action_import_orders()` and `b.action_process_order_queue()` each raise a **UserError** that says the backend is catalog-only.
    - Backstop: `b._sync_order("<id of any demo order>")` returns `("error", None, "catalog-only backend (Import Orders off): not imported")` and creates no sale order.
160. **Webhook ignored.** Write down `env["salla.order.queue"].search_count([])` first. Then (zsh, helpers from the top of this file):
    ```sh
    B='{"event":"order.created","merchant":'"$STORE_ID"',"data":{"id":1000000001}}'; post "$B" "$(sig "$B")"
    B='{"event":"order.status.updated","merchant":'"$STORE_ID"',"data":{"order":{"id":1000000001},"status":"in_progress"}}'; post "$B" "$(sig "$B")"
    ```
    Expected: both answer **200 `ok:ignored:catalog_only`** in well under 1 s; the queue count is unchanged; the log says *ignored (Import Orders off)*. An unsigned body still gets **401** (step 11 command).
161. **Crons skip it.** Create a demo order (Salla dashboard, or `tests/staging_api_orders.py`), write down its id as `ORDER_ID`, then:
    ```python
    env.ref("salla_connector.ir_cron_salla_order_queue").method_direct_trigger()
    env.ref("salla_connector.ir_cron_salla_reconcile_orders").method_direct_trigger()
    env.cr.commit()
    env["sale.order"].search_count([("salla_order_id", "=", str(ORDER_ID))])   # -> 0
    ```
    **Refresh Tokens still runs for it:** `print(fp(current()[0]))`, then as admin set **Token Expires At** to about 1 hour from now, `env.ref("salla_connector.ir_cron_salla_refresh_tokens").method_direct_trigger()`, `print(fp(current()[0]))`: the fingerprint **changed** and Test Connection is green.
162. **Authorize still works.** With Import Orders still off, reinstall the app on the demo store. The webhook answers `ok:authorized` (build log), the token fingerprints change, Test Connection is green.
163. Turn **Import Orders back on** (the demo backend is used with it on for the rest of S; the uploader does not care). Optional: run the reconcile cron and check that the order of step 161 now imports once (write down the result).

### S.3 Spike: settle the open API questions (one throwaway hidden product)
164. Paste the whole of `tests/staging_products_spike.py` into the shell (round 3: `GET /languages` runs first; the option/value EN experiment is back, on the spike product only and only when English is active; steps 9-11 and an embedded 64x64 WebP, no Pillow needed). **Before pasting, check Settings > Languages in the demo dashboard: English must be ON** (it was OFF on the first run, 2026-11-10, so those English results are not meaningful). Expected: `store verified: demo 461067869`, `English is present and active in this store.`, then the **F8 SPIKE FINDINGS** block. If it prints **ENGLISH NOT ACTIVE IN THIS STORE: English results below are not meaningful**, the step 4/5/10/11 results do not count: enable English and paste again (if the dashboard shows English ON but the reason says `unknown`, set `FORCE_EN_EXPERIMENTS = True` at the top and paste again). If it prints `STOP`, nothing was sent: fix what it says (wrong backend, module not upgraded) and paste again. Copy only the findings block into the ticket. Check in the Salla dashboard that the spike product (`SPIKE-F8-...`) is **hidden**.
165. Act on the findings **before** step 168 (tell the lead/developer; do not work around them by hand):

    | Finding | If it says | Then |
    |---|---|---|
    | `1 create needs weight` | yes (422 `fields.weight` without it) | Expected (demo 2026-11-10): the uploader sends the weight on create and refuses a new handle without one (168, 170, 171a) |
    | `1 parent sku kept` | False | Lookup by parent SKU cannot work: developer |
    | `1 variants created` | not 2, or prices not 10 | Options create shape is wrong: developer, **STOP S** |
    | `2 variant PUT with weight_type` | 422 | Developer drops `weight_type` from `variant_payload` |
    | `2 decimal weight 0.25 kept` / `2 barcode leading zeros kept` | False | Developer + Ops (barcodes as text) |
    | `3 GET /products/sku/<variant sku>` | 404 | Fine only if `3 ...keyword...` finds ours (fallback) |
    | `2 status after variant quantity` | `sale` | Expected (2026-11-10): Salla publishes by itself. The uploader puts it back (171b) |
    | `2 POST status hidden` / `2 status after the POST (GET)` | an HTTP error / not `hidden` | The uploader relies on it right after the stock writes: developer, **STOP S** |
    | `4 AR name survived` | False | Expected handling: the uploader restores AR and says *English must be entered by hand* (check in 170) |
    | `4 AR description survived` | False | The developer's Arabic re-write after a lost EN (`translation_payload(product, "ar")`) is needed: keep it; tell the developer |
    | `4 EN name shown with lang en` | False with `0 English active` = `yes` | English enabled and still not shown: developer (the EN write is wrong, not the store). If `0 English active` is not `yes`, the result does not count |
    | `4 variants kept ...` / `4 price kept ...` | False | A plain PUT wipes data: developer, **STOP S** |
    | `4 status after the EN PUT`, `6 status after the image uploads`, `11 status after ...` | not `hidden` | That write also publishes: the wizard only re-checks after the stock writes and at the end; tell the developer which write |
    | `0 English active (GET /languages)` | `NO` / `unknown` | English results of this run are not meaningful (banner printed): enable English in the store and paste again |
    | `5 option/value EN writes` | SKIPPED: English not active | Expected only when `0 English active` is not `yes`; otherwise a bug in the spike: tell the tester |
    | `5 option/value EN writes` | SKIPPED: spike option not found as created | The spike product's option is not the one step 1 created (wrong option name or value, or no option read back): no EN write was sent. Tell the developer (paste the line: it shows the option and value read) |
    | `5 values kept` / `5 variants kept` | False (either one) | **STOP**: an option/value PUT changed the option's values or the product's variants (the line shows the value ids, or the variant count, before the EN PUTs, after them and after the Arabic restore; `5 values (id, name)` has the names). **Never re-enable option/value EN writes in the uploader**, whatever `5 option EN shown` says. Tell the developer and check the spike product's variants in the dashboard |
    | `5 option AR survived` / `5 value AR survived` | True, and `5 option EN shown` / `5 value EN shown` True | Unexpected (run 4, 2026-11-10: lang `en` overwrote the Arabic): write it down; the uploader keeps the 5b method anyway |
    | `5b option ...` / `5b value ...` | `AR kept` True, `EN shown` True, `values kept` / `variants kept` True | Expected (run 4, 2026-11-10, English enabled): the method the uploader uses since v17.0.5.0.2 (lang ar + `translations.en.option_name` / `option_details_name`). Any of them False: **STOP S.5 option English** (do not Apply an options product), tell the developer; until fixed, option English is entered by hand |
    | `5 option AR survived` / `5 value AR survived` | False | Expected (run 4): lang `en` overwrites the Arabic; the uploader never sends that. `5 AR restored` must be True for both |
    | `5 option EN shown` / `5 value EN shown` | False, AR survived True | Salla ignored the lang `en` write: no change for the uploader (it uses the 5b body) |
    | `5 AR restore FAILED` | any | Put the Arabic option/value names back by hand on the spike product (names in the line) and tell the developer |
    | `5 ?with=translations (lang ...)` | translations shown per option/value | Write it down: tells how Salla stores option translations |
    | `6 Pillow WebP support on this server` | False | Convert WebP is refused (169b). Same probe as step 157 and the wizard: it must agree with step 157; if not, tell the developer |
    | `6 embedded webp header (mapping.image_size)` | not `(64, 64), 110 bytes` | The module on the build is not the tested one: developer |
    | `6 attach webp (embedded 64x64)` | ok | Salla accepts WebP: upload WebP as is, Convert WebP stays off |
    | `6 attach webp (embedded 64x64)` | an HTTP error, and `6 control: 64x64 PNG ...` ok | Salla refuses WebP: convert the images to JPEG **before zipping** (odoo.sh cannot convert) |
    | `6 attach webp (embedded 64x64)` and `6 control ...` both HTTP errors | | Salla refuses the 64 px size, not the format: WebP still unknown; tell the developer |
    | `8 status after images + quantity` | not `hidden` | Images (or a later write) publish too: the wizard's final check puts it back; write it down |
    | `8 POST status hidden` | an HTTP error | Developer (the run relies on it), **STOP S** |
    | `9 GET /languages` | `en` listed and enabled | English should be kept: if `4 EN name shown` is still False, tell the developer (the EN write is wrong, not the store) |
    | `9 GET /languages` | only `ar`, or `en` disabled | Explains the lost English: enable English in the store (demo: Settings > Languages) and paste the spike again; for the real store, decide with Marketing |
    | `9 GET /languages` | HTTP 401/403 | Scope missing (not in the granted scopes): check Settings > Languages by hand and write it down |
    | `10 GET ?with=translations (lang en)` | `en` name = the step 4 EN name | Salla stores the EN PUT but `lang en` does not show it: developer (read back via `?with=translations` in `english_kept`) |
    | `10 ...` | no `translations` key / no `en` | Salla dropped the EN PUT |
    | `11 PUT {translations: ...}` ok and `11 EN name via ...` True | | A `translations` body works: developer may switch the EN write to it |
    | `11 AR name unchanged` | False | Restored by the spike (`11 AR restored` must be True); the `translations` body is not usable |

    Any `... crashed` line: send it to the developer as is.

### S.4 Dry run on the demo store
166. **Download Template.** It downloads an .xlsx with a **Products** sheet (the header row + 2 fake example rows: one simple product, one Size x Scent product) and an **Instructions** sheet. It opens in Excel/Numbers with the Arabic readable.
167. **Test files** (make them from the template, all values fake):
    - `stg-f8-simple`: one row, SKU `STG-F8-001`, price 25, **sale_price 20**, stock 12, weight 0.5 kg, barcode `000123456789`, `image_1 = stg-f8-1.jpg`, AR + EN name/description.
    - `stg-f8-options`: Size (500 مل / 1 لتر) x Scent (لافندر / ليمون), 4 rows `STG-F8-011` ... `STG-F8-014`, prices 30 / 32 / 45 / 47 (different on purpose), stock 4 / 0 / 12 / 3, **weight 0.5 kg on all 4 rows** (Salla requires a weight to create), one variant with sale_price 28 (< its price 30), `image_1..image_4 = stg-f8-1.jpg, stg-f8-2.webp, stg-f8-3.png, stg-f8-4.jpg`, `image_alt` set, `category_ids` = one demo category id (from the dashboard URL).
    - `stg-f8-broken`: one row with price `abc`.
    - `stg-f8-noweight`: one simple row, SKU `STG-F8-090`, price 25, stock 3, AR name/description, **weight and weight_unit empty**.
    - Images ZIP (inside a folder, as a Mac zips it): `stg-f8-1.jpg` (1200 x 1200, < 300 KB), `stg-f8-2.webp` (**1200 x 1200 lossy WebP**, < 300 KB), `stg-f8-3.png` (800 x 600). **`stg-f8-4.jpg` is left out on purpose.**
168. **Dry Run, Step Everything** (as admin). Before: `sl_find()` -> write down (expected empty). Expected result:
    - `stg-f8-simple` and `stg-f8-options`: *would create it hidden with 1 / 4 variant(s)*, *would attach image(s) ...*.
    - `stg-f8-options`: warning *images stop: stg-f8-4.jpg not in the ZIP* (images 1-3 only) and a warning that `stg-f8-3.png` is not square.
    - `stg-f8-options`: *would set English option/value names: 6* (2 options + 4 values, counted from the sheet: the product is new) and **no** *English option/value names must be entered by hand* warning. `stg-f8-simple` (no options) has neither line.
    - `stg-f8-2.webp`: **no** message at all (1200 x 1200 read from its header even though Pillow on odoo.sh cannot open WebP). Never *not a readable image* and never *size not checked*.
    - `stg-f8-broken`: error starting with `Row N:` (N = its sheet row) about the price; it is skipped.
    - `stg-f8-noweight`: action **would not create**, error *Salla requires a weight to create a product: fill weight (and weight_unit) in the sheet*; no "would create" / "would attach" line for it.
    - Warnings *SKU not found in Odoo* for the `STG-F8-*` SKUs (they are fake): expected.
    - **Download the result sheet:** the input rows plus `salla_product_id`, `salla_variant_id`, `upload_action`, `upload_status`, `upload_message`.
    - **No write in dry run:** `sl_find()` is still the same as before, and nothing new in the Salla dashboard.
169. Save the same sheet as **CSV UTF-8** and dry-run it: same result as 168. Also dry-run the .xlsx with **Only Handles** = `stg-f8-simple`: only that handle is listed.
169a. **Image checks without Pillow WebP (Dry Run only, never Apply).** Separate sheet, one simple handle `stg-f8-imgcheck` (SKU `STG-F8-095`, price 25, stock 1, weight 0.5 kg), `image_1..image_5` = `ic-1.webp, ic-2.webp, ic-3.webp, ic-4.webp, ic-5.jpg`. Make the files on a laptop (Python 3, no Pillow needed), zip them, and dry-run:
    ```python
    import base64, zipfile
    full = base64.b64decode("UklGRmYAAABXRUJQVlA4IFoAAADQBACdASpAAEAAPrFInUmnJCKhMegA4BYJQBpGIAaADeAA"
                            "P7BD0SV+jyHoTKG4AAD+4Ll+q8QZmA/ys1sxthqyRlG2r//9zfv7fOA6l6N7S38Vw7NxDQAAAAA=")
    lossless = base64.b64decode("UklGRh4AAABXRUJQVlA4TBEAAAAvJIAFAAdQ5CrUo/+BiOh/AAA=")   # 37 x 23
    unknown = b"RIFF\x14\x00\x00\x00WEBPALPH" + b"\x08\x00\x00\x00" + b"\x00" * 8  # no size chunk
    with zipfile.ZipFile("stg-f8-imgcheck.zip", "w") as z:
        z.writestr("ic/ic-1.webp", full); z.writestr("ic/ic-2.webp", lossless)
        z.writestr("ic/ic-3.webp", unknown); z.writestr("ic/ic-4.webp", b"not an image at all")
        z.writestr("ic/ic-5.jpg", b"not an image at all")
    ```
    Expected for `stg-f8-imgcheck` (Pillow without WebP, step 157):
    - `ic-1.webp`: *is 64 px, not 1200 px* (size read from the header).
    - `ic-2.webp`: *is not square (37x23)*.
    - `ic-3.webp`: *size not checked (format not readable on this server)*, **not** *not a readable image*.
    - `ic-4.webp` (no RIFF header): *not a readable image* (Pillow cannot open it). Write down the exact text.
    - `ic-5.jpg` (not a JPEG): *not a readable image*.
    - No traceback, and the other handles of the run are unaffected. Do not Apply this sheet.
169b. **Convert WebP refused on odoo.sh.** Same S.4 sheet + ZIP, turn **Convert WebP to JPEG** on, Mode **Dry Run**, Run. Expected (Pillow without WebP, step 157): a UserError *This server cannot convert WebP (Pillow without WebP): convert the images to JPEG before zipping, or leave the toggle off.* before anything is read; no result sheet; `sl_find()` unchanged. Same with Mode Apply (still refused, nothing created). The field tooltip says it needs Pillow with WebP support. Turn the toggle **off** again for the rest of S. (If step 157 said WebP True: the dry run runs normally; write it down.)

### S.5 Apply with images
170. **Mode Apply, Step Everything** (as admin), same files. Expected:
    - `stg-f8-simple` and `stg-f8-options` **created**; `stg-f8-broken` skipped with its error.
    - `stg-f8-noweight`: action **not created**, the same *Salla requires a weight...* error, **no POST**: `sl_find("STG-F8-090")` is empty and nothing new in the dashboard (Salla would have answered 422 anyway; the error must be ours, not a `422`/`invalid_fields` text). The run continues with the other handles.
    - The result sheet has `salla_product_id` filled for the two.
    - `sl(<id>)` for each: status **hidden**; parent SKU `STG-F8-001` (simple) and `STG-F8-OPTIONS` (options product: the handle in upper case), if the spike said the parent sku is kept; every variant with its own SKU, price (30 / 32 / 45 / 47, not all the lowest), sale price where set, stock 4 / 0 / 12 / 3 (the 0 is a 0, not empty), weight 0.5, barcode `000123456789` with its zeros.
    - In the dashboard: AR name and description (paragraphs and bullet lists rendered, no raw `<p>` text), options Size x Scent with the 4 combinations, images 1-3 in sheet order with image 1 as the main one and the alt text, the category set.
    - `sl_names(<id>)`: the AR name is **always** intact. The EN name with lang en is one of:
        - shown -> no English warning (English enabled and kept);
        - not shown (the demo on 2026-11-10) -> the **first** product with EN texts has *Salla did not keep the English (check that English is enabled in the store's languages); enter it by hand (no more English writes in this run)*, and every later product with EN texts has *English must be entered by hand in Salla* (no EN PUT for them). Write down `sl_tr(<id>)` for both products.
    - In the dashboard the Arabic description of both products is intact (not the English one): the uploader re-writes the Arabic texts after a lost English. If instead the result has *the Arabic texts could not be written again after the English write ...*: an error, tell the developer.
    - `stg-f8-options` option/value English (needs English **ON** in the demo, as in step 164; v17.0.5.0.2):
        - the result has *English option/value names set: 6* and **no** *English option/value names must be entered by hand*, *Salla wrote the English over the Arabic*, *Salla did not keep the English option names* or *not verified* line. If any of those appears: copy it, **STOP S.5 option English**, developer.
        - `sl_options(<id>)` still shows the **Arabic** names, unchanged: `الحجم` with 500 مل / 1 لتر, `الرائحة` with لافندر / ليمون (never `Size`, `500 ml`...).
        - `sl_options_en(<id>)`: for each option / value, the lang `en` name and the `translations.en` name are the sheet English: `Size` (500 ml / 1 L), `Scent` (Lavender / Lemon). Write down the ids.
        - Values and variants kept: the option value ids in `sl_options_en(<id>)` are 2 + 2 and `sl(<id>)["variants"]` still has the 4 variant ids, SKUs, prices 30 / 32 / 45 / 47 and stock 4 / 0 / 12 / 3.
        - **Salla dashboard, English view** (switch the dashboard language to English, or open the product and pick the English tab of the options): options read `Size` / `Scent` with values `500 ml`, `1 L`, `Lavender`, `Lemon`. Switch back to Arabic: `الحجم` / `الرائحة` with the Arabic values. Write down what each view shows.
        - If English is **OFF** in the demo: the result says *English option/value names must be entered by hand in Salla: English writes stopped earlier in this run* (no options PUT). That is not the expected run: enable English and repeat 170 on a new handle.
    - `stg-f8-2.webp`: attached as image 2 if the spike said Salla accepts WebP (`6 attach webp (embedded 64x64)` ok). If the spike said Salla refuses WebP: the result reports image 2 failed and images stop there (3 is not attached); convert it to JPEG on a laptop, re-zip, and Step Images (175) attaches 2 and 3.
    - `sl_find()` lists exactly **two** products.
    - Build log: one summary line per product (handle, Salla id, action, counts). **No request bodies, no marketing copy, no token.**
171. Status after the run: both **hidden** (`sl(<id>)["status"]`), although both got stock (Salla flipped them to `sale` after the variant PUT; the uploader put them back right after the stock writes and again at the end). The uploader never publishes. If either is not hidden: **STOP S**, developer.
171a. **Options product whose first row has no weight** (own SKU prefix so the `STG-F8` counts below do not change). Separate sheet, handle `stg-w8-options`, option Size (500 مل / 1 لتر), 2 rows `STG-W8-001` (500 مل, price 30, stock 4, **weight empty**) and `STG-W8-002` (1 لتر, price 45, stock 12, **weight 600, weight_unit g**). Dry Run: *would create it hidden with 2 variant(s)* (no weight error: one row has a weight). Apply: **created**, no 422; `sl(<id>)`: status hidden, variant `STG-W8-002` weight 600 g (or 0.6 if Salla shows kg: write down which). Write down the weight Salla shows for `STG-W8-001` (no row weight: the create sent 600 g at product level; this says whether Salla copies it to variants without their own). Leave it hidden.

### S.6 Re-run idempotence
172. **Apply again**, same files (also once with the result sheet of 170 as input, `salla_product_id` filled). Expected:
    - Both products *update #id*; `sl_find()` still lists exactly **two** (no duplicates).
    - Images count unchanged (3): nothing re-attached. Variant values unchanged; no variant PUT reported when nothing changed.
    - **Option English already set:** Dry Run first: `stg-f8-options` says *would set English option/value names: 0 (6 already set)*. Then Apply through the spy (shell, wizard `w` = `last_wiz()` with the same file): `calls = sl_spy(w, "stg-f8-options", "apply"); print(opt_calls(calls))` -> `[]` (**no** `/products/options` PUT) and no *English option/value names set* line in the result. `sl_options(<id>)` and `sl_options_en(<id>)` unchanged from 170.
172b. **Option English: one change, one PUT, always lang ar** (v17.0.5.0.2). In the sheet set `option2_value_en` of **every** ليمون row (`STG-F8-012`, `STG-F8-014`) to `Lime`.
    - **Dry Run:** *would set English option/value names: 1 (5 already set)*.
    - **Apply via the spy:** `calls = sl_spy(w, "stg-f8-options", "apply"); print(opt_calls(calls))` -> exactly **one** call `("PUT", "/products/options/values/<ليمون value id>", "ar")` (plus no other `/options` call; the lang is `ar`, **never** `en`, never a DELETE). Result: *English option/value names set: 1*.
    - `sl_options(<id>)`: Arabic unchanged (`ليمون` still `ليمون`). `sl_options_en(<id>)`: that value shows `Lime` with lang en and in `translations.en`; the other 5 unchanged. `sl(<id>)["variants"]`: same 4 ids, prices and stock as before. Dashboard English view shows `Lime`.
    - Put `Lemon` back on both rows and Apply: one PUT again, `Lemon` shown.
172c. **Option English left out with a reason, nothing sent** (Dry Run and Apply via the spy, `stg-f8-options` only; restore the sheet after each case):
    - Different English on rows of one value: row of `STG-F8-013` `option2_value_en` = `Lavande` (row of `STG-F8-011` stays `Lavender`). Expected: warning *English option/value names must be entered by hand in Salla: option2 value لافندر: different English on rows N, M (Lavender, Lavande)* (N, M = the sheet rows); `opt_calls(calls)` has no PUT for the لافندر value id; Salla still shows `Lavender` for it.
    - Empty English: clear `option1_name_en` (first row). Expected: warning *... option1 الحجم: option1_name_en is empty*; no PUT for the الحجم option id; Salla keeps `Size` (an empty cell never clears Salla's English).
    - English equal to the Arabic: `option2_name_en` = `الرائحة`. Expected: warning *... option2 الرائحة: the English name is the same as the Arabic*; no PUT for that option.
    - In all three: the Arabic names in `sl_options(<id>)` are unchanged and no *Salla wrote the English over the Arabic* line.
172a. **Existing product: no weight needed to update.** Clear `weight` and `weight_unit` of `stg-f8-simple` in the sheet, change its `stock` to 7, Apply. Expected: *update #id* (no *Salla requires a weight* error), stock 7 in `sl(<id>)`, its weight in Salla **unchanged** (0.5: an empty cell never clears it). Restore the sheet (weight 0.5 kg, stock 12) and Apply again.
171b. **Existing hidden product + new stock stays hidden.** Both products are hidden (171). In the sheet change the stock of `STG-F8-012` from 0 to 5 (the variant with no stock) and of `STG-F8-001` from 12 to 9 (simple product: its stock goes in the product PUT). Before, write down `sl(<options id>)["status"]` and `sl(<simple id>)["status"]` (both `hidden`).
    - **Dry Run:** both say *hidden in Salla: kept hidden (Salla publishes a product by itself when a variant gets stock; Apply puts it back to hidden)*; no write (statuses still hidden).
    - **Apply:** both *update #id*; stock 5 and 9 in `sl()`; status **hidden** at the end. For each product Salla flipped, the result has the warning *Salla changed the status to sale after the stock update: put back to hidden* (**once** per product, not twice). Write down for which product Salla flipped (none / options / simple / both). No *Salla changed the status from ... (not touched ...)* line for these two.
    - Restore the sheet (0 and 12) and Apply again: same, hidden at the end.
171c. **Interrupted run: the marker hides it on the next run (v17.0.5.0.1).** Simulates "both hide calls failed" (the same state a worker killed mid-product leaves). Shell, wizard of 171b, sheet with the stock of `STG-F8-012` changed again (5 -> 6), both products hidden before:
    ```python
    Cls = type(w); keep, ens = Cls._keep_hidden, Cls._ensure_hidden
    Cls._keep_hidden = lambda *a, **k: None; Cls._ensure_hidden = lambda *a, **k: False
    w.handles = "stg-f8-options"; w.mode = "apply"; w.action_run(); env.cr.commit()
    Cls._keep_hidden, Cls._ensure_hidden = keep, ens
    print(sl(<options id>)["status"]); print(env["salla.product.hide"].search([]).mapped("ref"))
    ```
    Expected: the status is whatever Salla made it (write it down: `sale` expected) and the marker list has `product:<options id>`. Also visible in Sales -> Configuration -> Salla -> **Products Kept Hidden** (admin only). Then, in the UI:
    - **Dry Run** (Only Handles `stg-f8-options`): warning *a previous upload did not finish on this product (Salla status now: sale): Apply puts it back to hidden*; no write.
    - **Apply**: warning *a previous upload did not finish on this product (Salla status at the start of this run: sale): kept hidden*; status **hidden** at the end; the marker row is **gone**.
    - Apply once more: no such warning, no marker left after it.
    If the status stays published or the marker stays after a hidden status: **STOP S**, developer.
171c2. **Stale marker (older than 24 h) on a published product is only reported (v17.0.5.0.1).** Needs a product that is **published** (`sale`) and has a marker. Repeat the 171c shell block (stock of `STG-F8-012` changed again, 6 -> 7) to leave `stg-f8-options` with a marker and the status Salla gave it. If `sl(<options id>)["status"]` is not `sale` afterwards, skip this step and write down the status (never publish it through the API). Then age the marker past 24 h in the shell:
    ```python
    env.cr.execute("UPDATE salla_product_hide SET write_date = (now() at time zone 'UTC') "
                   "- interval '25 hours' WHERE ref = %s", ("product:<options id>",))
    print(env.cr.rowcount); env.cr.commit()   # 1 expected
    print(env["salla.product.hide"].search([("ref", "=", "product:<options id>")]).write_date)
    ```
    Change the stock of `STG-F8-012` again (7 -> 8) so Apply has something to write.
    - **Dry Run** (Only Handles `stg-f8-options`): warning *a previous upload left this product marked "must stay hidden" more than 24 h ago; Salla status sale: Apply does not touch it (it may have been published on purpose) ...*; **not** *a previous upload did not finish ... Apply puts it back to hidden*; no write.
    - **Apply**, with every Salla call recorded (shell, wizard `w`):
      ```python
      B = type(w.backend_id); req = B._request; calls = []
      def spy(self, method, path, *a, **k):
          calls.append((method, path)); return req(self, method, path, *a, **k)
      B._request = spy
      try:
          w.handles = "stg-f8-options"; w.mode = "apply"; w.action_run(); env.cr.commit()
      finally:
          B._request = req
      print([c for c in calls if "/status" in c[1]])   # [] expected: no status call
      print(sl(<options id>)["status"]); print(env["salla.product.hide"].search([]).mapped("ref"))
      ```
      Expected: warning *... more than 24 h ago; Salla status sale: not touched ...*; **no** `/status` call in the list (the stock PUT is there); the status is still `sale`; the marker `product:<options id>` is **still there** (a stale marker is never cleared by a run). If a `/status` call was sent or the status became `hidden`: **STOP S**, developer.
    - Clean up: hide `stg-f8-options` by hand in the Salla dashboard, delete its row in Sales -> Configuration -> Salla -> **Products Kept Hidden**, and check `sl(<options id>)["status"]` is `hidden` and the marker list is empty (step 175 expects it hidden). The sheet can keep stock 8 for `STG-F8-012` (no later step depends on it).
171d. **Dry run warns before stock publishes a product that is not hidden.** In the dashboard set `stg-f8-simple` to out of stock / unpublished so `sl(<simple id>)["status"]` is neither `hidden` nor `sale` (write down the value, `out` expected; if the dashboard cannot reach such a status, skip and say so). Change its stock in the sheet, **Dry Run**: warning *Salla status out: writing the stock makes Salla publish it (sale) by itself; hide it in Salla first if it must stay hidden*. Hide it by hand again; restore the sheet.
171e. **EN text without its AR column is not sent.** On `stg-f8-simple` set `subtitle_en` = `Fake subtitle` with `subtitle_ar` empty. **Dry Run** and **Apply**: warning *English texts not sent for subtitle_en: their Arabic column is empty ...*; the Arabic subtitle in Salla (empty, or one typed by hand) is unchanged. Clear `subtitle_en`.
173. **Published product untouched.** In the Salla dashboard, publish `stg-f8-simple` by hand (demo only). Change its `price` to 27 in the sheet and Apply. Expected: price 27 in Salla, status still **published** (the uploader never writes the status of an existing product that was not hidden). No *put back to hidden* warning. Keep it published for 173a.
173a. **Published product whose status Salla changes is only reported.** Still published: set the stock of `STG-F8-001` to **0** in the sheet and Apply; write down the status (`out` expected) and whether this run already says *Salla changed the status from sale to out ... (not touched ...)*. Then stock **5**, Apply. Expected: status in Salla is what Salla made it (`sale` expected), **never** put back to hidden, and the result says *Salla changed the status from out to sale during the upload (not touched: the product was not hidden before)* (with the statuses Salla really showed). If Salla did not change it: no such line. Restore the sheet (stock 12, price 25), Apply, and **hide it again by hand** in the dashboard.
174. **New option value is never created by the uploader.** Add a 5th row to `stg-f8-options` with a new scent (e.g. نعناع / Mint, SKU `STG-F8-015`) and Apply. Expected: error *add the option value in Salla by hand; the uploader never edits options* for that row, the 4 existing variants untouched, no new option value in Salla. Remove the row.

### S.7 Images only
175. Add `stg-f8-4.jpg` to the ZIP. Change `name_en` of `stg-f8-options` in the sheet, and add a new handle `stg-f8-new` (one simple row). **Step Images only, Apply.** Expected:
    - `stg-f8-options`: exactly one image attached (sort 4); `sl(<id>)["images"]` = 4. The EN name in Salla is **not** changed (no product PUT in this step).
    - `stg-f8-new`: error *not in Salla yet: run step Everything first*; nothing created (`sl_find()` still two).
    - Run it again: nothing attached (4 already there).
    - Status of `stg-f8-options` after the images step: **hidden** (it was hidden before). If Salla flipped it on the image upload, the result has *Salla changed the status to sale after the image upload: put back to hidden*; write down whether it appeared. The second run (nothing attached) makes **no** status call for it.

### S.8 Claims on hold block apply
176. Put `Baby-Safe formula` in `description_en` of `stg-f8-simple` and `It won’t scratch` (curly apostrophe, as pasted from Word/Notion) in its `subtitle_en`. **Dry Run:** warnings naming the phrases found. **Apply:** error for `stg-f8-simple`, product skipped: its EN description and subtitle in Salla are unchanged (`sl_names()` and the dashboard). Remove the phrases afterwards. Also check that clearing **Blocked Phrases** to a blank line does not flag every product.

### S.9 Time budget
177. Run a Dry Run once in the UI (so the wizard record exists), then in the shell:
    ```python
    from odoo.addons.salla_connector.wizard import salla_product_upload as W
    w = last_wiz(); w = w.with_user(w.create_uid)    # wizard records are owner-only
    W.TIME_BUDGET = 0; W.TIME_BUDGET_MIN = 0   # both: on odoo.sh limit_time_real is set, so the 30 s floor would apply
    w.handles = False; w.mode = "dry_run"; w.action_run(); print(w.result_html)
    W.TIME_BUDGET = 240; W.TIME_BUDGET_MIN = 30
    ```
    Expected: *N product(s) left (time budget): run again, re-runs are idempotent.*, each product marked *time budget reached: run again*, no API write. Restore 240 / 30 (or exit the shell).
177a. **Run continues with the remaining handles.** Stop after the **first** product (not at 0, where "remaining" = "all" and proves nothing). Same shell, same wizard, the S.4 sheet (at least 2 valid handles, e.g. `stg-f8-simple`, `stg-f8-options` in that sheet order):
    ```python
    import time
    Cls = type(w); orig = Cls._run_product
    def slow(self, product, res, state):        # each product now takes > 1 s
        orig(self, product, res, state); time.sleep(1.5)
    Cls._run_product = slow
    W.TIME_BUDGET = 1; W.TIME_BUDGET_MIN = 1
    w.handles = False; w.mode = "dry_run"; w.action_run()
    print(w.handles); print(w.result_html)
    ```
    Expected:
    - The first handle of the sheet ran (its normal dry-run result); every later one is *time budget reached: run again* and the summary says *N product(s) left*.
    - **`w.handles` (Only Handles) lists exactly the handles left**, comma-separated, in sheet order, and **not** the one that already ran. A handle with a row error (`stg-f8-broken`) is listed only if the run stopped before it.
    - Again with a filter: `w.handles = "stg-f8-simple,stg-f8-options"` (2 handles), run: Only Handles becomes `stg-f8-options` only (never a handle outside the original filter).
    - Restore: `Cls._run_product = orig; W.TIME_BUDGET = 240; W.TIME_BUDGET_MIN = 30` (or exit the shell; the patch lives only in this shell process). Then `w.action_run()` with the remaining handles still in Only Handles: it runs **only** those, none is marked *time budget*, no *left* line. Same in the UI: open the wizard result, check Only Handles shows the remaining handles, press **Run**.
    - When a run finishes without stopping, Only Handles is left as it was (a run with it empty stays empty).

### S.10 Access
178. As a **sale manager who is not admin**: the menu and the backend button are visible; **Dry Run** works; **Apply** raises *Only an administrator can apply a product upload to Salla; run a Dry Run instead.* Same through the shell, with a wizard owned by that user (wizard records are owner-only): `src = last_wiz(); w = env["salla.product.upload"].with_user(<uid>).create({"backend_id": BID, "mode": "apply", "file": src.file, "file_name": src.file_name}); w.action_run()` -> **AccessError** with that message, and `sl_find()` unchanged.
179. As a **salesman** (not manager): no menu, no button. Shell: `env["salla.product.upload"].with_user(<uid>).create({"backend_id": BID})` -> **AccessError** (no ACL row).
180. Clean-up and record:
    - The spike product and the `stg-f8-*` / `stg-w8-*` products stay **hidden** on the demo store. Delete them by hand in the Salla dashboard if wanted (the uploader and the spike never delete).
    - Ticket: Salla product ids, statuses, HTTP codes, the spike findings block, which steps passed / failed / were not run. No tokens, no URLs with tokens, no customer data.

### S.11 Real store: catalog-only backend BEFORE the app is installed there
Only after S.1-S.10 passed and the spike findings are settled. **Order matters.** A backend for
the real store with **Import Orders on** makes the "Salla: Reconcile Orders" cron (every 30 min)
import the last `DEFAULT_LOOKBACK_DAYS` (3) days of the real store's orders into staging, the
orders **Tecfy already created in production**, and queues every real order webhook. The Store ID
must be on the backend before the authorize arrives (routing is by exact Store ID). Never tick
Import Orders on this backend, not even for a moment: turning it on later imports everything
since Orders Synced Until.

181. Write down: `env["sale.order"].search_count([("salla_order_id", "!=", False)])` and `env["salla.order.queue"].search_count([])`. The demo backend stays as it is (`store_id` `461067869`).
182. **Create the real-store backend, Import Orders off, then save.** As **admin**: Sales > Configuration > Salla > New. Name e.g. `Salla REAL store (catalog only)`, company **KSA (id 1)**, warehouse **WH**, Website **empty**, **Store ID** = the real store's id, typed by hand from the real store's Salla dashboard. **Untick Import Orders before the first Save.** Save. Do not touch any token field.
183. **Check it reads off** before going further. Reload the page (F5): the **Import Orders** box is **unticked**, and the header buttons **Import Orders Now** / **Process Order Queue** are **not shown**. In the shell (`REAL_STORE_ID` = the id typed in 182):
    ```python
    r = env["salla.backend"].search([("store_id", "=", REAL_STORE_ID)]); r.ensure_one()
    r.import_orders, r.store_id, r.access_token and "SET" or "EMPTY"   # -> False, the real id, "EMPTY"
    env["salla.backend"].search_count([("store_id", "=", "461067869")])  # -> 1 (demo untouched)
    ```
    If `import_orders` is **True**, the Store ID is empty or wrong, or `ensure_one()` fails: **STOP, do not install the app on the real store**; fix it and repeat 183.
184. **Only now** install the app on the real store (Mafer, real store's Salla dashboard; on a new build, update the Webhook URL in the Partners Portal first). Expected: the build log shows `ok:authorized` for this backend; **Test Connection** on the real backend is green; Test Connection on the demo backend is still green.
185. **Nothing imported.** Right after 184 and again ~30 min later (one cron cycle):
    ```python
    env.ref("salla_connector.ir_cron_salla_reconcile_orders").method_direct_trigger()
    env.ref("salla_connector.ir_cron_salla_order_queue").method_direct_trigger()
    env.cr.commit()
    env["salla.order.queue"].search_count([("backend_id", "=", r.id)])   # -> 0
    env["sale.order"].search_count([("salla_backend_id", "=", r.id)])    # -> 0
    ```
    and both counts of step 181 unchanged. Any real-store order event in the build log reads `ok:ignored:catalog_only`. If a single real order appears in staging: **STOP**, uninstall the app from the real store, tell the lead (do not confirm, invoice or delete it by hand).
186. Run the upload on the real store with **this** backend picked in the wizard, Dry Run first. Leave Import Orders off for the whole real run.
187. **Every new build** (each push to `mainTest` = clean prod DB copy, no real backend): repeat 181-185 in the same order (create with Import Orders off, check it reads off) **before** the Webhook URL is updated in the Partners Portal or the app is reinstalled on the real store.

## T. Option images spike (photo per size)

**DEMO STORE ONLY (`461067869`).** Script: `tests/staging_option_images_spike.py`. It settles
whether each **Size** value of a Salla product can show its own gallery photo through the API,
and whether linking the photo damages the variants. It creates **one** throwaway product
`SPIKE-OI-<yymmddhhmmss>` (Size صغير / كبير x Scent رائحة أ / رائحة ب = 4 variants, prices
10 / 11 / 20 / 21, stock 3 / 4 / 5 / 6) and attaches 3 fake PNGs (grey **MAIN**, green **SMALL**,
orange **LARGE**). It sets the Size option to `display_type: image` (A), then sets each Size value's
`display_value` to its image id (B). After that it only reads. It refuses any store but the demo
(checked on the backend and with `GET /store/info`), never deletes and never sends a status other
than `hidden`. It writes only to the ids it created in the run, never sends `values` in an option PUT,
never sends price or quantity in a value PUT, and never creates a value or a variant. Every paste creates
a **new** product, so paste it once per run. No token is printed or typed.

188. **Build and backend.** Build green with `salla_connector` **17.0.5.0.0 or later** (`_request` with `lang=` / `files=`). The demo backend (`store_id` `461067869`) exists and **Test Connection** is green. On a new build, redo step 37 first.
189. **Run it.** odoo.sh > branch `mainTest` > current build > **Shell** tab > `odoo-bin shell`. Paste the **whole** file as it is in the repo (`RUN_SPIKE = True`). Expected: `store verified: demo 461067869`, some raw prints (keys, one value, the option GETs), then the block `===== OPTION IMAGES SPIKE FINDINGS (demo store 461067869, product #<id>, parent SKU SPIKE-OI-...) =====`, which ends with `Product #<id> left HIDDEN on the demo store, never deleted. ...` (or `Product #<id> NOT confirmed hidden (last status read '...'): hide it BY HAND ...`; see 190). If it prints `STOP: ...`, nothing was sent. Fix what it says (no backend bound to the demo store, module not upgraded, or `/store/info` answered another store), then paste again.
190. **Copy only the FINDINGS block into the ticket** (from the `=====` line to the closing `Product #...` line, or to the last finding when no product was created). It holds only ids, statuses, HTTP codes and Salla error messages. If the developer asks for the raw prints above it, paste those to them as well: they contain only spike data and image file names. Read the lines like this:

    | Finding | If it says | Then |
    |---|---|---|
    | `0 product created by this run` | an id | The spike product: check it in 191-192 |
    | `0 product created by this run` | `none`, with `1 create outcome unknown: GET /products/sku/<parent> answered no product id ...: check the demo by hand` or `... not found by parent SKU (HTTP ...)` | The create timed out and the product could not be adopted, but it **may still exist** (created hidden, nothing else written to it). Search `SPIKE-OI-` in the demo dashboard, write down what you find and tell the developer |
    | `1 create outcome unknown` | `adopted #<id> by parent SKU` | The create timed out but the spike found its product and went on: fine |
    | `1 create` | `FAILED ...` | Nothing else ran. Send the line to the developer |
    | `2 image ids` | each file `-> <id> (..., response id)` or `(..., detail, sort N)` | OK. `NOT FOUND` for the small or large file: that size is not linked (its `5 value ...` line says `SKIPPED: no image id`). Tell the developer |
    | `2 attach stopped` | `unknown outcome on <file>: not re-sent` | Expected behaviour after a timeout. The later images were not sent. Paste again later (a new product) |
    | `4 PUT /products/options/<size> {name, display_type: image}` | `ok`, or `HTTP 422 ...` | Write it down. On 422, look at the `5r ...` lines (A is retried once after B linked the images) |
    | `4 Size after: display_type / type / name kept` (or `5r ...`) | `'image' / ... / True` | Salla took the image display type |
    | `5 value #<id> (صغير)` / `(كبير)` | `display_value '<id>' (str): ok`, or `... HTTP 422 ... \| display_value <id> (int): ok` | Write down which type Salla accepted. `HTTP 422` on both: the API link with `display_value` does not work. Do 193 (link by hand + probe) |
    | `5 value #<id> after: display_value / hashed / image_url -> linked to <file>: True/False` | `True` for both sizes | The API link works |
    | `4` / `5` / `5r` / `7 variants/options intact after ...` | `yes` / `NO: ...` / `unknown: product unreadable ...` | Per-write detail for the verdict below |
    | `7 VARIANTS INTACT` | `yes (option/value ids, names, prices, quantities; variant ids, skus, prices, stock, related_option_values identical at every step)` | Expected. Linking the photos does not touch the variants |
    | `7 VARIANTS INTACT` | `NO: changed at step(s) [...]` | **STOP.** That write regenerated or changed the values or variants. Do not use option images in the uploader. Send every `variants/options intact` line to the developer and check the spike product's variants in the dashboard (191) |
    | `7 VARIANTS INTACT` | `UNKNOWN: product unreadable at step(s) [...]` | A read failed (no change was seen in the other reads). Check the variants by hand in 191, or paste again later |
    | `7 VARIANTS INTACT` | `unknown: no step 3 snapshot` | `3 snapshot FAILED`: A and B were not run (`step_a crashed` / `step_b crashed` with *no step 3 snapshot* is expected then). Paste again later |
    | `<n> status after <write>` | `sale`, then `<n> POST status hidden: ok` and `<n> status after the POST (GET): hidden` | Expected: that write published the product and the spike hid it again. Write down which write it was |
    | `<n> POST status hidden` | an HTTP error, or the last `status after ...` line is not `hidden` | **Hide the product by hand now** in the demo dashboard. Tell the developer |
    | `7 product` and the closing `Product #...` line | `#<id> left HIDDEN on the demo store, never deleted.` | The last status the spike **read** was hidden. Confirm it in 191 |
    | `7 product` and the closing `Product #...` line | `#<id> NOT confirmed hidden (last status read '<status>'): hide it BY HAND in the demo dashboard now.` | **Hide it by hand now**, reload the dashboard to confirm **Hidden**, and tell the developer |
    | `7 final POST status hidden` / `7 final hide` | present | A step crashed or was refused, so the spike hid the product once more. If `7 final hide: FAILED ...: hide #<id> by hand` appears, **hide it by hand** (the closing line then says `NOT confirmed hidden (last status read None)`) |
    | `REFUSED` | any | The guard stopped the run before a write it does not allow. Nothing outside the spike product was written. Send the line to the developer |
    | `... crashed` | any | Send the line as it is to the developer |
    | `6 GET ...` / `6 ?with=translations ...` | keys and values | Read-only. Write them down for the developer (where Salla keeps the link) |

191. **Demo dashboard.** Products > search `SPIKE-OI-` > open the product with the id from `0 product created by this run`. Check and write down:
    - Status **Hidden**.
    - **Options:** Size (الحجم) shows as an image option, and each value shows its photo: صغير = green **SMALL**, كبير = orange **LARGE**. The grey **MAIN** image is linked to no size. Scent (الرائحة) is still a text option with no images.
    - **Variants:** 4, SKUs `SPIKE-OI-...-S-A`, `-S-B`, `-L-A`, `-L-B`, prices 10 / 11 / 20 / 21, stock 3 / 4 / 5 / 6.
    - A screenshot in the ticket is fine (only fake spike data).
192. **Optional, storefront (demo only, never on the real store).** In the demo dashboard, make the spike product **visible by hand**. Open its page in the demo storefront, pick صغير, then كبير. Write down whether the main photo switches to the green SMALL / orange LARGE image. Then **hide it again by hand** and reload the dashboard to confirm it shows **Hidden**.
193. **Probe after linking an image by hand** (when 190 shows the API link failing, or to compare with what the dashboard writes):
    - In the demo dashboard, on the spike product (or another throwaway demo product with a size option), link an image to a size value by hand.
    - Shell: in your copy of the file, change `RUN_SPIKE = True` to `RUN_SPIKE = False` **before** pasting (then nothing is created or written), paste it, and call `probe(<product id>)`. In a shell where the spike already ran, call `probe(<product id>)` directly.
    - Expected: `store verified: demo 461067869`, then the product keys, each image (raw), `option #<id> '<name>' display_type ... type ..., keys [...]`, a `value, raw: {...}` line per value, the sku lines, the `?with=translations` lines and the `GET /products/options/...` lines. It sends GETs only (a write would raise `REFUSED: probe() never writes`).
    - Copy for the developer: the Size `option #...` line, and the `value, raw:` lines of the value you linked by hand and of a value without an image. The difference shows which field the dashboard writes (`display_value`, `hashed_display_value`, `image_url` or another one).
    - `STOP: ...` = wrong backend or store. Nothing was read.
194. **Clean-up and record.** The spike product stays **hidden** on the demo store (the script never deletes; delete it by hand if wanted). Ticket: the FINDINGS block, what the dashboard showed (191), the storefront result (192, or *not run*), the probe lines (193, or *not run*), and which steps passed / failed / were not run. No tokens, no URLs with tokens, no customer data.

## U. Photo per size in the upload wizard (17.0.5.1.0)

**DEMO STORE ONLY (`461067869`), never the real store.** New in 17.0.5.1.0: sheet column
`variant_image` = the photo of the row's **option1** value (Size). Apply sets option1 to
`display_type: image` and links each of its values to its gallery photo (`display_value`), after
the gallery attach and after the option English. Rules and messages: `claude-docs/14-product-upload.md`
§3 (`variant_image` row), §5 step 7b and §8. Paste the S helpers first (`BID` = the DEMO backend id),
then this one (ids, sort numbers and names only):
```python
def sl_oi(pid):  # gallery (id, sort, main) + each option's display_type and its values' linked image
    d = (b._request("GET", "/products/%s" % pid, lang="ar") or {}).get("data") or {}
    return dict(status=mapping.detail_status(d),
                images=[(i.get("id"), i.get("sort"), i.get("main"))
                        for i in mapping.detail_images(d)],
                options=[(o.get("id"), o.get("name"), o.get("display_type"),
                          [(v.get("id"), v.get("name"), v.get("display_value"),
                            v.get("hashed_display_value")) for v in o.get("values") or []])
                         for o in d.get("options") or []])
```

195. **Build.** Build green; `salla_connector` upgrades to **17.0.5.1.0** with no error or warning about the module in the build log. On a new build redo step 37; **Test Connection** green on the demo backend. `python3 salla_connector/tests/test_mapping.py` ended `all passed` before the push.
196. **(a) Download Template.** The **Products** sheet has the column `variant_image` (between `image_alt` and `salla_product_id`). The `example-options` rows: `image_1 = example-options-1.jpg`, `image_2 = example-options-500ml.jpg`, `image_3 = example-options-1l.jpg`; `variant_image` = `example-options-500ml.jpg` on the 500 مل row and `example-options-1l.jpg` on the 1 لتر row. `example-simple` has `variant_image` empty. The **Instructions** sheet has a `variant_image` row (level `variant`, required `no`) that says it must be one of image_1 ... image_10, the same file on every row of one option1 value, and not for a product without options.
197. **Test files** (from the template, all values fake):
    - `stg-u-sizes`: Size (500 مل / 1 لتر) x Scent (لافندر / ليمون), 4 rows `STG-U-001` ... `STG-U-004` (500/لافندر, 500/ليمون, 1 لتر/لافندر, 1 لتر/ليمون), prices 30 / 32 / 45 / 47, stock 4 / 0 / 12 / 3, weight 0.5 kg on all 4 rows, AR + EN names (option and values: Size / Scent, 500 ml / 1 L, Lavender / Lemon). `image_1 = stg-u-main.jpg`, `image_2 = stg-u-500.jpg`, `image_3 = stg-u-1l.jpg`. `variant_image` = `stg-u-500.jpg` on both 500 مل rows and `stg-u-1l.jpg` on both 1 لتر rows.
    - Images ZIP (inside a folder, as a Mac zips it): the 3 files, 1200 x 1200 JPEG < 300 KB, easy to tell apart (e.g. grey **MAIN**, green **500**, orange **1L**).
    - Broken copies of `stg-u-sizes` (same handle and SKUs, **Dry Run only, never Apply**), sheet rows 2-5 = `STG-U-001` ... `STG-U-004`:
        - `partial`: `variant_image` of `STG-U-002` (row 3) empty.
        - `mismatch`: `variant_image` of `STG-U-002` (row 3, a 500 مل row) = `stg-u-1l.jpg`.
        - `outside`: `variant_image` of both 1 لتر rows = `stg-u-other.jpg` (in the ZIP, but in no `image_N` column).
        - `simple`: one simple handle `stg-u-simple` (SKU `STG-U-090`, price 25, stock 3, weight 0.5 kg, `image_1 = stg-u-main.jpg`) with `variant_image = stg-u-main.jpg`.
198. **(b) Dry Run, Step Everything** (as admin), good sheet + ZIP. Before: `sl_find("STG-U")` -> `[]`. Expected for `stg-u-sizes`:
    - *would create it hidden with 4 variant(s)*, *would attach image(s) 1=stg-u-main.jpg, 2=stg-u-500.jpg, 3=stg-u-1l.jpg*.
    - *would show الحجم as image swatches* and *would link size photos: 500 مل -> stg-u-500.jpg, 1 لتر -> stg-u-1l.jpg*. No *size photos would not be linked* warning.
    - Same sheet **without the ZIP**: warning *size photos would not be linked: stg-u-500.jpg would not be attached; stg-u-1l.jpg would not be attached*.
    - **No write:** `sl_find("STG-U")` still `[]`.
    - **Broken copies** (each one, Dry Run): `stg-u-sizes` is listed with an error and skipped; no *would link size photos* line. Copy each error into the ticket. Expected texts:
        - `partial`: *Row 3: variant_image is empty: once a row of stg-u-sizes has one, every row needs the photo of its option1 value (an image option cannot have a value without a photo)*.
        - `mismatch`: *Row 3: variant_image stg-u-1l.jpg differs from row 2 (stg-u-500.jpg) for option1 value 500 مل: one photo per option1 value, the same on each of its rows*.
        - `outside`: *Row 4: variant_image stg-u-other.jpg is not one of image_1 ... image_10 of stg-u-sizes: add it to the gallery columns (Salla links a value to a gallery photo)* and the same for row 5.
        - `simple`: *Row 2: variant_image needs option1 (it is the photo of an option1 value); a product without options shows image_1* for `stg-u-simple`.
    - Any broken copy that does **not** show its error, or shows *would link size photos*: **STOP U**, developer.
199. **(c) Apply on a new demo product**, Step Everything, good sheet + ZIP, through the spy (shell, wizard `w` = `last_wiz()` with the same file): `calls = sl_spy(w, "stg-u-sizes", "apply"); print(opt_calls(calls))`. Expected:
    - `stg-u-sizes` **created**. Result lines *size photos linked: 500 مل -> stg-u-500.jpg, 1 لتر -> stg-u-1l.jpg* and *الحجم shown as image swatches*; **no** *size photos not linked*, *not set to image swatches*, *not linked to*, *every size photo was refused*, *time budget reached: size photos not linked* or *Salla undid the size photo link* line. If one appears: copy it, **STOP U**, developer.
    - `opt_calls(calls)`: the English option/value PUTs of S.5 (lang `ar`), then, **after** the 3 `POST /products/<id>/images` in `calls`, exactly one `("PUT", "/products/options/<Size option id>", "ar")` and two `("PUT", "/products/options/values/<Size value id>", "ar")`. Every option call has lang `ar` (never `en`, never a DELETE), and none is on the Scent option or its values.
    - `sl_oi(<id>)`: `images` = 3 with `sort` **exactly 1, 2, 3** as the uploader sent them (sort 1 main = MAIN). If Salla shows other sort numbers (0-based, gaps), write them down and tell the developer: the link of images already in Salla relies on sort == sheet position. Size option `display_type` `image`; the 500 مل value `display_value` (or `hashed_display_value`) = the id of the **sort 2** image, 1 لتر = the id of **sort 3**. Scent `display_type` `text`, no `display_value`. Write down the ids.
    - `sl(<id>)`: 4 variants with SKUs `STG-U-001` ... `004`, prices 30 / 32 / 45 / 47, stock 4 / 0 / 12 / 3 (the link did not touch them). `sl_options(<id>)`: Arabic names unchanged. `sl_options_en(<id>)`: Size / 500 ml / 1 L / Scent / Lavender / Lemon. If the result also says *Salla dropped the English name(s) ... on the size photo link: put back*, write it down (the first sighting; see 201).
    - **Ends hidden:** `sl(<id>)["status"]` = `hidden` and Sales -> Configuration -> Salla -> **Products Kept Hidden** has no row for it. Not hidden: **STOP U**, developer.
    - **Dashboard:** Products -> `stg-u-sizes`: Options -> Size shows **Option type: Image** with each value's thumbnail (500 مل = green, 1 لتر = orange); Scent stays Text; gallery MAIN (primary), 500, 1L in that order.
    - **Storefront (demo only):** make the product **visible by hand**, open its page, pick 500 مل then 1 لتر: the swatches show the photos with the value name under them and the main photo switches to the green / orange image. Then **hide it again by hand** and reload the dashboard: **Hidden**.
200. **(d) Re-run.** First **Dry Run** with the same files: *size photos already linked: 500 مل -> stg-u-500.jpg, 1 لتر -> stg-u-1l.jpg*, no *would show ... as image swatches*, no *would link size photos* (if it says *would link* again, write it down: the dry run reads the lookup answer, which may not carry `display_value`; tell the developer). Then **Apply** through the spy: `calls = sl_spy(w, "stg-u-sizes", "apply"); print(opt_calls(calls))` -> **no** `PUT` in the list. Result: *size photos already linked: ...*, no *size photos linked* line. `sl_oi(<id>)` and `sl(<id>)` identical to 199 (still 3 images, same ids, same variants), status `hidden`. Repeat with **Step Images only**, Apply: same result, no option PUT.
201. **(e) English value names survive the link** (the open question of §8). Demo product `glass-cleaner` (doc §7.2: Size x Scent, English option/value names already shown on the English dashboard, no images).
    - Before: write down `sl_options(<gc id>)`, `sl_options_en(<gc id>)`, `sl_oi(<gc id>)` and `sl(<gc id>)` (status, variants).
    - Sheet: the Wave 1 rows of `glass-cleaner` only. Add `image_1` = a main photo and one `image_N` per size (placeholder pack shots are fine on the demo), and `variant_image` on every row = the photo of its size. ZIP with those files. **Only Handles** = `glass-cleaner`, **Step Images only**.
    - **Dry Run:** *would attach image(s) ...*, *would show الحجم as image swatches*, *would link size photos: ...* (one entry per size).
    - **Apply** through the spy: `calls = sl_spy(w, "glass-cleaner", "apply"); print(opt_calls(calls))`. Expected: *size photos linked: ...* and *الحجم shown as image swatches*; every option call lang `ar`.
    - **English still there:** `sl_options_en(<gc id>)` shows the same English as before for Size and every Size value (`700 mL` ...), with lang en and in `translations.en`; the **English dashboard** shows them too. `sl_options(<gc id>)`: the Arabic unchanged. `sl(<gc id>)`: same variant ids, SKUs and prices; status as before (if it was hidden, still `hidden`).
    - **Write down which line appeared** (this is the finding):
        - no line about English -> Salla keeps the English through the link PUTs (`opt_calls` shows only the link PUTs);
        - *Salla dropped the English name(s) X on the size photo link: put back* -> Salla drops it and the uploader put it back (`opt_calls` shows extra lang `ar` PUTs on the same paths after the link PUTs). Write down X.
        - *Salla changed the Arabic value name X to Y on the size photo link: put back* (warning) -> Salla moved the Arabic and the uploader put it back: check `sl_options(<gc id>)` shows X again, write it down, tell the developer.
        - *Salla did not keep the English name(s) ... put back*, *English names not read before the link*, *not re-checked after the size photo link*, *names put back after the size photo link but not verified*, *the Arabic ... name changed when its English was put back*, *... putting it back failed*, *Salla undid the size photo link when the names were put back*, or *Salla dropped ... English writes are stopped in this run*: copy it, **STOP U**, developer. Fix the English / Arabic / photo link by hand in the dashboard.
    - Run Apply once more: *size photos already linked: ...*, no option PUT.
201a. **Gallery changed by hand is not guessed** (separate throwaway product, so `stg-u-sizes` stays clean). Sheet `stg-u-gap`: Size only (500 مل / 1 لتر), 2 rows `STG-U-101` / `STG-U-102`, price 30 / 45, stock 2 / 5, weight 0.5 kg, `image_1..image_3 = stg-u-main.jpg, stg-u-500.jpg, stg-u-1l.jpg`, `variant_image` = `stg-u-500.jpg` / `stg-u-1l.jpg`. **Apply** (Step Everything, same ZIP): created, *size photos linked: ...*, hidden. Write down `sl_oi(<gap id>)` (3 images, sorts 1, 2, 3).
    - In the demo dashboard **delete the middle image** (`stg-u-500`, sort 2) of `stg-u-gap` by hand. Write down `sl_oi(<gap id>)["images"]` (ids and sorts).
    - **Dry Run** (Only Handles `stg-u-gap`, same sheet and ZIP). **Do not Apply** this state (Apply would attach `stg-u-1l.jpg` again at sort 3).
    - If the sorts read **1, 3** (Salla did not renumber): expected warning *size photos would not be linked: option1 value 500 مل: no Salla image id for stg-u-500.jpg (not attached, or Salla's answer had no id: see the image messages, then re-upload the images with Images Only); Salla's images are not in the uploader's 1..2 order (deleted, added or moved by hand): which photo is which cannot be told; make the gallery in Salla match image_1..image_N*, and **no** *would link size photos* line.
    - If the sorts read **1, 2** (Salla renumbered after the delete): the dry run cannot see the delete (doc §8, "Not detectable") and may say *would link size photos*: write that down, **do not Apply**, and tell the developer (it means a hand delete can make the uploader link the wrong photo).
    - Leave `stg-u-gap` hidden (delete it by hand if wanted).
202. **Clean-up and record.** `stg-u-sizes`, `stg-u-gap` and `glass-cleaner` stay **hidden** on the demo store (the uploader never deletes or publishes). Ticket: the dry-run and error texts (198), the spy lists and `sl_oi` before/after (199-201), the dashboard and storefront result (199), the English line of 201, the sorts and dry-run result of 201a, and which steps passed / failed / were not run. No tokens, no URLs with tokens, no customer data.

## V. Phone and email on the delivery contact (17.0.5.1.2)

**DEMO STORE ONLY (`461067869`).** Bug seen in production (Salla 301578515 = S02622): when the
customer already had another address, the order shipped to a new `type=delivery` child that had
**no phone and no email**; Ops looks for the phone there. Now the child gets the **receiver's**
phone/email from the webhook (`data.shipments[0].ship_to.phone` / `.email`, kept on the queue row
until import), else the Salla customer's (`customer.mobile` + `mobile_code`, `customer.email`),
else the Odoo customer's. Phone always E.164 `+9665XXXXXXXX`. A reused child only gets **empty**
fields (phone only when phone **and** mobile are empty). Nothing else of the import changes.
Print ids and True/False only, never the numbers or emails themselves.

203. **Build.** Build green; `salla_connector` upgrades to **17.0.5.1.2** (Apps > Salla Connector > Upgrade if the build did not do it). `python3 salla_connector/tests/test_mapping.py` ended `all passed` before the push. Webhook URL in the Partners Portal = this build's (step 37) and Test Connection green.
204. **Customer with another address.** In Odoo staging, pick (or create) a contact `C` that Salla will match (same mobile as the demo customer you will use), with an address in a **different** city/street than the one you will type in Salla. Write down its id and whether `phone` is set.
205. **Order shipped to a receiver with its own phone.** Dashboard order **3 x P1**, paid shipping, receiver name + **receiver phone typed as `05XXXXXXXX`** (a made-up number) + email if the form asks for it, street/city different from `C`'s. After the queue imports it:
    ```python
    o = env["sale.order"].search([("salla_order_id", "=", "<ORD>")])
    s, c = o.partner_shipping_id, o.partner_id
    import re
    print(o.name, c.id, s.id, s.type, s.parent_id == c,
          bool(re.fullmatch(r"\+9665\d{8}", s.phone or "")), bool(s.email),
          s.phone == c.phone, s.email == c.email)
    ```
    Expected: `s.type == "delivery"`, child of `C`, phone E.164 **True**, email **True**. If the receiver phone differs from the customer's: `s.phone == c.phone` **False** (receiver's number, not the buyer's). `C` itself unchanged (its phone/email as in 204). Order confirmed, totals and lines as before.
    Not E.164 / empty phone: look at the build log line `Salla webhook order.created ...` (masked, Log Full Webhook Payloads on) and write in the ticket whether `shipments[0].ship_to` has the keys `phone` / `email` (key names only). If Salla puts the receiver's number under another key, **STOP V**, developer.
206. **Fallback to the customer.** Same as 205 but leave the receiver phone/email empty (or use the customer's own), different street again. Expected: new child with phone = the Salla customer's mobile in E.164 and email = the customer's email.
207. **Reused child keeps hand-typed data.** On the child of 205, type a phone by hand (e.g. `0500000000`) and empty its email. New dashboard order to the **same** street + city, receiver phone different. Expected: same child reused (same id), phone still `0500000000`, email filled.
208. **Backfill server action.** Pick one Salla order in staging whose delivery child has no phone (or empty the phone/email of the child of 206 by hand). As admin: Sales > Orders (list) > select any order > **Action > "Salla: Fill Delivery Contacts Phone/Email (all Salla orders)"**. Expected: sticky notification "Updated: N ..." with N >= 1; the child now has the customer's phone in E.164 and the email; the build log has one line `Salla delivery contacts backfill: ...` with counts only. **Run it again:** "Updated: 0". It works whatever company is selected in the switcher (it runs as superuser). Access: Settings > Technical > Server Actions > that action > **Groups** = Settings (Administration) only; do not create a user to test it.
208a. **Guest order.** Dashboard order without a customer account if the demo allows it (no customer id, phone or email) with paid shipping and a receiver phone. Expected: the order goes to "Salla Guest Customer"; its delivery child has the receiver's phone in E.164; the guest contact itself still has **empty** `phone`, `mobile` and `email`. A second guest order to the same street + city with a **different** receiver phone gets a **new** child (never the first receiver's number). If the demo cannot create a guest order, skip and write so.
209. **Record.** Ticket: order names, the True/False lines of 205-208a, the notification texts of 208, and the `ship_to` key names seen in 205. No phone numbers, emails or addresses.


## W. Review rewards: one coupon per order for a star review (17.0.5.2.0)

**DEMO STORE ONLY (`461067869`).** Staging backend id **1** ("Salla KSA") is bound to the demo
store since 2026-11-30. A star review of a Salla order earns ONE coupon per order: Odoo creates it
in Salla (`POST /coupons`: 10 %, single use, valid until review date + 60 days) and sends the coupon
e-mail (Arabic on top, English below) and, if a template is set, the coupon WhatsApp. Webhook
`review.added` only queues (Sales > Configuration > **Salla Review Queue**); the cron
"Salla: Review Rewards" does the rest, plus a backup poll of the last 3 days. Only reviews written
at or after the backend's **Rewards From** earn a coupon. The review invitation is NOT part of this
(Marketing Automation, by hand). A review whose order stays a quotation, or is never imported, gives up
after 7 days (Failed): with an order, an alert note on it pings the **Review Alerts** users; with no order,
a WARNING and one OdooBot chat message per run to the Review Alerts users.

**Who is alerted (since this round):** every review-reward alert (refused coupon 219, 7-day "not
confirmed" note 213a, OdooBot give-up digest 218a) goes to the backend's **Review Alerts** users
(admin-only field on the Review Rewards page); only when Review Alerts is **empty** does it fall back to
**Notify on New Order**. New-order notifications (the "New Salla order ..." note, the total-mismatch
alert) still go to Notify on New Order only. To tell them apart, this section runs with the two lists
**disjoint** (210b, 211): Review Alerts = you, Notify on New Order = other existing users.
**Queue Past Reviews** (button on the Review Rewards page) asks the next run to list every rating since
Rewards From (all pages) and queue the never-seen ones with event `backfill` (218b); the backup poll
only looks 3 days back. **Re-open (since this round):** a review whose rows were all closed Done only
because of the Rewards From window ("not rewarded: before rewards start" / "not rewarded: Rewards From
not set", plus any "already processed" redeliveries) and that rewarded no order is re-opened by the
backfill or the backup poll once Rewards From moves earlier and the review falls inside it (218c-218e):
its Done rows are **replaced by ONE fresh Pending row** (new row id, attempts 0, Result empty, event
`backfill` or `poll` = who re-opened it; a fresh creation date restarts the 7-day wait and the 30-day
clean-up).
A row closed for any other reason (order cancelled, already has its coupon, not eligible) is never
re-opened. Log lines: `review backfill since ... queued N new + R re-opened of M eligible review(s)` and
`review poll queued N new + R re-opened review(s)` (the poll line only when N or R is not 0).

Ground rules for this section:
- **Reviews are left only from the customer account:** demo storefront > My orders >
  **"بانتظار تقييمك"** > **"أضف تقييمك"** (the tab shows orders that are **Shipped** or later). Never
  from the product page box "Share your comment or question": that creates a **question**
  (`type: ask`), which earns nothing (step 217 only).
- **Orders are created from the Salla dashboard**, not the storefront (the demo checkout does not
  load while the demo is in maintenance mode): Orders > **New order**, customer **Maria Fernanda
  Morales Aguilar**, product **Air freshener dispenser `FP-ACC-00004`**, **"No shipping required"**,
  payment **fully paid / external payment**. Such orders show **0 % tax**, so the connector's VAT
  rule imports them as **quotations** with "Salla Total Mismatch" and an alert to the notify users.
  That is expected here: each step says whether to **confirm the order by hand in Odoo** (Confirm
  button) or to use it as the "still a quotation" case.
- **Salla ids:** the dashboard shows the order **reference** (e.g. 303221009); the review and Odoo
  use the **internal** Salla order id (`salla_order_id`, e.g. 810536372). `w_ref()` below maps one
  to the other.
- Staging mails go to the build's **Mails** tab (mailcatcher). WhatsApp is neutralized on staging:
  a WhatsApp "failed" there is expected.
- Print ids, states and True/False only; never paste customer names, phones or e-mails in the
  ticket. Coupon codes of the demo store may go in the ticket.
- Never create Odoo users for this section.

**Orders needed (create them in 211b, before the reviews):**

| Order | Lines (dashboard) | Odoo state before its review | Used in |
|---|---|---|---|
| R0 | existing: review **342879629** on Salla order **189352102** (ref 295017475), 2026-11-30 | whatever it is in staging (may not exist) | 218 |
| A | `FP-ACC-00004` x 2 **and** a second product whose SKU exists in Odoo (e.g. `FP-ACC-00003`) x 2 | quotation (left as is until 213a) | 212-216a, 220a |
| B | `FP-ACC-00004` x 3 | confirmed by hand | 219 |
| C | `FP-ACC-00004` x 2 | confirmed by hand | 220, 220b |
| D | `FP-ACC-00004` x 2 | confirmed by hand | 221 (or 222a if no WhatsApp template) |
| E | `FP-ACC-00004` x 2, customer switched in Odoo to a contact **without e-mail** | confirmed by hand after the switch | 222 |
| F | `FP-ACC-00004` x 2 (created in 218c, not 211b) | confirmed by hand | 218c (re-open by backfill -> coupon) |
| G | `FP-ACC-00004` x 2 (created in 218c) | confirmed by hand, then **cancelled** in Odoo | 218d (re-open -> "order cancelled", never again) |
| H | `FP-ACC-00004` x 2 (created in 218c) | confirmed by hand | 218e (re-open by the backup poll -> coupon) |

A SKU that does not exist in Odoo holds the order in the import queue: pick another product.

Odoo shell helpers (odoo.sh web shell > `odoo-bin shell`; paste once per shell). They print ids,
states, codes and booleans, never customer data:
```python
from datetime import timedelta
from odoo import fields
from odoo.addons.salla_connector.models import mapping
BID = 1
b = env["salla.backend"].browse(BID)
assert b.store_id == "461067869", "STOP W: backend 1 is not bound to the demo store"
SO, Q = env["sale.order"], env["salla.review.queue"]

def w_ref(ref):      # dashboard reference -> (odoo id, name, internal salla id, state, mismatch)
    return [(o.id, o.name, o.salla_order_id, o.state, o.salla_total_mismatch)
            for o in SO.search([("salla_reference", "=", str(ref)), ("salla_backend_id", "=", BID)])]

def w_order(salla_id):   # the order's review fields (internal salla id)
    o = SO.search([("salla_order_id", "=", str(salla_id)), ("salla_backend_id", "=", BID)])
    if not o:
        return "not in Odoo"
    return dict(id=o.id, name=o.name, state=o.state, salla_status=o.salla_status,
                has_email=bool(o.partner_id.email), review=o.salla_review_id,
                coupon=o.salla_review_coupon_state, code=o.salla_review_coupon_code,
                salla_coupon_id=o.salla_review_coupon_salla_id, pct=o.salla_review_coupon_percent,
                expiry=str(o.salla_review_coupon_expiry or ""),
                attempted=o.salla_review_coupon_attempted,
                stored=str(o.salla_review_coupon_created_at or ""),
                sent=str(o.salla_review_coupon_sent_at or ""))

def w_reviews():     # GET /reviews?type=rating, first page: ids only (parse_review drops PII)
    res = b._request("GET", "/reviews", params={"type": "rating", "per_page": 60})
    for item in (res.get("data") or []) if isinstance(res, dict) else []:
        r = mapping.parse_review(item)
        if r:
            print(r["id"], r["type"], r["rating"], "order", r["order_id"], r["created_at"], "UTC")

def w_review(review_id):  # one review, ids only
    print(mapping.parse_review(b._request("GET", "/reviews/%s" % review_id)))

def w_queue(review_id=None):  # every row (done ones too) of a review, oldest first
    dom = [("backend_id", "=", BID)] + ([("review_id", "=", str(review_id))] if review_id else [])
    for q in Q.search(dom, order="id"):
        print(q.id, q.review_id, q.salla_order_id, q.sale_order_id.name, q.event, q.state,
              q.attempts, q.last_try, q.last_error)

def w_coupons(keyword):  # coupons Salla returns for a keyword: no customer fields
    res = b._request("GET", "/coupons", params={"keyword": keyword})
    items = res.get("data") if isinstance(res, dict) else res
    items = items if isinstance(items, list) else [items] if isinstance(items, dict) else []
    for c in items:
        print(c.get("id"), c.get("code"), c.get("type"), c.get("amount"), c.get("status"),
              c.get("usage_limit"), c.get("usage_limit_per_user"), c.get("start_date"),
              c.get("expiry_date"))
    print(len(items), "coupon(s)")

def w_due(review_id):    # make a waiting row due now (a row is retried only 25 min after its last try)
    Q.search([("backend_id", "=", BID), ("review_id", "=", str(review_id)),
              ("state", "=", "pending")]).write({"last_try": False})
    env.cr.commit()

def w_age(review_id, days=8):   # make a review's queue rows look `days` older (staging only: the 7-day give-up)
    env.cr.execute("UPDATE salla_review_queue SET create_date = create_date - %s * interval '1 day' "
                   "WHERE backend_id = %s AND review_id = %s", (days, BID, str(review_id)))
    env.invalidate_all(); env.cr.commit()

def w_run():  # one run of the cron in this shell (same code as Run Manually); commits
    env["salla.backend"].sudo()._cron_salla_review_rewards()
    env.cr.commit()

from odoo.tools import html2plaintext
U = env["res.users"].with_context(active_test=False)
def w_uids(partners):   # partners -> user ids (ids only, never names)
    return set(U.search([("partner_id", "in", partners.ids)]).ids)

def w_pinged(order_id, last=6):   # who the last chatter messages of an order notified (user ids only)
    ra, nn = set(b.review_alert_user_ids.ids), set(b.notify_user_ids.ids)
    print("Review Alerts", sorted(ra), "| Notify on New Order", sorted(nn))
    for m in env["mail.message"].search([("model", "=", "sale.order"), ("res_id", "=", order_id)],
                                        order="id desc", limit=last):
        txt = html2plaintext(m.body or "").replace("\n", " ")
        txt = txt[:40] if txt.startswith(("Salla", "New Salla order")) else "(other message)"
        uids = w_uids(m.notification_ids.res_partner_id)
        print(m.id, txt, "| pinged", sorted(uids), "| Review Alerts hit", bool(uids & ra),
              "| Notify-only hit", bool(uids & (nn - ra)))

def w_digests(since):   # OdooBot chat messages about review give-ups since `since` (UTC "YYYY-MM-DD HH:MM:SS")
    bot = env.ref("base.partner_root")
    for m in env["mail.message"].search([("model", "=", "discuss.channel"), ("author_id", "=", bot.id),
                                         ("body", "ilike", "Salla review reward ("),
                                         ("create_date", ">=", since)], order="id"):
        members = env["discuss.channel"].browse(m.res_id).channel_member_ids.partner_id - bot
        print(m.id, m.create_date, "to users", sorted(w_uids(members)))

P = env["ir.config_parameter"].sudo()
KEY = "salla_connector.review_backfill_requested.%s" % BID
def w_param():   # the pending "Queue Past Reviews" request (None/False = none). Fresh read:
    env.cr.rollback(); env.registry.clear_cache(); env.invalidate_all()   # call it only after a commit
    print(KEY, "=", P.get_param(KEY))

def w_unseen():   # what a backfill would queue now: ratings since Rewards From with no queue row and no rewarded order
    cands, complete = b._review_collect(b.review_rewards_from, 200)   # GET only, writes nothing
    seen = set(Q.search([("backend_id", "=", BID), ("review_id", "in", list(cands))]).mapped("review_id")) \
        | set(SO.search([("salla_review_id", "in", list(cands))]).mapped("salla_review_id"))
    print("eligible", len(cands), sorted(cands), "| unseen", sorted(set(cands) - seen), "| complete", complete)

CRON = env.ref("salla_connector.ir_cron_salla_review_rewards")
def w_triggers():   # pending wake-ups of the review rewards cron
    return env["ir.cron.trigger"].search_count([("cron_id", "=", CRON.id)])

def w_local(dt, uid):   # a UTC datetime as user `uid` sees it (his Preferences timezone; none = UTC)
    u = env["res.users"].browse(uid)
    print(u.tz or "no timezone (UTC)", fields.Datetime.context_timestamp(
        b.with_context(tz=u.tz), fields.Datetime.to_datetime(dt)).strftime("%Y-%m-%d %H:%M"))

def w_rf_future():   # Rewards From = tomorrow: a review written now is "before rewards start" (218c-218e)
    b.write({"review_rewards_from": fields.Datetime.now() + timedelta(days=1)}); env.cr.commit()
    b.invalidate_recordset(); print("Rewards From (UTC)", b.review_rewards_from)
```
Everywhere below, "**run**" means: backend > **Run Review Rewards Now** and wait 1-2 minutes, or
`w_run()` in the shell. A row that already ran and is waiting (Pending) is picked up again only
after 25 minutes: call `w_due("<REVIEW_ID>")` first.

**Shell cache trap (Queue Past Reviews only):** the shell process caches `ir.config_parameter`. After a
click on **Queue Past Reviews** in the browser, a bare `w_run()` in an old shell can miss the request.
Either wait for the run the click triggers (1-2 minutes, the normal path) or call `w_param()` first
(it clears the cache) and then `w_run()`.

### W.1 Build, webhook URL, configuration

210. **Build.** Build green; `salla_connector` upgrades to **17.0.5.2.0** (Apps > Salla Connector > Upgrade if the build did not do it); no error or warning about the module in the build log. It now depends on `whatsapp` (installed in prod and staging). `python3 salla_connector/tests/test_mapping.py` ended `all passed` before the push. Backend id 1: Store ID `461067869`, **Test Connection** green, Granted Scopes include `marketing.read_write` and `reviews.read`. If the backend lost its Store ID or tokens (the staging DB normally persists across pushes): **STOP W**, reinstall the app on the demo first (210a, last bullet).
210a. **Webhook URL of the new build.** The build URL changes on every push (`...-maintest-<build number>.dev.odoo.com`).
    - Partners Portal > the app > webhook settings: **Webhook URL** = `https://<this build host>/sl/webhook`; event **Review Added** ticked (with the order events). **Save. NEVER click "Publish updates"**: it would publish the staging URL to the real store.
    - Terminal (header helpers, `WEBHOOK_URL` = the new URL): `post '{}'` -> `HTTP 401` (the route answers on this build; unsigned = refused). Any other code or an HTML page: wrong URL, fix it before going on.
    - If no webhook reaches the build later (212 shows no `Salla webhook review.added` line within 5 minutes): Partners Portal > the app > **App Testing** > demo store card > ⋮ > **Install App**, then Test Connection green again. Still never "Publish updates".
210b. **Safety settings for this section (write down the old values, 224a restores them).** Backend id 1:
    - **Invoice Confirmed Orders** **off** (the orders of this section are confirmed by hand; with it on, F5 would invoice them).
    - **Log Full Webhook Payloads** **on** (212 needs the first real `review.added` body, masked).
    - **Notify on New Order** and **Review Alerts** (new field, Review Rewards page; empty right after the upgrade): write down both as user ids (`print(sorted(b.notify_user_ids.ids), sorted(b.review_alert_user_ids.ids))`). Then make Notify on New Order **not** contain the user you are logged in as and contain **at least one other existing internal user** (remove yourself; if nobody is left, add an existing internal user, e.g. Ghanimah's if she exists in staging). **Never create a user.** Your own user goes in Review Alerts in 211. Write down your user id (`<UID_ME>`).
211. **Review Rewards page and its constraints (admin).** Backend > page **Review Rewards** (only visible to administrators). Each bad value below must be refused on **Save** with the message shown; discard after each.
    - Review Rewards **off**, Coupon % **0** -> "Coupon % must be more than 0 and at most 100." Same for **150** and **-5**. **100** saves (then put 10 back).
    - Coupon Valid (days) **0** -> "Coupon Valid (days) must be at least 1."
    - Review Rewards **on** with Store URL empty and Rewards From empty -> one error with both lines "Store URL is required (an http(s) link) while Review Rewards is on: ..." and "Rewards From is required while Review Rewards is on: ...". With Rewards From filled, Store URL `demostore.salla.sa` (no `https://`) -> only the Store URL line.
    - **Final values (Save):** Review Rewards **off**, Coupon % **10**, Coupon Valid (days) **60**, **Rewards From = now** (hover the field: its help ends "Shown and typed in your own timezone (stored as UTC)." Type your local time; the shell below prints it in UTC), Store URL = the demo store home page (open it once to check it loads), Coupon E-mail empty (= "Salla Review: coupon code"), Coupon WhatsApp empty, **Review Alerts = only the user you are logged in as** (existing users only; the field's placeholder reads "Empty = Notify on New Order"; its dropdown offers internal users only). Write down Rewards From as the shell prints it in UTC: `b.invalidate_recordset(); print(b.review_rewards_from)` (`<RF_211>`, used again in 218, 218b, 218c-218e and 224a). Also write down the local time you typed: 218c types it again.
    - Shell: `b.invalidate_recordset(); print(sorted(b.review_alert_user_ids.ids), sorted(b.notify_user_ids.ids), sorted(b._review_alert_users().ids))` -> `[<UID_ME>]`, a list **without** `<UID_ME>`, `[<UID_ME>]`. The two lists overlap: fix 210b before going on (219a depends on it).
    - **Production (go-live, not here):** Review Alerts = Luisa, Ghanimah and Dalal.
    - Any bad value that saves: **STOP W**, developer.
211a. **Pieces installed.** Settings > Technical > Scheduled Actions > **"Salla: Review Rewards"**: active, every 30 minutes, user OdooBot. Sales > Configuration > **Salla Review Queue** opens (filter "To Do"). Backend form: header button **Run Review Rewards Now**, smart button **Review Queue**; page Review Rewards: field **Review Alerts** (group Messages) and, below the groups, button **Queue Past Reviews** (visible now only if Review Rewards is on and Rewards From is set: with the 211 final values it is **hidden**). Settings > Technical > Email Templates > **"Salla Review: coupon code"** exists (model Sales Order). Paste the shell helpers: the `assert` passes.
211b. **Create orders A-E** in the Salla dashboard as described above the table (A with 2 products, every line quantity 2 or 3). For each one, wait for the import (~1 minute, Sales > Quotations) and run `w_ref("<reference>")`. Expected: one Odoo order per reference, state `draft`, mismatch `True` (0 % tax). Write down for each: reference, internal Salla id, Odoo name. Then:
    - In Odoo, **confirm B, C and D by hand** (Confirm). Leave **A** as a quotation.
    - **E:** in Odoo, Contacts > New: a company-less contact named `W TEST no email`, **no e-mail, no phone** (a contact, not a user). Open quotation E, set **Customer** = `W TEST no email`, Save, **Confirm**. `w_order("<E id>")["has_email"]` -> `False`.
    - In the Salla dashboard, set **A, B, C, D, E** to **Shipped** (or a later status such as Delivered / Completed if Salla does not offer Shipped for a "No shipping required" order), so "أضف تقييمك" appears in the customer account. The status webhooks only refresh `salla_status` in Odoo: A stays a quotation.
    - Not imported after 5 minutes: Sales > Configuration > Salla Order Queue shows why (usually a SKU not in Odoo). Fix or recreate the order with another product.
    - **New-order notifications unchanged (first half of 219a).** For each of A-E: `w_pinged(<odoo id>)`. Expected: the "New Salla order ..." note and the total-mismatch alert ("Salla ...") each show `Review Alerts hit False | Notify-only hit True` and `pinged` = the Notify on New Order ids of 210b. You (Review Alerts only) get **no** inbox notification for them. A new-order note that pings Review Alerts, or does not ping the Notify users: **STOP W**, developer. Write the result in the ticket.
211c. **Coupon WhatsApp template refused on Save when Odoo cannot fill it.** The backend refuses (on Save, not later at send time) a template that is not on Sale Order, that has a free-text variable in its header or button, or whose body has free-text variables other than {{1}} (first name) and {{2}} (code). The form's dropdown only offers Sale Order templates, so this is checked in the shell against the templates that already exist in staging (nothing is created, nothing is saved: each try is rolled back):
    ```python
    from odoo.exceptions import ValidationError
    def w_wa_expect(t):   # what the rule says for this template
        free = t.variable_ids.filtered(lambda v: v.field_type == "free_text")
        if t.model != "sale.order":
            return "refused: must apply to Sale Order"
        if free.filtered(lambda v: v.line_type != "body"):
            return "refused: header or button free text"
        extra = [n for n in free.mapped("name") if n.replace(" ", "") not in ("{{1}}", "{{2}}")]
        return "refused: body also has %s" % extra if extra else "accepted"
    for t in env["whatsapp.template"].search([]):
        expect = w_wa_expect(t)
        try:
            b.write({"review_coupon_wa_template_id": t.id}); b.flush_recordset()
            got = "accepted"
        except ValidationError as e:
            got = "refused: " + str(e.args[0])[:90]
        env.cr.rollback()
        print(t.id, t.name, t.model, t.status, "| expect", expect, "| got", got)
    b.invalidate_recordset(); print(b.review_coupon_wa_template_id)   # -> whatsapp.template()
    ```
    Expected: on every line, "got" agrees with "expect" (accepted/refused, and the refusal text names the same reason: "must apply to Sale Order", "free-text variables in its header or button ... use a static button URL", or "may only be {{1}} (first name) and {{2}} (coupon code); it also has {{3}}"). The last line prints an empty `whatsapp.template()`. Write in the ticket how many templates fell in each case; a case with no template in staging is "not covered". A template accepted where the rule says refused (or the opposite): **STOP W**, developer. In the UI: picking a refused Sale Order template in **Coupon WhatsApp** and clicking Save shows the same message; discard.

### W.2 First review, poll, coupon

212. **First real `review.added` body (Review Rewards OFF).** Customer account > My orders > "بانتظار تقييمك" > order A > "أضف تقييمك": review the **first** product, **4 stars**, any text. Expected within a minute:
    - Build log: `Salla webhook review.added (store 461067869): {...}` (masked body; ids are not masked) and `Salla backend Salla KSA: review.added, payload keys: [...]`.
    - **No row** in the Salla Review Queue (`w_queue()` prints nothing new); nothing on order A. (The webhook answered `ok:ignored:review_reward_off`; if the Partners Portal shows webhook delivery logs, check it there.)
    - Shell `w_reviews()`: a line `<A1> rating 4 order <A internal id> ...`. Write down **A1** (the review id).
    - **Copy the key names of the `payload keys` line into the ticket** (first real body of this event), and where A1 appears in the masked body.
    - **STOP W** (developer) if A1 is not the value of `data.id`, `data.review.id` or `data.review_id` in the masked body: the webhook would never queue a review (`ignored:no-review-id`); the backup poll (213) is then the only path.
    - No `Salla webhook review.added` line at all after 5 minutes: redo 210a (URL / reinstall), write it in the ticket, and go on (213 does not need the webhook).
213. **Rewards From + backup poll -> "still a quotation".** Backend: Review Rewards **on** (Rewards From as in 211, i.e. before A1), Save, then **run**. Expected:
    - `w_queue("<A1>")`: one row, event `poll`, state **Pending**, Result "order S0xxxx is not confirmed yet", attempts **0** (waiting for the order never counts as an attempt).
    - `w_queue("342879629")` prints nothing: review R0 (2026-11-30) is older than Rewards From, so the poll does not queue it even when it is in the 3-day window.
    - Build log of this run: **no** `review backfill` line (nobody pressed Queue Past Reviews); `w_param()` -> `None` (or `False`).
    - Nothing created in Salla, nothing on order A yet.
    - **If A1 has no row** (poll failed or skipped it): build log, search `review backup poll failed`. If present, paste the last line of its traceback (Salla's error text; it carries no token) into the ticket for the developer. If absent, run `w_reviews()`: when A1 is listed with a time after Rewards From and still was not queued, write it down (the `start_date` filter of the poll is unverified) and tell the developer. In both cases queue it by hand to go on: `b._enqueue_review("<A1>", "manual"); env.cr.commit()`, then **run**: same expected row, event `manual`.
    - If A was already confirmed (Salla sent a 15 % tax and it imported as a sale order), the row ends Done "coupon created in Salla" right away: write so and go to 214.
213a. **Still a quotation after 7 days -> Failed + alert on the order; then confirmed by hand -> Retry -> coupon.** (Skip the first two bullets if 213 already ended Done because A was confirmed.)
    - Age the A1 row by 8 days (the 7 days count from the row's creation): `w_age("<A1>")`, then `w_due("<A1>")` and **run**.
    - Expected: `w_queue("<A1>")` -> **Failed**, Result "gave up after 7 days: order S0xxxx is not confirmed yet", attempts **0**, Order = A. Order A chatter: **one** note "Salla review reward: the customer reviewed this order but it was not confirmed within 7 days, so no coupon was created. Once it is confirmed, use Retry on the review's row in Sales > Configuration > Salla Review Queue." that **pings the Review Alerts users** (you: it lands in your Discuss inbox). `w_pinged(<A odoo id>)`: that note shows `pinged [<UID_ME>] | Review Alerts hit True | Notify-only hit False` (the Notify on New Order users are **not** pinged, even though they follow order A since its import). `w_order("<A id>")`: coupon empty, attempted `False`, code empty (nothing was sent to Salla). **No** OdooBot chat message (that digest is only for reviews with no order, 218a) and no `gave up with no order in Odoo` line in the build log. **Run** again (or wait for the next run): no second note (a Failed row is not processed). Row still Pending, no note on A, or a note that pings a Notify on New Order user instead of (or besides) Review Alerts: **STOP W**, developer.
    - Confirm order **A** by hand in Odoo. Salla Review Queue > filter **Failed** > the A1 row > **Retry** (it becomes Pending and wakes the cron), then **run** if it has not run yet. Expected: `w_queue("<A1>")` -> **Done** "coupon created in Salla", Order = A.
214. **Coupon in Salla and on the order.** `w_order("<A id>")`: coupon `created`, code `WK` + 8 characters (letters and digits, none of `0 O 1 I`), salla_coupon_id set, pct `10.0`, review = A1, attempted `True`, stored and sent set, expiry = the review's Riyadh date + 60 days (`w_review("<A1>")` gives `created_at` in UTC: add 3 h for the Riyadh date). Also on the form: Other Info > group **Salla review**, all read-only. `w_coupons("<CODE_A>")`: exactly **1** coupon, type `percentage`, amount 10, usage_limit 1, usage_limit_per_user 1, start date = today (Riyadh), expiry as in Odoo. Demo dashboard > Marketing > Coupons shows the same, no maximum amount. Order A chatter: one note "Salla review reward: 10% coupon created in Salla (Salla id ...), valid until DD/MM/YYYY, single use." with "E-mail: queued (Salla Review: coupon code)." and "WhatsApp: skipped, no template set on the Salla backend."; nobody pinged. Build log: `review coupon created in Salla (Salla id ...)` and the **code itself appears nowhere in the build log** (search it). The code in the log: **STOP W**, developer.
215. **The e-mail.** Build > **Mails**: one mail for order A's customer. If it is not there after a few minutes: Settings > Technical > Emails (state Outgoing) > Send Now, or run the scheduled action "Mail: Email Queue Manager". Expected: subject Arabic + English with 10 % (Arabic numerals in the Arabic part); no grey Odoo frame and no "Powered by Odoo" footer; Arabic block on top, right-aligned; the code in both blocks; "صالح لمدة ٦٠ يومًا (حتى <date in Arabic numerals>)" and "Valid for 60 days (until DD/MM/YYYY)" with the same date as the order (if the review is from an earlier day, the days count down from today: e.g. 59); both "Shop now" buttons open the Store URL. A broken logo on staging is expected (absolute production URL, #2 §2.7).
216. **Webhook path + one coupon per order.** Customer account > order A > review the **second** product (any stars). Expected within a minute: build log `Salla backend Salla KSA: review.added, payload keys: ...`; `w_reviews()` shows **A2**; `w_queue("<A2>")` -> one row, event `review.added`, **Done** "order already has its coupon". `w_order("<A id>")` identical to 214 (same code, same sent time), `w_coupons("<CODE_A>")` still 1, no second mail in Mails. If Salla lets the customer edit the first review, edit it: no new coupon, no mail (if a `review.added` webhook arrives for A1, its new row ends Done "already processed"). Row ends `ignored`/no row at all while the log shows the event: copy the payload keys, **STOP W**, developer.
216a. **Duplicate webhook delivery.** Terminal (header helpers; `WEBHOOK_SECRET` = the app's webhook secret from the Partners Portal or the backend's Webhook Secret field; never paste it anywhere):
    ```sh
    B='{"event":"review.added","merchant":461067869,"data":{"id":<A2>}}'
    post "$B" "$(sig "$B")"; post "$B" "$(sig "$B")"
    ```
    Expected: `ok:queued:review | HTTP 200` **twice**, each in well under 1 s. After the run(s) they trigger: `w_queue("<A2>")` shows the Done row of 216 plus one or two new rows, all **Done** "already processed" (one row when both deliveries were in the same run: the duplicate is merged and deleted); build log `review rewards -> {'done': 1}`; order A unchanged, `w_coupons("<CODE_A>")` still 1, no mail. A new row Pending or Failed, or a second coupon: **STOP W**, developer. `HTTP 401`: wrong secret or URL (210a). `ok:ignored:review_reward_off`: Review Rewards is off.
217. **Question = nothing.** Demo storefront, a product page > "Share your comment or question", type something. If a `review.added` webhook arrives, its row ends **Done** "not eligible: type ask, not a rating". No coupon, no mail. If no webhook arrives (Salla may not send one for questions), write so.
218. **R0: Rewards From, duplicate rows, order not in Odoo.** Shell: `w_order("189352102")`.
    - Queue R0 twice by hand: `b._enqueue_review("342879629", "manual"); b._enqueue_review("342879629", "manual"); env.cr.commit()`, then **run**. Expected: `w_queue("342879629")` shows **one** row (the duplicate was deleted), **Done** "not rewarded: before rewards start". This holds whether or not order 189352102 is in staging (Rewards From is checked before the order).
    - Move **Rewards From** to 16 s before R0 (17:15:16 Riyadh = 14:15:16 UTC), in the shell so no time zone gets in the way: `b.write({"review_rewards_from": "2026-11-30 14:15:00"}); env.cr.commit()`. A Done row closes every later delivery of the same review without asking Salla, so delete it first: Salla Review Queue > remove the "To Do" filter > select the 342879629 row > Action > Delete (or shell `Q.search([("review_id", "=", "342879629")]).unlink(); env.cr.commit()`). Queue it again (`b._enqueue_review("342879629", "manual"); env.cr.commit()`) and **run**. Expected:
        - order **not in staging** (`"not in Odoo"`): row **Pending** "order 189352102 not in Odoo yet", attempts 0. Go on with 218a before putting Rewards From back.
        - order in staging and a **quotation**: row **Pending** "order S0xxxx is not confirmed yet" (its 7-day give-up is the one of 213a). Optional: confirm it by hand, `w_due("342879629")`, run -> Done "coupon created in Salla", as in 213a-214.
        - order in staging and **confirmed**: row **Done** "coupon created in Salla"; check it as in 214.
        - order **cancelled** in Odoo or Salla: row **Done** "order cancelled: no reward".
    - While Rewards From is that early, the backup poll may also queue other demo reviews written since 2026-11-30 (earlier test passes): `w_queue()` and write down any row you did not create; their orders are rarely in staging (row Pending "not in Odoo yet", deleted in 224a). Then (after 218a when it applies) put Rewards From back at once: `b.write({"review_rewards_from": "<RF_211>"}); env.cr.commit()`.
218a. **Give-up with no order: WARNING + one OdooBot digest (only when 218 left R0 Pending "not in Odoo yet").** Note the time in UTC (`print(fields.Datetime.now())`). `w_age("342879629")`, `w_due("342879629")`, **run**. Expected:
    - `w_queue("342879629")`: **Failed**, Result "gave up after 7 days: order 189352102 not in Odoo yet", attempts 0, no Order.
    - Build log, one WARNING `Salla backend Salla KSA: review 342879629 gave up with no order in Odoo: gave up after 7 days: ...`.
    - Each **Review Alerts** user (active, internal; here only you) gets **one** Discuss chat message from **OdooBot** (Discuss > the OdooBot chat): "Salla review reward (Salla KSA): 1 Salla review(s) gave up without a coupon because their order was never found in Odoo or Salla kept failing: 342879629. See Sales > Configuration > Salla Review Queue (filter Failed); Retry once the cause is fixed." Review ids only: no customer name, phone or e-mail in it. Shell `w_digests("<the time noted, UTC>")`: exactly one line, `to users [<UID_ME>]` (no Notify on New Order user got it). If other polled rows (218, last bullet) were also aged in this run, they are listed in the **same** message, never one message per review.
    - No note on any order (there is none).
    - **Run** again: no new OdooBot message (a Failed row is not processed again). A second message, a message per review, a message to a Notify on New Order user, or no message while the WARNING is there: **STOP W**, developer. (With Review Alerts empty it goes to the Notify on New Order users instead, 219a; with both empty the log says `no Review Alerts / Notify on New Order users, nobody alerted about 1 review(s) that gave up`.)
    - Delete the Failed R0 row now (Salla Review Queue > remove the "To Do" filter > select it > Action > Delete), so 224a has nothing to Retry by mistake.
218b. **Queue Past Reviews: backfill since Rewards From (admin).** Rewards From = `<RF_211>` again (218 put it back), Review Rewards **on**. A1 and A2 (216) were written after Rewards From; R0 before it. B-E are not reviewed yet (219+), so the only ratings since Rewards From are A1 and A2 (plus any other rating written on the demo since `<RF_211>`: write them down).
    - **Button visibility.** Backend > Review Rewards page: **Queue Past Reviews** is visible. Untick **Review Rewards** (do not save): the button disappears. Tick it again and clear **Rewards From** (do not save): it disappears. **Discard**; after the reload it is visible again. (A non-administrator never sees it: 223a.)
    - **Prepare (shell).** `w_param()` -> `None`/`False` (no request pending). Make A2 "never seen": A2 rewarded no order (order A holds A1), so deleting its rows is enough: `Q.search([("backend_id", "=", BID), ("review_id", "=", "<A2>")]).unlink(); env.cr.commit()`. `w_queue("342879629")` prints nothing (218a deleted R0's row; if a row is still there, leave it). Then `w_unseen()` -> `eligible 2 ['<A1>', '<A2>'] | unseen ['<A2>'] | complete True` (more ids only for the extra ratings written down above). Write down eligible (`<M>`) and unseen (`<N>`) counts. Go straight to the next bullet: a scheduled run in between would re-queue A2 through the 3-day poll (event `poll`); if that happens, delete A2's rows again and redo.
    - **First click.** Queue Past Reviews > the dialog "Queue every Salla review since Rewards From? ..." > **OK**. Expected at once: a notification "Past reviews since YYYY-MM-DD HH:MM will be queued by the next Review Rewards run ..." with Rewards From in **your local time** (the same date and hour:minute the form shows in the Rewards From field, and what `w_local(b.review_rewards_from, <UID_ME>)` prints; **not** the UTC value `<RF_211>` unless your user has no timezone in Preferences). The UTC value there (3 h behind for Asia/Riyadh): **STOP W**, developer. `w_param()` -> a timestamp. Then **wait 1-2 minutes for the run the click triggered** (not `w_run()` in an old shell: shell cache trap above). Expected after the run:
        - Build log, same run, in this order: `Salla backend Salla KSA: review backfill since <RF_211> queued <N> new + 0 re-opened of <M> eligible review(s)` (normally `queued 1 new + 0 re-opened of 2`; the log prints Rewards From in UTC), then `review rewards -> {...}`. No `review backfill stopped at the 200-page cap` WARNING, no `review poll queued` line for A2.
        - `w_queue("<A2>")`: exactly **one** row, event **`backfill`**, **Done** "order already has its coupon", Order = A. `w_order("<A id>")` identical to 214 (same code, review = A1, same sent time); `w_coupons("<CODE_A>")` still 1; no new mail in Mails; no new note on A.
        - `w_queue("342879629")` still prints nothing: R0 is before Rewards From and the backfill never queues it.
        - `w_queue()`: no other new `backfill` row than the ids `w_unseen()` listed as unseen; none for the question of 217.
        - `w_param()` -> `None`/`False`: the request was cleared by the run.
        - A2's new row says `poll` (the backfill did not run before the poll, or did not list A2), two `backfill` rows for A2, or a coupon/mail for it: **STOP W**, developer, with the log lines of that run. No `review backfill since` line and `w_param()` still set: search the log for `review backfill failed, the request stays`, paste the last line of its traceback (Salla's text, no token) for the developer.
    - **Second click = nothing new.** Queue Past Reviews > OK again, wait 1-2 minutes. Expected: `... review backfill since <RF_211> queued 0 new + 0 re-opened of <M> eligible review(s)`; `w_queue("<A1>")` and `w_queue("<A2>")` unchanged (no new row, no row back to Pending: A2's row is Done "order already has its coupon", not a Rewards From result); `w_param()` -> `None`/`False`. Any new or re-opened row: **STOP W**, developer.
    - **A stale request is consumed once.** Shell, as if an old click had been left behind:
    ```python
    P.set_param(KEY, "2026-01-01 00:00:00"); env.cr.commit(); w_run(); w_param()
    ```
    Expected: the shell log shows `... queued 0 new + 0 re-opened of <M> eligible review(s)` and `w_param()` -> `None`/`False`. `w_run()` once more: no `review backfill` line at all (the request does not repeat every 30 minutes). Param still set after the run: **STOP W**, developer.
    - **A second press while a backfill is running: no WARNING, the rows stay, the next run pages again.** The click only rewrites the request; the run that was already paging must keep what it queued, leave the newer request in place and not fail. On the demo the paging takes a second, so the second press is simulated in the shell: right after the run lists the reviews, a separate connection rewrites the request as a click would (shell process only, put back in `finally`). A2 is made "never seen" again so the run has a row to keep:
    ```python
    env.cr.rollback()
    Q.search([("backend_id", "=", BID), ("review_id", "=", "<A2>")]).unlink()
    P.set_param(KEY, "2026-01-01 00:00:00"); env.cr.commit()
    Backend = type(b); w_orig_collect = Backend._review_collect
    def w_press_during(self, since, max_pages):   # the button pressed again mid-run
        res = w_orig_collect(self, since, max_pages)
        with env.registry.cursor() as cr2:        # commits on exit, like the click's request
            cr2.execute("UPDATE ir_config_parameter SET value = %s WHERE key = %s",
                        ("2026-01-01 00:00:01", KEY))
        return res
    Backend._review_collect = w_press_during
    try:
        w_run()
    finally:
        Backend._review_collect = w_orig_collect
    w_param(); w_queue("<A2>")
    ```
    Expected: the shell log shows `review backfill since <RF_211> queued 1 new + 0 re-opened of <M> eligible review(s)` and then `review rewards -> {...}`, and **no WARNING at all** (above all no `review backfill failed, the request stays for the next run` and no serialization error). `w_param()` -> `2026-01-01 00:00:01` (the second press is kept). `w_queue("<A2>")`: exactly **one** row, event **`backfill`** (not `poll`: the backfill's row was kept, not rolled back and re-queued by the poll), Done "order already has its coupon". Then `w_run(); w_param()`: the log shows a **second** `review backfill since ... queued 0 new + 0 re-opened of <M>` line (the kept request paged again) and `w_param()` -> `None`/`False`; `w_run()` once more: no `review backfill` line. A WARNING, A2's row with event `poll` or missing, `w_param()` -> `None` right after the first run, or no second backfill line: **STOP W**, developer, with the shell output. `w_unseen()` afterwards: `unseen []`.
    - **For the record (expected, not a failure):** with Review Rewards **off** the run skips the backend, so a left-over request waits until it is on again:
    ```python
    b.write({"review_reward_active": False}); P.set_param(KEY, "2026-01-01 00:00:00"); env.cr.commit(); w_run(); w_param()   # -> still the timestamp
    b.write({"review_reward_active": True}); env.cr.commit(); w_run(); w_param()   # -> "queued 0 new + 0 re-opened of <M>" in the log, then None/False
    ```
    - **Rows the cron queues itself no longer wake the cron one by one** (everything rolled back, nothing kept):
    ```python
    env.cr.rollback()
    t0 = w_triggers()
    b._review_enqueue_unseen({"W-FAKE-1": "1", "W-FAKE-2": "2", "W-FAKE-3": "3"}, "backfill")
    t1 = w_triggers()
    b._enqueue_review("W-FAKE-4", "manual")   # control: the webhook / manual path still wakes it
    t2 = w_triggers()
    env.cr.rollback(); print(t1 - t0, t2 - t1, Q.search_count([("review_id", "like", "W-FAKE")]))
    ```
    Expected `0 1 0`. `3 1 0` (one trigger per queued row): **STOP W**, developer. `0 0 0`: webhook rows no longer wake the cron: **STOP W**, developer.
    - **Not covered on the demo:** the 200-page cap and its WARNING, and multi-page listing (the demo has a handful of reviews: one page). Write so in the ticket.
218c. **Re-open by Queue Past Reviews: a review closed "before rewards start" earns its coupon once Rewards From moves earlier (order F).** Run 218c-218e right after 218b and before 220a (B-E are not reviewed yet, so the counts below stay small). Rewards From = `<RF_211>` and Review Rewards **on** at the start.
    - **Orders F, G, H (all three now, used in 218c-218e).** In the Salla dashboard create F, G and H exactly as A-E in 211b (customer Maria Fernanda Morales Aguilar, `FP-ACC-00004` **x 2**, "No shipping required", fully paid / external payment). For each: wait for the import, `w_ref("<reference>")` -> one order, `draft`, mismatch `True`; write down reference, internal Salla id and Odoo name. In Odoo **confirm F, G and H by hand**. Then **cancel G** in Odoo (Cancel; in the cancel dialog choose the button that does not send an e-mail), `w_order("<G id>")["state"]` -> `cancel`. In the dashboard set F, G and H to **Shipped** (or a later status, as in 211b) so "أضف تقييمك" appears. `w_order("<F id>")`, `w_order("<H id>")`: state `sale`, review empty, coupon empty.
    - **1. Rewards From after the review -> Done "not rewarded: before rewards start".** Shell: `w_rf_future()` (Rewards From = tomorrow, so a review written now is before it). Customer account > My orders > "بانتظار تقييمك" > order F > "أضف تقييمك": 4 stars. After the run the webhook triggers (no webhook within 5 minutes: `w_reviews()` for **F1**, then `b._enqueue_review("<F1>", "manual"); env.cr.commit()` and **run**). Write down **F1**. Expected: `w_queue("<F1>")` -> one row (more if Salla delivered the webhook twice: the extra ones are merged), **Done** "not rewarded: before rewards start", attempts 0; `w_order("<F id>")`: coupon empty, attempted `False`, review empty; no mail, no note on F. Any coupon here: **STOP W**, developer (Rewards From is not applied).
    - **2. Move Rewards From earlier and press Queue Past Reviews -> re-opened -> coupon.** In the **form** (so the save and the click are one action and no scheduled run slips in between): backend > Review Rewards page > **Rewards From** = the same local date and time you typed in 211 (`w_local("<RF_211>", <UID_ME>)` prints it; any moment after R0, 2026-11-30 17:15:16 Riyadh, and before A1 gives the same counts) and, **without saving first**, click **Queue Past Reviews** > OK (Odoo saves the form, then runs the button). Expected at once: the notification "Past reviews since YYYY-MM-DD HH:MM ..." shows the time you just typed, in your local time (not UTC). Shell: `b.invalidate_recordset(); print(b.review_rewards_from)` -> `<RF_211>` (UTC). Wait 1-2 minutes for the run the click triggered, then `w_unseen()` -> `eligible <M>` (normally 3: A1, A2, F1; plus the extra ratings written down in 218b) and `unseen []`. Expected:
        - Build log, same run, in this order: `review backfill since <RF_211> queued 0 new + 1 re-opened of <M> eligible review(s)` (normally `of 3`), then `review rewards -> {'done': 1}` (or with the counts of other rows due in that run). **No** `review poll queued` line in that run (the backfill runs first and re-opened it; the poll found nothing left to do).
        - The Pending state lives only inside that run (the backfill deletes the Done row(s) of bullet 1 and queues one fresh **Pending** row, attempts **0**, event `backfill`; the same run processes it right after); the shell split of 218d shows that intermediate state. What you see now: `w_queue("<F1>")` -> exactly **one** row, a **new** row id (the row id(s) of bullet 1 are gone), event **`backfill`**, **Done** "coupon created in Salla", Order = F.
        - `w_order("<F id>")`: coupon `created`, review = F1, code `WK` + 8 characters, pct `10.0`, attempted `True`, sent set, expiry = F1's Riyadh date + 60 days. `w_coupons("<CODE_F>")` -> exactly 1. One coupon mail in Mails; chatter note "Salla review reward: 10% coupon created in Salla ...". The code appears nowhere in the build log.
        - The row says event `poll` and the log has `review poll queued 0 new + 1 re-opened` instead of the backfill's `1 re-opened` (a scheduled run came between the save and the click): write it down, it still proves the poll path of 218e; not a failure. Row still Done "before rewards start" with `queued 0 new + 0 re-opened`, the old row still there next to a new one (two rows), or no coupon: **STOP W**, developer, with the log lines of that run.
    - **3. Press again -> nothing.** Queue Past Reviews > OK (Rewards From unchanged), wait 1-2 minutes. Expected: `review backfill since <RF_211> queued 0 new + 0 re-opened of <M> eligible review(s)`; `w_queue("<F1>")` unchanged (the same single `backfill` row, Done "coupon created in Salla", no new row); `w_order("<F id>")` same code, same sent time; `w_coupons("<CODE_F>")` still 1; no new mail, no new note; `w_param()` -> `None`/`False`. A re-opened F1 (it rewarded order F), a second coupon or mail: **STOP W**, developer.
218d. **Re-open of a cancelled order's review: Done "order cancelled: no reward", never re-opened again (order G, cancelled in 218c).** This one is run in the shell so the intermediate **Pending** state can be seen (the backfill is called without the processing that follows it in a real run).
    - **1.** `w_rf_future()`. Customer account > order G > "أضف تقييمك" (if Salla no longer offers the review for a cancelled order, set G back to Shipped in the dashboard only; Odoo stays `cancel`; if it still cannot be reviewed: write so and skip 218d). 4 stars. After the run the webhook triggers (no webhook: `w_reviews()` for **G1**, then `b._enqueue_review("<G1>", "manual"); env.cr.commit()` and **run**). Write down **G1**. Expected: `w_queue("<G1>")` -> **Done** "not rewarded: before rewards start" (Rewards From is checked before the order's state), no coupon, no mail.
    - **2. Re-open by the backfill, then processed.** One paste, so no scheduled run sees the earlier Rewards From before the backfill does (nothing is committed before the backfill's own commit):
    ```python
    env.cr.rollback()
    b.write({"review_rewards_from": "<RF_211>"})
    P.set_param(KEY, fields.Datetime.to_string(fields.Datetime.now()))   # as the button does
    b._review_backfill_if_requested(commit=env.cr.commit)   # the backfill alone: lists and re-opens, processes nothing
    env.cr.commit(); w_queue("<G1>"); w_param()
    ```
    Expected: the shell log shows `review backfill since <RF_211> queued 0 new + 1 re-opened of <M> eligible review(s)` (normally `of 4`: A1, A2, F1, G1). `w_queue("<G1>")`: exactly **one** row with a **new** id (the Done row(s) of bullet 1 are gone), event **`backfill`**, **Pending**, attempts **0**, last_try empty, Result empty. `w_param()` -> `None`/`False`. The old Done row still there, or the row still Done: **STOP W**, developer. Then `w_run()`. Expected: `w_queue("<G1>")` -> one row, **Done** "order cancelled: no reward", Order = G; `w_order("<G id>")`: coupon empty, attempted `False`; no mail, no note asking for a coupon; `w_coupons` nothing new.
    - **3. Never re-opened again.** Queue Past Reviews > OK (browser), wait 1-2 minutes. Expected: `review backfill since <RF_211> queued 0 new + 0 re-opened of <M> eligible review(s)`; `w_queue("<G1>")` unchanged (the same single row, Done "order cancelled: no reward", not Pending, no new row). `w_run()` again: no `review poll queued` line for G1 (G1 is in the 3-day window, but "order cancelled" is not a Rewards From result). G1 Pending again, or a coupon for G: **STOP W**, developer.
218e. **Re-open by the backup poll, without the Queue Past Reviews button (order H).** A review from the last 3 days is re-opened by the regular run once Rewards From covers it.
    - **1.** `w_rf_future()`. Customer account > order H > "أضف تقييمك": 5 stars. After the run (no webhook: `w_reviews()` for **H1**, `b._enqueue_review("<H1>", "manual"); env.cr.commit()`, **run**). Write down **H1**. Expected: `w_queue("<H1>")` -> **Done** "not rewarded: before rewards start"; `w_order("<H id>")` coupon empty.
    - **2. Move Rewards From earlier; nobody presses Queue Past Reviews.** Shell: `w_param()` -> `None`/`False` (no backfill request: whatever happens next is the poll). Then:
    ```python
    b.write({"review_rewards_from": "<RF_211>"})
    b._review_poll()        # the backup poll alone (log line below); nothing processed yet
    env.cr.commit(); w_queue("<H1>")
    ```
    Expected: the shell log shows `review poll queued 0 new + 1 re-opened review(s)`; `w_queue("<H1>")` -> exactly **one** row with a **new** id (bullet 1's Done row(s) are gone), event **`poll`**, **Pending**, attempts 0, Result empty. Now let the cron do the rest **without any button**: wait for the next scheduled run (at most 30 minutes; Settings > Technical > Scheduled Actions > "Salla: Review Rewards" shows the next call) or call `w_run()`. Expected: **no** `review backfill` line in that run; `w_queue("<H1>")` -> **Done** "coupon created in Salla", Order = H; `w_order("<H id>")` coupon `created`, review = H1, pct `10.0`; `w_coupons("<CODE_H>")` exactly 1; one mail; chatter note "10% coupon created". The next run again: no `review poll queued` line (H1 rewarded order H: never re-opened).
    - Optional, real cron only (no shell call): the same with a fresh order, writing Rewards From in the form and **Save** (not Queue Past Reviews), then waiting for the scheduled run: its log shows `review poll queued 0 new + 1 re-opened review(s)` and the row ends Done "coupon created in Salla". Write whether you ran it.
    - H1 not re-opened (no poll line, row still Done "before rewards start"), the old Done row still there next to the new `poll` row, or a second coupon: **STOP W**, developer.
    - **For the record (not tested on the demo):** the re-opened review gets a fresh row, so its 7-day wait for the order restarts at the re-open (a review first closed weeks ago whose order is still a quotation gets 7 more days, not an immediate give-up). Every re-opened order here is confirmed, so it does not show; the fresh row id/event checked above is the evidence.

### W.3 Code rules: duplicate code, refused coupon, lost answer, resend

220a. **Salla refuses a duplicate code. Run this NOW, before 219 and 220** (numbered 220a to match the module doc; the retry rules of 219/220 depend on it). Shell, demo store only, `<CODE_A>` = the code of 214:
    ```python
    from datetime import date
    body = mapping.coupon_payload("<CODE_A>", 10, date.today(), date.today() + timedelta(days=1))
    try:
        b._request("POST", "/coupons", payload=body, idempotent=False); print("CREATED: STOP W")
    except Exception as e:
        print(getattr(e, "http_status", None), mapping.is_coupon_code_conflict(getattr(e, "http_status", None), str(e)))
    ```
    Expected: `422 True`. If it prints `CREATED`: Salla accepts two coupons with the same code. Delete the new one in the dashboard (Marketing > Coupons, the one expiring tomorrow), **STOP W**, developer: do not run 219-220 (a retry after a lost answer could duplicate the coupon). If `422 False`: paste the error text (it carries no token) into the ticket; the conflict detection needs Salla's real field name; go on, but expect 219's Retry still to work (it does not depend on the conflict text) and write any difference.
219. **Refused coupon, then Retry with the same code (order B, confirmed).** The form refuses a Coupon % above 100 since this version, so set 150 in the database (staging only; nothing else in the transaction):
    ```python
    env.cr.execute("UPDATE salla_backend SET review_coupon_percent = 150 WHERE id = %s", (BID,)); env.cr.commit()
    ```
    Review Rewards **on**. Customer account > order B > review the product. Expected after the run the webhook triggers (no webhook: `w_reviews()` for **B1**, then `b._enqueue_review("<B1>", "manual"); env.cr.commit()` and run):
    - `w_queue("<B1>")`: **Failed**, Result = Salla's 422 text (the code masked as `***` if Salla echoes it).
    - `w_order("<B id>")`: coupon `failed`, attempted `True`, code set, **pct `150.0`** (the percent is stored with the code before the first POST), sent empty. **Write down the code.**
    - Chatter of B: **one** note "Salla review reward: the customer reviewed this order but the coupon could not be created in Salla: ..." that pings the **Review Alerts** users (you: it lands in your Discuss inbox). `w_pinged(<B odoo id>)`: that note shows `pinged [<UID_ME>] | Review Alerts hit True | Notify-only hit False`; B's own "New Salla order ..." note (211b) shows the opposite (second half of 219a). No mail, no WhatsApp. `w_coupons("<CODE_B>")` -> 0 coupons.
    - **If Salla accepts 150** (row Done, coupon `created` with pct 150): write so in the ticket, delete that coupon in the dashboard **right away** (it is a live 150 % code), reset with the form (next bullet) and skip the two Retry bullets.
    - Backend form: Coupon % back to **10**, Save (allowed). `b.invalidate_recordset(); print(b.review_coupon_percent)` -> `10.0`.
    - **A backend % change never reaches a coupon already in flight.** Salla Review Queue > filter **Failed** > B1 row > **Retry**. Expected after the run: row **Failed** again with the same Salla 422 text (the retry looked the code up, did not find it, and re-sent the **stored 150 %**, not the backend's 10 %); `w_order("<B id>")` same code, pct still `150.0`, coupon `failed`; **no second** alert note on B (only the first refusal pings); `w_coupons("<CODE_B>")` -> 0; no mail. Row Done with amount 10, or pct changed to 10: **STOP W**, developer (the in-flight percent rule is broken).
    - Fix the order's stored percent (staging only; this is what a human would have to do for a coupon refused because of its percent): `env.cr.execute("UPDATE sale_order SET salla_review_coupon_percent = 10 WHERE id = %s", (<B odoo id>,)); env.invalidate_all(); env.cr.commit()`. **Retry** the B1 row again. Expected after the run: row **Done** "coupon created in Salla"; `w_order("<B id>")` coupon `created` with the **same code** as written down, pct `10.0`; `w_coupons("<CODE_B>")` -> exactly 1 coupon, amount 10; one mail in Mails, and the chatter note says "10% coupon created". A different code, or 2 coupons: **STOP W**, developer.
219a. **Review Alerts vs Notify on New Order, and the fallback.**
    - **Separation (no extra action):** with Review Alerts (you) and Notify on New Order (others) disjoint, the new-order notes of A-E pinged only Notify on New Order (211b) and the refused coupon of B pinged only Review Alerts (219). Both as expected = pass; write both in the ticket.
    - **Fallback to Notify on New Order when Review Alerts is empty** (shell; everything rolled back, nothing kept):
    ```python
    from markupsafe import Markup
    env.cr.rollback()
    env.cr.execute("SELECT now() at time zone 'UTC'"); t = str(env.cr.fetchone()[0])   # this transaction's time
    o = SO.browse(<B odoo id>)
    b.write({"review_alert_user_ids": [(5, 0, 0)]})    # Review Alerts empty, this transaction only
    print(sorted(b._review_alert_users().ids))         # -> the active internal Notify on New Order ids
    o._salla_review_notify(Markup("<p>Salla review reward: W TEST fallback (rolled back)</p>"))
    w_pinged(o.id, 1)                                  # -> Review Alerts hit False | Notify-only hit True
    b._review_alert_gave_up(["W-FAKE-1"], testing=True)   # the give-up digest, no commit
    w_digests(t)                                       # -> one line per Notify on New Order user, never <UID_ME>
    b.write({"notify_user_ids": [(5, 0, 0)]})          # both lists empty
    b._review_alert_gave_up(["W-FAKE-1"], testing=True)   # -> WARNING "no Review Alerts / Notify on New Order users, nobody alerted about 1 review(s) that gave up"
    env.cr.rollback(); b.invalidate_recordset(); print(sorted(b.review_alert_user_ids.ids), sorted(b.notify_user_ids.ids))
    ```
    Expected as in the comments (the WARNING is in the shell output or the build log); the last line prints `[<UID_ME>]` and the Notify on New Order ids of 210b (nothing was kept). `w_pinged(<B odoo id>, 1)` afterwards does not show the W TEST note. Any difference: **STOP W**, developer.
220. **Lost answer adopted, never duplicated (order C, confirmed).** Uses the spike coupon `WKREV9VEM0` (Salla id 1274737822, created by API on 2026-11-30, linked to no order).
    - Check first: `w_coupons("WKREV9VEM0")` -> 1 coupon; `SO.search_count([("salla_review_coupon_code", "=", "WKREV9VEM0")])` -> `0`. Otherwise use another coupon that exists in Salla and no Odoo order holds, and write which.
    - Review Rewards **off**. Customer account > order C > review the product. `w_reviews()` -> **C1**. (The webhook is ignored: no row.)
    - Simulate "POST sent, answer lost":
    ```python
    o = SO.search([("salla_order_id", "=", "<C id>"), ("salla_backend_id", "=", BID)])
    o.write({"salla_review_coupon_code": "WKREV9VEM0", "salla_review_coupon_attempted": True,
             "salla_review_coupon_state": "pending"})
    env.cr.commit()
    ```
    - Review Rewards **on**, then `b._enqueue_review("<C1>", "manual"); env.cr.commit()` and **run**. Expected: `w_queue("<C1>")` **Done** "coupon found in Salla (earlier answer lost)" (a second row from the poll for C1, if any, is merged); `w_order("<C id>")` coupon `created`, code `WKREV9VEM0`, salla_coupon_id `1274737822`, pct = the coupon's real amount; chatter note "... coupon found in Salla ..."; one mail; `w_coupons("WKREV9VEM0")` still **1**, and no new coupon in the dashboard.
    - **Limit of this test:** the demo has only a handful of coupons, so the keyword search cannot show it ignores other coupons whose code merely contains the keyword; that exact-match rule is covered only by the standalone tests (`test_coupon_result_and_find`). For the record, write down how many coupons `w_coupons("WK")` returns (all WK codes = keyword is a substring search).
220b. **Resend of a coupon stored but never sent (order C).** Simulates a crash after the coupon was committed. Each case sets the stored time; the resend window is "stored more than 5 minutes and less than 7 days ago, never sent":
    ```python
    o = SO.search([("salla_order_id", "=", "<C id>"), ("salla_backend_id", "=", BID)])
    def w_unsent(minutes):
        o._salla_review_write({"salla_review_coupon_sent_at": False,
                               "salla_review_coupon_created_at": fields.Datetime.now() - timedelta(minutes=minutes)})
        env.cr.commit()
    ```
    - `w_unsent(1)`, `w_run()`: nothing sent (too recent, the sending may still be running): `w_order("<C id>")["sent"]` empty, no new mail.
    - `w_unsent(10)`, `w_run()`: sent **once**: sent set, one new mail in Mails, a new chatter note "Salla review reward: <pct>% coupon (Salla id 1274737822, valid until DD/MM/YYYY, single use) re-sent: the first sending did not complete." with "E-mail: queued (Salla Review: coupon code)." (and the WhatsApp line); `w_coupons("WKREV9VEM0")` still 1 (no new coupon), no queue row changes. `w_run()` again: no further mail, no further note.
    - `w_unsent(8 * 24 * 60)`, `w_run()`: nothing sent (older than 7 days: left to a human); sent stays empty.
    - Tidy: `o._salla_review_write({"salla_review_coupon_sent_at": fields.Datetime.now()}); env.cr.commit()`.

### W.4 Channels, cancelled order, lock, access

221. **WhatsApp (order D, confirmed; only if an approved Sale Order WhatsApp template with body free-text {{1}} and {{2}} exists in staging).** Set it as **Coupon WhatsApp**, Save. Review Rewards on. Customer account > order D > review the product. Expected after the run: coupon `created` (as in 213a-214) and the chatter note has "WhatsApp: sent (...)" or "WhatsApp: failed (...)" (neutralized staging account: expected), plus "E-mail: queued". Coupon and mail are there either way. A template with a {{3}} body free text, a header/button free text, or not on Sale Order can no longer be chosen (refused on Save, 211c); the send-time "WhatsApp: skipped, template ..." lines only cover a template whose variables were edited after it was chosen, and are not tested here. A template that is chosen but not approved yet -> "WhatsApp: skipped, template ... is not an approved Sale Order template." (optional, if one exists). No such template: skip, write so (Mafer creates and submits them to Meta by hand), and use D in 222a. Afterwards empty **Coupon WhatsApp** again.
222. **Customer without e-mail (order E).** Review Rewards on. Customer account > order E > review the product (the Salla customer is the same; the Odoo order points to `W TEST no email`). Expected after the run: `w_order("<E id>")` coupon `created`; chatter note "E-mail: skipped, the customer has no e-mail." and "WhatsApp: skipped, ..." (no template, or no usable phone); nothing for E in Mails.
222a. **Cancelled order (optional; order D when 221 was skipped).** Cancel order D in Odoo **before** reviewing it (Cancel, and in the cancel dialog choose the button that does not send an e-mail; nothing was shipped from Odoo). Then review D from the customer account. Expected after the run: row **Done** "order cancelled: no reward"; no coupon, no mail.
223. **Never two runs at once (advisory lock).** Shell (a second database connection holds the run's lock):
    ```python
    from odoo.addons.salla_connector.models.salla_review import REVIEW_RUN_LOCK_KEY
    cr2 = env.registry.cursor()
    cr2.execute("SELECT pg_try_advisory_lock(%s)", (REVIEW_RUN_LOCK_KEY,)); print(cr2.fetchone())
    ```
    Prints `(True,)`. Now Settings > Technical > Scheduled Actions > "Salla: Review Rewards" > **Run Manually**. Expected: returns at once; build log `Salla review rewards: another run holds the lock, retrying in 5 min` and **no** `review rewards ->` line from that click; no queue row or order changes; the scheduled action has a trigger about 5 minutes ahead (Settings > Technical > Scheduled Actions Triggers, if the menu is there; skip if not). Then release it:
    ```python
    cr2.execute("SELECT pg_advisory_unlock(%s)", (REVIEW_RUN_LOCK_KEY,)); print(cr2.fetchone()); cr2.close()
    ```
    Prints `(True,)`. Run Manually again: no "another run holds the lock" line this time. (Closing the shell also releases the lock.) Optional: click Run Manually in two browser tabs at the same moment; the second either shows Odoo's "This cron task is currently being executed" error or logs the lock line. Two runs side by side with no such line: **STOP W**, developer.
    - Not observable in the UI, for the record: the run commits right after it takes the lock, so it starts from a fresh snapshot and never re-acts on what the run that held the lock just finished. Indirect evidence across this section: no review ever got a second coupon or a second coupon e-mail (216a, 219, 220, 220b); if one did, write which steps ran close together.
223a. **Access (only with users that already exist; never create one).**
    - As a sales manager who is **not** administrator: the backend form has no **Review Rewards** page (so no **Review Alerts** field and no **Queue Past Reviews** button) and no **Run Review Rewards Now** button; the order's **Salla review** group is visible and read-only; the Salla Review Queue opens and **Retry** works on a Failed row.
    - As a salesman (not manager): the queue is readable, Retry is not shown.
    - Shell, `<UID>` = the id of an existing internal user who is not administrator:
    ```python
    from odoo.exceptions import AccessError
    for label, call in [
            ("write review field", lambda: SO.with_user(<UID>).browse(<A odoo id>).write({"salla_review_coupon_state": False})),
            ("cron over RPC", lambda: env["salla.backend"].with_user(<UID>)._cron_salla_review_rewards()),
            ("run button", lambda: b.with_user(<UID>).action_run_review_rewards()),
            ("queue past reviews button", lambda: b.with_user(<UID>).action_queue_past_reviews()),
            ("read Review Alerts", lambda: b.with_user(<UID>).read(["review_alert_user_ids"]))]:
        try:
            call(); print(label, "ALLOWED: STOP W")
        except AccessError:
            print(label, "refused")
    env.cr.rollback()
    ```
    Expected: five `refused`, and `w_param()` afterwards -> `None`/`False` (the refused click left no request). No such user at hand: skip, write so.
224. **Redemption.** Use the code of 214 at the demo storefront checkout: expected -10 % and a second use refused. The checkout does not load while the demo is in maintenance mode (CLAUDE.md §14), and dashboard orders do **not** consume `usage_limit`, so do not test it from the dashboard. If still blocked: write so; it is checked with the first real redemption in production (coupon statistics).

### W.5 Clean-up and record

224a. **Clean-up.**
    - **Live test coupons in the demo dashboard** (Marketing > Coupons): delete any coupon of a refused or failed test still active there, above all a **150 %** one (219, or left by an earlier pass) and any duplicate created by 220a. `w_coupons("WK")` lists the WK codes: keep only those of orders A-H (and `WKREV9VEM0`) or delete them too if nobody needs them; write down what was deleted.
    - Salla Review Queue: delete Pending rows left by this section that would otherwise give up in 7 days (one with no order sends the Review Alerts users an OdooBot message; one whose order is still a quotation posts an alert note on that order that pings them), and any Failed row left (e.g. R0 if 218a's row was not deleted): remove the "To Do" filter, select them, Action > Delete. A deleted row makes its review "never seen" again: a later Queue Past Reviews (with Rewards From before it) would queue it once more.
    - Backend: **Rewards From** = `<RF_211>` (if not already), **Invoice Confirmed Orders**, **Notify on New Order** and **Review Alerts** as written down in 210b, **Coupon WhatsApp** empty, **Coupon %** 10.
    - No backfill request left: `w_param()` -> `None`/`False`; otherwise `P.set_param(KEY, False); env.cr.commit()` (left set, it would run as soon as someone turns Review Rewards on again, 218b).
225. **Switch it off and record.** Backend id 1: **Review Rewards OFF**, **Log Full Webhook Payloads OFF**, Save (the staging DB persists across builds: left on, the next build would keep creating coupons in the demo). `b.invalidate_recordset(); print(b.review_reward_active, b.log_payloads)` -> `False False`; `w_param()` -> `None`/`False`. Ticket: the steps passed / failed / not run; order names and internal Salla ids of A-H; review ids; the `review.added` key names of 212 and where the review id was; the 211c counts per case (and any case not covered); queue results of 213-222a, including the 213a and 218a give-ups (note pinged / OdooBot message received: yes/no); coupon codes and Salla ids; the 220a output; the 219 Salla text (or "Salla accepted 150") and whether the first Retry kept 150 %; the `w_coupons("WK")` count of 220; who was pinged in 211b (new orders), 213a, 218a, 219 and the 219a fallback (user ids only: Review Alerts hit / Notify-only hit); the 218b log lines of both clicks (`queued N new + R re-opened of M`), the notification time vs the Rewards From field (local time: yes/no), A2's backfill row, the stale-request, second-press-during-a-run (WARNING yes/no, param kept, second backfill line) and trigger (`0 1 0`) outputs, and "200-page cap not covered"; 218c-218e: F1, G1, H1 ids, each log line (`0 new + 1 re-opened`, then `0 new + 0 re-opened`; `review poll queued 0 new + 1 re-opened` for H1), the old and new row ids with their event, the final Results, codes of F and H, and whether the optional real-cron variant of 218e was run; what 224a deleted. No customer names, phones or e-mails.


## X. Guest customer id shared by unregistered buyers (17.0.5.2.3)

Bug seen in production: Salla puts the **same** `customer.id` (`187661634`) on the orders of every
guest (unregistered) buyer, while name, mobile and e-mail are each buyer's own. The importer looked
for a contact by that id first, so different buyers were attached to the first guest's contact.
Now: an id listed in the backend's new **Guest Customer IDs** field is ignored (the buyer is matched
by mobile, then e-mail, else a new contact is created) and is never saved on a contact. Safety net:
a contact found by any Salla id is reused only if its phone/mobile or e-mail matches the order's.

Everything here runs in the **Odoo shell** (odoo.sh > branch `mainTest` > current build > **Shell**
tab > type `odoo-bin shell`): a Python prompt connected to the staging database. Every step only
creates **fabricated test contacts** (`X TEST ...`, `+96650000000N`, `x-test-N@example.com`) and
step 233 **rolls back** (undoes) all of it: nothing stays in the database. No Odoo user is created.
Do not type `env.cr.commit()` anywhere in this section. Print ids and True/False only.

226. **Build and field.** Build green; `salla_connector` upgraded to **17.0.5.2.3** (Apps > Salla Connector > Upgrade if the build did not do it). `python3 salla_connector/tests/test_mapping.py` ended `all passed` before the push. As administrator, open the Salla backend form: the **Orders** group shows **Guest Customer IDs** = `187661634` (after "Orders Synced Until"). Shell:
    ```python
    for b in env["salla.backend"].search([]): print(b.id, repr(b.guest_customer_ids))
    ```
    Expected: every backend prints `'187661634'` (backends that existed before the upgrade too). `False` on an existing backend: **STOP X**, developer.
227. **Helpers (paste once).** `_salla_partner(backend, buyer)` is the method the importer calls to choose or create the customer of an order; `buyer` below is a hand-made dict with the same keys the importer builds from a Salla order.
    ```python
    SO, P = env["sale.order"], env["res.partner"].with_context(active_test=False)
    b = env["salla.backend"].browse(1)
    GUEST_ID = "187661634"
    shared_guest = env.ref("salla_connector.partner_salla_guest")
    def buyer(ref, n, phone=True, email=True):
        return {"ref": ref, "name": "X TEST Buyer %s" % n,
                "phone": "+96650000000%s" % n if phone else "",
                "phone_state": "ok" if phone else "missing",
                "email": "x-test-%s@example.com" % n if email else "",
                "city": "", "address": {}, "address_missing": False,
                "receiver_phone": "", "receiver_email": ""}
    # The fabricated numbers/e-mails must not belong to any contact already in staging.
    print("clash:", [n for n in range(1, 10)
                     if SO._salla_match_ids(b, phone="+96650000000%s" % n)
                     or SO._salla_match_ids(b, email="x-test-%s@example.com" % n)])
    holders = P.search([("salla_customer_id", "=", GUEST_ID)])
    print("contacts already holding the guest id:", len(holders))
    ```
    Expected: `clash: []` (otherwise use other digits, e.g. `+96650000001N`, and adapt the steps). The holder count is informative (the copy of production has at least the first guest's contact): write the number down.
228. **Two guests, same guest id, different phones.**
    ```python
    p1, s1, n1 = SO._salla_partner(b, buyer(GUEST_ID, 1))
    p2, s2, n2 = SO._salla_partner(b, buyer(GUEST_ID, 2))
    print(p1.id != p2.id, bool(p1.salla_customer_id), bool(p2.salla_customer_id),
          p1 in holders, p2 in holders, p1 == shared_guest, p2 == shared_guest,
          p1.phone == "+966500000001", p2.phone == "+966500000002", n1, n2)
    ```
    Expected: `True False False False False False False True True [] []`: two different new contacts, neither with a Salla customer id, neither the contact that already holds the guest id, neither the shared "Salla Guest Customer".
229. **Same guest buys again.**
    ```python
    before = P.search_count([("name", "=like", "X TEST Buyer %")])
    p1b, _s, n1b = SO._salla_partner(b, buyer(GUEST_ID, 1))
    p1c, _s, _n = SO._salla_partner(b, buyer(GUEST_ID, 1, phone=False))   # e-mail only
    print(p1b == p1, p1c == p1, bool(p1.salla_customer_id),
          P.search_count([("name", "=like", "X TEST Buyer %")]) == before, n1b)
    ```
    Expected: `True True False True []`: reused by mobile, then by e-mail; still no Salla id written; no extra contact.
230. **Safety net: a real (non-guest) id arriving with someone else's phone and e-mail.** `990000001` is a made-up id that is **not** in Guest Customer IDs.
    ```python
    seeded = P.create({"name": "X TEST Seeded", "salla_customer_id": "990000001",
                       "phone": "+966500000008", "mobile": "+966500000008",
                       "email": "x-test-8@example.com", "company_id": b.company_id.id})
    p9, _s, n9 = SO._salla_partner(b, buyer("990000001", 9))
    print(p9 != seeded, bool(p9.salla_customer_id), [k for k, t in n9])
    for k, t in n9: print(t)
    p8, _s, n8 = SO._salla_partner(b, buyer("990000001", 8))                       # her own phone
    p8b, _s, _n = SO._salla_partner(b, buyer("990000001", 7, email=False) | {"email": "x-test-8@example.com"})  # new phone, same e-mail
    print(p8 == seeded, p8b == seeded, n8, seeded.phone == "+966500000008")
    ```
    Expected: first line `True False ['note']`, then the note text: *Salla: customer id 990000001 came with a different phone and e-mail than contact X TEST Seeded (id ...), so that contact was not reused. If Salla shares this id between buyers, add it to Guest Customer IDs on the Salla backend.* Last line `True True [] True`: the real customer is still reused by id with her own phone, or with a changed phone but the same e-mail, and her phone is not overwritten. `p9 == seeded` (`False` on the first value): **STOP X**, developer.
231. **Guest with nothing else.**
    ```python
    pg, _s, ng = SO._salla_partner(b, buyer(GUEST_ID, 0, phone=False, email=False))
    print(pg == shared_guest, bool(shared_guest.phone or shared_guest.mobile or shared_guest.email))
    ```
    Expected: `True False`: only the guest id -> the shared "Salla Guest Customer", which still has no phone/e-mail.
231a. **A contact holding the guest id, whose buyer registers later.** Like the first guest's contact in production today. `555000555` is a made-up registered id.
    ```python
    print("555000555 in use:", P.search_count([("salla_customer_id", "=", "555000555")]))
    holder = P.create({"name": "X TEST Holder", "salla_customer_id": GUEST_ID,
                       "phone": "+966500000006", "mobile": "+966500000006",
                       "email": "x-test-6@example.com", "company_id": b.company_id.id})
    ph1, _s, _n = SO._salla_partner(b, buyer(GUEST_ID, 6))         # guest order, her phone
    print(ph1 == holder, holder.salla_customer_id == GUEST_ID)
    ph2, _s, nh2 = SO._salla_partner(b, buyer("555000555", 6))     # she registered
    print(ph2 == holder, holder.salla_customer_id, nh2)
    ```
    Expected: `555000555 in use: 0` (otherwise pick another made-up id), then `True True` (the guest order reuses her by phone and writes nothing about ids), then `True 555000555 []` (the guest id is replaced by her real id). `holder.salla_customer_id` still `187661634` on the last line: **STOP X**, developer.
232. **Edit the list (optional).** Add a second made-up id to the field and check it is honoured, still inside the same shell session:
    ```python
    b.guest_customer_ids = "187661634, 990000001"
    p9b, _s, n9b = SO._salla_partner(b, buyer("990000001", 9))
    print(p9b == p9, bool(p9b.salla_customer_id), n9b)
    ```
    Expected: `True False []`: `990000001` is now a guest id, so buyer 9 is matched by mobile to the contact of 230 without any note.
233. **Roll back and check nothing stayed.**
    ```python
    env.cr.rollback(); env.invalidate_all()
    print(P.search_count([("name", "=like", "X TEST %")]),
          P.search_count([("email", "=like", "x-test-%@example.com")]),
          repr(env["salla.backend"].browse(1).guest_customer_ids))
    ```
    Expected: `0 0 '187661634'`. Anything else: an earlier command committed; delete the `X TEST` contacts by hand (Contacts > search "X TEST" > Action > Delete, or Archive if Delete is refused) and set the field back to `187661634`.
234. **Record.** Ticket: the True/False lines of 226-233 (including 231a), the holder count of 227, and whether 232 was run. No customer names, phones or e-mails (the fabricated ones above are fine).

## Y. Address changed after the import (17.0.5.3.0 + wayakit_customization 1.0.57)

Why: Ops type the Aramex waybill **by hand from the order's delivery address in Odoo** (Salla
cannot print it). In production the customer often finishes the address about 35 seconds after
Salla's first message (`order.created`), when Odoo has already imported the order. The complete
address then arrives in a second message (`order.updated`, a *webhook*: Salla calling Odoo). Before
this version Odoo only read the status from that second message and kept the incomplete address.

What changed, in plain words:
- Odoo now applies an address that arrives after the import. It stores a **fingerprint** of the
  last address Salla sent (a hash, a code computed from the address, not the address itself). The
  same address sent again changes nothing, so a correction typed by hand in Odoo is only replaced
  when the customer really changes the address in Salla.
- An address with no street or no city never replaces a fuller one. A field Salla leaves empty
  (district, postal code, short code) keeps Odoo's value. An invalid short code is skipped with a note.
- **Not shipped** yet (the delivery, *WH/OUT*, is not validated): if no other order uses the
  delivery contact, it is corrected **in place**. If other orders use it (a repeat customer), it is
  left alone and the order and its open delivery move to a **delivery address** (a child contact
  of type "Delivery Address" under the customer): an exact match is reused, otherwise a new one is
  created.
- **Already shipped**: the order and its delivery are not changed (they record where the package
  went). The new address is saved as a delivery address for the next order, and Ops always get an
  **activity** (a To-Do in their Odoo inbox).
- Every change leaves an internal note on the order (old -> new). Ops also get an activity when the
  order is confirmed and the change arrives more than 15 minutes after the import, because the
  waybill may already exist.
- An order imported while Salla had **no address yet** is marked as such (fingerprint `none`), so the
  first real address is applied in full, even for a repeat customer whose contact holds an older
  address. Before this fix it was treated like an old order and ignored.
- When the import reuses a contact whose address differs from Salla's (for example an older short
  code next to the same street), an internal note on the order shows "Odoo X, Salla Y".
- If the customer moves (new street or city) and Salla sends no short code, Odoo keeps the old
  code on the contact it corrects in place, and Ops get an activity at once, even within the 15
  minutes: that code belongs to the old building.
- Round 3: a **new or reused delivery address** (repeat customer, or an order already shipped) only
  holds what Salla sent. The old short code, postal code and district are NOT copied to it (the
  next order would reuse that address and the package would go to the old building). The note says
  "Salla sent no ... the previous one was not copied ... get it from the customer", and the
  incomplete-address safety net (below) alerts Ops 30 minutes after the import.
- Round 3: an order imported before this version whose contact has a street but no short code is
  only filled when Salla's street and city are the same place. If Salla sends ANOTHER street or
  city, nothing is written: a note "Odoo X, Salla Y" and an Ops activity (quotation or confirmed
  order) ask Ops which one is right. Only the same street, city and code is a silent baseline.
- Round 3: an order imported while Salla had no address, whose delivery contact Ops then typed by
  hand, follows the same rule: Salla sending an address later never overwrites what Ops typed.
- Round 3: a short code the customer sends over WhatsApp about an order also leaves an internal
  note on that order naming the address that received it.
- A company contact, or a contact with colleagues under it, is never edited in place (Odoo would
  copy the new address to the colleagues): the order moves to a delivery address instead.
- Safety net in the "Salla: Reconcile Orders" job: a confirmed Salla order 30 minutes to 14 days old,
  not shipped, not pickup, whose delivery address has no street or no short code gets ONE activity
  for Ops ("send the customer Salla's address update link").
- wayakit_customization 1.0.57: the order's **National Address Short Code** field now shows the
  code of the order's **delivery address** (empty when the delivery address has none: never the
  customer's code, which may be another building), and a code the customer sends over WhatsApp about an order is saved on that order's
  delivery address.

Everything below runs in the **Odoo shell** (odoo.sh > branch `mainTest` > current build > **Shell**
tab > type `odoo-bin shell`): a Python prompt connected to the staging database. It creates only
**fabricated test records** (`X TEST ...` contacts with no phone or e-mail, orders `X-TEST-Y-N`, a
test backend and product). It never calls Salla and creates no Odoo user (the activities go to the
existing administrator; the test contacts have no phone or e-mail, so no WhatsApp or e-mail can
go out). Step 252 **rolls back** (undoes) everything: nothing stays in the
database. Do not type `env.cr.commit()` anywhere in this section. Paste the steps in order, in
the same shell session. The prints are True/False, outcomes and fake test values only.
Outcome words returned by the method: `updated` = corrected in place, `moved` = order moved to
another delivery address, `shipped` = already shipped (saved for the future + activity),
`unchanged` = same address as last time, `incomplete` = ignored (no street or city), `baseline` /
`same` = only the fingerprint was stored.

All of 236-252 (and 251a-251c, round 3) were dry-run by the tester on a local Odoo 17 (throwaway
database), and the expected outputs below are what they printed. Staging can still differ (copy of production data,
real configuration), so run them all.

235. **Build and versions.** Build green. Apps: **Salla Connector 17.0.5.3.0** and **wayakit_cutomization 1.0.57** (Upgrade them if the build did not). Before the push: `python3 salla_connector/tests/test_mapping.py` ended `all passed`. Shell:
    ```python
    f = env["sale.order"]._fields
    print([n in f for n in ("salla_ship_to_fingerprint", "salla_delivery_method", "salla_address_alerted")],
          f["x_national_short_code"].store, bool(f["x_national_short_code"].compute))
    ```
    Expected: `[True, True, True] False True`. Anything else: **STOP Y**, developer.
236. **Helpers (paste once).** Creates a test backend (`bt`), a test product, and small functions: `st()` builds the address Salla would send (all values fake), `order()` creates and confirms a fabricated order as if imported with the old address, `age()` makes an order look N minutes old, `ship()` validates its delivery.
    ```python
    from datetime import timedelta
    from unittest.mock import patch
    from odoo import fields
    from odoo.addons.salla_connector.models import mapping
    SO, P = env["sale.order"], env["res.partner"]
    sa, admin = env.ref("base.sa"), env.ref("base.user_admin")
    company = env["res.company"].browse(1)
    HAS_CODE = "x_national_short_code" in P._fields
    bt = env["salla.backend"].create({
        "name": "X TEST address backend", "company_id": company.id, "import_orders": True,
        "ops_alert_user_ids": [(6, 0, admin.ids)], "notify_user_ids": [(6, 0, admin.ids)]})
    prod = env["product.product"].create({"name": "X TEST Product", "type": "consu",
                                          "list_price": 10.0, "taxes_id": [(5, 0, 0)]})
    WARN = env.ref("mail.mail_activity_data_warning")
    seq = [0]
    def st(**over):
        d = {"name": "X TEST Receiver", "city": "NewCity", "district": "New District",
             "address_line": "77 New Test Road", "postal_code": "22222",
             "short_address": "XTST1234", "phone": "+966500000099"}
        d.update(over)
        return {k: v for k, v in d.items() if v is not None}
    def fp(s):
        return mapping.address_fingerprint(mapping.buyer(mapping.with_ship_to({}, s))["address"])
    OLD = st(address_line="1 Old Test St", city="OldCity", district=None, postal_code="11111",
             short_address=None)
    def buyer_p(n, **kw):
        vals = {"name": "X TEST Y Buyer %s" % n, "country_id": sa.id, "company_id": company.id,
                "street": "1 Old Test St", "city": "OldCity", "zip": "11111"}
        vals.update(kw)
        return P.create(vals)
    def order(partner, ship=None, imported=OLD, confirm=True, method="shipping"):
        seq[0] += 1
        so = SO.with_company(company).create({
            "partner_id": partner.id, "partner_invoice_id": partner.id,
            "partner_shipping_id": (ship or partner).id, "company_id": company.id,
            "salla_backend_id": bt.id, "salla_order_id": "X-TEST-Y-%s" % seq[0],
            "salla_delivery_method": method or False,
            "salla_ship_to_fingerprint": fp(imported) if imported else False,
            "order_line": [(0, 0, {"product_id": prod.id, "product_uom_qty": 3,
                                   "price_unit": 10.0, "discount": 10.0})]})
        if confirm:
            so.action_confirm()
        return so
    def age(so, minutes):
        env.cr.execute("UPDATE sale_order SET create_date = now() at time zone 'UTC' - interval '%s minutes' WHERE id = %s", (minutes, so.id))
        so.invalidate_recordset(["create_date"])
    def acts(rec):
        return env["mail.activity"].search([("res_model", "=", rec._name), ("res_id", "=", rec.id)])
    def ship(so):
        pk = so._salla_out_pickings()
        for m in pk.move_ids:
            m.quantity = m.product_uom_qty
            m.picked = True
        pk.button_validate()
        return pk
    print("ready", bt.id, HAS_CODE, bool(prod))
    ```
    Expected: `ready <id> True True`. `HAS_CODE` must be `True` (the short code field exists); `False`: **STOP Y**.
237. **(a) Not shipped, contact used only by this order -> corrected in place.**
    ```python
    p1 = buyer_p(1)
    o1 = order(p1); age(o1, 3); pk1 = o1._salla_out_pickings()
    print(o1._salla_apply_ship_to(st()), o1.partner_shipping_id == p1,
          (p1.street, p1.city, p1.street2, p1.zip), p1.x_national_short_code if HAS_CODE else "-",
          pk1.partner_id == p1, o1.salla_ship_to_fingerprint == fp(st()), len(acts(o1)))
    print(o1.message_ids[:1].body)
    ```
    Expected first line: `updated True ('77 New Test Road', 'NewCity', 'New District', '22222') XTST1234 True True 0`: same contact, now with the new street, district, city, postal code and short code; the delivery (WH/OUT) still points to it; fingerprint stored; **no** activity (only 3 minutes after the import). Second line: the internal note listing old -> new, plus "Receiver name / phone in Salla ... (not changed in Odoo)".
238. **(b) Repeat customer: the contact is used by another order -> moved to a delivery address.**
    ```python
    p2 = buyer_p(2)
    other = order(p2)
    o2 = order(p2); pk2 = o2._salla_out_pickings()
    fpos, total = o2.fiscal_position_id, o2.amount_total
    print(o2._salla_apply_ship_to(st()), o2.partner_shipping_id != p2,
          o2.partner_shipping_id.parent_id == p2, o2.partner_shipping_id.type,
          (o2.partner_shipping_id.street, o2.partner_shipping_id.city), o2.partner_shipping_id.phone,
          (p2.street, p2.city), other.partner_shipping_id == p2,
          pk2.partner_id == o2.partner_shipping_id, o2.partner_id == p2,
          o2.fiscal_position_id == fpos, o2.amount_total == total,
          len(acts(pk2).filtered(lambda a: a.activity_type_id == WARN)))
    ```
    Expected: `moved True True delivery ('77 New Test Road', 'NewCity') +966500000099 ('1 Old Test St', 'OldCity') True True True True True 0`. In words: the order now ships to a new "Delivery Address" under the customer, carrying the receiver's (fake) phone; the customer's own address and the other order are untouched; the open delivery points to the new address; same customer, same fiscal position and total; the last `0` = no leftover "You should probably update the partner" warning on the delivery. A number other than `0` there: report it (cosmetic, not a STOP).
239. **(c) A hand correction survives; an emptier address is ignored.**
    ```python
    p1.street = "77 New Test Road, gate 3"          # Ops fixes it by hand
    print(o1._salla_apply_ship_to(st()), o1._salla_apply_ship_to(st(city=" newcity ")),
          p1.street)
    print(o1._salla_apply_ship_to(st(address_line=None)), o1._salla_apply_ship_to(st(city=None)),
          p1.street, p1.city)
    ```
    Expected: `unchanged unchanged 77 New Test Road, gate 3` (Salla re-sending the same address, even typed differently, never overwrites Ops' fix) and `incomplete incomplete 77 New Test Road, gate 3 NewCity` (no street, or no city -> ignored). Any `updated` here: **STOP Y**, developer.
240. **(d) Invalid short code from Salla -> no crash, Odoo's code kept, note.**
    ```python
    p3 = buyer_p(3, x_national_short_code="ABCD1234") if HAS_CODE else buyer_p(3)
    o3 = order(p3)
    print(o3._salla_apply_ship_to(st(short_address="AB-12")), p3.street,
          p3.x_national_short_code if HAS_CODE else "-", len(acts(o3)))
    print(o3.message_ids[:1].body)
    ```
    Expected: `updated 77 New Test Road ABCD1234 1` and a note containing `"AB-12". It was not saved. The previous code was kept: check that it belongs to the new address.` The `1` is an Ops activity: the old code was kept next to a NEW street, so Ops must check it (even right after the import). The note must NOT also say "Salla sent no National short code". An error (ValidationError) instead: **STOP Y**, developer.
241. **(e) Already shipped -> nothing changes on the order; delivery address saved; activity.**
    ```python
    p4 = buyer_p(4)
    o4 = order(p4); pk4 = ship(o4); age(o4, 2)
    print(pk4.state, o4._salla_apply_ship_to(st()), o4.partner_shipping_id == p4,
          pk4.partner_id == p4, (p4.street, p4.city),
          [(c.street, c.city) for c in p4.child_ids], acts(o4).mapped("summary"),
          acts(o4).user_id == admin)
    print(o4._salla_apply_ship_to(st()), len(acts(o4)))
    ```
    Expected: `done shipped True True ('1 Old Test St', 'OldCity') [('77 New Test Road', 'NewCity')] ['Salla: address changed after shipping'] True`, then `unchanged 1` (the same address again creates nothing more). If the delivery does not reach `done`, the test product did not validate: write down what `pk4.state` printed and skip to 242.
242. **(f) 15-minute rule for the Ops activity.**
    ```python
    res = []
    for minutes, confirm in ((5, True), (20, True), (120, False)):
        p = buyer_p("W%s" % minutes)
        o = order(p, confirm=confirm); age(o, minutes)
        res.append((minutes, o.state, o._salla_apply_ship_to(st()), len(acts(o))))
    print(res)
    ```
    Expected: `[(5, 'sale', 'updated', 0), (20, 'sale', 'updated', 1), (120, 'draft', 'updated', 0)]`: no activity 5 minutes after the import, one after 20 minutes, none for a quotation.
243. **(g) Orders imported before this version (no fingerprint): only fill, and only on the same street + city.**
    ```python
    p5 = buyer_p(5, street="5 Hand Typed St", city="HandCity", zip=False)
    o5 = order(p5, imported=None)
    print(o5._salla_apply_ship_to(st()), (p5.street, p5.city, p5.zip),
          p5.x_national_short_code if HAS_CODE else "-", len(acts(o5)), acts(o5).summary)
    p5b = buyer_p("5b", street="77 new test road", city="NEWCITY", zip=False)
    o5b = order(p5b, imported=None)
    print(o5b._salla_apply_ship_to(st()), (p5b.street, p5b.city, p5b.zip),
          p5b.x_national_short_code if HAS_CODE else "-")
    p6 = buyer_p(6, x_national_short_code="QRST5678") if HAS_CODE else buyer_p(6)
    o6 = order(p6, imported=None)
    print(o6._salla_apply_ship_to(st()), (p6.street, p6.city), bool(o6.salla_ship_to_fingerprint))
    ```
    Expected (changed in round 3), three lines:
    - `differs ('5 Hand Typed St', 'HandCity', False) False 1 Salla: delivery address differs`: Salla's street is ANOTHER one, so nothing is written (no postal code, no short code next to the hand-typed street) and Ops get one activity listing "Odoo X, Salla Y". `updated` here: **STOP Y**, developer.
    - `updated ('77 new test road', 'NEWCITY', '22222') XTST1234`: same street and city (typed differently): Odoo's text stays, only the empty postal code and short code are filled.
    - `differs ('1 Old Test St', 'OldCity') True`: a complete contact at ANOTHER place is not touched; the fingerprint is stored and Ops get one "Salla: delivery address differs" activity (only the same street, city and code would be a silent `baseline`, see test `test_09b` in the module). `baseline` here: **STOP Y**, developer.
244. **(h) Safety net for incomplete addresses (runs only on the test backend `bt`, real orders are not looked at).**
    ```python
    mk = lambda n, **kw: order(buyer_p(n, **kw), imported=None)
    a_nocode, a_nostreet, a_unknown = mk("S1"), mk("S2", street=False), order(buyer_p("S3"), imported=None, method=None)
    a_new, a_pickup, a_quote = mk("S4"), order(buyer_p("S5"), imported=None, method="pickup"), order(buyer_p("S6"), imported=None, confirm=False)
    a_shipped = mk("S7"); ship(a_shipped)
    for o in (a_nocode, a_nostreet, a_unknown, a_pickup, a_quote, a_shipped):
        age(o, 45)
    age(a_new, 10)
    SOc = SO.with_company(company)
    print(SOc._salla_alert_incomplete_addresses(bt), SOc._salla_alert_incomplete_addresses(bt))
    print([len(acts(o)) for o in (a_nocode, a_nostreet, a_unknown)],
          [len(acts(o)) for o in (a_new, a_pickup, a_quote, a_shipped)])
    print(acts(a_nocode).note)
    ```
    Expected: `3 0` (three orders alerted, and nobody a second time), `[1, 1, 1] [0, 0, 0, 0]` (alerted: no short code, no street, unknown delivery method; not alerted: imported 10 minutes ago, pickup, quotation, shipped), then the activity text.
245. **(i) Through the order queue, like a real `order.updated`.** The queue is the list of webhooks waiting to be processed (Sales > Configuration > Salla > Order Queue). The call to Salla's API is replaced by a fake answer (`patch`), so nothing leaves Odoo.
    ```python
    p7 = buyer_p(7, street=False)
    o7 = order(p7, imported=st(address_line=None, short_address=None))
    bt._enqueue_order(o7.salla_order_id, "order.updated", st())
    detail = {"id": o7.salla_order_id, "reference_id": "7000001", "status": {"slug": "in_progress"}}
    with patch.object(type(bt), "_fetch_order", return_value=detail):
        print(bt._process_order_queue(), p7.street, o7.salla_status,
              env["salla.order.queue"].search_count([("backend_id", "=", bt.id)]))
    ```
    Expected: `{'known': 1} 77 New Test Road in_progress 0`: the address was applied, the status refreshed, and the queue row (which holds the address) deleted.
246. **(j) wayakit_customization: the order shows the DELIVERY address's short code.**
    ```python
    c = buyer_p(8, x_national_short_code="AAAA1111")
    d1 = P.create({"name": "X TEST Y Receiver", "type": "delivery", "parent_id": c.id,
                   "street": "9 Test St", "x_national_short_code": "BBBB2222"})
    d2 = P.create({"name": "X TEST Y Receiver 2", "type": "delivery", "parent_id": c.id,
                   "street": "10 Test St"})
    oa, ob = order(c, ship=d1, confirm=False), order(c, ship=d2, confirm=False)
    print(oa.x_national_short_code, ob.x_national_short_code)
    print(SO.search([("x_national_short_code", "=", "BBBB2222"), ("id", "in", (oa | ob).ids)]) == oa,
          not SO.search([("x_national_short_code", "=", "AAAA1111"), ("id", "in", (oa | ob).ids)]))
    oa.x_national_short_code = "cccc3333"
    print(d1.x_national_short_code, c.x_national_short_code,
          env["whatsapp.message"]._wayakit_short_code_target(oa, c) == d1)
    ```
    Expected: `BBBB2222 False` (the delivery address's own code; EMPTY when the delivery address has none, never the customer's: that code is another building and would end up on the Aramex waybill), `True True` (searching/filtering by the field follows the same rule: the customer's code does not find `ob`), then `CCCC3333 AAAA1111 True` (editing the field on the order writes the delivery address, uppercased, never the customer; a WhatsApp code about that order goes to the delivery address too).
247. **(k) Order imported while Salla had NO address yet, repeat customer.** Salla's first message (`order.created`) can arrive before the customer typed the address. The import now stores the marker `none` instead of leaving the fingerprint empty (empty = order imported before 17.0.5.3.0, only filled). `o9b` is the same situation with an empty fingerprint, for comparison.
    ```python
    print(mapping.import_fingerprint({}))
    p9 = buyer_p(9, x_national_short_code="QRST5678")
    order(p9)                                   # an earlier order: p9 is used by another order
    o9 = order(p9, imported=None); o9.salla_ship_to_fingerprint = mapping.NO_ADDRESS_FINGERPRINT
    o9b = order(p9, imported=None)              # old order, empty fingerprint
    d9 = o9._salla_apply_ship_to(st())
    print(d9, o9.partner_shipping_id.parent_id == p9, o9.partner_shipping_id.street,
          o9.partner_shipping_id.x_national_short_code, (p9.street, p9.x_national_short_code))
    print(o9b._salla_apply_ship_to(st()), o9b.partner_shipping_id == p9)
    ```
    Expected: `none`, then `moved True 77 New Test Road XTST1234 ('1 Old Test St', 'QRST5678')` (the full new address is used, on a new delivery address, and the customer's own contact keeps its old address because another order uses it), then `differs True` (the old order keeps its contact and Ops get a "differs" activity, because Odoo has another complete address there). `baseline` on the second line of `o9`: **STOP Y**, developer.
248. **(l) Import note when Odoo kept a different short code.** At import Odoo only fills EMPTY fields of a contact it reuses. Here the contact has the same street as Salla's but another short code, so Odoo keeps its own and leaves a note.
    ```python
    p10 = buyer_p(10, street="77 New Test Road", street2="New District", city="NewCity",
                  zip="22222", x_national_short_code="QRST5678")
    o10 = order(p10, imported=st())
    o10._salla_note_address_conflicts(mapping.buyer(mapping.with_ship_to({}, st()))["address"])
    print(p10.x_national_short_code, o10.message_ids[:1].body)
    ```
    Expected: `QRST5678` and a note "Salla: the delivery address Odoo already had for this customer was kept, and it differs from the one Salla sent. Check which is right before shipping ..." with ONE line `National short code: Odoo QRST5678, Salla XTST1234` (street, city, district and postal code are equal, so not listed).
249. **(m) Customer moved, Salla sent no short code: activity at once.**
    ```python
    p11 = buyer_p(11, x_national_short_code="ABCD1234")
    o11 = order(p11); age(o11, 3)
    print(o11._salla_apply_ship_to(st(short_address=None)), p11.street, p11.x_national_short_code,
          len(acts(o11)), acts(o11).summary)
    ```
    Expected: `updated 77 New Test Road ABCD1234 1 Salla: delivery address changed`. Only 3 minutes after the import, but the kept code belongs to the old building, so Ops get the activity now. `0` activities: **STOP Y**, developer.
250. **(n) Company contact, or a contact with colleagues under it: never edited in place.** In Odoo, an address typed on a company (or on a person with colleagues under them) is copied to the colleagues.
    ```python
    co = buyer_p(12, is_company=True)
    oc = order(co)
    pp = buyer_p(13)
    col = P.create({"name": "X TEST Y Colleague", "type": "contact", "parent_id": pp.id})
    op = order(pp)
    print(oc._salla_apply_ship_to(st()), co.street, oc.partner_shipping_id.street)
    print(op._salla_apply_ship_to(st()), pp.street, col.street, op.partner_shipping_id.street)
    ```
    Expected: `moved 1 Old Test St 77 New Test Road` and `moved 1 Old Test St 1 Old Test St 77 New Test Road`: company, person and colleague keep their address; the orders ship to a new delivery address. `updated` on either line: **STOP Y**, developer.
251. **(o) wayakit_customization: the order form no longer copies the customer's code onto a delivery address without one** (bug found locally in round 1, fixed). `Form` simulates the order form in the shell: same fields, same save.
    ```python
    from odoo.tests import Form
    c2 = buyer_p(14, x_national_short_code="AAAA1111")
    dn = P.create({"name": "X TEST Y Receiver 3", "type": "delivery", "parent_id": c2.id,
                   "street": "11 Test St"})
    dy = P.create({"name": "X TEST Y Receiver 4", "type": "delivery", "parent_id": c2.id,
                   "street": "12 Test St", "x_national_short_code": "BBBB2222"})
    of = order(c2, ship=dy, confirm=False)
    if "x_studio_channel" in of._fields:   # Studio field the form requires (staging/prod)
        of.x_studio_channel = "B2C"
    with Form(of) as f:
        f.partner_shipping_id = dn
    print(dn.x_national_short_code, c2.x_national_short_code, of.x_national_short_code)
    with Form(of) as f:
        f.x_national_short_code = "dddd4444"
    print(dn.x_national_short_code, c2.x_national_short_code, dy.x_national_short_code)
    ```
    Expected: `False AAAA1111 False` (the delivery address without a code stays without one, and the order shows it EMPTY, not the customer's code) then `DDDD4444 AAAA1111 BBBB2222` (a code typed on the order is saved on its delivery address only). `AAAA1111` as the first value: the bug is back, **STOP Y**, developer.
251a. **(p) Round 3: a NEW delivery address never inherits the old short code.** A repeat customer (contact used by another order) with a home address and code switches to an office address and Salla sends no short code, postal code or district. Then the same for an order already shipped.
    ```python
    p15 = buyer_p(15, street2="Old District", x_national_short_code="QRST5678")
    order(p15)                                  # an earlier order: p15 is shared
    o15 = order(p15); age(o15, 3)
    office = st(address_line="9 Office Test Tower", district=None, postal_code=None, short_address=None)
    d15 = o15._salla_apply_ship_to(office); c15 = o15.partner_shipping_id
    print(d15, c15.parent_id == p15, (c15.street, c15.city), c15.x_national_short_code, c15.zip,
          c15.street2, (p15.street, p15.x_national_short_code), len(acts(o15)))
    print("was not copied" in o15.message_ids[:1].body, "previous value was kept" in o15.message_ids[:1].body)
    age(o15, 45)
    print(SO.with_company(company)._salla_alert_incomplete_addresses(bt), acts(o15).summary)
    p16 = buyer_p(16, x_national_short_code="QRST5678")
    o16 = order(p16); pk16 = ship(o16); age(o16, 2)
    print(pk16.state, o16._salla_apply_ship_to(office), o16.partner_shipping_id == p16,
          [(c.street, c.x_national_short_code, c.zip) for c in p16.child_ids], len(acts(o16)))
    ```
    Expected, four lines:
    - `moved True ('9 Office Test Tower', 'NewCity') False False False ('1 Old Test St', 'QRST5678') 0`: the new delivery address has NO short code, postal code or district (the home ones were not copied); the customer keeps the home address and code; no activity yet (3 minutes after the import). `QRST5678` in the 4th value: **STOP Y**, developer (the blocker of round 3 is back).
    - `True False`: the note says the previous code "was not copied" (and not "was kept").
    - `1 Salla: incomplete delivery address`: 45 minutes later the safety net alerts Ops once for the missing code.
    - `done shipped True [('9 Office Test Tower', False, False)] 1`: shipped order untouched, the address saved for the next order also without the old code, one activity.
251b. **(q) Round 3: order imported with NO address, then typed by hand by Ops: Salla does not overwrite it.** `age(..., 20)` makes the import 20 minutes old, so the hand edit comes after it (as in real life).
    ```python
    p17 = buyer_p(17, street=False, city=False)
    o17 = order(p17, imported=None); o17.salla_ship_to_fingerprint = mapping.NO_ADDRESS_FINGERPRINT
    age(o17, 20)
    p17.write({"street": "5 Hand Typed St", "city": "HandCity", "x_national_short_code": "QRST5678"})
    print(o17._salla_apply_ship_to(st()), (p17.street, p17.city, p17.x_national_short_code), len(acts(o17)))
    p18 = buyer_p(18, street=False, city=False)
    o18 = order(p18, imported=None); o18.salla_ship_to_fingerprint = mapping.NO_ADDRESS_FINGERPRINT
    age(o18, 20)
    p18.write({"street": "5 Hand Typed St", "city": "HandCity"})
    print(o18._salla_apply_ship_to(st()), (p18.street, p18.city, p18.x_national_short_code), len(acts(o18)), acts(o18).summary)
    p19 = buyer_p(19, x_national_short_code="QRST5678")
    o19 = order(p19, imported=None); o19.salla_ship_to_fingerprint = mapping.NO_ADDRESS_FINGERPRINT
    print(o19._salla_apply_ship_to(st()), (p19.street, p19.x_national_short_code))
    ```
    Expected:
    - `differs ('5 Hand Typed St', 'HandCity', 'QRST5678') 1`: Ops' complete hand address stays, and because Salla points to ANOTHER place Ops get one activity to check which is right. `baseline` or `updated` here: **STOP Y**, developer.
    - `differs ('5 Hand Typed St', 'HandCity', False) 1 Salla: delivery address differs`: hand street without a code and Salla points elsewhere: nothing written, Ops asked which is right.
    - `updated ('77 New Test Road', 'XTST1234')`: control. Nobody edited the contact after the import, so Salla's address is applied as before. `baseline` here: **STOP Y**, developer.
251c. **(r) wayakit_customization: WhatsApp short code leaves a note on the order.** Calls the same two functions the WhatsApp capture uses (no WhatsApp message is created or sent).
    ```python
    c3 = buyer_p(20, x_national_short_code="AAAA1111")
    d3 = P.create({"name": "X TEST Y Receiver 5", "type": "delivery", "parent_id": c3.id,
                   "street": "13 Test St"})
    og = order(c3, ship=d3, confirm=False)
    W = env["whatsapp.message"]
    tgt = W._wayakit_short_code_target(og, c3)
    tgt.x_national_short_code = "EEEE5555"
    W._wayakit_note_short_code_on_order(og, tgt, "EEEE5555")
    print(tgt == d3, d3.x_national_short_code, c3.x_national_short_code, og.x_national_short_code)
    print(og.message_ids[:1].body, og.message_ids[:1].subtype_id == env.ref("mail.mt_note"))
    ```
    Expected: `True EEEE5555 AAAA1111 EEEE5555` (the code goes to the order's delivery address, never to the customer) and the note `National Address short code EEEE5555 received via WhatsApp and saved on the delivery address X TEST Y Buyer 20, X TEST Y Receiver 5. If the customer meant another order, correct both addresses.` followed by `True` (internal note, not e-mailed).
252. **Roll back and check nothing stayed.**
    ```python
    env.cr.rollback(); env.invalidate_all()
    print(env["res.partner"].with_context(active_test=False).search_count([("name", "=like", "X TEST%")]),
          env["sale.order"].search_count([("salla_order_id", "=like", "X-TEST-Y-%")]),
          env["salla.backend"].with_context(active_test=False).search_count([("name", "=like", "X TEST%")]))
    ```
    Expected: `0 0 0`. Anything else: an earlier command committed. Archive the `X TEST` contacts/backend and cancel the `X-TEST-Y-*` orders by hand, and tell the developer.
253. **UI look (read only, do not save anything).** Open a real Salla order whose delivery address is a separate contact (Delivery Address field different from Customer). The **National Address Short Code** field is now right after **Delivery Address** and shows the code of the Delivery Address (open that contact to compare). If that delivery address has no code, the field is **empty** (it never shows the customer's code, which may be another building). Close without saving. (The round-1 bug, the form saving the customer's code onto the delivery address, is checked in step 251.)
254. **Record.** Ticket: the printed lines of 235-252 (including 251a-251c) (they contain only fake values) and anything different from the expected output. No real customer names, phones, addresses or codes.
255. **After production go-live (read only).** In the odoo.sh production log, look for `delivery address updated`, `delivery address moved` or `delivery address shipped` lines (order ids only), and on those orders check the internal note. For the next orders imported with an incomplete address, check that the Ops activity "Salla: incomplete delivery address" appears once, 30-60 minutes after the import.

## Z. Order attribution (UTM) and abandoned carts (17.0.5.4.0)

What changed, in plain words:
- **Attribution.** When Odoo imports a Salla order it now keeps where the buyer came from, as Salla
  recorded it: the **source** (`store`, `buy_now`, ...), the **UTM** tags of the link the buyer clicked
  (*utm_source* = who sent the visit, e.g. `meta`; *utm_medium* = `paid`; *utm_campaign* = the ad
  campaign name; *utm_term* = the ad set; *utm_content* = the ad) and the **device** (`mobile`,
  `desktop`). They are written once, at import, on the order's **Other Info** tab (group **Salla
  attribution**), and also on Odoo's own **Campaign / Source / Medium** fields, so the Sales reports
  can group by campaign. The buyer's IP address and browser are **never** stored. If the UTM part
  fails, the order is imported anyway, without UTM.
- **Fill old orders.** An admin-only action, **"Salla: Fill Order Attribution"** (Action menu of the
  sale order list), asks Salla once per old Salla order without attribution and fills it.
- **Abandoned carts.** A new scheduled action, **"Salla: Sync Abandoned Carts"** (every 2 hours), reads
  the store's abandoned carts into **Sales > Orders > Salla Abandoned Carts** (amounts, coupon,
  city, lines with product and SKU; **Salla Abandoned Cart Products** next to it lists the lines).
  The menus are for "User: All Documents" and above (a salesman who sees only his own documents does not get them); each user only sees the carts of the
  companies selected in the company switcher (KSA and Mexico stay separate).
  The backend form has a **Sync Abandoned Carts Now** button that does the same at once. It stores **no** customer name, phone, e-mail or checkout link, and it never
  creates contacts: the Customer field is filled only when the Salla customer already is a contact.
  A cart that disappears from Salla's list becomes **Gone** (only when the whole list was read). If
  that customer placed a Salla order between the cart's creation and 1 hour after it went away, the
  cart shows that order as **Recovered Order** (guests cannot be linked; accepted).

**The demo store's checkout is in maintenance (2026-12).** While it is, no storefront order can be
placed, so the UTM part (259-260) cannot be checked on staging: the order is created from the Salla
dashboard instead (261) and the UTM check moves to production (272). Write "259-260 not run: demo
checkout in maintenance" in the ticket rather than skipping silently.

Everything runs on the **demo store `461067869`** and the KSA company (id 1). Shell steps are read-only
or roll back. **No Odoo user is created** anywhere in this section. Never quote a real customer, phone,
e-mail, IP or checkout link in the ticket; campaign names and counts are fine.

Before pushing: `python3 salla_connector/tests/test_mapping.py` and
`python3 salla_connector/tests/test_attribution_carts.py` both end in `all passed`.

256. **FIRST, before anything else: archive the new cart cron on staging.** odoo.sh switches staging crons off when it neutralizes the database, but a cron **created by a module upgrade** after that is created **active**, so "Salla: Sync Abandoned Carts" may run (every 2 hours) before you reach 257. The code has a guard (257a: on a neutralized database it only calls stores listed in a system parameter, and the parameter does not exist yet, so a run now only logs `skipped`), but archive the cron anyway. As admin, right after the upgrade: Settings > Technical > Scheduled Actions > search `Salla: Sync Abandoned Carts` > open it > Action > **Archive** (or untick Active and save). Then search the log for `abandoned carts`: only `skipped, the database is neutralized ...` lines (or none) are fine; an `abandoned carts -> N listed ...` line before 257a: **STOP Z**, write down its counts, developer (the guard did not hold). Every cart sync in this section is then started by hand: **Run Manually** works on an archived scheduled action (Odoo 17 shows the button by type, not by Active), or the backend button.
256a. **Build and upgrade.** Build green; Apps > Salla Connector shows **17.0.5.4.0** (press **Upgrade** if the build did not). No ERROR in the build log for `salla_connector`. As admin:
    - Settings > Technical > Scheduled Actions: **"Salla: Sync Abandoned Carts"** exists (xmlid `salla_connector.ir_cron_salla_abandoned_carts`), active, every **2 hours**, model *Salla Abandoned Cart*, code `model._cron_sync_abandoned_carts()`.
    - Sales > Orders > list view > select one order > **Action**: **"Salla: Fill Order Attribution"** is listed. (Do not click it yet: step 263.)
    - Menus **Sales > Orders > Salla Abandoned Carts** (list, form, pivot, graph) and **Salla Abandoned Cart Products** (pivot by SKU, list) open (empty is fine before 264). Cart search: filters Open, Gone, Recovered, Reminder Sent, Known Customer, date filter Cart Created; group by Salla Status / State / City / Cart Created. Products search: filters Open Carts, Gone Carts, **SKU Not in Odoo**.
    - Sales > Orders search: filter **Salla With Campaign** and group-bys Campaign / UTM Source / UTM Medium / Salla Ad (UTM Content) exist.
    - The demo backend form shows the button **Sync Abandoned Carts Now** (sales managers only, hidden when Import Orders is off; not clicked yet).
    - The cart cron stays **archived** on staging (step 256): that is why 264 uses **Run Manually**. Never re-activate it on staging.
257. **Which backends would the new code touch (shell, read only).** The cart cron reads every **active** backend with **Import Orders** on that holds a token; the fill action asks Salla about old orders of any backend.
    ```python
    SO = env["sale.order"]
    for b in env["salla.backend"].with_context(active_test=False).search([]):
        print(b.id, b.store_id == "461067869", b.import_orders, b.active,
              SO.search_count([("salla_backend_id", "=", b.id)]),
              SO.search_count([("salla_backend_id", "=", b.id), ("salla_order_id", "!=", False),
                               ("salla_source", "in", (False, ""))]))
    ```
    Also, still read only: `print(env["ir.config_parameter"].sudo().get_param("database.is_neutralized"))`. It must print a truthy value (e.g. `True`) on staging. `None`/`False`: this database is not neutralized (staging crons, mails and tokens are live): **STOP Z** and ask the lead.
    Expected for the loop: one line per backend: `id, is-demo, import_orders, active, Salla orders, orders without attribution`. Write all of them down. Normally only the demo backend (`True` in the 2nd value) shows `import_orders` **True**. Another active backend with Import Orders on (e.g. the real-store backend of S.11) is tolerated **only if 257a shows it `skipped`**; otherwise it would call the **real store's API from staging** with staging's copy of its tokens (Salla refresh tokens are single-use, CLAUDE.md §4). Note: the staging backend that points to the demo store may hold the orders copied from production (its Store ID was changed to the demo in §14 of the module doc); their Salla ids do not exist in the demo store (see 263).
257a. **Neutralized-database guard (the parameter is set by hand on staging only; never in prod).** On a neutralized database the cart sync (cron and button) and the attribution fill only call stores listed in the system parameter `salla_connector.neutralized_store_ids`; missing or empty = no store at all.
    1. Shell, read only: `print(repr(env["ir.config_parameter"].sudo().get_param("salla_connector.neutralized_store_ids")))` -> `None` (not created yet). If it already has a value, write it down and check it holds only `461067869`.
    2. **With the parameter missing**: Scheduled Actions > "Salla: Sync Abandoned Carts" > **Run Manually**. Expected log, INFO, one per active backend with Import Orders on and a token: `Salla backend <name>: skipped, the database is neutralized and its store is not listed in salla_connector.neutralized_store_ids`; **no** `abandoned carts ->` line, no `GET /carts/abandoned` / HTTP line; shell `print(env["salla.abandoned.cart"].search_count([]))` -> `0`. On the demo backend form, **Sync Abandoned Carts Now** -> an error dialog saying the same (store not listed in the parameter, database neutralized); nothing created. An `abandoned carts ->` line or a cart created: **STOP Z**, developer.
    3. **Set the parameter (staging only).** Settings > Technical > System Parameters > New: Key `salla_connector.neutralized_store_ids`, Value `461067869` (the demo store only). Save.
    4. Run Manually again. Expected: the demo backend logs `abandoned carts -> N listed, ...` (checked in 264); **every other** backend of 257 with Import Orders on still logs `skipped ...`. A non-demo backend without `skipped`: **STOP Z** at once, archive the cron and the parameter, developer.
    (Optional extra check, if the lead wants it: Value `999000111` (a made-up store), Run Manually -> the demo backend now logs `skipped`; set the value back to `461067869`.)
258. **Fields and model (shell, read only).**
    ```python
    SO = env["sale.order"]
    print([f for f in ("salla_source", "salla_utm_source", "salla_utm_medium", "salla_utm_campaign",
                       "salla_utm_term", "salla_utm_content", "salla_device",
                       "campaign_id", "source_id", "medium_id") if f not in SO._fields])
    PII = ("name", "mobile", "phone", "email", "checkout", "avatar", "url", "user_agent", "ip_addr")
    for m in ("salla.abandoned.cart", "salla.abandoned.cart.line"):
        print(m, sorted(f for f in env[m]._fields
                        if any(p in f for p in PII) and f != "display_name"))
    ```
    Expected: `[]` (every attribution field exists), then `salla.abandoned.cart []` and `salla.abandoned.cart.line ['name']` (the line's `name` is the product name). Any other field in those two lists, or one holding a customer name, mobile, e-mail, IP or checkout link: **STOP Z**, developer.
259. **New order WITH UTM (only if the demo checkout works).** In a private browser window open the demo storefront with this link (fake campaign values):
    `https://<demo-store-domain>/?utm_source=z-test-src&utm_medium=z-test-med&utm_campaign=z%20test%20campaign&utm_term=z-term-123&utm_content=z%20test%20ad`
    Buy **2 x P1 + 1 x P2** (never 1 unit only) and pay with the demo method used in earlier sections. Wait for the import (webhook, or Run Manually on "Salla: Reconcile Orders"). On the Odoo order > **Other Info**:
    - Group **Salla attribution**: Source `store`, UTM Source `z-test-src`, UTM Medium `z-test-med`, UTM Campaign `z test campaign`, UTM Term `z-term-123`, UTM Content `z test ad`, Device `mobile` or `desktop` (whichever you used).
    - Odoo's own **Campaign** `z test campaign`, **Source** `Salla` (always the channel since 17.0.5.4.1; `z-test-src` is only in UTM Source), **Medium** `z-test-med`.
    - No IP address or browser text anywhere on the form.
    Shell: `print(env["utm.campaign"].search_count([("name", "=", "z test campaign")]))` -> `1`.
    UTM fields empty although the link carried them: write down what Salla shows in the order's dashboard page (it may not keep UTM from the demo link) and tell the lead; it is checked again in prod (272).
260. **Second order, same campaign: no duplicate campaign.** Same link, **3 x P2**. Expected: same values as 259 on the new order; the shell count of 259 still prints `1` (the existing campaign, source and medium are reused).
261. **Order created from the Salla dashboard (works while the checkout is in maintenance).** In the demo store's dashboard create an order for an existing **demo** test customer with **2 x P1 + 2 x P2** and a non-zero coupon or discount if the dashboard allows. Expected: imported as usual (amount checks of the earlier sections still hold); **Salla Source** shows whatever Salla sends for dashboard orders, or `unknown` when Salla sends none (write it down; it is never empty after an import); UTM fields and Odoo's Campaign/Medium **empty**, Odoo's Source `Salla`; no ERROR or traceback in the log for this order. An import failure or a missing order here: **STOP Z**, developer (attribution must never block an import).
262. **Attribution is written once.** On the order of 261 (or 259), change the status in the Salla dashboard (e.g. to In progress). After the webhook is processed, the Salla attribution group shows exactly the same values as before (nothing blanked, nothing overwritten).
263. **Fill old orders (admin; after 257a).** The action works on ALL Salla orders without Salla Source, whatever is selected: each click fills up to **100** of them (one Salla API call each, newest first, at most 60 s per click), and also fills Campaign/Medium from the stored UTM text and Source `Salla` where those are empty (no API, so this part also touches the prod orders copied into staging; harmless). On staging it only calls the demo store (257a): orders of any other backend are never picked, only counted as **Skipped**. Shell, before: `print(env["sale.order"].search_count([("salla_order_id", "!=", False), ("salla_backend_id", "!=", False), ("salla_source", "in", (False, ""))]))`, write the number down (it is the sum of the last column of 257). Then as admin: Sales > Orders > list > select any order > Action > **Salla: Fill Order Attribution**. Expected:
    - A sticky notification **"Salla order attribution"**: `Filled from Salla: N (with UTM: M). Campaign/source/medium filled from the stored UTM: X. Not found in Salla: K. Failed, retried next click: F. Skipped (neutralized database, Salla refused the token, or time limit): S. Orders checked: C. Left: L.` No error dialog.
    - `Skipped` = **all** unfilled orders of non-demo backends (the sum of their last column in 257), on every click, plus orders left when the 60 s limit was reached. They are never picked, so the demo orders are reached even when thousands of copied prod orders sit above them.
    - Orders copied from production under the demo backend have Salla ids the demo store does not know. Expected: **Not found in Salla** (Source `unknown`; any permanent 4xx such as 404 or 422 counts here). If instead the log shows `Salla backend <name>: attribution backfill stopped (HTTP 401)` or `(HTTP 403)`, the demo store refused the token: that backend is stopped for this click and its orders count as **Failed** (never `unknown`). Check **Test Connection** on the demo backend: red = token problem, **STOP Z**, developer. Green = the demo store answers 403 for order ids it does not know, so these copied orders will block every click: write "263: blocked by HTTP 403 on foreign ids (Failed F, Left L)", stop clicking, tell the developer.
    - `Failed` above 0 without a `stopped (HTTP ...)` line: the odoo.sh log lines `Salla order <id>: attribution not read (<ErrorType>), retried on the next run` carry Odoo order ids only (temporary errors, retried next click). The same orders failing click after click with `Filled from Salla: 0`: write "263: batch blocked (Failed F, Left L unchanged)", stop clicking, tell the developer.
    - Open two of the filled demo orders: the Salla attribution group is filled (old demo orders usually show only Source and Device; Source `unknown` = Salla sent none or no longer has the order).
    - odoo.sh log line `Salla attribution backfill: C orders checked, N filled from Salla (M with UTM), X campaign/source/medium filled from the stored UTM, K unknown, F failed, S skipped, L left`: counts only (no customer names, phones, e-mails, IPs).
    - Click again until `Left` stops going down. On staging `Left` ends at the skipped (non-demo) orders plus any failed ones, not 0 (dev's example: 150 orders of a blocked backend + 5 demo orders -> demo 5 filled, `Skipped: 150`, `Left: 150`). Then one more click: `Filled from Salla: 0` and the orders of the previous bullets are unchanged (filled orders are never read again). A Campaign/Source/Medium someone set by hand on an old order is kept.
264. **Abandoned cart appears (cron).** If the demo storefront lets a logged-in **demo** customer add to cart: add **2 x P1 + 1 x P2**, then leave without paying (do not use a real person's account). If the storefront is unavailable, use whatever abandoned carts the demo dashboard already shows (Customers > Abandoned carts) and write down how many. Shell, before: `print(env["res.partner"].search_count([]))`. Then Scheduled Actions > **"Salla: Sync Abandoned Carts"** > **Run Manually** (runs as OdooBot). Expected:
    - odoo.sh log, INFO, counts only: `Salla backend <backend name>: abandoned carts -> N listed, N created, N updated, N reopened, N closed, N recovered, N failed` with `listed` = the dashboard's count, `created` = the same on this first run, `failed` 0, and **no** `(listing incomplete)` at the end. Only the demo backend gets this line; any other backend with Import Orders on logs `skipped ...` (257a).
    - Sales > Orders > Salla Abandoned Carts: one row per cart in the dashboard, State **Open**; the form title (**Salla Cart ID**) is the full 19-digit number (compare the last digits with the dashboard); **Salla Status** (`new`, `reminder_sent`, `not_updated`, `moved_to_store`, `sending_error`), **Reminder Status** and **Reminder Channel** (e.g. `email,mobile`) as the dashboard shows; **Cart Created** in your browser's time = the dashboard's time (Riyadh) when your browser is on Riyadh time.
    - Open the cart of this step: **2** lines, quantities **2** and **1**, **SKU** of P1 / P2, each line's **Product** = the Odoo product with that SKU (a SKU not in Odoo: Product empty, SKU and **Product Name (Salla)** still shown, and the line appears under **SKU Not in Odoo** in Salla Abandoned Cart Products), **Unit Price (excl. VAT)**, **VAT %** (15, or 0 if the dashboard shows 0) and line **Total** as in the dashboard. Cart **Subtotal**, **Salla Discount** and **Total** equal to the dashboard (the discount is stored as Salla sends it, even if it looks like 10 % of the total although Total = Subtotal). **Coupon** empty unless the cart had one.
    - **Customer** filled only if that demo customer is already an Odoo contact with the same Salla customer id (filter **Known Customer**); otherwise empty. **City** shown. **No** name, phone, e-mail or checkout link anywhere on the form.
    - Shell: the `res.partner` count is **unchanged** (no contact created).
    - **Salla Abandoned Cart Products** pivot (rows = SKU) shows Quantity 2 for P1 and 1 for P2 from this cart (plus other carts' lines).
265. **Re-run: no duplicates.** Press **Sync Abandoned Carts Now** on the demo backend (sales manager or admin). Notification: `N cart(s) listed: 0 new, N updated, 0 reopened, 0 gone (0 recovered), 0 failed.` Expected: same number of carts (no second row for the same Salla cart id), **Last Seen** updated, **First Seen** unchanged. Change the quantity of P2 to **3** in the storefront cart if possible and sync again: the cart's lines now show 2 and 3 (lines replaced, not added), Total updated.
266. **Gone.** In the demo storefront empty that cart (remove the items) or wait until Salla drops it from the list; sync again. Expected: notification `... N gone ...` (at least 1); the cart is **Gone** with **Gone At** set; filters **Open / Gone** show it in the right place; nothing deleted. If the same cart comes back in Salla's list later, the next sync shows it in `reopened` and it is **Open** again (its Recovered Order, if any, cleared).
267. **Recovered.** With a cart of a demo customer who IS an Odoo contact (Customer filled in 264), complete the purchase (or, with the checkout in maintenance, create a dashboard order for the same customer). After the order is imported, sync. Expected: notification `... (1 recovered) ...`; the cart is **Gone** and **Recovered Order** = that Salla order (filter **Recovered** shows it). The order must be dated between the cart's creation and 1 hour after Gone At; an earlier order of the same customer never counts. A cart without Customer is never linked to an order (accepted). If neither path is possible on the demo store, write "267 not run".
268. **Access rights, menus and companies, without creating users (shell, read only).** Uses users that already exist; nothing is written.
    ```python
    G = lambda x: env.ref("sales_team." + x)
    sm, al, mg = G("group_sale_salesman"), G("group_sale_salesman_all_leads"), G("group_sale_manager")
    U = env["res.users"]
    internal = [("share", "=", False), ("active", "=", True)]
    salesman = U.search(internal + [("groups_id", "in", sm.id), ("groups_id", "not in", al.id)], limit=1)
    all_docs = U.search(internal + [("groups_id", "in", al.id), ("groups_id", "not in", mg.id)], limit=1)
    manager = U.search(internal + [("groups_id", "in", mg.id), ("id", "!=", env.ref("base.user_admin").id)], limit=1)
    M = ("salla.abandoned.cart", "salla.abandoned.cart.line")
    menus = env.ref("salla_connector.menu_salla_abandoned_carts") | env.ref("salla_connector.menu_salla_abandoned_cart_lines")
    for label, u in (("salesman", salesman), ("all_docs", all_docs), ("manager", manager)):
        if not u:
            print(label, "no such user"); continue
        print(label, [(m, [env[m].with_user(u).check_access_rights(op, raise_exception=False)
                           for op in ("read", "write", "create", "unlink")]) for m in M],
              "menus visible:", set(menus.ids) <= set(env["ir.ui.menu"].with_user(u)._visible_menu_ids()))
    try:   # a sales manager (not superuser) must not be able to run the cron method
        env["salla.abandoned.cart"].with_user(manager or salesman)._cron_sync_abandoned_carts()
        print("cron callable: BAD")
    except Exception as e:
        print("cron refused:", type(e).__name__)
    env.cr.rollback()
    print(env.ref("salla_connector.action_salla_backfill_attribution").groups_id.mapped("full_name"))
    # company rules: carts are KSA (company 1); seen from another company only, none are visible
    for r in (env.ref("salla_connector.rule_salla_abandoned_cart_company"),
              env.ref("salla_connector.rule_salla_abandoned_cart_line_company")):
        print(r.model_id.model, r.active, r["global"], r.domain_force)
    C = env["salla.abandoned.cart"]
    print("cart companies:", sorted(set(C.sudo().search([]).mapped("company_id").ids)))
    other = env["res.company"].search([("id", "!=", 1)], limit=1)
    u = manager
    if u and other and other in u.company_ids:
        print("manager, KSA only:", C.with_user(u).with_company(1).with_context(allowed_company_ids=[1]).search_count([]),
              "| other company only:", C.with_user(u).with_company(other).with_context(allowed_company_ids=[other.id]).search_count([]),
              env["salla.abandoned.cart.line"].with_user(u).with_company(other).with_context(allowed_company_ids=[other.id]).search_count([]))
    else:
        print("company check: no manager with access to a second company")
    ```
    Expected:
    - `salesman [('salla.abandoned.cart', [False, False, False, False]), ('salla.abandoned.cart.line', [False, False, False, False])] menus visible: False`: a salesman who sees only his own documents has **no** access and **no** menu. Any `True` here: **STOP Z**, developer.
    - `all_docs [... [True, False, False, False] ...] menus visible: True`: "User: All Documents" reads the carts and **sees** both menus under Sales > Orders. `menus visible: False` here: **STOP Z**, developer (the menus do not reach the users they are for).
    - `manager [... [True, True, True, True] ...] menus visible: True`.
    - `no such user` on any line: write "268 not run for that role" (do **not** create one).
    - `cron refused: AccessError` (only the scheduler, as superuser, runs it) and `['Administration / Settings']` (the fill action is admin only).
    - Two rule lines, each `True True` (active, global) with a domain on `company_id in company_ids` (the line rule through `cart_id.company_id`).
    - `cart companies: [1]` (KSA only) after 264.
    - The company line: `manager, KSA only: N | other company only: 0 0` with `N` = the carts of 264. Anything above 0 for the other company: **STOP Z**, developer (KSA carts visible from Mexico). If no manager can switch to a second company, write the printed message instead.
    An "All Documents" user with write/create/unlink, or `cron callable: BAD`: **STOP Z**, developer.
269. **Incomplete read never closes carts.** Not reproducible by hand on staging (it needs Salla to fail in the middle of the list). Covered by `test_carts_to_close_incomplete_never_closes` in `tests/test_attribution_carts.py`. If the cron log ever shows one of these WARNINGs: `Salla backend <name>: /carts/abandoned listing not provably complete (N item(s) read, pagination total <total or None>); no cart closed`, `... stopped at the 30-page cap; listing incomplete, no cart closed`, `... page N has no data list; listing incomplete` (or the summary line ends with `(listing incomplete)`, or the button says `Listing incomplete: no cart was closed (see the server log).`), check that the run shows `0 closed` and no cart went **Gone** at that time. A line `abandoned cart <salla id> not stored (<ErrorType>)` or `not closed (<ErrorType>)` is a single cart that failed; `abandoned carts sync failed` (with a traceback) is the whole backend run: write down the error type for the developer. `N cart(s) without id skipped` means Salla sent carts without id (informative).
270. **Clean-up.** Nothing to roll back (no shell writes). Cancel the demo orders of 259-261 in the Salla demo dashboard if they are in the way of later tests; leave the abandoned carts (they are demo data).
271. **Record.** Ticket: the printed lines of 257, 257a (which backends were `skipped`), 258, 263 (counts, and whether a batch was blocked) and 268, the Source written down in 261, which of 259/260/263/267 were **not run** and why. Only fake/demo values and counts; no real customer data.
272. **After production go-live (read only, Odoo MCP points to prod).** After the next real Salla orders from Meta ads: count of Salla orders with Campaign set (`campaign_id != False`), a "sales by campaign" group-by, and count of **Open** abandoned carts (`salla.abandoned.cart`, `state = open`) and their `amount_total` sum, carts with `recovered_order_id` set. Open one recent Meta order and check UTM Campaign / Term / Content against the campaign name in Ads Manager (names only, no customer data). Running "Salla: Fill Order Attribution" in **prod** is Mafer's decision (it makes one Salla API call per old order, in batches of 100).
273. **Before running "Salla: Fill Order Attribution" in prod (read only, Odoo MCP).** Prod is not neutralized, so the guard of 257a does not apply there and every backend's orders are read; `salla_connector.neutralized_store_ids` must **not** exist in prod (check it read-only: `ir.config_parameter` with that key -> no record). The backfill writes up to 100 Salla orders per click (most of them confirmed). An automation that fires on *any* write of a sale order would run once per order (e.g. a WhatsApp or e-mail send to 100 real customers). Through the Odoo MCP, list `base.automation` records with model `sale.order`, `trigger` in (`on_write`, `on_create_or_write`) and **empty** `trigger_field_ids`; for each, note its name, `filter_domain` and action(s). If any could send a message or change data on a Salla order whose only change is the `salla_*` / Campaign / Source / Medium fields: **do not run** the backfill in prod until Mafer decides (narrow the rule's trigger fields by hand in the UI, or skip the backfill). No rules found: OK to run (Mafer's decision). Write the rule names (not customer data) in the ticket.

## AB. "Completed" in Salla issues the Aramex waybill (17.0.6.0.0)

What changed, in plain words:
- A **waybill** is the Aramex shipping label (it carries the tracking number). Until now Ops typed
  every waybill **by hand** in Aramex from the Odoo order. From this version Salla's own Aramex
  integration issues it: Salla does so when the order's status becomes **Completed**
  (تم التنفيذ, slug `completed`).
- Once the order's **tax invoice** is on Salla (uploaded by Odoo after ZATCA, the Saudi e-invoicing
  authority, accepted it; section R), Odoo sets the order to **Completed** in Salla, **without any
  message to the customer** (`send_status_sms` always false for Completed), but **not before** the order date + **Completed Delay (min)** (new field on the
  backend, tab where **Send Status SMS** is; default 60). The delay leaves time for an address the
  customer corrects right after ordering (section Y) to reach Odoo and Salla before the waybill exists.
- "Completed" now comes **before** "Shipped". Validating the delivery (**WH/OUT**, the outgoing
  delivery order in Odoo) still sets **Shipped** (with SMS when **Send Status SMS** is on). If the
  WH/OUT is validated before "Completed" went (inside the delay, or the invoice is not on Salla yet),
  Odoo sends **Completed then Shipped**, a few seconds apart, so the waybill always exists.
- **Ops Alerts** (the backend users who get To-Do activities) get, once per order: **"Salla: no
  Aramex waybill yet"** when an invoice problem stops the upload (no upload = no Completed = no
  waybill), and **"Salla: cancel the Aramex waybill"** when Salla cancels an order that was at
  Completed or later and nothing left the warehouse in Odoo.
- **Push Status to Salla** (button on the order) with nothing pending sends what is due: Shipped when
  every delivery is validated, else Completed only if the invoice is already on Salla (it never
  waits for the delay: Ops chose to send it now).
- **Completed From** (new backend field, admin only, UTC; filled with the moment of the upgrade):
  only orders whose **order date** (in Odoo: the confirmation time) is at or after it ever get the
  Completed step. Older orders get **Shipped only**, as before this version: Ops typed their
  waybill by hand, a second one from Salla would duplicate it. Moving it back in time would issue
  waybills for those orders, so only an admin can change it. **Empty = switched off:** no order
  gets Completed at all (Shipped only for everyone).
- **Address hold.** The waybill is made by Salla **from the address Salla holds**, not from Odoo's.
  So while the address **Salla** last sent for the order has no street or no valid national short
  code (new read-only order field **Salla Address Incomplete**, set at the import and on every
  `order.updated` that carries an address), Completed **waits**. It is re-checked every **30 min**
  inside Odoo (no call to Salla while it waits; not a failed attempt). Ops get the "incomplete
  delivery address" activity of section Y, which now also fires on this flag. Fixing the address
  only in Odoo does **not** release it: the customer must fix it in Salla. The button and the WH/OUT
  do not wait: validating the WH/OUT sends Completed then Shipped anyway (with Salla's address).
- **Pickup** orders (Salla delivery method `pickup`, any spelling) never get Completed: no waybill,
  Shipped only. The method now comes from the **webhook body** (`order.created` / `order.updated`,
  `data.delivery_method`), carried by the order queue row, because Salla's light order detail has
  none (prod 2026-12-03). It is stored at the import and also on an order Odoo already has; a later
  webhook without it never blanks it. Empty (webhook lost, order imported before this version) =
  treated as shipping.
- **Tracking number.** When an order webhook carries the shipment Salla created
  (`data.shipments[]`, or `data.order.shipments[]`), and only once a waybill can exist (Odoo pushed
  Completed, or Salla is at Completed or later), Odoo fills the order's Studio fields on the
  **Shipping details** tab: **Tracking number** (from `tracking_number` only; returns and cancelled
  shipments are ignored; the **last** valid entry wins, so a re-issued waybill replaces the old
  one), and, only for an Aramex courier and only when empty, **Shipping company** = ARAMEX and
  **Tracking URL**. Odoo remembers the last number it wrote itself (**Tracking Number Written by
  Odoo**, read only): the Tracking number field is only updated while it is empty or still shows
  that value. A number **typed by hand** by Ops is never overwritten: a chatter note shows Salla's
  number, once per Salla value. **Shipped** is never ticked by Odoo. A concurrent update on the
  same order makes the queue keep its rows and retry, so a number is not lost. The
  shipment field names come from Salla's docs and have not been seen in a real payload yet: every
  order webhook logs the shipment **key names** (never values) until they are confirmed (307).
- Orders whose invoice was uploaded **before** this version are never set to Completed by the
  scheduled job (only invoices with **Uploaded to Salla On** filled, a new field on the invoice's
  Salla tab, count), and Completed From keeps their WH/OUT to Shipped only.
- **SMS only on Shipped (17.0.6.2.1, Mafer 2026-12-07, after the real test S02922).** Only
  Shipped follows **Send Status SMS**. Completed never asks Salla for a customer message, and
  neither does the `under_review` -> `in_progress` move Odoo makes before the invoice upload
  (section R) nor any other status, whatever the flag says.
  - History: 17.0.6.1.0 briefly let Completed follow the flag. In S02922 Salla sent nothing at
    Completed anyway, neither a status SMS nor Aramex's.
  - The customer is told at **Shipped**, with the Aramex tracking number (AB.3).
  - When Completed and Shipped go together (295/296), the customer gets **one** SMS (Shipped).
- **Completed Delay (min)** cannot be negative (saving a negative value gives an error).

Before pushing: `python3 salla_connector/tests/test_mapping.py` and
`python3 salla_connector/tests/test_attribution_carts.py` both end in `all passed`.

### AB.1 Staging (demo store `461067869`, no Aramex)

The demo store has **no Aramex**: Completed only changes the status, no waybill is created. The demo
checkout is in maintenance (section Z), so orders are created **from the Salla demo dashboard** for an
existing demo test customer, always with **2 x P1 + 1 x P2** and a **non-zero coupon or discount**
when the dashboard allows (never 1 unit only). **No Odoo user is created** anywhere in this section.
Staging crons are switched off by the database neutralization: every run below is started by hand with
the shell helpers of sections Q (`push`, `picks`, `acts`, `run_push`) and R (`moves`, `run_inv`,
`salla_docs`), plus these:
```python
from odoo.addons.salla_connector.models.salla_backend import SallaBackend
def slug(salla_id):     # Salla's current status of the order (slug only)
    return mapping.order_status(b._fetch_order(salla_id) or {})
def run_queue():        # process queued webhooks now (status updates, cancellations)
    env.ref("salla_connector.ir_cron_salla_order_queue").method_direct_trigger()
    env.cr.commit()
_orig_request = SallaBackend._request
def spy_on():           # print every status POST (slug + send_status_sms), this shell only
    def _spy(self, method, path, *a, **kw):
        if method == "POST" and path.endswith("/status"):
            print("POST status", kw.get("payload"))
        return _orig_request(self, method, path, *a, **kw)
    SallaBackend._request = _spy
def spy_off():
    SallaBackend._request = _orig_request
def inv_up(salla_id):   # tax invoice upload fields
    return [(m.name, m.salla_upload_state, bool(m.salla_invoice_id), m.salla_uploaded_at)
            for m in so(salla_id).invoice_ids.filtered(lambda m: m.move_type == "out_invoice")]
```
`run_push()` with `spy_on()` prints the exact bodies Odoo sends to Salla. That is how the SMS flag
of each status is checked without texting anyone (Send Status SMS stays off in staging, so every
spy line below shows `'send_status_sms': False` unless the step turns it on).

288. **Build and upgrade.** Build green; Apps > Salla Connector shows **17.0.6.0.0** (press **Upgrade** if the build did not). No ERROR for `salla_connector` in the build log. The backend is still bound to the demo store (Store ID `461067869`, **Test Connection** green; if the build number changed, update the Webhook URL in the Partners Portal, without publishing, as in step 37). Backend form, group **Order Status to Salla**: **Send Status SMS** and **Completed Delay (min)** with help text; the existing backend shows **60**, and **Completed From** shows the upgrade time (your browser's time zone; stored in UTC). As admin, type `-5` in Completed Delay and save: an error, nothing saved (discard). As a sales manager who is **not** admin (existing user only), Completed From is read-only. Shell, right after the upgrade: `print(env["sale.order"].search_count([("salla_push_pending", "=", "completed")]), env["account.move"].search_count([("salla_uploaded_at", "!=", False)]))` -> `0 0` (no old order is waiting for Completed, no old invoice counts as uploaded by this version).
289. **First push run touches no old order.** `run_push()` once, then the same shell line as 288: still `0 0` (unless you already uploaded a new invoice), and the log shows no `status completed pushed` line. Any old order (copied from production) now pending or pushed `completed`: **STOP AB**, developer (that would be a second waybill in production).
290. **Configuration (staging only).** **Ops Alerts** = your own user only (never ghanimah or the Operations account on a staging DB). **Send Status SMS** = **off** (as in section Q). **Invoice Confirmed Orders** on, **Require ZATCA Acceptance Before Upload** off (as in section R, staging cannot get ZATCA acceptance). **Completed Delay (min)** = **10** (small enough to wait, large enough to see the "wait"; never test the delay only with 0). **Completed From**: keep the upgrade value (every order of this section is newer; write it down for 303).
291. **New order -> invoice uploaded -> In progress -> Completed after the delay.** Create a dashboard order (**2 x P1 + 1 x P2**, coupon/discount, a full delivery address with short code), note its Salla id as `ORDER_ID`. Import it (backend **Import Orders Now**, then `run_queue()` if needed): state sale, invoice posted. Right away: `run_inv()`, then:
    - `inv_up(ORDER_ID)`: `done`, `True`, a time (Uploaded to Salla On). `slug(ORDER_ID)` -> `in_progress` (Odoo moves `under_review` to `in_progress` before uploading, section R).
    - `push(ORDER_ID)`: `pending == "completed"`, `next_try` = the order date + 10 min (the order date is the confirmation time). If the upload ran after that, `next_try` is the upload time.
    - `spy_on(); run_push()` **before** `next_try`: nothing printed, `pending` still `completed`, `attempts == 0`, `slug` still `in_progress`.
    - After `next_try`: `run_push()` prints exactly one line `POST status {'slug': 'completed', 'send_status_sms': False}`. `push()`: `pushed == "completed"`, `pending` empty, `attempts == 0`. Chatter note: *Salla: order set to "completed" in Salla (no message to the customer), so Salla issues the Aramex waybill.* `slug(ORDER_ID)` -> `completed`; the demo dashboard shows Completed. No activity (`acts(ORDER_ID)` empty).
    - `run_queue()` (Salla's `order.status.updated` comes back): `salla_status == "completed"`, a second `run_push()` prints nothing, no new chatter note.
    - **Salla accepts `in_progress` -> `completed`** (201). A 4xx here: write the HTTP code and message, **STOP AB**, developer.
292. **Address after Completed (webhook payload).** Before 291's Completed push, as admin turn on **Log Full Webhook Payloads** on the backend (staging only) and note `so(ORDER_ID).salla_ship_to_fingerprint` (a hash, not the address). After Completed and `run_queue()`:
    - In the odoo.sh log, the `Salla webhook order.updated` / `order.status.updated` lines after the push: write down whether `data.shipments[]` is present, its `ship_to.type`, and whether it now carries `tracking_number`, `shipping_number`, `tracking_link` or similar keys (key names only, never values). On the demo there is no Aramex, so probably none: the real check is 307.
    - The fingerprint is **unchanged**, and the order has no new note "address changed" and no activity. A changed fingerprint (Salla re-sending a different `ship_to` at Completed) would rewrite the Odoo contact and alert Ops after the waybill exists: **STOP AB**, write which key differs (names only), developer.
    - Turn **Log Full Webhook Payloads** off again.
    - **Tracking fields (Studio, read only first).** Shell:
      ```python
      F = env["sale.order"]._fields
      for f in ("x_studio_tracking_number", "x_studio_shipping_company", "x_studio_tracking_url", "x_studio_shipped"):
          fld = F.get(f)
          print(f, fld and fld.type, fld.get_values(env) if fld and fld.type == "selection" else "")
      ```
      Expected: the four fields exist (the number a Char; company and URL selections listing `ARAMEX` and `https://www.aramex.com/us/en/track/shipments`). A missing field or key: write it down and tell the developer (the code then skips that field silently).
    - **Tracking from a webhook (simulated: the demo store has no Aramex).** Feed a fake number through the queue the way a real webhook arrives: `b._enqueue_order(ORDER_ID, "order.status.updated", None, "", {"tracking_number": "FAKE-TRK-0001", "courier": "aramex"}); env.cr.commit(); run_queue()`.
      - On an order **not yet** at Completed (no Completed pushed, Salla `in_progress`): nothing is written (tracking only after Completed).
      - On the order of 291 (Completed pushed): **Shipping details** tab: Tracking number `FAKE-TRK-0001`, Shipping company ARAMEX, Tracking URL the Aramex page, **Shipped** not ticked; chatter note *tracking number FAKE-TRK-0001 recorded from Salla's waybill*; shell `print(so(ORDER_ID).salla_tracking_number)` -> `FAKE-TRK-0001`. Feeding the same number again: nothing changes, no note.
      - **Re-issued waybill.** Feed `FAKE-TRK-0002` on the same order: the field becomes `FAKE-TRK-0002` with a note *changed from FAKE-TRK-0001 to FAKE-TRK-0002*.
      - **Hand-typed number is kept.** Type `FAKE-HAND-0001` in Tracking number by hand; feed `FAKE-TRK-0003`. Expected: Tracking number stays `FAKE-HAND-0001`, a chatter note *the waybill in Salla has tracking number FAKE-TRK-0003, Odoo has FAKE-HAND-0001 (typed by hand). Odoo's was kept*. Feed `FAKE-TRK-0003` again: no second note. Feed `FAKE-TRK-0004`: one new note. Clear the field by hand and feed `FAKE-TRK-0004` again: written.
      - Clear the fields by hand afterwards.
    - **Rules and templates on the tracking fields (read only).** Shell:
      ```python
      TF = ("x_studio_tracking_number", "x_studio_shipping_company", "x_studio_tracking_url")
      for a in env["base.automation"].with_context(active_test=False).search([("model_id.model", "=", "sale.order"), ("trigger", "in", ("on_write", "on_create_or_write"))]):
          tf = a.trigger_field_ids.mapped("name")
          if not tf or set(tf) & set(TF):
              print(a.id, a.name, a.active, a.trigger, tf, "| after:", a.filter_domain, [(s.name, s.state) for s in a.action_server_ids])
      for model in ("mail.template", "whatsapp.template"):
          if model in env:
              for t in env[model].with_context(active_test=False).search([]):
                  txt = " ".join(str(t[f] or "") for f in ("body_html", "subject", "body") if f in t._fields)
                  if any(f in txt for f in TF):
                      print(model, t.id, t.name)
      if "whatsapp.template.variable" in env:
          print(env["whatsapp.template.variable"].search([("field_name", "in", TF)]).mapped(lambda v: (v.wa_template_id.name, v.field_name)))
      ```
      Write down every rule and template printed: each would now run, or send, when Odoo writes a tracking number. Anything that sends a message to the customer: **STOP before production**, tell Mafer (rules and templates live in the production DB; she decides).
293. **WH/OUT validated -> Shipped.** On the order of 291 validate the WH/OUT by hand (done 2 and 1). `push()["pending"] == "shipped"`. `run_push()` prints exactly one line `POST status {'slug': 'shipped', 'send_status_sms': False}` (no second `completed`). `pushed == "shipped"`, `slug` -> `shipped`. **Salla accepts `completed` -> `shipped`** (201); a 4xx: **STOP AB**, developer. The **Push Status to Salla** button is gone.
294. **Only Shipped follows Send Status SMS (17.0.6.2.1).**
    - Turn **Send Status SMS** on, `spy_on()`, and repeat 291 + 293 on a new order.
    - The spy prints `completed ... False` (even with the flag on) and later `shipped ... True`.
    - The chatter of Completed says *(no message to the customer)*.
    - Optional, only if the demo customer's phone is your own: your phone gets Salla's SMS for **Shipped only**. Nothing arrives at Completed; write down anything that does arrive. If the phone is not yours, write "294 SMS part not run"; the bodies are covered by `test_status_sms_shipped_only` and `test_post_status_completed_never_carries_note`.
    - Turn the flag **off** again.
295. **WH/OUT validated before the delay ends -> Completed then Shipped.** Completed Delay = **30**. New order, import, `run_inv()` (uploaded, `pending == "completed"`, `next_try` about 30 min ahead). Validate the WH/OUT at once. `push()["pending"] == "shipped"`. `run_push()` prints **two** lines, in this order: `completed` with `send_status_sms: False` (always), then `shipped` with `send_status_sms` = the backend flag (off in staging: `False`). In production the customer gets one SMS, for Shipped. `pushed == "shipped"`, two chatter notes, `slug` -> `shipped`. **Salla accepts `completed` -> `shipped` seconds later** (both 201).
296. **WH/OUT validated before the invoice upload, Salla still `under_review` -> Completed then Shipped.** New order, import, and **do not** run `run_inv()` (or turn **Require ZATCA** on first so the upload holds). Check `slug(ORDER_ID) == "under_review"` (if the dashboard order arrives already `in_progress`, write it down: then this step only covers "invoice not uploaded"). Validate the WH/OUT, `run_push()`: two lines `completed` then `shipped`, both 201. **Salla accepts `under_review` -> `completed` directly.** A 4xx on `completed`: write the code and message, **STOP AB**, developer (a Shipped that cannot follow a refused Completed leaves the order without a waybill).
297. **Invoice upload blocked -> one Ops alert.** Turn **Require ZATCA Acceptance Before Upload** **on**. New order, import, `run_inv()`: the invoice upload holds (`inv_up` -> `pending`, Accounting gets **"Salla: upload on hold"**, section R step 151). `acts(ORDER_ID)`: one activity **"Salla: no Aramex waybill yet"** per Ops Alerts user, with the reason in the text; `push()["pending"]` empty. `run_inv()` twice more: still **one** Ops activity per user, no second note. Then turn **Require ZATCA** off, press **Upload Invoice to Salla** on the invoice, `run_inv()`: uploaded, `pending == "completed"` (the hold flag is reset, so a new failure would alert again). Mark the activity done. Variant, no ZATCA change needed: an order whose WH/OUT is already validated gets **no** "no Aramex waybill yet" activity (its Shipped push sends Completed first).
298. **Completed push fails -> alert says no waybill.** As in step 111: on an order with `pending == "completed"` and `next_try` passed, set Base URL to `https://api.salla.dev/admin/v2/fake-broken`, `run_push()`. Expected: one activity **"Salla: status push failed"** whose text says *Salla has not issued the Aramex waybill for it*; `pending` stays `completed`. Restore Base URL (Test Connection green), press **Push Status to Salla**: pushed `completed`.
299. **Cancel in Salla an order at Completed -> existing cancel flow + "cancel the Aramex waybill" once.** Order at `completed` (291 flow, WH/OUT **not** validated, invoice posted and uploaded). Cancel it in the demo dashboard (write down if Salla refuses to cancel from Completed). `run_queue()`. Expected: the section R behaviour (full credit note, order and open WH/OUT cancelled, Accounting To-Do for the refund) **plus** one activity **"Salla: cancel the Aramex waybill"** per Ops Alerts user. Replay the webhook or `run_queue()` again: still one. Variant: cancel an order already **shipped** (293): only the existing "already shipped" alert, **no** "cancel the Aramex waybill". Variant: cancel an order still at `in_progress` with Completed never pushed: no waybill alert.
300. **Push Status to Salla button.** (a) Order with `pending == "completed"` inside the delay (Completed Delay 30): press the button -> *Salla status set to "completed"* at once (the button does not wait). (b) Uploaded order, nothing pending, nothing pushed, WH/OUT open (clear the pending in the shell as in 114a: `so(ORDER_ID).write({"salla_push_pending": False}); env.cr.commit()`): button -> sends `completed`. (c) The same order after (b): button -> *Not pushed: not every delivery of this order is validated yet ... "completed" is sent once its tax invoice is on Salla.*, nothing sent. (d) Order whose invoice is **not** on Salla, WH/OUT open: button -> the same "Not pushed" message, nothing sent (the button never issues a waybill before the invoice). (e) An order with `pending == "completed"` and every delivery validated (normally the validation turns the pending into `shipped`; to simulate a lost mark: archive the push scheduled action as in 301, validate the WH/OUT, then `so(ORDER_ID).write({"salla_push_pending": "completed"}); env.cr.commit()`) -> one click on the button sends **Shipped**, with Completed first (spy: two lines). Set the scheduled action Active again. A salesman can press it; check with an existing salesman user only (no new users).
301. **Safety net for a lost Completed mark.** Archive the scheduled action "Salla: Push Order Status", take a new order, `run_inv()` (uploaded, pending `completed`), clear the pending in the shell (`so(ORDER_ID).write({"salla_push_pending": False}); env.cr.commit()`), then after the delay `run_push()`: the sweep marks it again (`pending == "completed"`) and pushes `completed` in the same run or, if the mark landed a second after the run started, on a second `run_push()`. Shell: `print(env["account.move"].search_count([("salla_uploaded_at", "=", False), ("salla_invoice_id", "!=", False)]))` > 0 on this copy of production, and none of those orders got `pending == "completed"` (288 line still counts only this section's orders). **Set the scheduled action Active again** (as staging had it).
302. **Studio automations on `salla_status` (read only, then observe).** Production has three automation rules on sale.order triggered by `salla_status` ("Salla confirmed / shipped / delivered", ids 13/14/15 in prod; the staging DB is a copy). Shell, read only:
    ```python
    for a in env["base.automation"].with_context(active_test=False).search([("model_id.model", "=", "sale.order")]):
        tf = a.trigger_field_ids.mapped("name")
        if "salla_status" in tf or "salla_status" in (a.filter_domain or "") + (a.filter_pre_domain or ""):
            print(a.id, a.name, a.active, a.trigger, tf, "| before:", a.filter_pre_domain, "| after:", a.filter_domain)
            for s in a.action_server_ids:
                tpl = {f: s[f].display_name for f in ("template_id", "wa_template_id", "sms_template_id")
                       if f in s._fields and s[f]}
                print("    action", s.id, s.name, s.state, tpl)
    ```
    Write down each rule's domains and actions. For each: does its domain match `salla_status == "completed"` (e.g. `in (...)` with `completed`, `!=` something, or no status condition)? If **yes**, or the actions send a message (template), **STOP before production**: tell Mafer (the rule lives in the production DB, not in git; she narrows its domain by hand in the UI). Then observe on the order of 291 after `run_queue()` set `salla_status = completed`: `o = so(ORDER_ID); print(env["mail.mail"].search_count([("model", "=", "sale.order"), ("res_id", "=", o.id)]), env["whatsapp.message"].search_count([("mail_message_id.res_id", "=", o.id), ("mail_message_id.model", "=", "sale.order")]) if "whatsapp.message" in env else "no whatsapp")` before and after Completed: the numbers do not grow, and the chatter has no message from those rules. Repeat the count after Shipped (293): rule "Salla shipped" may act there as it did before this version (write down what it did).
303. **Pickup, address hold, cut-off, silent `in_progress`.**
    - (a) **Pickup (method from the webhook).** A dashboard order with **pickup** (if the demo store offers it). Before `run_queue()`, shell: `print(env["salla.order.queue"].search([("salla_order_id", "=", ORDER_ID)]).mapped("delivery_method"))` -> contains `pickup` (from the webhook body). After the import: `print(so(ORDER_ID).salla_delivery_method)` -> `pickup`. Empty: write down which webhook events arrived for it and tell the lead **before production** (empty = shipping: Completed + waybill). With `pickup`: after the upload `push()["pending"]` stays empty, never `completed`, no "no Aramex waybill yet" activity; validating its WH/OUT pushes Shipped **only** (spy: one `shipped` line).
      If the demo store offers no pickup, check the queue path on a throwaway demo order instead (fake values; it changes only that demo order): `b._enqueue_order(ORDER_ID, "order.updated", None, "pickup"); env.cr.commit(); run_queue(); print(so(ORDER_ID).salla_delivery_method)` -> `pickup` (an order Odoo already had takes the method). Then a webhook without it: `b._enqueue_order(ORDER_ID, "order.status.updated"); env.cr.commit(); run_queue(); print(so(ORDER_ID).salla_delivery_method)` -> still `pickup` (never blanked). Cancel that demo order afterwards.
    - (b) **Address hold (Salla's address incomplete).** Salla's dashboard does not let you type an invalid short code (section O), so the incomplete address is fed to Odoo the way a real `order.updated` arrives: through the order queue, with fake values only (the queue then also re-reads the order's status from the demo store). Take a new order of this section (full address, uploaded, `pending == "completed"`). Shell:
      ```python
      def fake_ship_to(code):   # what webhook_ship_to() keeps from an order.updated body (fake values)
          st = {"type": "address", "city": "FakeCity", "address_line": "Fake Line 1",
                "building_number": "1234", "postal_code": "12345"}
          if code:
              st["short_address"] = code
          return mapping.webhook_ship_to({"event": "order.updated", "data": {
              "delivery_method": "shipping", "shipments": [{"ship_to": st}]}})
      def feed(code):
          b._enqueue_order(ORDER_ID, "order.updated", fake_ship_to(code))
          env.cr.commit(); run_queue()
          print(so(ORDER_ID).salla_ship_to_incomplete)
      ```
      `feed("")` -> `True` (Salla's address has no short code). Section Y applies the rest of that address to the demo contact and **keeps** Odoo's short code (a field Salla leaves empty is never blanked): expected, and the point of this step, since Odoo's contact now looks complete while Salla's is not. After the delay, `run_push()`: spy prints nothing, **no** `GET` of the order in the log for this run (local hold), `pending` stays `completed`, `attempts == 0`, `error` empty, `next_try` about **30 min** ahead. `feed("ZZ12")` (invalid code) -> still `True`. `feed("ABCD1234")` -> `False`; then `so(ORDER_ID).write({"salla_push_next_try": fields.Datetime.now()}); env.cr.commit()` (instead of waiting 30 min) and `run_push()` -> one line, `completed`.
      Variants (each on a new order held with `feed("")`): validate the WH/OUT -> two lines, `completed` then `shipped` (the WH/OUT does not wait); the button -> sends `completed` at once. Reverse case: Salla's address complete but the short code removed from the **Odoo** delivery contact by hand -> `salla_ship_to_incomplete` stays `False` and Completed goes after the delay (the hold follows Salla's address; the section Y safety-net activity still asks Ops about Odoo's gap).
    - (c) **Cut-off.** Take an order of this section that is uploaded and still pending `completed`. As admin set **Completed From** to a time **after** that order's date (e.g. now + 1 min), then `run_push()` after its `next_try`: spy prints nothing, `pending` cleared, `pushed` empty (skip). Validate its WH/OUT, `run_push()`: **one** line, `shipped` only (no Completed for an order dated before the cut-off). The button on another such order with the WH/OUT open: *Not pushed* message, nothing sent. Set **Completed From** back to the value written down in 290.
    - (d) **Silent `in_progress`.** Turn **Send Status SMS** on, `spy_on()`, new dashboard order that arrives `under_review`, `run_inv()`: the spy prints `POST status {'slug': 'in_progress', 'send_status_sms': False}` before the upload. Turn **Send Status SMS** off again (do not validate this order's WH/OUT while the flag is on unless the demo customer's phone is yours).
304. **Clean-up and record.** Set **Completed Delay (min)** back to **60**, **Send Status SMS** off, **Require ZATCA** off, **Log Full Webhook Payloads** off, the push scheduled action as it was before 301, `spy_off()`. Cancel leftover demo orders in the demo dashboard if they are in the way. Ticket: the spy lines of 291/293/295/296 (slug + flag only), HTTP results of the three transitions (in_progress -> completed, under_review -> completed, completed -> shipped), the key names of 292, the rules and domains of 302, which steps were **not run** and why. Demo data and counts only.

### AB.2 Production: ghanimah's real order

**Go-live risk, read before deploying.** Orders already in flight at the deploy may have a waybill
Ops typed **by hand** in Aramex. If their invoice uploads, or their WH/OUT is validated, after the
deploy, Odoo sets them to Completed and Salla issues a **second waybill** (a second Aramex shipment
for the same parcel). **Completed From** prevents this for orders dated (confirmed in Odoo) before
it: they get Shipped only. The risk left is orders confirmed **after** Completed From whose waybill
Ops still typed by hand (between the upgrade and the moment Ops hear they must stop), and a Completed
From moved back in time. So: set Completed From to the cut-over moment, tell Ops at that moment, and
before the deploy list read-only (Odoo MCP) the Salla orders in state sale with no WH/OUT done and
Salla status `under_review` / `in_progress` / `processing`, and orders under the **Salla Push Failed**
filter (a pending Shipped retried after the deploy would send Completed first); Ops say which already
have a hand-made waybill and cancel the duplicate in Aramex if one is issued. Order names and counts
only in the ticket.

305. **Prerequisites (Mafer / lead; production data is changed by hand in the UI by Mafer).**
    - `salla_connector` upgraded in production to the version the lead ported to `main`; no ERROR in the build log.
    - Backend **Salla KSA**: **Completed Delay (min)** set (60 unless Mafer decides otherwise); **Completed From** = the cut-over moment (filled with the upgrade time automatically; Mafer checks it, and only moves it **forward** if Ops keep typing waybills a while longer; never back); **Ops Alerts** filled with the Ops users (as today); **Send Status SMS** on; **Invoice Confirmed Orders** on; **Require ZATCA Acceptance Before Upload** on.
    - **Ops stop typing waybills by hand only for orders confirmed after Completed From.** Orders confirmed before it keep the manual waybill (Odoo never sets them to Completed).
    - Salla dashboard of the real store: Aramex is the active shipping company and is set to create the shipment when the order becomes Completed (as Mafer configured it). Write down the setting's name as Salla shows it.
    - Studio rules of 302: their domains checked and, if needed, narrowed by Mafer (302 result).
    - **Rules and templates on the tracking fields (Odoo MCP, read only, before go-live).** List `base.automation` on `sale.order` with trigger `on_write` / `on_create_or_write` and **no** trigger fields, or with trigger fields among `x_studio_tracking_number`, `x_studio_shipping_company`, `x_studio_tracking_url`; and any mail or WhatsApp template whose body or variables use those fields (same check as the staging step after 292). Write down names and what they do; anything that would message the customer when Odoo fills the tracking number: Mafer decides before go-live.
306. **The real order.** ghanimah orders on https://wayakit.sa as a customer: **2 units of one product + 1 of another** (never 1 unit only), with a coupon if one is available, **delivery** (not pickup) to an address with a short code, paid by card. Write down the Salla order number (not the address or phone). In Odoo (UI, or Odoo MCP read only): imported and confirmed, invoice posted, accepted by ZATCA and uploaded (invoice **Salla** tab: **Uploaded to Salla On** filled); the order shows **Salla Status to Push** = `completed` with **Salla Push Next Try** = order date + the delay. Before that time the Salla order is still In progress (قيد التنفيذ) and has **no** Aramex shipment. ghanimah gets **no** SMS when the order moves to In progress for the invoice upload. Read only: the order's **Salla Delivery Method** shows `shipping` (it now comes from the webhook body; empty = the webhook was lost: write it down, see 303 (a) and 311).
307. **Completed -> waybill.** Within a few minutes after the delay: the Salla order is **Completed** (تم التنفيذ); Odoo's chatter has the note *Salla: order set to "completed" in Salla (no message to the customer), so Salla issues the Aramex waybill.* In the Salla order page, an **Aramex shipment / waybill was created automatically**: write down how long after Completed. ghanimah receives **no** SMS, WhatsApp or e-mail at Completed (17.0.6.2.1). If anything arrives, write down what and when, and tell the lead. Never copy numbers or links into the ticket. No waybill after 30 min: write it down, tell the lead (Salla setting of 305), and Ops type it by hand for this order as before.
    - **Tracking number in Odoo.** Within a few minutes of the waybill, the Odoo order's **Shipping details** tab shows **Tracking number** = the waybill number Salla shows (compare on screen, do not copy it into the ticket), **Shipping company** ARAMEX and **Tracking URL** the Aramex page (if they were empty), **Shipped** not ticked, and a chatter note *tracking number ... recorded from Salla's waybill*. If Ops had already typed a number by hand, it is kept and a note shows Salla's: write down whether they matched (not the numbers).
    - **Payload check (key names only).** In the odoo.sh production log, the lines `Salla backend <name>: order.updated` / `order.status.updated for order <id>, shipment keys: [...]` (and `payload keys: ...` of the webhook) appear even with **Log Full Webhook Payloads** off. Write down the shipment key names (e.g. whether `tracking_number`, `shipping_number`, `courier_name`, `tracking_link`, `type` are there). Also write down **which event** carried the waybill number (the event name on the same line: `order.updated`, `order.status.updated`, ...). If no order event ever shows a shipment with a tracking key, and Salla only sends it on `shipment.created` / `shipment.updated` (events the app is **not** subscribed to in the Partners Portal), Odoo will never write the tracking number: tell the lead (subscribing them is a Partners Portal change and needs the developer). If the Tracking number above was **not** filled, these names tell the developer what Salla really sends (the names in the code are from Salla's docs). Only if the key list is not enough, and with Mafer's OK, turn **Log Full Webhook Payloads** on for this one order and off right after (customer data is masked, but never paste values into the ticket).
    - The Odoo order's **address fingerprint** is unchanged after those webhooks (read only, `salla_ship_to_fingerprint`, before and after), and there is no "address changed" note or activity: Salla's shipment did not rewrite the address.
308. **Ops print the label from Salla.** Ops open the order in the Salla dashboard and print the Aramex waybill. Check, without copying it into the ticket: receiver, city, street and **short code** on the label = the Odoo order's **Delivery Address** and **National Short Code**; the order's short code is the one of its delivery address. Any difference: write which field differs (not the values) and tell the lead; the waybill comes from Salla's address, so a correction typed only in Odoo no longer reaches the label.
309. **Shipped SMS.** Ops pack, check and validate the WH/OUT in Odoo as usual. Within ~1 min: the Salla order is **Shipped**, Odoo's chatter has the note *set to "shipped"*, and ghanimah receives Salla's **Shipped** SMS (write down whether it has the tracking link; no numbers in the ticket). Odoo sends no Completed again (one Completed note only). No Ops activity on the order. Aramex picks the parcel up with the Salla waybill.
310. **Studio rules in production.** On ghanimah's order (Odoo UI): no WhatsApp, e-mail or note from the rules "Salla confirmed / shipped / delivered" when it became Completed; at Shipped and Delivered, what they did matches what they did before this version.
311. **Pickup orders.** Pickup orders are never set to Completed by Odoo; the order's **Salla Delivery Method** (from the webhook body) must say `pickup`. If the store offers pickup and a real pickup order arrives: check its Salla Delivery Method (read only) is `pickup`; its Salla status never becomes Completed from Odoo and Salla creates **no** Aramex waybill for it, including after its WH/OUT is validated. If the field is empty (webhook lost), write it down and tell the lead (empty = treated as shipping: Completed + waybill at WH/OUT; Ops can still cancel that waybill in Salla). Write "no pickup in the store" if pickup is not offered.
311a. **Address hold in production (read only, when it happens).** A real order whose address **in Salla** lacks the street or a valid short code shows **Salla Address Incomplete** ticked: it stays In progress in Salla (no waybill) and Ops get the "incomplete delivery address" activity. Fixing the address only in Odoo does **not** release it (the waybill is printed from Salla's address): the customer has to fix it in Salla (Salla's address update link); when that `order.updated` arrives the flag clears and Completed follows within ~30 min. If Ops validate the WH/OUT first, Completed and Shipped go together and the waybill carries Salla's address as it is: Ops must check that label. Write down how long such orders waited and how the customer fixed it.
311b. **First week: orders held by Salla's address (Odoo MCP, read only, 7 days after go-live).** Count Salla orders in state sale, created since Completed From, with **Salla Address Incomplete** ticked (`salla_ship_to_incomplete = True`); of those, how many are still waiting for Completed (`salla_push_pending = completed`) and how many went out by WH/OUT validation anyway. Also count orders still pending Completed more than 24 h after their order date. Counts and order names only, for Mafer and Ops to judge whether the hold helps or stalls orders.
312. **Record.** Ticket: the Salla order number, times (order, upload, Completed, waybill created, Shipped), whether any message arrived at In progress or Completed (neither must), the Salla Delivery Method of 306, whether the Tracking number / Shipping company / Tracking URL were filled (307), the shipment key names of 307, the label check result of 308 (match / which field differed), 311, and the list of in-flight orders of the go-live risk with what Ops decided. No customer data.

### AB.3 Tracking number in the Shipped SMS (17.0.6.1.0)

What changed, in plain words: when Odoo sets an order to **Shipped** in Salla, it now sends the
Aramex tracking number with it as a **note** (a free text attached to the status change). Salla
shows that note in the customer's status SMS, because Salla's own Shipped SMS template has no
tracking number. The note is **two lines in one language**: English when the Salla customer's
language starts with `en`, Arabic for everyone else (and when the language is unknown):
```
Aramex tracking number: <number>
Track your shipment: https://www.aramex.com/track/shipments
```
```
رقم الشحنة (أرامكس): <number>
تتبع الشحنة: https://www.aramex.com/track/shipments
```
- It is built only for **Shipped** (never for Completed), only from the order's **Tracking number**
  (Shipping details tab), and only when that is an **Aramex waybill number**: 8 to 15 digits
  (spaces are removed and Arabic digits converted; letters, dashes or another length mean **no
  note**). **Shipping company** must be empty or ARAMEX; another carrier means no note. Without a
  note, Shipped goes exactly as before.
- The language comes from the Salla order Odoo already re-reads just before pushing
  (`customer.lang`, else `customer.language`; no extra call to Salla). Salla's docs show it in the
  expanded order detail only: it is **not confirmed** in the light detail Odoo reads (313 (c), 318 (a)).
  If it is missing, every customer gets the Arabic note.
- If Salla **refuses** the status with the note with **HTTP 400 or 422** (the body was not
  accepted, so nothing changed in Salla and no SMS went out), Odoo first **re-reads the order in
  Salla**:
  - Salla already at Shipped or later: nothing is sent again (no second SMS). The chatter says
    *Salla refused the status with the tracking note, but the order was already "shipped" in Salla:
    not sent again.*
  - Otherwise Odoo sends Shipped once more **without** the note. The chatter says *Salla refused the
    tracking note, so "shipped" was sent without it: the customer's message has no Aramex tracking
    number.*
  - Every other error (401/403/404, 5xx, 429, timeout) is handled as before (give up or retry
    later) and is never resent without the note.
- Completed never carries a note and never texts the customer (17.0.6.2.1, AB intro).
- The `note` field is in Salla's API docs but has **not** been seen working yet (313 and 318).
- Timing: the tracking number arrives from Salla's webhook after Completed (AB.2). If Ops validate
  the WH/OUT before it arrives (or Completed and Shipped go together, 295/296), Shipped carries no
  note. That is expected: the customer then gets the plain Shipped SMS.
- **The note is customer-facing text.** It must be reviewed by the area lead before go-live, with
  Dalal reviewing the Arabic (317). The text lives in the code (`mapping.tracking_note`), so any
  wording change goes through the developer.

Before pushing: `python3 salla_connector/tests/test_mapping.py` and
`python3 salla_connector/tests/test_attribution_carts.py` both end in `all passed`.

Staging uses the AB.1 helpers (`spy_on`, `spy_off`, `run_push`, `push`, `slug`), the demo store
and **Send Status SMS off** (so every spy line shows `'send_status_sms': False`). Tracking numbers
are **fake**, digits only (`12345678901`, ...): never type a real waybill number. Extra helpers for
313 and 315 (this shell only):
```python
from odoo.addons.salla_connector.models.salla_backend import SallaApiError
def cust_lang(salla_id):      # the language Odoo will use, and the customer key NAMES (no values)
    raw = b._fetch_order(salla_id) or {}
    cust = raw.get("customer") if isinstance(raw.get("customer"), dict) else {}
    return mapping.customer_lang(raw), sorted(cust)
def spy_refuse_note_once():   # like spy_on(), but the first status POST WITH a note gets a fake 422
    state = {"done": False}
    def _spy(self, method, path, *a, **kw):
        p = kw.get("payload") or {}
        if method == "POST" and path.endswith("/status"):
            print("POST status", p)
            if "note" in p and not state["done"]:
                state["done"] = True
                raise SallaApiError("fake 422 for the staging check", http_status=422)
        return _orig_request(self, method, path, *a, **kw)
    SallaBackend._request = _spy
def spy_apply_then_refuse_once():   # the first POST with a note REACHES Salla, then a fake 422 comes back
    state = {"done": False}
    def _spy(self, method, path, *a, **kw):
        p = kw.get("payload") or {}
        if method == "POST" and path.endswith("/status"):
            print("POST status", p)
            if "note" in p and not state["done"]:
                state["done"] = True
                _orig_request(self, method, path, *a, **kw)
                raise SallaApiError("fake 422 after Salla applied it", http_status=422)
        return _orig_request(self, method, path, *a, **kw)
    SallaBackend._request = _spy
```

313. **Build, and the note reaching Salla (staging).** Build green, **17.0.6.1.0**, no ERROR for `salla_connector`. Take a demo order from AB.1 that is at **Completed** (291 flow: pushed `completed`, WH/OUT still open). On its **Shipping details** tab, type Tracking number `12345678901` by hand, leave Shipping company empty, and save. `spy_on()`, validate the WH/OUT, then `run_push()`. Expected:
    - (a) The spy prints **one** line, with the note in the language of (c): `POST status {'slug': 'shipped', 'send_status_sms': False, 'note': 'رقم الشحنة (أرامكس): 12345678901\nتتبع الشحنة: https://www.aramex.com/track/shipments'}` (Arabic), or `... 'note': 'Aramex tracking number: 12345678901\nTrack your shipment: https://www.aramex.com/track/shipments'}` (English). Never both languages in one note.
    - (b) Salla answers 201. `push(ORDER_ID)` shows `pushed == "shipped"` with `error` empty, and `slug(ORDER_ID) == "shipped"`. Chatter: *Salla: order set to "shipped" in Salla (every delivery validated). Aramex tracking number 12345678901 sent to Salla as the status note.*
    - (c) Run `cust_lang(ORDER_ID)` and write down both outputs: the language (`""`, `"ar"`, `"en"`...) and the customer **key names**. Do the key names include `lang` or `language`? The note in (a) must be English exactly when the language starts with `en`. If both keys are missing, every customer gets Arabic: write it down and tell the lead.
    - (d) In the demo dashboard, open the order's status history and write down **where** the note shows (history line, customer view, nowhere). If Salla answers 4xx instead of 201, the fallback of 315 sends Shipped without the note: take the HTTP code from the log and tell the lead (`note` is then not accepted on this endpoint).
314. **No note when it does not apply (staging).** Each case uses another Completed demo order. Validate the WH/OUT, then `run_push()`. Expected each time: one spy line **without** `note`, and the chatter has only *... set to "shipped" in Salla (every delivery validated).*
    - (a) **No tracking number.**
    - (b) **Another carrier:** Tracking number `12345678902`, and Shipping company set by hand to another carrier (only if the selection has one).
    - (c) **Not an Aramex number:** Tracking number `FAKE-AWB-0001`, and on another order `1234567` (7 digits).
    - (d) **Completed never carries a note.** The spy line for `completed` (any 291 order, even with a tracking number typed before Completed) never has `note`. Its `send_status_sms` is always `False`, even with Send Status SMS on, and the chatter says *(no message to the customer)*.
    - (e) **Spaces are cleaned:** a typed `1234 5678 903` gives a note with `12345678903`. Optional: only if a demo order is free.
315. **Salla refuses the note (staging, forced).**
    - (a) **Refused -> Shipped without the note.** New Completed demo order, Tracking number `12345678904`. `spy_refuse_note_once()`, validate the WH/OUT, then `run_push()`. Expected:
        - **two** spy lines: first with `note` (the fake 422), then `{'slug': 'shipped', 'send_status_sms': False}` without it;
        - `pushed == "shipped"`, `attempts == 0`, and no Ops activity;
        - chatter: *Salla refused the tracking note, so "shipped" was sent without it: the customer's message has no Aramex tracking number.*;
        - log: one WARNING *status shipped with a tracking note refused (HTTP 422): sent without the note*, with no tracking number in the line;
        - `slug(ORDER_ID) == "shipped"`.
    - (b) **Refused but Salla is already Shipped -> nothing sent again.** New Completed demo order, Tracking number `12345678905`. `spy_apply_then_refuse_once()`, validate the WH/OUT, then `run_push()`. Expected:
        - **one** spy line only (with `note`); Odoo re-reads Salla, sees Shipped, and sends no second POST;
        - `pushed == "shipped"`;
        - chatter: *Salla refused the status with the tracking note, but the order was already "shipped" in Salla: not sent again.*;
        - log: one WARNING ending *already there in Salla*.

      Then `spy_off()`.
316. **Optional, only if the demo customer's phone is your own.** Turn **Send Status SMS** on and repeat 313 on a new order. Your phone gets nothing at Completed, then the Shipped SMS. Write down whether Shipped shows the two tracking lines, in which language, and how they look (line breaks, Arabic rendering, link clickable). Turn the flag off again. Otherwise write "316 not run".
317. **Text review before go-live (customer-facing).** The two notes above (English and Arabic) go to real customers. The area lead reviews both texts, and **Dalal** reviews the Arabic, before the version goes to production. Record who approved, and when, in the ticket. A wording change goes back to the developer (the text is in the code), followed by a re-run of the standalone tests.
318. **Production: Luisa's real order, and one English customer.**
    - (a) **Language field (read only).** With Mafer's OK, in the odoo.sh production shell: `b = env["salla.backend"].search([], limit=1)`, `from odoo.addons.salla_connector.models import mapping`, define `cust_lang` as in staging, then `cust_lang(<Salla id of Luisa's order>)`. This is one GET to Salla; nothing is written. Write down the language value and the customer **key names** only (no names, phones or e-mails). If neither `lang` nor `language` is there, every customer gets the Arabic note: tell the lead (the developer then needs another source for the language).
    - (b) **Luisa's order.** This is the real order placed for the AB.2 production check. After Completed and the waybill (307), check that the order's **Tracking number** is filled, either from Salla or typed by Ops. When Ops validate the WH/OUT:
        - the chatter says *Aramex tracking number ... sent to Salla as the status note*;
        - the customer's **Shipped SMS** shows the **two** tracking lines, in the language of (a) (English if it starts with `en`, otherwise Arabic), with the same number as the printed label and a link that opens Aramex's tracking page.

      Write down: SMS received yes/no, lines present, language, Arabic shown correctly, link works. Never write the number itself. Tell the lead if:
        - the chatter says *Salla refused the tracking note* or *already "shipped"*, or
        - the SMS has no tracking lines although the chatter says *sent to Salla as the status note* (Salla does not pass the note to the SMS).
    - (c) **One English-speaking customer.** Check one real Shipped SMS whose customer's language (as in (a)) starts with `en`: the tracking lines must be in **English** only. If Luisa's account is English, (b) covers this. Otherwise, with Mafer's OK, a team member places a real order with the store switched to English (2 units of one product + 1 of another, never 1 unit only). Do not use a test user. Same checks as (b). Write "no English customer yet" if neither is possible, and repeat at the first real English order.
319. **Record.** In the ticket:
    - the spy lines of 313–315 (fake numbers only);
    - the language value and key names of 313 (c) and 318 (a);
    - where the note shows in the demo dashboard (313);
    - whether 316 was run;
    - the text approval of 317;
    - the SMS checks of 318 (b) and (c).

    No real tracking numbers, phones or customer data.

## AC. Upload as soon as ZATCA accepts (17.0.6.2.0)

What changed, in plain words:
- **ZATCA** is the Saudi tax authority: every KSA invoice is sent to it from Odoo, and Odoo uploads a
  Salla order's invoice to Salla only **after ZATCA accepted it** (section R). The upload is done by
  the **scheduled action** (an Odoo job that runs on its own, also called a cron) **"Salla: Invoices
  and Upload"**, every 30 minutes.
- Before this version, if ZATCA had not accepted the invoice yet when the job looked at it, the job
  set **Salla Upload Next Try** to 10 minutes later, but nothing ran the job again before its next
  regular slot. Real case **S02922**: ZATCA accepted at 14:40:32, the invoice reached Salla at 15:12:37,
  and the customer's WhatsApp went out about 35 minutes late.
- Now:
  - (A) The moment ZATCA accepts a Salla invoice (or credit note) that is waiting, Odoo sets its next
    try to "now" and starts the upload job once. Expected gap between ZATCA's acceptance and the
    upload: **a couple of minutes at most**.
  - (B) Safety net: at the end of every run, if some upload is due **before** the job's next regular
    slot, the job is woken at that time (never in the past). So even if (A) were missed, the gap
    stays around **10 minutes**, not 30.
- Invoices that are **not** from Salla (POS, manual invoices, B2B) are not touched: ZATCA works for
  them exactly as before.

**Where to run it: production, read only.** Staging cannot run ZATCA end to end here, so these steps
use **real Salla orders** in production and only **look** at the screens: nothing is clicked,
edited, posted or resent. Do not post or resend invoices to test (golden rule of section R: invoices
in INV are reported to ZATCA and cannot be undone). No new users are needed.

How to read times: the **chatter** is the message history at the bottom (or right) of an invoice or
order. Hover over the time of a message to see the exact time. All times in this section are read in
the same screen and time zone, so only the **difference** matters (write it in minutes).

Before pushing: `python3 salla_connector/tests/test_mapping.py` and
`python3 salla_connector/tests/test_attribution_carts.py` both end in `all passed`.

320. **Version in production.** Apps > search `salla_connector` (remove the "Apps" filter): the version
    is the one the lead ported to `main` for this change (main uses its own numbering, so it is not
    `17.0.6.2.0`; take the number from the lead). Settings > Technical > Scheduled Actions (developer
    mode): **"Salla: Invoices and Upload"** is still active and **every 30 minutes**. Write down the
    time the new version went live: only invoices posted **after** it count below.
321. **A Salla invoice where ZATCA took a while (the main case).** Invoicing > Customers > Invoices,
    filter **Salla Invoices**, sort by date, open one posted after 320 whose **Other Info** tab >
    **Salla** group shows **Salla Upload = Uploaded**. In its chatter find:
    - (a) the ZATCA acceptance message, a green or yellow box posted by Odoo's ZATCA module: **Invoice
      Successfully Submitted to ZATCA** (accepted), or **Invoice was Accepted by ZATCA (with
      Warnings)** (accepted with warnings; also counts). Write its time. A red *Invoice was rejected by
      ZATCA* or *Warning: Unable to Retrieve a Response from ZATCA* is **not** an acceptance: skip that
      invoice here (see 324);
    - (b) the note *Salla: <invoice> uploaded to Salla as tax_invoice (Salla id ...)*; write its time;
    - (c) **Uploaded to Salla On** (Other Info > Salla) must match (b).

    Expected: (b) − (a) is **a couple of minutes at most** (pass: up to 2 minutes; tell the lead if it
    is 3–10 minutes, that means only the safety net (B) worked; **fail** if it is more than 10 minutes,
    as before the change). Check at least **3** invoices like this, not only one; prefer ones where
    the posting time and (a) are a few minutes apart (ZATCA was not instant).
322. **The customer's WhatsApp on the same orders.** From each invoice of 321, open its sale order
    (the **Salla Order** field). In the order's chatter find the WhatsApp message **"Salla Order
    Confirmed"** and write its time. Expected: it comes right after the upload of 321 (b), within a
    couple of minutes, and no longer ~30 minutes after ZATCA's acceptance. Only one such WhatsApp per
    order (no duplicate because of the earlier wake-up). Write down the gap ZATCA (321 a) → WhatsApp,
    in minutes. If the order has no such WhatsApp at all, write that down and tell the lead (it is
    sent by an automation in the database, not by this change).
323. **A Salla invoice where ZATCA was instant.** Find a Salla invoice posted after 320 whose ZATCA
    acceptance message has the **same minute** as its posting (ZATCA answered at once). Expected: the
    upload note (321 b) comes within a couple of minutes of the acceptance, as before this change
    (posting already starts the job). It is uploaded **once**: exactly one *uploaded to Salla* note,
    one **Salla Invoice ID**, no *already on Salla* note, no **Salla Upload Error**.
324. **Nothing stuck.** Invoicing > Customers > Invoices, filters **Salla Invoices** + **Salla Upload
    Pending**. For each invoice listed, open it and compare: if its ZATCA acceptance message is more
    than **10 minutes** old, it should not still be Pending; write down its name, its **Salla Upload
    Next Try** and **Salla Upload Error** (if shown) and tell the lead. Pending invoices that ZATCA has
    **not** accepted yet (or rejected) are normal: they wait, and ZATCA errors still raise the
    accounting alert once, as in section R. Also with filter **Salla Upload Failed**: nothing new since
    320 because of this change.

    **Server log (read only).** On odoo.sh, open the **production** branch > **Logs** > `odoo.log` and
    search for both texts below, over the period since 320:
    - `Salla: upload not woken after ZATCA acceptance`: the wake-up of (A) failed. It must be
      **absent**.
    - `Salla: next upload not scheduled`: the safety net of (B) failed. It must be **absent**.

    If either appears, copy the warning and the traceback under it (they contain no customer data,
    but remove any name or phone before sharing), tell the lead, and also check that the invoice
    of that time still shows its ZATCA acceptance message (the acceptance must never be lost
    because of this change).
325. **A non-Salla invoice is unaffected.** Open one **POS invoice** (journal **POSS**, from a POS
    order) and one **manual customer invoice** (journal **INV**, not from Salla), both posted after
    320 and both accepted by ZATCA. Expected for each:
    - the ZATCA acceptance message (*Invoice Successfully Submitted to ZATCA*, or *... Accepted by ZATCA
      (with Warnings)*) is there, exactly as on older invoices of the same kind;
    - **no** *Salla:* note in the chatter, and **no Salla** group in the Other Info tab (it only shows
      on Salla invoices);
    - no new error on the invoice (no red ZATCA banner caused by this change).

    Optional: if a credit note of a non-Salla invoice was accepted by ZATCA after 320, same checks.
326. **Optional: a Salla credit note.** Only if one was posted after 320 for a real reason (never create
    one to test). Same as 321: ZATCA acceptance → *uploaded to Salla as credit_note* within a couple of
    minutes.
327. **Record.** In the ticket: the version and live time of 320; for each invoice of 321–323 only the
    invoice name, the posting → ZATCA and ZATCA → upload gaps in minutes, and the ZATCA → WhatsApp gap
    of 322; anything listed in 324; the two invoice names checked in 325 and the result. No customer
    names, phones or amounts.

## AD. Salla orders always ship with Aramex (17.0.6.2.1)

What changed, in plain words:
- **The old default.** In production, a Studio **default** (the value a new sales order gets
  automatically) used to put **UPS** in **Shipping company** on every new order. Odoo read that as
  "Ops chose UPS", so it never set ARAMEX or the Aramex tracking URL. Mafer has since changed the
  production defaults to **ARAMEX** and the Aramex URL by hand, but about **58 open orders still show
  UPS**.
- **The new rule: Salla orders always ship with Aramex.** When Salla's Aramex waybill reaches Odoo
  (AB, 292/307), Odoo sets **Shipping company = ARAMEX** and **Tracking URL = the Aramex page**,
  whatever they held before (UPS, SMSA, empty, anything). When the company changes, the chatter note
  adds *Shipping company set to Aramex (Salla's waybill).*
  - Nothing is written when the field already holds the Aramex value.
  - A value that is not in the Studio selection list is never written.
  - Orders from another courier are not touched.
- **A tracking number typed by hand is still never overwritten.** In that case Odoo touches neither
  the company nor the URL; it only posts the "Odoo's was kept" note.
- **The Shipped note (AB.3) no longer looks at Shipping company.** It goes out whenever **Tracking
  number** is 8 to 15 digits. Anything else gives **no note**, for example a UPS-style number with
  letters or a wrong length. Any 8–15 digit number is presented to the customer as an Aramex number
  (accepted by Mafer).

Before pushing: `python3 salla_connector/tests/test_mapping.py` and
`python3 salla_connector/tests/test_attribution_carts.py` both end in `all passed`.

Staging uses the AB.1 helpers (`so`, `slug`, `run_queue`, `spy_on`, `spy_off`, `run_push`, `push`)
on the demo store, plus the simulated tracking feed of 292. Fake tracking numbers only.
**No Odoo user is created.**

328. **Build and defaults (staging, read only).** Build green, the app shows **17.0.6.2.1**, and the build log has no ERROR for `salla_connector`. Run `print(env["sale.order"].with_company(b.company_id).default_get(["x_studio_shipping_company", "x_studio_tracking_url"]))` and write down the result. If staging was copied after Mafer's change it shows ARAMEX and the Aramex URL, otherwise UPS. Either is fine: the steps below set the company by hand.
329. **UPS replaced by Salla's Aramex waybill (staging, simulated).**
    - Setup: a demo order from AB.1 at **Completed** (pushed `completed`, WH/OUT open) is `ORDER_ID`. On its **Shipping details** tab, set Shipping company **UPS** by hand. If the selection has another URL, set Tracking URL to it; leave Tracking number empty. Save.
    - Feed the number: `b._enqueue_order(ORDER_ID, "order.status.updated", None, "", {"tracking_number": "12345678906", "courier": "aramex"}); env.cr.commit(); run_queue()`.
    - Expected on the order: **Tracking number** `12345678906`, **Shipping company ARAMEX**, **Tracking URL** the Aramex page, **Shipped** not ticked.
    - Expected chatter: *Salla: tracking number 12345678906 recorded from Salla's waybill. Shipping company set to Aramex (Salla's waybill).*
    - Company still UPS: **STOP AD**, tell the developer.
330. **Already Aramex: nothing extra (staging).** Use another Completed demo order with Shipping company **ARAMEX** and Tracking URL the Aramex page. Feed `12345678907` as in 329.
    - The number is written and company and URL are unchanged.
    - The chatter has only *... recorded from Salla's waybill.*, **without** the "Shipping company set to Aramex" sentence.
331. **A number typed by hand is kept, with its company (staging).** Use a third Completed demo order. Type Tracking number `99999999999` by hand, set Shipping company **UPS**, and save. Feed `12345678908` as in 329.
    - Tracking number is still `99999999999`, Shipping company still **UPS**, Tracking URL unchanged.
    - One chatter note: *the waybill in Salla has tracking number 12345678908, Odoo has 99999999999 (typed by hand). Odoo's was kept: check which one is right.*
    - Feeding the same number again adds nothing.
332. **Shipped note whatever the company (staging).**
    - (a) Use a Completed demo order with Shipping company **UPS** and Tracking number `12345678909` typed by hand. Run `spy_on()`, validate the WH/OUT, then `run_push()`. The shipped line **has** `note` with `12345678909`, in the language of 313 (c). The chatter says *Aramex tracking number 12345678909 sent to Salla as the status note.* The note going out does not change Shipping company: it stays UPS, because only Salla's waybill sets ARAMEX (329).
    - (b) Do the same on another order with Tracking number `1ZFAKE0001` (letters, UPS style). The shipped line has **no** `note`, and the chatter has no tracking sentence.
    - Then run `spy_off()`.
333. **Production (Odoo MCP, read only).**
    - (a) **Next real order.** On the next real Salla order whose waybill arrives from Salla, the **Shipping details** tab shows ARAMEX and the Aramex tracking page. If it showed UPS before, the chatter has *Shipping company set to Aramex (Salla's waybill).* After Ops validate the WH/OUT, the chatter says *... sent to Salla as the status note* (AB.3 318 checks the SMS).
    - (b) **No message at Completed.** On the same real order, the Completed push went out with `send_status_sms` false: the chatter says *Salla: order set to "completed" in Salla (no message to the customer), so Salla issues the Aramex waybill.* The customer (or the team member who ordered) received **no** SMS, WhatsApp or e-mail at Completed, only at Shipped. Anything that arrives at Completed: write down what and when, and tell the lead.
    - (c) **The open orders that still show UPS.** Count Salla orders (`salla_order_id` set, state sale, WH/OUT not done) with Shipping company **UPS**, right after the deploy and again one week later, and write down the order names. Each one becomes ARAMEX only when Salla's waybill webhook reaches Odoo. Orders that never get a Salla waybill keep UPS: orders confirmed before **Completed From**, or with a number typed by hand. Mafer decides whether Ops correct those by hand. Non-Salla orders (website, B2B) are never touched by this code.
334. **Record.** In the ticket:
    - the defaults of 328;
    - the Shipping details before and after 329 and 330;
    - the result of 331;
    - the spy lines of 332 (fake numbers only);
    - 333 (a) and (b) yes/no;
    - the two counts and order names of 333 (c).

    No real tracking numbers or customer data.

## AE. Team members who buy on Salla (17.0.6.4.0)

A contact linked to an internal Odoo user is never used as the customer of a Salla order. The new
field **Team Members Who Buy** on the Salla backend (admin only) lists the exceptions: Luisa (3) and
Sandra (207). It must be live and filled in production **before** their duplicate contacts are merged.

Staging, on the demo store. In the Shell, `b` is the backend. The calls below create nothing in Salla;
end with `env.cr.rollback()`.

335. **Build.** Green, the app shows **17.0.6.4.0**, no ERROR for `salla_connector`. The backend form shows **Team Members Who Buy**, empty, next to Guest Customer IDs.
336. **Empty list = as before.** `SO = env["sale.order"]; p = env["res.partner"].browse([3, 207, 214]); print(SO._salla_not_buyers(b, p).ids)` includes 3 and 214.
337. **Listed contacts are allowed.** `b.internal_buyer_ids = [(6, 0, [3, 207])]`, then the same print: 3 and 207 are gone, **214 is still there** (it is linked to Sandra's user until the merge).
338. **Matching (Luisa).** `n = []; print(SO._salla_pick(b, [3], "", env["res.partner"], "mobile number", n).id)` prints 3. With the list emptied it prints False.
339. **After a trial merge.** On the staging copy, merge 309 into 3 (Administrator). Contact 3 must hold Salla Customer ID `94433639`, and the list must still contain 3. Then `print(SO._salla_partner(b, {"ref": "94433639", "phone": env["res.partner"].browse(3).mobile, "email": "", "name": "Test"})[0].id)` prints 3. The same call with `"ref": ""` (guest checkout) also prints 3.
340. **Other team members.** Repeat 338 with the contact of another internal user who is not listed: it prints False.
341. **Production.** After the deploy, fill the field by hand with 3 and 207. On the next real order from Luisa or Sandra, after the merge, the customer is 3 or 207 and no contact was created.
