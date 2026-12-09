/** @odoo-module **/
/* WAYAKIT B2B KSA · Press (/press).
   Only what this page alone needs, as a publicWidget with selector ".wks-p-press" (same style as
   ../ksa_b2b.js). Tabs, accordions, form modes and the menu are already in ../ksa_b2b.js.
   Below 992px the article lists become horizontal scrollers (press.css): a tap on an item that
   only peeks out at the edge selects it (ksa_b2b.js) but leaves it half hidden, so the list is
   scrolled just enough to show it whole. Keyboard focus already scrolls by itself. */
import publicWidget from "@web/legacy/js/public/public_widget";

publicWidget.registry.WksPagePress = publicWidget.Widget.extend({
    selector: ".wks-p-press",

    start() {
        this._cleanups = [];
        this._lists = [...this.el.querySelectorAll(".wks-press-list")];
        const reduce = window.matchMedia("(prefers-reduced-motion: reduce)");
        this._lists.forEach((list) => {
            const onTap = (e) => {
                const tab = e.target instanceof Element ? e.target.closest(".wks-press-tab") : null;
                // Vertical list (desktop): nothing to scroll.
                if (!tab || list.scrollWidth <= list.clientWidth) {
                    return;
                }
                const box = list.getBoundingClientRect();
                const r = tab.getBoundingClientRect();
                let delta = 0;
                if (r.left < box.left) {
                    delta = r.left - box.left - 8;
                } else if (r.right > box.right) {
                    delta = r.right - box.right + 8;
                }
                if (delta) {
                    list.scrollBy({ left: delta, behavior: reduce.matches ? "auto" : "smooth" });
                }
            };
            list.addEventListener("click", onTap);
            this._cleanups.push(() => list.removeEventListener("click", onTap));
        });
        return this._super(...arguments);
    },

    destroy() {
        (this._cleanups || []).forEach((cleanup) => cleanup());
        // ksa_b2b.js puts the first article back; bring its list item back into view too.
        (this._lists || []).forEach((list) => (list.scrollLeft = 0));
        this._super(...arguments);
    },
});

export default publicWidget.registry.WksPagePress;
