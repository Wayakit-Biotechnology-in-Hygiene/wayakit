from odoo import api, models


class WebsitePage(models.Model):
    _inherit = 'website.page'

    @api.model
    def _get_cache_key(self, request):
        """Overridden standard Odoo 20 method.

        Extend the page cache key with individual cookie consent states
        to prevent sharing pages between visitors with different consents."""
        cache_key = super()._get_cache_key(request)
        consents = self.env.website._get_cookie_consents()

        consent_key = (bool(consents),) + tuple(
            (cookie_type, bool(is_granted) if is_granted is not None else None)
            for cookie_type, is_granted in consents.items()
            if cookie_type in (
                'required', 'optional', 'functional', 'analytics', 'marketing',
            )
        )

        return cache_key + (consent_key,)
