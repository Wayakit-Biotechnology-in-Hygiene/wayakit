/** @odoo-module **/
/* WAYAKIT B2B KSA · Home (/home).
   Only what this page alone needs, as a publicWidget with selector ".wks-p-home" (same style as
   ../ksa_b2b.js). Tabs, accordions, form modes and the menu are already in ../ksa_b2b.js.
   Below 768px the industry tabs are a horizontal strip (home.css): a tapped tab that is half
   off-screen is scrolled to the middle of the strip, so the reader sees which one is selected. */
import publicWidget from "@web/legacy/js/public/public_widget";

publicWidget.registry.WksPageHome = publicWidget.Widget.extend({
    selector: ".wks-p-home",

    start() {
        this._cleanups = [];
        const strip = this.el.querySelector(".wks-home-ind-tabs");
        if (strip) {
            const reduce = window.matchMedia("(prefers-reduced-motion: reduce)");
            const onClick = (e) => {
                const tab = e.target.closest(".wks-home-tab");
                if (!tab || strip.scrollWidth <= strip.clientWidth) {
                    return;
                }
                // Scroll the strip only: scrollIntoView() would also move the page vertically.
                const left = tab.offsetLeft - (strip.clientWidth - tab.offsetWidth) / 2;
                strip.scrollTo({ left: Math.max(0, left), behavior: reduce.matches ? "auto" : "smooth" });
            };
            strip.addEventListener("click", onClick);
            this._cleanups.push(() => strip.removeEventListener("click", onClick));
        }
        return this._super(...arguments);
    },

    destroy() {
        (this._cleanups || []).forEach((cleanup) => cleanup());
        const strip = this.el.querySelector(".wks-home-ind-tabs");
        if (strip) {
            strip.scrollLeft = 0;
        }
        this._super(...arguments);
    },
});

export default publicWidget.registry.WksPageHome;
