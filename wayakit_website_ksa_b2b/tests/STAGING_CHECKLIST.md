# Staging checklist: `wayakit_website_ksa_b2b`

odoo.sh staging build of branch `mainTest`, module version **17.0.1.0.6** (section 12 = what changed since 17.0.1.0.0, section 13 = 1.0.2, section 14 = 1.0.3, section 15 = 1.0.4, section 16 = 1.0.5, section 17 = 1.0.6), website **B2B KSA** (company **Advanced Solutions for Detergents LLC**, Saudi Arabia, language **English** only).
Tick each box and write down the result. If something fails, write down the input, what you expected and what you got, and send it to the developer.

> **Before you start (read once)**
> - **Staging DB.** The `mainTest` staging database is a copy of production that is **not refreshed** on each push: what you create there (the B2B KSA website, system parameters, test e-mails, test leads) stays until someone refreshes it. A **new module is never installed automatically** there: you install it by hand (section 2). Still, nothing you do in staging reaches production.
> - **The Odoo MCP connector points to PRODUCTION.** Section 0 is the only part done through MCP (read-only, by Claude). Everything else is manual, by hand, in the staging UI.
> - **Never open, curl or submit forms on the real domains** (`ksasystem.wayakit.com`, `mx.wayakit.com`, `sistema.wayakit.com`): those are production.
> - **Fake data only** in the forms: company "B2B Test Co", name "QA Tester", e-mail `b2b.ksa.qa+1@example.com` (change the number for each submission), phone `+966500000000`. Never a real customer, never your own address (the visitor's e-mail becomes the **Reply-To** of the e-mail sent to the team).
> - **No step creates Odoo users.** Logged-out checks use a private browser window.
> - Placeholders: `$STAGING_URL` = URL of the staging build (e.g. `https://<build>.dev.odoo.com`, no trailing slash). `$B2B_KSA_ID` = id of the B2B KSA website (*Website › Configuration › Websites* › open B2B KSA › the number in the browser address bar after `/website/`).
>
> **Words used below, in plain terms**
> - **Developer mode**: Odoo's "technical" mode that shows hidden menus (*Settings › Technical*). Turn it on in *Settings* › scroll to the bottom › *Activate the developer mode*.
> - **System parameter**: a key/value setting stored in the database (*Settings › Technical › System Parameters*). This module reads up to three of them (`form_email_to`, `lead_team_id`, `lead_notify_users`), so e-mail addresses and logins never appear in code or in the public page.
> - **`mail.mail`**: Odoo's record of an outgoing e-mail (*Settings › Technical › Emails*). Each form submission creates one.
> - **Lead / `crm.lead`**: an entry in the CRM app (a potential customer). Each successful form submission also creates one.
> - **Tag**: the coloured label on a lead; this module puts the tag **B2B KSA web** on its leads.
> - **Build log**: odoo.sh › branch `mainTest` › the build › *Logs* › `odoo.log`. Lines with `wayakit_website_ksa_b2b:` come from this module.
> - **Intercepted mail**: odoo.sh staging does **not** deliver e-mails to real inboxes. It catches them; you read them in the build's **Mails** tab, or in *Settings › Technical › Emails*.
> - **Website switcher**: the website name in the top bar of the backend *Website* app; it lets you look at one website without its domain.
> - **Homepage URL**: setting of each website saying which page `/` shows.
> - **reCAPTCHA**: Google's invisible anti-bot check on website forms. Its keys are global (all websites); a form posted without a valid token is rejected with "Suspicious activity".
> - **Upgrade**: reload a module's code into the database (*Apps* › module › *Upgrade*). Pages are "noupdate": edits made in the website editor survive an upgrade; the header/footer is not, so editor changes to it are overwritten.

The 22 pages of the module (all published, all bound to **B2B KSA only**):

| # | URL | Browser tab title (starts with) | Form |
|---|---|---|---|
| 1 | `/home` (also served at `/`) | Proven by science. Honestly priced. · WAYAKIT Saudi Arabia | Quotation (`/home#contact`) |
| 2 | `/products` | Products · WAYAKIT Saudi Arabia | no |
| 3 | `/science` | Science & proof · WAYAKIT Saudi Arabia | no |
| 4 | `/certifications` | Certifications · WAYAKIT Saudi Arabia | no |
| 5 | `/about` | About us · WAYAKIT Saudi Arabia | no |
| 6 | `/contact` | Contact · WAYAKIT Saudi Arabia | DEMO / Quotation / Question |
| 7 | `/press` | Press · WAYAKIT Saudi Arabia | no |
| 8 | `/industries/transportation` | Transportation Industry Cleaning · … | no |
| 9 | `/industries/facilities-management` | Facilities Management Cleaning · … | no |
| 10 | `/industries/industrial` | Industrial Cleaning · … | no |
| 11 | `/industries/aviation` | GreenTech Aviation · … | no |
| 12 | `/industries/hajj-umrah` | GreenTech Faith · … | no |
| 13 | `/industries/transportation/airports` | GreenTech Airports · … | no |
| 14 | `/industries/transportation/ground-transportation` | GreenTech Transportation · … | no |
| 15 | `/industries/transportation/maritime` | GreenTech Maritime · … | no |
| 16 | `/industries/facilities-management/facilities-management` | GreenTech Facilities Management · … | no |
| 17 | `/industries/facilities-management/restaurants` | GreenTech Food Services · … | no |
| 18 | `/industries/facilities-management/hotels` | GreenTech Hospitality · … | no |
| 19 | `/industries/facilities-management/spas-and-salons` | GreenTech Spas and Salons · … | no |
| 20 | `/industries/facilities-management/sports` | GreenTech Sports · … | no |
| 21 | `/industries/industrial/defense` | GreenTech Defense · … | no |
| 22 | `/industries/industrial/industrial-facilities` | GreenTech Industrial Facilities · … | no |

Shell variable used by the commands below (paste it first in the terminal):

```
PAGES="/ /home /products /science /certifications /about /contact /press /industries/transportation /industries/facilities-management /industries/industrial /industries/aviation /industries/hajj-umrah /industries/transportation/airports /industries/transportation/ground-transportation /industries/transportation/maritime /industries/facilities-management/facilities-management /industries/facilities-management/restaurants /industries/facilities-management/hotels /industries/facilities-management/spas-and-salons /industries/facilities-management/sports /industries/industrial/defense /industries/industrial/industrial-facilities"
```

---

## 0. Pre-install read-only checks (PRODUCTION, Odoo MCP, by Claude)

Read-only: no write, no create. They tell us what the staging copy contains.

- [ ] 0.1 `website` with `name ilike 'B2B'`: list them. Expected **B2B MX** only (B2B KSA does not exist in prod yet). No near-duplicates such as "B2B KSA " or "B2B Ksa". **Why:** the install looks the website up by its **exact** name and stops with an error if it finds 0 (outside test DBs) or 2+.
- [ ] 0.2 Record name, `domain`, `homepage_url`, `sequence` and `company_id` of every website (**KSA Website**, **B2B MX**, **Kit Pets KSA**, **WAYAKIT MX**, **My Website**, …). Sections 8 and 11 compare against these.
- [ ] 0.3 `res.company` **Advanced Solutions for Detergents LLC**: `email` is **set**. It is the sender of every form e-mail and the fallback recipient. Empty = go-live blocker.
- [ ] 0.4 `crm.tag` with `name = 'B2B KSA web'`: **none** expected. If it exists the install **fails** (tag names are unique): rename it by hand first.
- [ ] 0.5 `website.page` with `url` in the 22 URLs and `website_id = False` (a "generic" page shown on every website): **none** expected. Record any found.
- [ ] 0.6 `ir.config_parameter` keys `wayakit_website_ksa_b2b.form_email_to`, `wayakit_website_ksa_b2b.lead_team_id` and `wayakit_website_ksa_b2b.lead_notify_users` (1.0.1): record whether they exist (yes / no). **Never copy their values into this file.**
- [ ] 0.7 `crm.team` of company Advanced Solutions for Detergents LLC: record `id` and `name` (candidate for `lead_team_id`, 3.3).
- [ ] 0.8 `ir.module.module`: `website` and `crm` **installed**; `wayakit_website_ksa_b2b` absent or uninstalled. `res.lang` `en_US` **active**.

## 1. Create the "B2B KSA" website by hand (staging, before installing)

The module never creates the website on a real database: it binds itself to an existing website named exactly **B2B KSA**.

- [ ] 1.1 Backend *Website › Configuration › Websites* › **New**. If Odoo opens the website **configurator** (a wizard asking for a theme / industry), leave it without choosing anything (close it or go back to the backend); the module brings its own design.
- [ ] 1.2 Fill in: **Website Name** = `B2B KSA` (exact, no trailing space) · **Company** = Advanced Solutions for Detergents LLC · **Languages** = English (US) **only** · **Default Language** = English (US) · **Domain** = empty · **Homepage URL** = empty · **Sequence** = a number **higher** than every other website (see 0.2). Save. **Why the sequence:** a website without a domain and with the lowest sequence can become the default site that anonymous visitors of the staging URL see.
- [ ] 1.3 Record its id as `$B2B_KSA_ID`. Check there is **exactly one** website named B2B KSA in the list.

## 2. Install the module by hand

- [ ] 2.1 The staging build of the `mainTest` commit is **green**.
- [ ] 2.2 Developer mode › *Apps* › **Update Apps List** › remove the "Apps" filter › search **Wayakit - B2B KSA Website** › **Activate** (install). **Expected:** no error.
- [ ] 2.3 Build log contains `wayakit_website_ksa_b2b: bound 23 views, 22 pages, 0 menus to website <id> (first bind: True, recreated: False)` with `<id>` = `$B2B_KSA_ID`. Copy the line here.
- [ ] 2.4 Build log has **no** `needs exactly one website named 'B2B KSA'` and **no** `already has other pages on` warning. If the warning appears, copy it here (two pages on the same URL: Odoo serves either one at random).
- [ ] 2.5 *Website › Site › Pages* (grouped by website): the 22 URLs of the table, **Website = B2B KSA**, **Published**. None with an empty website or another website.
- [ ] 2.6 *Settings › Technical › Views* › search `WAYAKIT B2B KSA: header and footer`: exactly **1** record, **Active**, **Website = B2B KSA**.
- [ ] 2.7 *Website › Configuration › Websites* › B2B KSA: **Homepage URL = `/home`**; the favicon (small icon in the browser tab) is the WAYAKIT mark.
- [ ] 2.8 *CRM › Configuration › Tags*: **B2B KSA web** exists.

## 3. System parameters (by hand, staging only)

*Settings › Technical › System Parameters* (developer mode).

- [ ] 3.1 Do **not** create `wayakit_website_ksa_b2b.form_email_to` yet (section 7.1 tests the fallback first). If 0.6 found it in prod, it is in staging too: note it, and for 7.1 **delete it in staging only**.
- [ ] 3.2 Later, at 7.2: **New** › Key `wayakit_website_ksa_b2b.form_email_to` (exact) › Value `b2b.ksa.dest1@example.com, b2b.ksa.dest2@example.com` (fake addresses; note the space after the comma) › Save.
- [ ] 3.3 Later, at 7.9: **New** › Key `wayakit_website_ksa_b2b.lead_team_id` › Value = id of a **KSA** sales team from 0.7 (a number only) › Save.
- [ ] 3.4 Later, at 12.12 (1.0.1): **New** › Key `wayakit_website_ksa_b2b.lead_notify_users` › Value = the **logins** of two existing internal users, comma separated (see 12.11). Do not create it before section 12.

## 4. Reaching B2B KSA in staging

- [ ] 4.1 **Before anything else**, from a terminal (hits whatever website staging shows to an anonymous visitor): **expected** every line `404` except `/` (`200`, that website's own home), and the title of `/` is **not** a B2B KSA title.
  ```
  for p in $PAGES; do printf '%-60s %s\n' "$p" "$(curl -s -o /dev/null -w '%{http_code}' "$STAGING_URL$p")"; done
  curl -s "$STAGING_URL/" | grep -o '<title>[^<]*</title>'
  ```
- [ ] 4.2 Logged in: backend *Website* app › website switcher › **B2B KSA**, or open `$STAGING_URL/website/force/$B2B_KSA_ID?path=/`. **Expected:** the B2B KSA home in the frontend. Note which worked.
- [ ] 4.3 (Only for logged-out checks and the curl commands of 5.4 / 7.13) *Websites* › B2B KSA › **Domain** = `$STAGING_URL` › Save. **Staging only, never in prod.** Undo it (empty the field) at the end of the session, otherwise the staging URL keeps showing B2B KSA to everybody.

## 5. Pages (desktop, window 1280 px or wider)

- [ ] 5.1 Open each of the 22 URLs on B2B KSA. For each: no error, tab title as in the table, the **design header** (top strip "Shopping for your home? Visit our online store →" with WhatsApp and e-mail, logo, menu *Industries ▾ / Products / Science & proof / Certifications / About us / Contact*, button **Book a DEMO**), the **design footer** (dark, 4 columns, "© 2026 Advanced Cleaning Solutions Company, LLC") and the round **WhatsApp button** bottom-right. Odoo's standard header/footer are **not** shown; the header appears **once**.
- [ ] 5.2 **Active menu entry**: the current section is highlighted in blue: Products on `/products`, Industries on every `/industries/...` page, nothing highlighted on `/press` and `/home` (they have no menu entry). Write down any page where the highlight is wrong.
- [ ] 5.3 `/` shows the same content as `/home`. An unknown URL (`/no-such-page-qa`) shows Odoo's 404 page, no error trace.
- [ ] 5.4 (After 4.3) Logged out, from a terminal. **Expected:** all `200`, then the counts in the comments:
  ```
  for p in $PAGES; do printf '%-60s %s\n' "$p" "$(curl -s -o /dev/null -w '%{http_code}' "$STAGING_URL$p")"; done
  curl -s "$STAGING_URL/home" | grep -c 'wks wks-header'     # 1 (header once)
  curl -s "$STAGING_URL/home" | grep -c 'wks wks-footer'     # 1 (footer once)
  curl -s "$STAGING_URL/home" | grep -c 'class="wks-wa"'     # 1 (WhatsApp button)
  curl -s "$STAGING_URL/home" | grep -c '<header id="top"'   # 0 (no Odoo header)
  curl -s -o /dev/null -w '%{http_code}\n' "$STAGING_URL/wayakit_website_ksa_b2b/static/src/img/logo-blue.png"   # 200
  ```
- [ ] 5.5 Developer tools › *Console*: **no errors** on any of the 22 pages; *Network*: no `404` for `/wayakit_website_ksa_b2b/static/...` or the Google Fonts (Cairo) CSS. Headings and text use the **Cairo** font (a deliberate KSA choice, not a bug).
- [ ] 5.6 Every link of the header, of the Industries dropdown and of the footer opens the right page (dropdown: Aviation, Transportation, Facilities management, Hajj & Umrah, Industrial, Tailor-made solution → `/contact`). External links open the right target: `https://wayakit.sa`, `https://wa.me/966545754908`, `mailto:contact@wayakit.com`, Instagram / Facebook / LinkedIn. Since 1.0.5 no footer link goes to `#`: "Privacy policy" and "Terms of service" open the wayakit.sa store pages in a new tab and "Work with us" opens `/jobs` (section 16).
- [ ] 5.7 **Industries dropdown** (desktop): opens on hover and on click, closes on click outside and with **Esc**; clicking an item navigates.
- [ ] 5.8 Floating WhatsApp button stays visible while scrolling and never covers a form's submit button.

## 6. Pages on a phone (390 px)

Chrome DevTools › device toolbar › width **390**, or a real phone after 4.3.

- [ ] 6.1 All 22 pages: **no horizontal scroll**, no cut text, images not stretched or flipped wrongly.
- [ ] 6.2 Header: menu hidden, **hamburger** (three lines) shown. Tap: the menu opens as a vertical list; tap again, tap outside or **Esc**: closes.
- [ ] 6.3 Inside the open menu, **Industries** opens as an accordion; tapping an item navigates and closes the menu.
- [ ] 6.4 Forms (home and `/contact`) are one column, the privacy checkbox can be tapped, the WhatsApp button does not hide the submit button.

## 7. Forms: e-mail (`mail.mail`) + CRM lead

Submit from a **private window** after 4.3 (anonymous visitor, the real case), or logged in if 4.3 was not done; note which. After each submission check:
1. developer mode › *Settings › Technical › Emails* (remove default filters, newest first) and/or the build's **Mails** tab;
2. *CRM* › switch the company (top-right) to **Advanced Solutions for Detergents LLC** › *Leads* or *Pipeline* (remove the "My Pipeline" filter);
3. the build log, for `wayakit_website_ksa_b2b:` lines.

**Expected e-mail** for every accepted submission (after 7.2):
- **To** = exactly `b2b.ksa.dest1@example.com,b2b.ksa.dest2@example.com`; **Cc / Bcc empty**; no attachment.
- **Reply-To** = the visitor's e-mail in lowercase, without name.
- **From** = `"Advanced Solutions for Detergents LLC form submission" <company e-mail from 0.3>` (a Mexican company name here is a failure).
- **Subject** as in the table below. **Status** Sent (or Outgoing), not Exception.
- **Body**: "This message has been posted on your website!", then one `Label : value` line per field you filled (`Page`, `Company`, `Name`, `email`, `Phone`, `Industry`, `City`, `Message`, `Privacy policy : Accepted`).

**Expected lead** for every accepted submission: exactly **one** new lead, company **Advanced Solutions for Detergents LLC**, tag **B2B KSA web**, **Salesperson empty**, **Sales Team empty** (until 7.9), Medium **Website**, name `<Kind> — B2B Test Co`, contact name / company / e-mail / phone filled, **Internal notes** = `Request: <Kind>` then one `Label: value` line per field. **Type**: without a team, **Lead** if *CRM › Configuration › Settings › Leads* is ticked (it shows under *CRM › Leads*), otherwise **Opportunity** (it shows in *Pipeline*); with a team (7.9), **Lead** if that team has *Leads* ticked, otherwise **Opportunity**. Write down which setting staging has and which type you got.

| Form | Mode | Subject | Lead name starts with |
|---|---|---|---|
| Home `/home#contact` | (only one) | `B2B KSA web — Quotation` | `Quotation — ` |
| `/contact` | **Book a DEMO** (selected on load) | `B2B KSA web — DEMO` | `DEMO — ` |
| `/contact` | **Request a quotation** | `B2B KSA web — Quotation` | `Quotation — ` |
| `/contact` | **Other question** | `B2B KSA web — Question` | `Question — ` |

**A. Recipients**

- [ ] 7.1 **Fallback (no parameter).** With no `form_email_to` parameter (3.1), submit the home form once. **Expected:** thank-you message; e-mail **To = company e-mail of 0.3**; build log WARNING `wayakit_website_ksa_b2b: system parameter wayakit_website_ksa_b2b.form_email_to is empty, form of website <id> sent to the company address`; the lead is created as usual.
- [ ] 7.2 Create the parameter (3.2). Submit the home form again. **Expected:** To = both fake addresses, company e-mail **not** added, no new WARNING.
- [ ] 7.3 Change the value to `not-an-address, b2b.ksa.dest1@example.com` › submit. **Expected:** To = `b2b.ksa.dest1@example.com` only. Then `solo-texto` (no valid address) › submit. **Expected:** To = company e-mail, WARNING `... is invalid ...`. Restore the value of 3.2.

**B. Each form and mode** (parameter as in 3.2)

- [ ] 7.4 **Home form**: Company, Name, Email, Phone, Industry = "Hajj & Umrah", Message with **two lines and `<b>test</b>`**, tick privacy › **Contact me →**. **Expected:** the form is replaced by "Thank you! Our team will contact you soon…"; the browser stays on the page (no JSON, no `/website/form/...` URL). E-mail + lead as above; in both, `<b>test</b>` shows as **literal text, not bold**.
- [ ] 7.5 **`/contact`, DEMO** (do not touch the chips): fill everything incl. **City** = "Jeddah" › **Send — Book a DEMO**. **Expected:** Subject `B2B KSA web — DEMO`, lead `DEMO — B2B Test Co`, body and notes include `City`, `Page : Contact`.
- [ ] 7.6 **`/contact`, Request a quotation**: reload, click the chip › the button reads "Send — Request a quotation" › submit. **Expected:** Subject exactly `B2B KSA web — Quotation` (not DEMO, not two subjects joined, no stray `subject` line in the body), lead `Quotation — …`.
- [ ] 7.7 **`/contact`, Other question**: reload, click "Other question" › submit. **Expected:** Subject `B2B KSA web — Question`, lead `Question — …`. Then reload › Quotation › back to DEMO › submit: Subject `… — DEMO`.
- [ ] 7.8 **Optional fields empty**: on `/contact` fill only Email + privacy › submit. **Expected:** accepted; lead name `DEMO — b2b.ksa.qa+N@example.com` (the e-mail, as no company or name was given). Odoo pre-fills an empty Phone box with the country prefix (e.g. `+966`): leave it as it is. **Expected:** the lead **Phone is empty** and the Internal notes have **no** `Phone:` line (the e-mail body may still show `Phone : +966`, that is Odoo's own text).
- [ ] 7.9 **Sales team**: create `lead_team_id` (3.3) › submit once. **Expected:** the lead has that **Sales Team**, Salesperson still empty, Type as described above for a team (open the team in *CRM › Configuration › Sales Teams* to see whether *Leads* is ticked; do not change it). Then set the value to the id of a team of **another company** (e.g. a Mexican team) › submit. **Expected:** lead without team, WARNING `names a team of another company` in the log. Delete the parameter afterwards.
- [ ] 7.10 **Required fields**: home form without Company, without Name, without Email, without Industry, with privacy unticked, and with Email = `test-without-at`; `/contact` without Email and with privacy unticked. **Expected:** the browser blocks each one; **no** new e-mail, **no** new lead (count before / after).
- [ ] 7.11 **Double click** the submit button. **Expected:** exactly one e-mail and one lead.
- [ ] 7.12 **One lead per e-mail**: count the e-mails and the leads created in section 7: the numbers match (every accepted submission = 1 e-mail + 1 lead).

**C. Abuse protection** (parameter as in 3.2)

- [ ] 7.13 **No recipient in the page** (logged out, after 4.3). **Expected:** `dest=0`, `email_to_empty=1`, `model=1` on both lines:
  ```
  for p in /home /contact; do
    html="$(curl -s "$STAGING_URL$p")"
    printf '%-10s dest=%s email_to_empty=%s model=%s\n' "$p" \
      "$(printf '%s' "$html" | grep -c 'b2b.ksa.dest')" \
      "$(printf '%s' "$html" | grep -c 'name="email_to" value=""')" \
      "$(printf '%s' "$html" | grep -c 'data-model_name="mail.mail"')"
  done
  ```
- [ ] 7.14 **Tampered recipient**: DevTools › Elements › set the hidden `email_to` value of the home form to `b2b.ksa.attacker@example.com` › submit. **Expected:** rejected with an error (the page signs an empty recipient, so Odoo's signature check fails), **no** e-mail and **no** lead (count before / after). Never `attacker` in To / Cc / Bcc. Write down what the visitor sees.
- [ ] 7.15 **Injected Cc**: add `<input type="hidden" name="email_cc" value="b2b.ksa.cc@example.com">` inside the form › submit. **Expected:** rejected (error shown), no e-mail, no lead. Write down what the visitor sees.
- [ ] 7.16 **Injected attachment**: add `<input type="hidden" name="attachment_ids" value="1">` inside the form › submit. **Expected:** accepted, but the e-mail has **no attachment** (open it in *Technical › Emails* › *Attachments*). This is a security check: without the module's filter, any stored file could be mailed out.
- [ ] 7.17 **Spam protection**: if reCAPTCHA (or Turnstile) is installed in staging, a normal submission works. If not installed, write it down: it is a go-live blocker (10.4).
- [ ] 7.18 **Lead failure never loses the e-mail** (information, only if the developer gives a safe way to simulate it in staging; otherwise write "covered by the automated test `test_lead_failure_keeps_mail_and_success`").

## 8. Other websites are not affected

Use the website switcher (never the real domains). Compare with 0.2.

- [ ] 8.1 **KSA Website** (appointments): `/` still shows its **appointments** home with its normal header/footer; **no** B2B KSA header, footer or WhatsApp button; Homepage URL unchanged. `/home`, `/products`, `/contact`, `/industries/aviation` are 404 or the page that existed before (0.5), never a B2B KSA page. An appointment page still opens (do not book).
- [ ] 8.2 **B2B MX**: `/` and `/inicio` show the Mexican B2B home with **its** header (`.wk`) and footer, once; nothing from B2B KSA; `/cotizar` form looks as before. Do **not** submit the MX form unless you need to; if you do, its e-mail goes to the MX parameter recipients and **no** KSA lead is created.
- [ ] 8.3 Every other website (Kit Pets KSA, WAYAKIT MX, My Website): same as 8.1.
- [ ] 8.4 On each: *Console* with no new errors, no visual change to headings, buttons or form fields (the module's CSS/JS load on every website but are scoped to `.wks`).
- [ ] 8.5 *Site › Pages* on each other website: none of the 22 module pages listed.

## 9. Website editor and upgrade

- [ ] 9.1 On `/about` › **Edit** › change a heading (add " QA") and replace one image › **Save**. **Expected:** saved, visible after reload, also logged out.
- [ ] 9.2 In edit mode, click the header and the footer. **Expected:** they cannot be edited and **no** Header / Footer option panels appear. If they do, change nothing and report it.
- [ ] 9.3 In edit mode, click inside the `/contact` form. Change nothing. Save, reload, view the source: the form still has `data-model_name="mail.mail"` and an **empty** `email_to`. Submit it once: e-mail + lead as in section 7, the DEMO / Quotation / Question chips still work.
- [ ] 9.4 *Console*: no errors when entering edit mode, saving and leaving it; dropdown, hamburger and form chips work after leaving edit mode without reloading.
- [ ] 9.5 **Upgrade**: *Apps* › Wayakit - B2B KSA Website › **Upgrade**. **Expected:** no error; build log `bound 23 views, 22 pages, 0 menus to website <id> (first bind: False, recreated: False)`.
- [ ] 9.6 After 9.5: the edit of 9.1 **survived** (only true for an upgrade at the same version; the upgrade **from 1.0.0 to 1.0.1** of section 12 resets `/about` and drops it, that is expected); Homepage URL still `/home`; header still once (`grep -c 'wks wks-header'` = 1); one form submission still gives e-mail + lead; the tag **B2B KSA web** still exists (if you renamed it in the CRM before upgrading, the new name is kept).
- [ ] 9.7 (Information) Edit a text of the header or footer if the editor allows it, save, upgrade as in 9.5, write down whether it survived (expected: overwritten, header/footer changes are made in code).
- [ ] 9.8 *Site › Pages*: still exactly one page per URL on B2B KSA.

## 10. Go-live blockers (not code; tracked here, owner decides)

- [ ] 10.1 Since 1.0.5 (section 16): **Privacy policy** → the WAYAKIT Saudi Arabia store policy on wayakit.sa (Mafer 2026-12-10), **Terms of service** → the store Terms of Use on wayakit.sa, **"Work with us"** → `/jobs` on B2B KSA (Mafer 2026-12-13). Open data point for Mafer before go-live: `/jobs` lists only the KSA jobs she publishes for this website (16.10). Open point for Mafer / area lead: that policy's text names only https://wayakit.sa, not the B2B site's forms nor the Google Maps embed on `/contact` (Saudi PDPL); a line may need adding in Salla.
- [ ] 10.2 **All public copy, claims, figures, images and the thank-you message** must be **reviewed and approved by an area lead** before go-live (see the module's CLAUDE.md "Pending": science claims, press items, Hajj imagery, footer company name "Advanced Cleaning Solutions Company, LLC" vs the Odoo company name).
- [ ] 10.3 **Prod setup by hand** (Mafer): create the website B2B KSA in prod as in section 1, then `form_email_to` with the real recipients (never in code, page or this file), optionally `lead_team_id`; company e-mail set (0.3); outgoing mail server working. After the 1.0.1 upgrade: `lead_notify_users` = Luisa's and Sandra's Odoo **logins** (never written in this file), then 12.17.
- [ ] 10.4 **Spam protection**: reCAPTCHA / Turnstile keys must allow the final domain (`sa.wayakit.com`), otherwise every real submission fails with "Suspicious activity".
- [ ] 10.5 **Domain**: Cloudflare `sa` record → `wayakit-wayakit.odoo.com`, odoo.sh custom domain, domain set on B2B KSA (recipe: B2B MX CLAUDE.md "Live").
- [ ] 10.6 After go-live: **one** real test submission with fake data from a private window; the inboxes receive it (check spam); the lead appears in the KSA CRM with the tag. Delete the test lead and e-mails afterwards.

## 11. Uninstall (staging only, at the very end)

In prod an uninstall deletes the pages and every editor change on them; it cannot be undone.

- [ ] 11.1 Before: on B2B KSA, *Site › Pages* › clone one module page (e.g. `/about` → `/about-copy-qa`). Record its URL.
- [ ] 11.2 *Apps* › Wayakit - B2B KSA Website › **Uninstall**. **Expected:** no error.
- [ ] 11.3 B2B KSA: the 22 pages are gone (404); write down whether the clone of 11.1 is gone or left behind.
- [ ] 11.4 B2B KSA **Homepage URL is empty** again (cleared by the module because it still pointed to `/home`); `/` shows Odoo's default page with the standard header/footer; no WhatsApp button.
- [ ] 11.5 The **website record B2B KSA itself still exists** (the module never deletes it), and the leads created in section 7 are still in the CRM. Write down whether the tag **B2B KSA web** was removed from them.
- [ ] 11.6 Other websites (section 8) unchanged; *Technical › Views*: no view `WAYAKIT B2B KSA: header and footer` or `WAYAKIT B2B KSA · …` left.
- [ ] 11.7 Reinstall the module (section 2) if staging must keep working: build log shows `first bind: True` again and Homepage URL is `/home` again.

## 12. Upgrade 17.0.1.0.0 → 17.0.1.0.1 (real images, SASO certificate number, new-lead notification)

What changed: home "OUR CLIENTS BACK US" shows 5 logos (SGS, Swissport, SAUDIA, Petco, KAUST); the 18 press cards (5 on `/home`, 13 on `/press`) show the photo of their article (same photos as the B2B MX press section); founders on `/about` and the home team cards use the teal-circle portraits; every Environmental Circle seal (6 hero rings on `/certifications`, 6 tier cards, home section 07) is the real **English** seal. The SASO **Certificate No.** (was "[to confirm]") now shows the real Product Conformity Certificate number **39186-098-26-2643785** on `/home`, `/science` and the 15 `/industries/...` pages. New optional system parameter `lead_notify_users`: the listed internal users follow each new B2B KSA lead and get one Odoo notification (12.11 to 12.17).
The pages are "noupdate", so the migration `migrations/17.0.1.0.1/post-migrate.py` re-reads **20 pages** from the code: `/home`, `/press`, `/about`, `/certifications`, `/science` and the 15 `/industries/...` pages. **Any website-editor edit on those 20 pages is discarded**; only `/products` and `/contact` keep theirs.

- [ ] 12.0 (PRODUCTION, read-only, by Claude via MCP, **before** the prod upgrade) For the 20 views `wayakit_website_ksa_b2b.page_home / page_press / page_about / page_certifications / page_science / page_industry_transportation / page_industry_facilities / page_industry_industrial / page_sector_aviation / page_sector_hajj_umrah / page_sector_airports / page_sector_ground_transportation / page_sector_maritime / page_sector_facilities_management / page_sector_restaurants / page_sector_hotels / page_sector_spas / page_sector_sports / page_sector_defense / page_sector_industrial_facilities`: `arch_updated` and `write_date`. **Expected:** `arch_updated` false and `write_date` = install time on all 20. If one was edited in the editor, tell Mafer what will be lost before upgrading.
- [ ] 12.1 Staging, module already installed at 1.0.0: *Apps* › Wayakit - B2B KSA Website › **Upgrade** (or the build does it). **Expected:** no error; build log has `Running upgrade [17.0.1.0.1>] post-migrate` and `wayakit_website_ksa_b2b: 20 page views reset to the 1.0.1 arch` (no `not found, not reset` / `has no arch_fs` WARNING). If the module was **not** installed yet, install it (section 2): no migration line then, and the pages already come with the images and the number. Write down which case it was.
- [ ] 12.2 After 12.1, if 9.1 was done before: the " QA" heading on `/about` is **gone** (expected, see above); an editor edit on `/products` or `/contact` is **still there**.
- [ ] 12.3 `/home` at 1280 px and at 390 px (phone or DevTools): 5 logo cards, each logo centred, not stretched, not cut, readable; at 390 px two per row (KAUST alone on the last row). SAUDIA is the airline logo (palm + swords, "SAUDIA", SkyTeam mark), not "Saudia Technic".
- [ ] 12.4 `/home` press tabs 1 to 6 and every article of `/press` (both tabs, "In Saudi media" and "International"): each shows a photo, never the "[Article image pending]" stamp; the photo fits its frame (no white bands, faces and the Líderes Mexicanos cover title not cut off at the top).
- [ ] 12.5 `/about` "Meet our founders" and the two team cards on `/home` show the teal-circle portraits of Luisa Javier and Sandra Medina.
- [ ] 12.6 `/certifications`: the 6 rings of the hero card show the seals in order green, blue, bronze / silver, gold, platinum, and so do the 6 tier cards and the home section 07. Every seal reads "WAYAKIT" (uppercase) and "ENVIRONMENTAL CIRCLE" in English. The seal files kept their names in 1.0.1: if you still see the old leaf seals, do a hard refresh (Cmd+Shift+R) before reporting. (Since 1.0.2 the seals have new file names: see section 13.)
- [ ] 12.7 Terminal (needs the domain of 4.3): no placeholder text left and no broken image. **Expected:** `0` on the 4 lines, then `all 200`.
  ```
  for p in /home /press /about /certifications; do printf '%-16s %s\n' "$p" "$(curl -s "$STAGING_URL$p" | grep -c -e 'Article image pending' -e 'wks-ref-label' -e 'press-placeholder-molecules' -e 'team-luisa-javier' -e 'team-sandra-medina')"; done
  for u in $(for p in /home /press /about /certifications; do curl -s "$STAGING_URL$p"; done | grep -o '/wayakit_website_ksa_b2b/static/src/img/[A-Za-z0-9_.-]*' | sort -u); do printf '%s %s\n' "$(curl -s -o /dev/null -w '%{http_code}' "$STAGING_URL$u")" "$u"; done | grep -v '^200 ' || echo "all 200"
  ```
- [ ] 12.8 *Console* on the 4 pages: no errors, no 404 under `/wayakit_website_ksa_b2b/static/src/img/`.
- [ ] 12.9 (Content sign-off, not a test: owner decides) The client logos are other companies' trademarks (confirm permission to show them), the seals carry "JUN 2020", the press photos come from third-party articles (one is a magazine cover with other people on it). All of it is external-facing: an area lead must approve it before the site goes public.

**SASO certificate number**

- [ ] 12.10 `/home` section "Regulations" (Certificate No.), `/science` SASO block, one industry page (e.g. `/industries/transportation`) and one sector page (e.g. `/industries/aviation`): the number reads exactly **39186-098-26-2643785**; on `/science` the SASO line reads "Product Conformity Certificate (COC) No. 39186-098-26-2643785 · Technical Regulation for Detergents."; no "[to confirm]" next to Certificate No. anywhere. Terminal (needs the domain of 4.3). **Expected:** `1 0` on each of the 17 lines (number once, no `to confirm]`):
  ```
  for p in /home /science $(printf '%s\n' $PAGES | grep '^/industries/'); do printf '%-60s %s %s\n' "$p" "$(curl -s "$STAGING_URL$p" | grep -o '39186-098-26-2643785' | wc -l | tr -d ' ')" "$(curl -s "$STAGING_URL$p" | grep -c 'to confirm]')"; done
  ```

**New-lead notification** (`lead_notify_users`). Staging intercepts e-mail: read notification e-mails in the build's **Mails** tab. **No step creates users.**

- [ ] 12.11 Pick two **existing internal** users of the KSA company (e.g. yours and a colleague's who agreed; *Settings › Users*: not a portal user, *Allowed Companies* includes Advanced Solutions for Detergents LLC). Note their **login** (not the name) and, in their *Preferences*, *Notification* = "Handle by Emails" or "Handle in Odoo". Call them `$NOTIFY_LOGIN_1` / `$NOTIFY_LOGIN_2` below; do not write the logins here.
- [ ] 12.12 **Parameter empty / missing** (3.4 not done yet): submit the home form once (fake data, section 7). **Expected:** e-mail + lead as in section 7, the lead's chatter has **no** "New lead from the B2B KSA website" message, its *Followers* count is 0, no `lead_notify_users` WARNING in the build log.
- [ ] 12.13 Create the parameter (3.4) with value `$NOTIFY_LOGIN_1, $NOTIFY_LOGIN_2` (try one of them in UPPER CASE: matching ignores case). Submit `/contact` › DEMO with fake data (`b2b.ksa.qa+N@example.com`, company "B2B Test Co", phone `+966500000000`). **Expected:**
  - the form e-mail is unchanged (To = parameter of 3.2, one e-mail) and one lead `DEMO — B2B Test Co` with tag **B2B KSA web**;
  - the lead's **Followers** (top-right of the chatter) = exactly the two users. **Not** the company "Advanced Solutions for Detergents LLC", not the visitor. Write down the follower list;
  - **one** chatter message, author **Advanced Solutions for Detergents LLC** (never "Public user"), text "New lead from the B2B KSA website: DEMO — B2B Test Co" then Mode: DEMO, Company, Contact, Email, Phone;
  - each user is notified per their preference: an e-mail in the **Mails** tab addressed to that user only (Handle by Emails) or a message in their Odoo *Inbox* (Handle in Odoo). The visitor's address receives **nothing** besides the normal flow (no notification e-mail to `b2b.ksa.qa+N@example.com`);
  - build log `wayakit_website_ksa_b2b: lead <id> notified to 2 user(s)`.
- [ ] 12.14 **Escaping**: submit the home form with Company `<b>QA Co</b>`. **Expected:** the notification shows `<b>QA Co</b>` as literal text (not bold), in the chatter and in the notification e-mail.
- [ ] 12.15 **Unknown login**: change the value to `$NOTIFY_LOGIN_1, b2b.ksa.unknown@example.com` › submit once. **Expected:** lead created and `$NOTIFY_LOGIN_1` notified as in 12.13; build log WARNING `... lead_notify_users lists b2b.ksa.unknown@example.com, which is no active internal user: not notified`. (Optional, only if such a user already exists: a portal user's login or a user without the KSA company gives the same kind of WARNING; never create one for this.)
- [ ] 12.16 **Later replies**: on the lead of 12.13, as one of the two users, *Send message* "QA reply (test)" (it goes to followers only; the lead has no customer). **Expected:** the other user is notified; the company e-mail address (0.3) does **not** receive it (Mails tab). Then empty the parameter (or delete it) and submit once more: no notification message, no follower (as 12.12).
- [ ] 12.17 (PRODUCTION, after the prod upgrade, by hand: Mafer) Set `lead_notify_users` to Luisa's and Sandra's **logins**. Then the first real submission (10.6) must show both as followers with one notification message; the form e-mail still goes to `form_email_to`. If a WARNING `lists ... not notified` appears in the log, the login is wrong or the user is not internal/KSA.

## 13. Upgrade 17.0.1.0.1 → 17.0.1.0.2 (seals renamed, "CERTIFIED COMPANIES" removed)

What changed: (1) the 6 Environmental Circle seals have **new file names** `seal-circle-<tier>.png` (same pictures as 1.0.1). 1.0.1 replaced the pictures but kept the old names `seal-<tier>-circle.png`, so browsers kept showing the old design seals from their cache (Mafer: only bronze looked right). (2) The "CERTIFIED COMPANIES" section (5 "[Logo]" boxes) is **removed** from `/certifications` (Mafer's decision). The migration `migrations/17.0.1.0.2/post-migrate.py` re-reads **2 pages** from the code: `/home` and `/certifications`. **Any website-editor edit on those 2 pages is discarded**; the other 20 pages keep theirs.

- [ ] 13.0 (PRODUCTION, read-only, by Claude via MCP, **before** the prod upgrade) Views `wayakit_website_ksa_b2b.page_home` and `wayakit_website_ksa_b2b.page_certifications`: `arch_updated` and `write_date`. **Expected:** `arch_updated` false on both and `write_date` = the 1.0.1 upgrade time (2026-12-10). If one was edited in the editor, tell Mafer what will be lost before upgrading.
- [ ] 13.1 Staging, module at 1.0.1: *Apps* › Wayakit - B2B KSA Website › **Upgrade** (or the build does it). **Expected:** no error; build log has `Running upgrade [17.0.1.0.2>] post-migrate` and `wayakit_website_ksa_b2b: 2 page views reset to the 1.0.2 arch` (no `not found, not reset` / `has no arch_fs` WARNING). If the DB was still at 1.0.0, the log shows the 1.0.1 line (20 views) **and** then the 1.0.2 line (2 views). Write down which case it was.
- [ ] 13.2 Open `/home` in the browser, then **hard refresh** (Cmd+Shift+R; on a phone: close the tab and open the page again). Section "07 CERTIFICATIONS": 6 cards, in order Green, Blue, Bronze, Silver, Gold, Platinum, each seal reads "WAYAKIT" (uppercase), "ENVIRONMENTAL CIRCLE" and its level name in English, the colour of the card's name. No leaf/molecule seal (the old design) anywhere.
- [ ] 13.3 `/certifications` after a hard refresh: the hero card shows **6 seals** (green, blue, bronze / silver, gold, platinum) and the "Get to know the different seals" steps show the same 6 seals, each above its "LEVEL n OF 6" card. Check at 1280 px and at 390 px.
- [ ] 13.4 DevTools › *Network*, filter `seal`, reload `/home` and `/certifications`. **Expected:** every request is `seal-circle-<tier>.png` with status **200**; no request to `seal-<tier>-circle.png`, no 404.
- [ ] 13.5 `/certifications`, scroll to the bottom: **no "CERTIFIED COMPANIES"** title and no "[Logo]" boxes. The section "03 SUSTAINABILITY WITH VALUE" (4 cards: Volume of sustainable products used, Environmental savings generated, Evidence for ESG reports, Sustainability recognition) is followed **directly** by the dark band "Would you like to certify your business?". The rest of the page (hero, seals, "02 SUSTAINABILITY IMPACT CATEGORIES" tabs) looks as before.
- [ ] 13.6 Terminal (needs the domain of 4.3). **Expected:** line 1 `0`, line 2 `0 0`, then `200` six times, then `404` six times.
  ```
  curl -s "$STAGING_URL/certifications" | grep -c -i -e 'CERTIFIED COMPANIES' -e '\[Logo\]' -e 'wks-certifications-companies'
  echo "$(curl -s "$STAGING_URL/home" | grep -c -E 'seal-(green|blue|bronze|silver|gold|platinum)-circle') $(curl -s "$STAGING_URL/certifications" | grep -c -E 'seal-(green|blue|bronze|silver|gold|platinum)-circle')"
  for t in green blue bronze silver gold platinum; do curl -s -o /dev/null -w '%{http_code} new %{url_effective}\n' "$STAGING_URL/wayakit_website_ksa_b2b/static/src/img/seal-circle-$t.png"; done
  for t in green blue bronze silver gold platinum; do curl -s -o /dev/null -w '%{http_code} old %{url_effective}\n' "$STAGING_URL/wayakit_website_ksa_b2b/static/src/img/seal-$t-circle.png"; done
  ```
- [ ] 13.7 An editor edit on another page (e.g. `/products` or `/about`, from 9.1) is **still there** after the upgrade; only `/home` and `/certifications` were reset.
- [ ] 13.8 (PRODUCTION, after the prod upgrade, by hand) Repeat 13.2 to 13.5 on prod (logged in, since the site has no public domain yet). If a seal still looks old, try a private window first: that is the browser cache, not the code.

## 14. Upgrade 17.0.1.0.2 → 17.0.1.0.3 (/science renamed "Science & proof")

What changed: the `/science` section is called **"Science & proof"** (was "Science & certifications", which sat right next to "Certifications" in the menu). Changed: the header menu entry and the footer link (header/footer are not "noupdate": the upgrade updates them by itself), the eyebrow at the top of `/science` ("SCIENCE & PROOF"), the page name in *Website › Site › Pages* ("WAYAKIT B2B KSA · Science & proof") and the browser tab title ("Science & proof · WAYAKIT Saudi Arabia"). The URL stays `/science`; the `/certifications` page does not change. The migration `migrations/17.0.1.0.3/post-migrate.py` writes the page name and tab title and re-reads **1 page** from the code: `/science`. **Any website-editor edit on `/science` is discarded** (also a tab title set by hand in *Optimize SEO*: it is replaced, and the old value is written to the build log as a WARNING); the other 21 pages keep theirs.

- [ ] 14.0 (PRODUCTION, read-only, by Claude via MCP, **before** the prod upgrade) View `wayakit_website_ksa_b2b.page_science`: `arch_updated`, `write_date` and `website_meta_title`. **Expected:** `arch_updated` false, `write_date` = the 1.0.1 upgrade time (2026-12-10), `website_meta_title` = "Science & certifications · WAYAKIT Saudi Arabia". If the page was edited in the editor or the tab title was changed by hand, tell Mafer what will be lost before upgrading.
- [ ] 14.1 Staging, module at 1.0.2: *Apps* › Wayakit - B2B KSA Website › **Upgrade** (or the build does it). **Expected:** no error; build log has `Running upgrade [17.0.1.0.3>] post-migrate` and `wayakit_website_ksa_b2b: 1 page views reset to the 1.0.3 arch`, and **no** WARNING `not found`, `has no arch_fs` or `/science meta title ... replaced`. If the DB was still at an older version, the 1.0.1 / 1.0.2 lines come first. Write down which case it was.
- [ ] 14.2 Any B2B KSA page at 1280 px: the menu reads *Industries ▾ / Products / **Science & proof** / Certifications / About us / Contact*; the footer column "Company" reads Products / **Science & proof** / Certifications / Press / About us / Work with us. "Science & certifications" appears **nowhere**. At 390 px open the menu (☰): same order.
- [ ] 14.3 Click **Science & proof** in the menu: it opens `/science`, the entry is highlighted as the current section, the eyebrow above "Where science solves hygiene." reads **SCIENCE & PROOF**, and the browser tab reads **Science & proof · WAYAKIT Saudi Arabia**. Click **Certifications**: it opens `/certifications` (tab "Certifications · WAYAKIT Saudi Arabia", page unchanged). Same with the two footer links.
- [ ] 14.4 *Website › Site › Pages* (B2B KSA): the `/science` row is named "WAYAKIT B2B KSA · Science & proof", URL `/science`, published.
- [ ] 14.5 Terminal (needs the domain of 4.3). **Expected:** line 1 `0` on every page; line 2 `2` on every page except `/science` (`3` or more there: title and meta tags too; the menu writes a plain `&`, the title `&amp;`, both are counted); then the `<title>` line of `/science`.
  ```
  for p in $PAGES; do printf '%-60s %s %s\n' "$p" "$(curl -s "$STAGING_URL$p" | grep -ciE 'science (&|&amp;) ?certifications')" "$(curl -s "$STAGING_URL$p" | grep -oE 'Science (&|&amp;) proof' | wc -l | tr -d ' ')"; done
  curl -s "$STAGING_URL/science" | grep -o '<title>[^<]*</title>'
  ```
- [ ] 14.6 An editor edit on another page (e.g. `/products` or `/about`, from 9.1) is **still there** after the upgrade; only `/science` was reset.
- [ ] 14.7 (PRODUCTION, after the prod upgrade, by hand) Repeat 14.2 to 14.4 on prod (logged in, since the site has no public domain yet).


## 15. Upgrade 17.0.1.0.3 → 17.0.1.0.4 (lighter pictures: WebP)

What changed: every picture of the site is now a **.webp** file (same name, new ending), resized to the size it is really shown at, so the pages load much faster (measured locally, after scrolling the whole page at 1440 px: `/home` 1826 → 474 KB, `/press` 369 → 135 KB, all 22 pages 18.4 → 6.2 MB). The pictures must look **the same** as before. Only the favicon (the small icon in the browser tab) stays a PNG. The migration `migrations/17.0.1.0.4/post-migrate.py` re-reads **all 22 pages** from the code. **Any website-editor edit on any B2B KSA page is discarded**, `/products` and `/contact` included.

- [ ] 15.0 (PRODUCTION, read-only, by Claude via MCP, **before** the prod upgrade) The 22 views `wayakit_website_ksa_b2b.page_*`: `arch_updated` and `write_date`. **Expected:** `arch_updated` false on all 22. If any page was edited in the editor, tell Mafer what will be lost before upgrading.
- [ ] 15.1 Staging, module at 1.0.3: *Apps* › Wayakit - B2B KSA Website › **Upgrade** (or the build does it). **Expected:** no error; build log has `Running upgrade [17.0.1.0.4>] post-migrate` and `wayakit_website_ksa_b2b: 22 page views reset to the 1.0.4 arch`, and **no** WARNING `not found, not reset` / `has no arch_fs`. If the DB was older, the earlier lines come first. Write down which case it was.
- [ ] 15.2 Open every page of section 5 at 1280 px or wider with a **hard refresh** (Cmd+Shift+R). **Expected:** no broken-picture icon, no empty box where a photo was; header and footer logos sharp; on `/home` click each of the 6 industry tabs and the 6 press tabs, on `/press` click every tab, open the *Industries ▾* menu: every picture appears. The hero photos, seals, founder portraits, client logos and icons look as sharp as before (seals: "JUN 2020" and "ENVIRONMENTAL CIRCLE" readable).
- [ ] 15.3 Same on a phone (390 px): `/home`, `/press`, `/certifications`, `/products`, one sector page (e.g. `/industries/aviation`); open the ☰ menu.
- [ ] 15.4 DevTools › *Network*, filter *Img*, hard refresh `/home`. **Expected:** every picture of the site is `….webp` with status **200** and type `webp`; no `.jpg`/`.png` from `wayakit_website_ksa_b2b` (the favicon may show as `favicon`/`.ico`); no red (failed) line.
- [ ] 15.5 The browser tab still shows the WAYAKIT favicon (unchanged).
- [ ] 15.6 Terminal (needs the domain of 4.3). **Expected:** line block 1: `0` for every page; block 2: `200 image/webp` four times; block 3: `404` four times; last line `200 image/png`.
  ```
  for p in $PAGES; do printf '%-60s %s\n' "$p" "$(curl -s "$STAGING_URL$p" | grep -cE 'wayakit_website_ksa_b2b/static/src/img/[A-Za-z0-9_-]+\.(jpg|png)')"; done
  for f in seal-circle-green.webp sector-aviation.webp logo-blue.webp ico-leaf.webp; do curl -s -o /dev/null -w '%{http_code} %{content_type}\n' "$STAGING_URL/wayakit_website_ksa_b2b/static/src/img/$f"; done
  for f in seal-circle-green.png sector-aviation.jpg logo-blue.png ico-leaf.png; do curl -s -o /dev/null -w '%{http_code}\n' "$STAGING_URL/wayakit_website_ksa_b2b/static/src/img/$f"; done
  curl -s -o /dev/null -w '%{http_code} %{content_type}\n' "$STAGING_URL/wayakit_website_ksa_b2b/static/src/img/favicon-wayakit.png"
  ```
- [ ] 15.7 (PRODUCTION, after the prod upgrade, by hand) Repeat 15.2, 15.4 and 15.5 on prod (logged in, since the site has no public domain yet). A picture that looks old or missing in a normal window but fine in a private window is the browser cache, not the code.

## 16. Upgrade 17.0.1.0.4 → 17.0.1.0.5 (privacy policy, terms, Work with us links)

What changed: the 3 "privacy policy" links now open the **WAYAKIT Saudi Arabia store policy** `https://wayakit.sa/en/privacy-policy/page-1969989750` in a **new tab**: the footer "Privacy policy" (every page) and the "I accept the privacy policy" link inside the required checkbox of the `/home` and `/contact` forms. The footer "Terms of service" opens the store **Terms of Use** `https://wayakit.sa/en/terms-of-use/page-1827816291` in a new tab, and "Work with us" opens Odoo's jobs page **`/jobs`** of this same website in the same tab (app *Website - Recruitment*). The footer is updated by the upgrade itself; the migration `migrations/17.0.1.0.5/post-migrate.py` re-reads **2 pages** from the code: `/home` and `/contact`. **Any website-editor edit on those 2 pages is discarded**; the other 20 pages keep theirs. Never submit a form for this section.

- [ ] 16.0 (PRODUCTION, read-only, by Claude via MCP, **before** the prod upgrade) Views `wayakit_website_ksa_b2b.page_home` and `wayakit_website_ksa_b2b.page_contact`: `arch_updated` and `write_date`. **Expected:** `arch_updated` false on both, `write_date` = the 1.0.4 upgrade time (2026-12-10). If one was edited in the editor, tell Mafer what will be lost before upgrading.
- [ ] 16.1 Staging, module at 1.0.4: *Apps* › Wayakit - B2B KSA Website › **Upgrade** (or the build does it). **Expected:** no error; build log has `Running upgrade [17.0.1.0.5>] post-migrate` and `wayakit_website_ksa_b2b: 2 page views reset to the 1.0.5 arch`, and **no** WARNING `not found, not reset` / `has no arch_fs`. If the DB was older, the earlier lines come first. Write down which case it was.
- [ ] 16.2 `/home` at 1280 px, form "Contact me": click the words **privacy policy** in "I accept the privacy policy *". **Expected:** a **new tab** opens on the WAYAKIT store's privacy policy page (wayakit.sa, English) and shows the policy text; back on the first tab you are still on `/home` and the checkbox is **still unticked**. Then click "I accept the" (outside the link): the box ticks. Untick it again.
- [ ] 16.3 Same on `/contact` (form at the bottom).
- [ ] 16.4 With the box **unticked** after 16.2, fill nothing else and click **Contact me →**: the browser still blocks the form (no "Thank you" message, no e-mail, no lead). Do not submit a complete form.
- [ ] 16.5 Footer of any page (e.g. `/products`): **Privacy policy** opens the same policy in a new tab; **Terms of service** opens the WAYAKIT store's *Terms of Use* page (wayakit.sa, English) in a **new tab**; **Work with us** opens `/jobs` in the **same tab**, still on the B2B KSA website: the B2B KSA header (WAYAKIT logo, Industries ▾, Products, Science & proof, …) and footer are shown, **no** header entry is highlighted in blue, and the browser console has no errors.
- [ ] 16.6 Phone (390 px): repeat 16.2 by tapping the link on `/home`: the policy opens in a new tab and the box stays unticked; tapping the label text ticks it.
- [ ] 16.7 Terminal (needs the domain of 4.3). **Expected:** `2` for `/` (if it shows `/home`), `/home` and `/contact`, `1` for every other page; then `0` twice (no privacy link left on `#`).
  ```
  for p in $PAGES; do printf '%-60s %s\n' "$p" "$(curl -s "$STAGING_URL$p" | grep -o 'href="https://wayakit.sa/en/privacy-policy/page-1969989750" target="_blank" rel="noopener"' | wc -l | tr -d ' ')"; done
  curl -s "$STAGING_URL/home" | grep -ci 'href="#">privacy'
  curl -s "$STAGING_URL/contact" | grep -ci 'href="#">privacy'
  ```
  Then the footer links (expected: `1`, `1`, `0`, then `200`):
  ```
  curl -s "$STAGING_URL/products" | grep -c 'href="https://wayakit.sa/en/terms-of-use/page-1827816291" target="_blank" rel="noopener">Terms of service'
  curl -s "$STAGING_URL/products" | grep -c '<a href="/jobs">Work with us</a>'
  curl -s "$STAGING_URL/products" | grep -c 'href="#"'
  curl -s -o /dev/null -w '%{http_code}\n' "$STAGING_URL/jobs"
  ```
- [ ] 16.8 An editor edit on another page (e.g. `/products` or `/about`, from 9.1) is **still there** after the upgrade; only `/home` and `/contact` were reset.
- [ ] 16.9 (PRODUCTION, after the prod upgrade, by hand) Repeat 16.2, 16.3 and 16.5 on prod (logged in, since the site has no public domain yet).
- [ ] 16.10 (DATA, Mafer, prod, by hand: not code) `/jobs` on B2B KSA shows **only published jobs** whose *Website* is empty or "B2B KSA". In *Recruitment*, for each KSA job to advertise: *Website* = B2B KSA (or empty, then it also shows on the other websites) and **Published** on. A job tied to another WAYAKIT website (e.g. the one where the jobs page lives today) does **not** show on B2B KSA until its *Website* is changed or cleared. Then, on `/jobs` with the website editor, replace Odoo's placeholder sidebar text with WAYAKIT KSA text (content to be reviewed by an area lead before it goes public). Expected: the jobs Mafer published are listed, no job of Mexico or of another company is listed, and no Odoo placeholder text is left. Staging copy of this edit is lost on the next build (editor edits live in the DB).

## 17. Upgrade 17.0.1.0.5 → 17.0.1.0.6 (photos appear sooner)

What changed (Mafer 2026-12-13: "photos on sa.wayakit.com take long to appear, on mx.wayakit.com they are fast"): nothing you can see changes in the design; only **when** the browser asks for each picture. (1) The pictures of the **tabs** (`/home` industry tabs and press tabs, `/press` tabs, `/certifications` impact tabs) and of the *Industries ▾* menu are downloaded in the background **after the page has finished loading**, two at a time, so clicking a tab shows its photo at once instead of an empty box for 0.5–3 s. (2) The pictures of the first screen (header logo, top-bar e-mail icon, hero icons, the 3 icons under the hero of each sector page, `/contact` channel icons, `/certifications` tier seals, `/science` icons) are requested right away. (3) The big hero background of `/about`, `/press` and `/products` starts downloading with the page, and `/science`'s hero photo gets top priority. The header/footer are updated by the upgrade itself; the migration `migrations/17.0.1.0.6/post-migrate.py` re-reads **19 pages** from the code: every page **except** the 3 industry overview pages (`/industries/transportation`, `/industries/facilities-management`, `/industries/industrial`). **Any website-editor edit on those 19 pages is discarded**; the 3 industry pages keep theirs. Never submit a form for this section.

- [ ] 17.0 (PRODUCTION, read-only, by Claude via MCP, **before** the prod upgrade) The 19 views `wayakit_website_ksa_b2b.page_*` (all but the 3 `page_industry_*`): `arch_updated` and `write_date`. **Expected:** `arch_updated` false on all 19. The site is public since 2026-12-13: if any page was edited in the editor, tell Mafer what will be lost before upgrading.
- [ ] 17.1 Staging, module at 1.0.5: *Apps* › Wayakit - B2B KSA Website › **Upgrade** (or the build does it). **Expected:** no error; build log has `Running upgrade [17.0.1.0.6>] post-migrate` and `wayakit_website_ksa_b2b: 19 page views reset to the 1.0.6 arch`, and **no** WARNING `not found, not reset` / `has no arch_fs`. If the DB was older, the earlier lines come first. Write down which case it was.
- [ ] 17.2 Private window (no cache), 1280 px or wider, open `/home` and **wait until the page has stopped loading** (the browser tab stops spinning), then wait 5 more seconds without scrolling. Scroll to the industry tabs and click each of the 5 other tabs (Transportation, Facilities management, Hajj & Umrah, Industrial, Laboratories): **Expected:** the photo is there **at the moment the tab opens**, never an empty box. Same with the 5 other press tabs further down.
- [ ] 17.3 Same as 17.2 on `/press` (click every tab of "In Saudi media" and "International") and on `/certifications` (the 4 other impact tabs: Pollution, Energy, Health, Society).
- [ ] 17.4 Open the *Industries ▾* menu after the page has loaded: the 6 icons are there at once.
- [ ] 17.5 Private window, hard refresh, each of `/home`, `/products`, `/science`, `/contact`, `/certifications`, `/industries/aviation`: the header logo and the icons in the first screen appear **together with the text**, not a moment later. `/products`, `/about`, `/press`: the light blue molecule/water background of the hero appears with the first paint (no white hero that fills in later).
- [ ] 17.6 Phone (390 px): repeat 17.2 on `/home` (tap the tabs after the page has loaded) and 17.5 on `/products`.
- [ ] 17.7 **Editor does not save the background download.** Terminal, logged out (needs the domain of 4.3), right after the upgrade. **Expected** (measured on the local 1.0.6 build): `/home 6`, `/press 3`, `/certifications 15` (each count = the `<img>` that must be `eager`: header logo, e-mail icon and the first-screen pictures; the tab pictures stay `lazy`):
  ```
  for p in /home /press /certifications; do echo "$p $(curl -s "$STAGING_URL$p" | grep -o 'loading="eager"' | wc -l | tr -d ' ')"; done
  ```
  Then, logged in, open each of the 3 pages, **wait 5 s** (the tab photos are downloaded and switched to eager in the browser), **Edit** › add " QA" to the first heading (Odoo only saves a page that changed) › **Save**. Run the command again logged out. **Expected:** the **same 3 numbers**. Then remove the " QA" from the 3 headings and save again. A higher number means the editor saved tab pictures as `eager` (they would then load with every first paint): send the developer the page and both numbers.
- [ ] 17.8 Terminal (needs the domain of 4.3). **Expected:** block 1: for each page, the number of `fetchpriority="high"` = `1`, except `/certifications` and `/contact` = `0` (and `/` = `1` if it shows `/home`). Block 2: one `<link rel="preload" … fetchpriority="high" href="…/hero-bg-….webp"/>` line for each of `/about`, `/press`, `/products`, and each of those hero URLs answers `200 image/webp`. Block 3: `eager` twice (header logo and top-bar e-mail icon).
  ```
  for p in $PAGES; do printf '%-60s %s\n' "$p" "$(curl -s "$STAGING_URL$p" | grep -o 'fetchpriority="high"' | wc -l | tr -d ' ')"; done
  for p in /about /press /products; do curl -s "$STAGING_URL$p" | grep -o '<link rel="preload" as="image"[^>]*>'; done
  for f in hero-bg-molecules-light.webp hero-bg-press.webp hero-bg-water-molecules.webp; do curl -s -o /dev/null -w '%{http_code} %{content_type}\n' "$STAGING_URL/wayakit_website_ksa_b2b/static/src/img/$f"; done
  curl -s "$STAGING_URL/products" | grep -oE '(logo-blue|ico-email)\.webp"[^>]*loading="[a-z]+"' | grep -oE 'loading="[a-z]+"' | head -2 | tr -d '"' | sed 's/loading=//'
  ```
- [ ] 17.9 Browser console on `/home`, `/press`, `/certifications`: no errors after the page loads, nor after entering and leaving edit mode (9.4); tabs, dropdown, hamburger and form chips still work.
- [ ] 17.10 An editor edit on one of the 3 industry pages (e.g. a heading of `/industries/transportation` + " QA", saved **before** the upgrade) is **still there** after the upgrade; every other page was reset. Remove the " QA" afterwards.
- [ ] 17.11 (PRODUCTION, after the prod upgrade, by hand) Repeat 17.2, 17.3 and 17.5 on `https://sa.wayakit.com` in a private window (the site is public: no login needed). A photo that still shows late in a normal window but not in a private one is the old cached HTML, not the code.

---

**Automated tests** (run by the tester on a local test DB, not on staging): `python3 -I wayakit_website_ksa_b2b/tests/test_mapping.py` (pure logic) and `odoo-bin … --test-enable --test-tags /wayakit_website_ksa_b2b` (`tests/test_ksa_b2b.py`: binding, mail filter, `/website/form/mail.mail` → one e-mail + one lead, forced lead failure, posted files / `attachment_ids` dropped, other websites untouched, 1.0.1 migration resets exactly the 20 listed pages (images + SASO number, also over the 1.0.0 "[to confirm]" text), 1.0.3 migration (/science only: view name, meta title and eyebrow written over the 1.0.2 values, translated copy dropped, other pages and their titles untouched, a hand-set meta title replaced with a WARNING, view key unchanged, missing view / missing page / view without `arch_fs` skipped with a WARNING, idempotent), header and footer of all 22 pages render "Science & proof" then "Certifications" (is-active only on the current section) and the old label nowhere, `/science` title "Science & proof · WAYAKIT Saudi Arabia", 1.0.2 migration resets only `/home` and `/certifications` (old seal names and the companies section put back as an editor edit are replaced, translated copies dropped, other pages keep their edits, missing view / view without `arch_fs` skipped with a WARNING), `/certifications` renders 12 renamed seals, no "CERTIFIED COMPANIES" and the value section followed by the CTA band, the old seal URLs answer 404, the pages render with the real images, every image URL answers 200 and the SASO number shows on `/home`, `/science` and the 15 industry/sector pages; new-lead notification: valid users only (unknown / portal / other-company / inactive / wildcard logins ignored with a WARNING), followers, one escaped message, per-user e-mail/inbox, empty parameter = nothing, a forced notification failure keeps the lead and the e-mail, the visitor never notified, a notified user's own e-mail as visitor does not become the lead's customer). `test_mapping.py` also checks the 1.0.1 assets without Odoo: every referenced image exists, none unused, no placeholder left, press photos byte-identical to the B2B MX photo of the same article, founders identical to the MX portraits, seals square with transparency (1.0.2: named `seal-circle-<tier>.png`, same bytes as the 1.0.1 files, old names gone from disk and from every reference, no `CERTIFIED COMPANIES` / `[Logo]` / dead CSS left, only `/home` and `/certifications` changed in the views, every migration flushes before the raw UPDATE; 1.0.3: header/footer labels and links, `/science` eyebrow, template name and meta title, only those lines changed since 1.0.2, the old label left only in the 1.0.3 migration, CHANGED_PAGES = page_science), the SASO number on every page that shows a certificate line; 1.0.4: only `.webp` files left in `static/src/img` besides `favicon-wayakit.png`, each 1.0.3 picture has its WebP (valid header, expected pixel size, never upscaled, aspect ratio kept, alpha kept, lighter than the original, optional PSNR check with Pillow), no `.jpg`/`.png` name left in views/CSS/JS/data/models/controllers/manifest/assets.json/generators, only image paths and 7 width/height attributes changed since 1.0.3, intrinsic width/height still match the files, downscaled pictures still at least 2x their display size, every page lighter, CHANGED_PAGES = the 22 page views that changed; and `parse_logins` / `lead_notification`. `test_ksa_b2b.py` 1.0.4: the migration resets the 22 pages from a 1.0.3 arch (translated copies dropped, a page of another website untouched, missing view / view without `arch_fs` skipped with a WARNING, idempotent), every picture of the 22 pages and of the page CSS answers 200 `image/webp`, the 75 old `.jpg`/`.png` URLs answer 404, the favicon is not WebP. 1.0.5 (`test_mapping.py`): the 3 privacy links (footer + `/home` and `/contact` consent labels) have the wayakit.sa URL, `target="_blank"` and `rel="noopener"`, the link sits inside the label of the required `Privacy policy` checkbox, Terms of service → the wayakit.sa Terms of Use (new tab, `noopener`), Work with us → `/jobs` (no target), `/jobs` and its sub-pages highlight no header entry, no `#` link or "Pending" comment left in `layout.xml`, no `#privacy` or "Pending: privacy" left (views, static, models, controllers, data, generators), every new-tab link has `noopener`, only those 3 privacy lines, the terms link, the Work with us link (with their removed "Pending" comments) and the version changed since 1.0.4 (git 35da5be), the only new file is the 1.0.5 migration, CHANGED_PAGES = page_home + page_contact (= the page files that changed) and its code is the 1.0.2 migration's; (`test_ksa_b2b.py`) the migration resets both pages from a 1.0.4 arch (translated copies dropped, 4 other pages keep an editor edit, missing view / view without `arch_fs` skipped with a WARNING, idempotent), the footer of all 22 pages renders the privacy and terms links and `/jobs`, the two consent labels render the link, and `/jobs` on B2B KSA answers 200 with this module's header/footer, Odoo's header off and no `is-active` entry (skipped if *Website - Recruitment* is not installed). 1.0.6 (`test_mapping.py`): only the `loading`/`fetchpriority` attributes of the 56 listed `<img>`, 5 hidden-panel comments, 3 `<head>` preloads and the `_warmHiddenImages` JS changed since 1.0.5 (git 41df44b; the earlier release checks chain these changes too), the only new file is the 1.0.6 migration; every picture of each page's first section, the header logo, the top-bar e-mail icon and the sector facts icons are `eager` (only the hidden `/contact` success check stays default); every picture inside a hidden element is in a `[data-wks-panel]` and `lazy` (10 home, 11 press, 4 certifications) and the 6 dropdown icons have no `loading` (Odoo renders lazy); the JS warms `.wks-dd-menu img[loading='lazy'], [data-wks-panel] img[loading='lazy']` two at a time after the load event, moves on on load **or** error, and puts `lazy` back on destroy; at most one `fetchpriority="high"` per page (img on home, science, industry/sector heroes; preload on about/press/products; none on certifications/contact); each preload is the only CSS background of its page CSS and sits in a `<t t-set="head">` before `#wrap`; the sector generator renders the 12 sector bodies byte for byte; CHANGED_PAGES = the 19 page files that changed (not the 3 industry pages) and its code is the 1.0.2 migration's; (`test_ksa_b2b.py`) the migration restores the 19 pages from an arch without any `loading`/`fetchpriority`/preload (translated copies dropped, the 3 industry pages keep an editor edit, missing view / view without `arch_fs` skipped with a WARNING, idempotent), and as served on all 22 pages every `<img>` carries its file's `loading` (missing = `lazy`), the header logo and e-mail icon are `eager`, the dropdown icons `lazy`, the preload sits in `<head>` and its picture answers `200 image/webp`, and the number of `fetchpriority="high"` is 1 (0 on certifications/contact). They never send e-mail (gateway mocked / `send` patched; the notification users are created inside the test transaction).
