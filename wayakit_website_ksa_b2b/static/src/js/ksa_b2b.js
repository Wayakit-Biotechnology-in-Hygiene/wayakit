/** @odoo-module **/
/* WAYAKIT B2B KSA: shared behaviour of the approved design. Acts only inside .wks (the KSA
   root; web.assets_frontend is shared with B2B MX, whose root is .wk).
   - .wks-nav: "Industries" dropdown (hover + click on desktop, accordion on mobile) and hamburger.
   - [data-wks-tabs]: tabs, [data-wks-tab="k"] buttons show the [data-wks-panel="k"] panel.
   - [data-wks-accordion]: buttons [data-wks-acc] open the element named by aria-controls
     (value "single": opening one closes the others).
   - [data-wks-modes]: request-type toggle of a form, [data-wks-mode="k"] buttons show the
     [data-wks-solo="k"] blocks; hidden "subject" inputs of the other modes are disabled.
   - forms: double-click guard. Sending is Odoo's s_website_form widget (mail.mail).
   - after the page load: the lazy pictures of the dropdown and of the tab panels are switched to
     eager, two at a time (a clicked tab shows its picture at once).
   Page files (js/pages/*.js) only add what a single page needs. */

import publicWidget from "@web/legacy/js/public/public_widget";

publicWidget.registry.WksB2bKsa = publicWidget.Widget.extend({
    selector: ".wks",

    start() {
        this._cleanups = [];
        // Run on destroy (e.g. entering edit mode) to put every block back in its first state:
        // the editor saves the DOM as it is, it must not save "tab 3" or "menu open" as default.
        this._resets = [];
        this.el.querySelectorAll("[data-wks-tabs]").forEach((box) => this._initTabs(box));
        this.el.querySelectorAll("[data-wks-accordion]").forEach((box) => this._initAccordion(box));
        this.el.querySelectorAll("[data-wks-modes]").forEach((box) => this._initModes(box));
        this.el.querySelectorAll("form").forEach((form) => this._initForm(form));
        if (this.el.querySelector(".wks-nav")) {
            this._initNav();
        }
        this._warmHiddenImages();
        return this._super(...arguments);
    },

    // Pictures of tab panels and of the Industries dropdown are lazy (Odoo renders every <img>
    // without a loading attribute as lazy): the browser only asks for them once they are shown,
    // so a clicked tab stayed an empty box for 0.5-3 s. Fetching them all with the page is worse
    // on a slow line: loading="eager" in the page delayed the first paint (+1.7 s on Fast 3G for
    // /home), and switching all of them at the load event (1.3 MB on /home) starved the pictures
    // the reader scrolls to. So after the load event they switch to eager WARM_PARALLEL at a time,
    // in page order. Put back on destroy: the editor saves the DOM as it is (1.0.6).
    _warmHiddenImages() {
        const WARM_PARALLEL = 2;
        const queue = [...this.el.querySelectorAll(".wks-dd-menu img[loading='lazy'], [data-wks-panel] img[loading='lazy']")];
        if (!queue.length) {
            return;
        }
        const next = () => {
            const img = queue.shift();
            if (!img) {
                return;
            }
            if (img.complete) {
                // Already shown and loaded (e.g. the first panel, or a tab clicked meanwhile).
                next();
                return;
            }
            img.addEventListener("load", next, { once: true });
            img.addEventListener("error", next, { once: true });
            img.loading = "eager";
            this._resets.push(() => (img.loading = "lazy"));
        };
        const warm = () => {
            for (let i = 0; i < WARM_PARALLEL; i++) {
                next();
            }
        };
        this._cleanups.push(() => (queue.length = 0));
        if (document.readyState === "complete") {
            warm();
        } else {
            this._on(window, "load", warm);
        }
    },

    destroy() {
        (this._cleanups || []).forEach((cleanup) => cleanup());
        (this._resets || []).forEach((reset) => reset());
        this._super(...arguments);
    },

    _on(target, type, handler) {
        target.addEventListener(type, handler);
        this._cleanups.push(() => target.removeEventListener(type, handler));
    },

    _initTabs(box) {
        const tabs = [...box.querySelectorAll("[data-wks-tab]")];
        if (!tabs.length) {
            return;
        }
        const select = (tab, focus = false) => {
            tabs.forEach((t) => {
                const on = t === tab;
                t.setAttribute("aria-selected", on ? "true" : "false");
                t.setAttribute("tabindex", on ? "0" : "-1");
            });
            box.querySelectorAll("[data-wks-panel]").forEach((p) => {
                p.hidden = p.getAttribute("data-wks-panel") !== tab.getAttribute("data-wks-tab");
            });
            if (focus) {
                tab.focus();
            }
        };
        const first = tabs.find((t) => t.getAttribute("aria-selected") === "true") || tabs[0];
        tabs.forEach((tab) => this._on(tab, "click", () => select(tab)));
        this._on(box, "keydown", (e) => {
            const i = tabs.indexOf(e.target);
            if (i < 0) {
                return;
            }
            const moves = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 };
            let next = null;
            if (e.key in moves) {
                next = tabs[(i + moves[e.key] + tabs.length) % tabs.length];
            } else if (e.key === "Home") {
                next = tabs[0];
            } else if (e.key === "End") {
                next = tabs[tabs.length - 1];
            }
            if (next) {
                e.preventDefault();
                select(next, true);
            }
        });
        select(first);
        this._resets.push(() => select(first));
    },

    _initAccordion(box) {
        const buttons = [...box.querySelectorAll("[data-wks-acc]")];
        if (!buttons.length) {
            return;
        }
        const single = box.getAttribute("data-wks-accordion") === "single";
        const panelOf = (b) => {
            const id = b.getAttribute("aria-controls");
            return id ? box.querySelector("#" + CSS.escape(id)) : null;
        };
        const set = (b, open) => {
            b.setAttribute("aria-expanded", open ? "true" : "false");
            const panel = panelOf(b);
            if (panel) {
                panel.hidden = !open;
            }
        };
        const initial = buttons.map((b) => b.getAttribute("aria-expanded") === "true");
        buttons.forEach((b) => this._on(b, "click", () => {
            const open = b.getAttribute("aria-expanded") !== "true";
            if (open && single) {
                buttons.forEach((o) => o !== b && set(o, false));
            }
            set(b, open);
        }));
        buttons.forEach((b, i) => set(b, initial[i]));
        this._resets.push(() => buttons.forEach((b, i) => set(b, initial[i])));
    },

    _initModes(box) {
        const buttons = [...box.querySelectorAll("[data-wks-mode]")];
        if (!buttons.length) {
            return;
        }
        const show = (mode) => {
            buttons.forEach((b) => b.setAttribute("aria-pressed", b.getAttribute("data-wks-mode") === mode ? "true" : "false"));
            box.querySelectorAll("[data-wks-solo]").forEach((e) => {
                e.hidden = e.getAttribute("data-wks-solo") !== mode;
                // The hidden "subject" inputs carry the e-mail subject of each mode: a disabled
                // input is not submitted, so the e-mail (and the lead) get the visible mode's.
                if (e.tagName === "INPUT") {
                    e.disabled = e.hidden;
                }
            });
        };
        const pressed = buttons.find((b) => b.getAttribute("aria-pressed") === "true") || buttons[0];
        const first = pressed.getAttribute("data-wks-mode");
        buttons.forEach((b) => this._on(b, "click", () => show(b.getAttribute("data-wks-mode"))));
        show(first);
        this._resets.push(() => show(first));
    },

    /* Odoo's form widget only disables buttons with .s_website_form_send, which would skip the
       browser's required-field check; block double clicks here once the check has passed. */
    _initForm(form) {
        const button = form.querySelector("button[type=submit]");
        if (!button) {
            return;
        }
        let timer = null;
        this._on(form, "submit", () => {
            button.disabled = true;
            clearTimeout(timer);
            timer = setTimeout(() => (button.disabled = false), 4000);
        });
        this._resets.push(() => {
            clearTimeout(timer);
            button.disabled = false;
        });
    },

    _initNav() {
        const root = this.el;
        const desktop = window.matchMedia("(min-width: 1200px) and (hover: hover)");
        let hoverTimer = null;
        const setDd = (dd, open) => {
            if (!dd) {
                return;
            }
            dd.classList.toggle("is-open", open);
            dd.querySelector(".wks-dd-btn").setAttribute("aria-expanded", String(open));
            if (!open) {
                dd.removeAttribute("data-hover");
            }
        };
        const setMenu = (nav, open) => {
            if (!nav) {
                return;
            }
            nav.classList.toggle("is-open", open);
            nav.querySelector(".wks-ham").setAttribute("aria-expanded", String(open));
            if (!open) {
                setDd(nav.querySelector(".wks-dd"), false);
            }
        };
        // Clicks are listened on the document so a click anywhere else closes the menus.
        this._on(document, "click", (e) => {
            const t = e.target instanceof Element ? e.target : null;
            let dd, nav;
            if (t && root.contains(t)) {
                if ((dd = t.closest(".wks-dd-btn") && t.closest(".wks-dd"))) {
                    // If hovering already opened it, the click keeps it open instead of closing it.
                    if (dd.hasAttribute("data-hover")) {
                        dd.removeAttribute("data-hover");
                        setDd(dd, true);
                    } else {
                        setDd(dd, !dd.classList.contains("is-open"));
                    }
                    return;
                }
                if ((nav = t.closest(".wks-ham") && t.closest(".wks-nav"))) {
                    setMenu(nav, !nav.classList.contains("is-open"));
                    return;
                }
                if (t.closest(".wks-dd-menu a")) {
                    setDd(t.closest(".wks-dd"), false);
                    setMenu(t.closest(".wks-nav"), false);
                    return;
                }
            }
            root.querySelectorAll(".wks-dd.is-open").forEach((d) => {
                if (!t || !d.contains(t)) {
                    setDd(d, false);
                }
            });
            root.querySelectorAll(".wks-nav.is-open").forEach((n) => {
                if (!t || !n.contains(t)) {
                    setMenu(n, false);
                }
            });
        });
        this._on(root, "mouseover", (e) => {
            const dd = desktop.matches && e.target.closest(".wks-dd");
            if (!dd) {
                return;
            }
            clearTimeout(hoverTimer);
            if (!dd.classList.contains("is-open")) {
                setDd(dd, true);
                dd.setAttribute("data-hover", "");
            }
        });
        this._on(root, "mouseout", (e) => {
            const dd = desktop.matches && e.target.closest(".wks-dd");
            if (!dd || dd.contains(e.relatedTarget)) {
                return;
            }
            clearTimeout(hoverTimer);
            hoverTimer = setTimeout(() => {
                if (!dd.contains(document.activeElement) || dd.hasAttribute("data-hover")) {
                    setDd(dd, false);
                }
            }, 200);
        });
        this._on(root, "focusout", (e) => {
            const dd = e.target.closest && e.target.closest(".wks-dd");
            if (dd && e.relatedTarget && !dd.contains(e.relatedTarget)) {
                setDd(dd, false);
            }
        });
        this._on(document, "keydown", (e) => {
            let dd, nav;
            if (e.key === "Escape") {
                if ((dd = root.querySelector(".wks-dd.is-open"))) {
                    const inside = dd.contains(document.activeElement);
                    setDd(dd, false);
                    if (inside) {
                        dd.querySelector(".wks-dd-btn").focus();
                    }
                } else if ((nav = root.querySelector(".wks-nav.is-open"))) {
                    setMenu(nav, false);
                    nav.querySelector(".wks-ham").focus();
                }
                return;
            }
            const t = e.target instanceof Element ? e.target : null;
            if ((e.key === "ArrowDown" || e.key === "ArrowUp") && t && root.contains(t) && (dd = t.closest(".wks-dd"))) {
                e.preventDefault();
                const links = [...dd.querySelectorAll(".wks-dd-menu a")];
                setDd(dd, true);
                let i = links.indexOf(document.activeElement);
                if (i < 0) {
                    i = e.key === "ArrowDown" ? 0 : links.length - 1;
                } else {
                    i = (i + (e.key === "ArrowDown" ? 1 : -1) + links.length) % links.length;
                }
                links[i].focus();
            }
        });
        this._resets.push(() => {
            clearTimeout(hoverTimer);
            root.querySelectorAll(".wks-dd").forEach((d) => setDd(d, false));
            root.querySelectorAll(".wks-nav").forEach((n) => setMenu(n, false));
        });
    },
});

export default publicWidget.registry.WksB2bKsa;
