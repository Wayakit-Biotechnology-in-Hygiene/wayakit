/** @odoo-module **/

import { patch } from '@web/core/utils/patch';
import { cookie } from '@web/core/browser/cookie';
import { CookiesConsentWidget } from '@website_cookies_consent/js/cookies_consent';

patch(CookiesConsentWidget.prototype, {
    /**
     * @override
     */
    async updateCookieConsent() {
        await super.updateCookieConsent(...arguments);
        // Pause to allow updating cookies by Odoo
        await new Promise(resolve => setTimeout(resolve, 2000));
        const consents = JSON.parse(cookie.get("website_cookies_bar") || "{}");
        // 'Marketing' cookie (from cookie banner module) has priority to check
        const isGranted = consents.marketing !== undefined ? consents.marketing : consents.optional === true;
        const websiteFbq = window.fbq || function () {};
        let logMsg;
        if (isGranted) {
            websiteFbq('consent', 'grant');
            logMsg = 'Grant';
        } else {
            websiteFbq('consent', 'revoke');
            logMsg = 'Revoke';
        }

        if (this.isCookieConsentLogged()) {
            console.log('[Cookie Consent | Facebook] updateCookieConsent');
            console.log(`[Cookie Consent | Facebook] - ${logMsg}`);
        }
    },
});
