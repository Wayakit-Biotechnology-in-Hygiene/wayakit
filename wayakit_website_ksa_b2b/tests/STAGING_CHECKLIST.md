# Staging checklist: `wayakit_website_ksa_b2b`

odoo.sh staging build of branch `mainTest`, module version **17.0.1.0.0**, website **B2B KSA** (company **Advanced Solutions for Detergents LLC**, Saudi Arabia, language **English** only).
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
> - **System parameter**: a key/value setting stored in the database (*Settings › Technical › System Parameters*). This module reads two of them, so e-mail addresses never appear in code or in the public page.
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
| 3 | `/science` | Science & certifications · WAYAKIT Saudi Arabia | no |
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
- [ ] 0.6 `ir.config_parameter` keys `wayakit_website_ksa_b2b.form_email_to` and `wayakit_website_ksa_b2b.lead_team_id`: record whether they exist (yes / no). **Never copy their values into this file.**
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

## 4. Reaching B2B KSA in staging

- [ ] 4.1 **Before anything else**, from a terminal (hits whatever website staging shows to an anonymous visitor): **expected** every line `404` except `/` (`200`, that website's own home), and the title of `/` is **not** a B2B KSA title.
  ```
  for p in $PAGES; do printf '%-60s %s\n' "$p" "$(curl -s -o /dev/null -w '%{http_code}' "$STAGING_URL$p")"; done
  curl -s "$STAGING_URL/" | grep -o '<title>[^<]*</title>'
  ```
- [ ] 4.2 Logged in: backend *Website* app › website switcher › **B2B KSA**, or open `$STAGING_URL/website/force/$B2B_KSA_ID?path=/`. **Expected:** the B2B KSA home in the frontend. Note which worked.
- [ ] 4.3 (Only for logged-out checks and the curl commands of 5.4 / 7.13) *Websites* › B2B KSA › **Domain** = `$STAGING_URL` › Save. **Staging only, never in prod.** Undo it (empty the field) at the end of the session, otherwise the staging URL keeps showing B2B KSA to everybody.

## 5. Pages (desktop, window 1280 px or wider)

- [ ] 5.1 Open each of the 22 URLs on B2B KSA. For each: no error, tab title as in the table, the **design header** (top strip "Shopping for your home? Visit our online store →" with WhatsApp and e-mail, logo, menu *Industries ▾ / Products / Science & certifications / Certifications / About us / Contact*, button **Book a DEMO**), the **design footer** (dark, 4 columns, "© 2026 Advanced Cleaning Solutions Company, LLC") and the round **WhatsApp button** bottom-right. Odoo's standard header/footer are **not** shown; the header appears **once**.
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
- [ ] 5.6 Every link of the header, of the Industries dropdown and of the footer opens the right page (dropdown: Aviation, Transportation, Facilities management, Hajj & Umrah, Industrial, Tailor-made solution → `/contact`). External links open the right target: `https://wayakit.sa`, `https://wa.me/966545754908`, `mailto:contact@wayakit.com`, Instagram / Facebook / LinkedIn. Links that still go to `#` (privacy policy, terms of service, "Work with us") are known gaps, see 10.1.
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
- [ ] 9.6 After 9.5: the edit of 9.1 **survived**; Homepage URL still `/home`; header still once (`grep -c 'wks wks-header'` = 1); one form submission still gives e-mail + lead; the tag **B2B KSA web** still exists (if you renamed it in the CRM before upgrading, the new name is kept).
- [ ] 9.7 (Information) Edit a text of the header or footer if the editor allows it, save, upgrade as in 9.5, write down whether it survived (expected: overwritten, header/footer changes are made in code).
- [ ] 9.8 *Site › Pages*: still exactly one page per URL on B2B KSA.

## 10. Go-live blockers (not code; tracked here, owner decides)

- [ ] 10.1 **Privacy policy URL** (forms require consent; Saudi PDPL; it must also cover the Google Maps embed on `/contact`), **terms of service** and **"Work with us"** links: still `#`.
- [ ] 10.2 **All public copy, claims, figures, images and the thank-you message** must be **reviewed and approved by an area lead** before go-live (see the module's CLAUDE.md "Pending": science claims, press items, Hajj imagery, footer company name "Advanced Cleaning Solutions Company, LLC" vs the Odoo company name).
- [ ] 10.3 **Prod setup by hand** (Mafer): create the website B2B KSA in prod as in section 1, then `form_email_to` with the real recipients (never in code, page or this file), optionally `lead_team_id`; company e-mail set (0.3); outgoing mail server working.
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

---

**Automated tests** (run by the tester on a local test DB, not on staging): `python3 -I wayakit_website_ksa_b2b/tests/test_mapping.py` (pure logic) and `odoo-bin … --test-enable --test-tags /wayakit_website_ksa_b2b` (`tests/test_ksa_b2b.py`: binding, mail filter, `/website/form/mail.mail` → one e-mail + one lead, forced lead failure, posted files / `attachment_ids` dropped, other websites untouched). They never send e-mail.
