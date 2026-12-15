/** @odoo-module **/
/* WAYAKIT global website: behaviour of the approved static design.
   - Country pop-up (.wkg-country): opened by every [data-wkg-open] button; on the home page
     (#wrap[data-wkg-autoopen]) also automatically 600 ms after load, as in the design.
   - Product pop-ups (.wkg-pm): opened by the product cards [data-wkg-product="<dialog id>"].
   - Floating WhatsApp menu (.wkg-wa).
   Esc / click on the backdrop / × close a pop-up; Tab stays inside it; focus returns to the
   button that opened it. The widget is attached to the country pop-up, which the layout
   renders exactly once per page of this website, and is off in the website editor. */

import publicWidget from "@web/legacy/js/public/public_widget";

const FOCUSABLE = "a[href], button:not([disabled])";

publicWidget.registry.WkGlobal = publicWidget.Widget.extend({
    selector: ".wkg-country",
    disabledInEditableMode: true,

    start() {
        this._quitar = [];
        this._abierto = null;
        this._ultimo = null;
        this._timer = null;

        document.querySelectorAll("[data-wkg-open]").forEach((b) =>
            this._on(b, "click", () => this._abrir(this.el)));
        document.querySelectorAll("[data-wkg-product]").forEach((b) =>
            this._on(b, "click", () => {
                const dlg = document.getElementById(b.dataset.wkgProduct);
                if (dlg) {
                    this._abrir(dlg);
                }
            }));
        document.querySelectorAll(".wkg-country, .wkg-pm").forEach((ov) => {
            this._on(ov, "click", (ev) => {
                if (ev.target === ov || ev.target.closest("[data-wkg-close]")) {
                    this._cerrar();
                }
            });
        });
        this._on(document, "keydown", (ev) => this._teclado(ev));
        this._iniciarWhatsapp();

        if (document.querySelector("#wrap[data-wkg-autoopen]")) {
            this._timer = setTimeout(() => {
                if (!this._abierto) {
                    this._abrir(this.el);
                }
            }, 600);
        }
        return this._super(...arguments);
    },

    destroy() {
        clearTimeout(this._timer);
        this._cerrar();
        (this._quitar || []).forEach((quitar) => quitar());
        this._super(...arguments);
    },

    _on(target, type, handler) {
        target.addEventListener(type, handler);
        this._quitar.push(() => target.removeEventListener(type, handler));
    },

    _abrir(ov) {
        if (this._abierto && this._abierto !== ov) {
            this._cerrar(false);
        }
        if (!this._ultimo) {
            this._ultimo = document.activeElement;
        }
        this._abierto = ov;
        ov.classList.add("wkg-open");
        ov.setAttribute("aria-hidden", "false");
        document.documentElement.classList.add("wkg-lock");
        const x = ov.querySelector("[data-wkg-close]");
        setTimeout(() => x && x.focus(), 30);
    },

    _cerrar(devolverFoco = true) {
        const ov = this._abierto;
        if (!ov) {
            return;
        }
        ov.classList.remove("wkg-open");
        ov.setAttribute("aria-hidden", "true");
        this._abierto = null;
        document.documentElement.classList.remove("wkg-lock");
        if (devolverFoco) {
            const ultimo = this._ultimo;
            this._ultimo = null;
            if (ultimo && ultimo.focus) {
                ultimo.focus();
            }
        }
    },

    _teclado(ev) {
        const ov = this._abierto;
        if (!ov) {
            return;
        }
        if (ev.key === "Escape") {
            this._cerrar();
        } else if (ev.key === "Tab") {
            const f = [...ov.querySelectorAll(FOCUSABLE)];
            if (!f.length) {
                return;
            }
            const a = f[0];
            const z = f[f.length - 1];
            if (ev.shiftKey && document.activeElement === a) {
                ev.preventDefault();
                z.focus();
            } else if (!ev.shiftKey && document.activeElement === z) {
                ev.preventDefault();
                a.focus();
            } else if (!ov.contains(document.activeElement)) {
                ev.preventDefault();
                a.focus();
            }
        }
    },

    _iniciarWhatsapp() {
        const wa = document.querySelector(".wkg-wa");
        const btn = wa && wa.querySelector(".wkg-wa-btn");
        if (!btn) {
            return;
        }
        const poner = (abierto) => {
            wa.classList.toggle("wkg-open", abierto);
            btn.setAttribute("aria-expanded", String(abierto));
        };
        this._on(btn, "click", () => poner(!wa.classList.contains("wkg-open")));
        this._on(document, "click", (ev) => {
            if (!wa.contains(ev.target)) {
                poner(false);
            }
        });
        this._on(document, "keydown", (ev) => {
            if (ev.key === "Escape" && wa.classList.contains("wkg-open")) {
                poner(false);
                btn.focus();
            }
        });
        this._quitar.push(() => poner(false));
    },
});

export default publicWidget.registry.WkGlobal;
