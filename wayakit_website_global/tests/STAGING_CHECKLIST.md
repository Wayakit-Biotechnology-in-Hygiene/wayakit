# Staging checklist: `wayakit_website_global`

odoo.sh build of branch `mainTest`, module version **17.0.1.0.0**. Website: the one named in the system
parameter `wayakit_website_global.website_name` (default **WAYAKIT Global**).
Tick each box and write down the result. If something fails, write down what you did, what you expected and
what you got, and send it to the developer.

> **Before you start**
> - **Staging = branch code + a copy of the PRODUCTION DB.** Everything you create here (website, parameter,
>   domain, page edits) is destroyed on the next build.
> - **The Odoo MCP connector points to PRODUCTION.** Section 0 is read-only through MCP (Claude). The rest is
>   manual in the staging UI.
> - The module is **not installed automatically**: the staging DB has no "WAYAKIT Global" website, and the
>   install stops with an error until one exists. Create it by hand first (section 1).
> - The page has **no forms** and reads/writes no records of any company: it is a static page + links.
> - `$STAGING_URL` = URL of the staging build (`https://<build>.dev.odoo.com`, no trailing slash).

## 0. Read-only checks in PRODUCTION (Claude, Odoo MCP)

- [ ] 0.1 `website` with `name = 'WAYAKIT Global'`: expected **0** (nobody created it yet). If one exists, note
      id / company / domain: the install binds to it.
- [ ] 0.2 `ir.config_parameter` key `wayakit_website_global.website_name`: expected missing (default name used).
- [ ] 0.3 List all websites (id, name, company, domain, sequence, homepage_url): the "before" for section 5.

## 1. Create the website in staging (by hand)

- [ ] 1.1 *Website › Configuration › Settings › + New website* (or *Configuration › Websites › New*).
      Name **WAYAKIT Global** (exact, no trailing space). Company: either (it is not decided yet; nothing on the
      page depends on it). Language: **English**. Domain: leave empty. Skip the website builder's theme
      wizard if it appears (close it: the module replaces header, footer and home).
- [ ] 1.2 *Website › Configuration › Websites*: put WAYAKIT Global **after** the existing websites (sequence):
      a website with no domain can otherwise be served as the default one.
- [ ] 1.3 (Optional, to test another name) *Settings › Technical › System Parameters › New*:
      key `wayakit_website_global.website_name`, value = the exact website name. Without it the name is
      "WAYAKIT Global".

## 2. Install

- [ ] 2.1 *Apps* › Update Apps List › search "Global Website" › **Install** "Wayakit - Global Website (country selector)".
- [ ] 2.2 Install finishes without error. (If it says "needs exactly one website named ...": section 1 not
      done, or the name differs.)
- [ ] 2.3 *Website › Configuration › Websites* › WAYAKIT Global: **Homepage URL = `/wayakit`** (only if it was
      empty before). Favicon = the WAYAKIT mark (only if it still had Odoo's default).
- [ ] 2.4 Install on a website that already has the B2B MX or B2B KSA header is refused with a clear error
      (only if you want to try it: set the parameter of 1.3 to "B2B MX", Upgrade, expect the error, then put the
      parameter back).

## 3. The page (backend website switcher › WAYAKIT Global › Go to website)

- [ ] 3.1 `/` and `/wayakit` show the global page; tab title "WAYAKIT · Biotechnology in hygiene · Saudi Arabia and México".
- [ ] 3.2 About 0.6 s after load the **"Choose your country"** pop-up opens. × , Esc and a click outside close it.
- [ ] 3.3 Pop-up buttons: Saudi Arabia › Online store → wayakit.sa · For businesses → sa.wayakit.com;
      México › Tienda en línea → mx-shop.wayakit.com · Empresas → mx.wayakit.com.
- [ ] 3.4 Header button, hero button and footer "Change country" open the same pop-up.
- [ ] 3.5 Top bar: "WAYAKIT around the world · Saudi Arabia · México" + contact@wayakit.com. Header logo +
      flags button; the header stays at the top while scrolling.
- [ ] 3.6 "Trusted by leading companies in Saudi Arabia and México": **real client logos** moving slowly
      (pause on hover).
- [ ] 3.7 Products: 6 photos (Laundry Spray, Glass Cleaner, Floor Cleaner, Pet Dry Shampoo, Kitchen Degreaser,
      Pet-Safe Disinfectant & Cleaner), the hovered one grows. Click each: pop-up with photo, tag, text, bullet
      list, "See it in Saudi Arabia · wayakit.sa" and "See it in México · wayakit.mx" (MX link = that product's
      page on wayakit.mx). × / Esc / outside click close it.
- [ ] 3.8 "Science and clean ideas, on your feed": Facebook, Instagram, LinkedIn, YouTube open the WAYAKIT accounts.
- [ ] 3.9 Footer: SAUDI ARABIA and MÉXICO columns (store, businesses, WhatsApp, address), privacy links KSA / MX.
- [ ] 3.10 Green WhatsApp button: menu with Saudi Arabia (+966 54 575 4908) and México (+52 55 1905 4912);
      each opens wa.me with that number.
- [ ] 3.11 Phone (or browser at ~390 px wide): no horizontal scroll; products in one column; pop-ups fit the screen.
- [ ] 3.12 Browser console: no errors.

## 4. Editor

- [ ] 4.1 *Edit* on the page: the country pop-up does **not** open while editing; texts of hero / sections can be
      edited and saved; header, footer and product pop-ups are not editable (they are changed in code).
- [ ] 4.2 After Save and leaving edit mode, pop-ups work again.

## 5. Other websites untouched

- [ ] 5.1 B2B MX (`/inicio`), B2B KSA (`/home`) and the KSA appointments site look exactly as before (their own
      header/footer, no country pop-up, no global footer).
- [ ] 5.2 `/wayakit` on another website = 404.

## 6. Uninstall (optional, only in staging)

- [ ] 6.1 Uninstall the module: the page disappears and WAYAKIT Global's Homepage URL is cleared; other websites unchanged.
