/** @odoo-module **/

import { Interaction } from '@web/public/interaction';
import { registry } from '@web/core/registry';

export class CookiesConsentWidget extends Interaction {
    static selector = '#website_cookies_bar';
    dynamicContent = {
        '#cookies-consent-essential': {'t-on-click': this.onAcceptRequiredCookies},
        '#cookies-consent-all': {'t-on-click': this.onAcceptOptionalCookies},
    }

    getCookieConsentManager() {
        return document.body.dataset.cookiesConsentManager;
    }

    isCookieConsentLogged() {
        return document.body.dataset.cookiesConsentDebugLogging;
    }

    /**
     * @private
     * Method to override
     */
    async updateCookieConsent() {
        if (this.isCookieConsentLogged()) { console.log(`[Cookie Consent | Base] _updateCookieConsent`) }
    }

    /**
     * @private
     * @param {Event} ev
     */
    onAcceptRequiredCookies(ev) {
        if (this.isCookieConsentLogged()) { console.log(`[Cookie Consent | Base] - Revoke`) }
        this.updateCookieConsent()
    }

    /**
     * @private
     * @param {Event} ev
     */
    onAcceptOptionalCookies(ev) {
        if (this.isCookieConsentLogged()) { console.log(`[Cookie Consent | Base] - Grant`) }
        this.updateCookieConsent()
    }

}

registry
    .category('public.interactions')
    .add('website_cookies_consent.cookies_consent_widget', CookiesConsentWidget);
