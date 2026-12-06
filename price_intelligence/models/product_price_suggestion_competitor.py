# -*- coding: utf-8 -*-
from odoo import models, fields


class ProductPriceSuggestionCompetitor(models.Model):
    """A competitor product that sets the market band of one price suggestion.

    The Price Intelligence pipeline uploads, with each suggestion, at most 25 market rows: the ones
    that set the band's minimum and maximum and the ones that set its ceiling. The prediction model
    itself uses every competitor row of the product type, so these lines explain the band, not the
    model's own estimate. They belong to one suggestion and go away with it (the pipeline deletes the
    previous batch of suggestions after each run), so only the latest run is kept.
    """
    _name = 'product.price.suggestion.competitor'
    _description = 'Competitor Product Used in a Price Suggestion'
    _order = 'sets_max desc, sets_min desc, in_ceiling desc, price_per_unit desc, id'

    suggestion_id = fields.Many2one('product.price.suggestion', string='Price Suggestion',
                                    required=True, index=True, ondelete='cascade', readonly=True)
    name = fields.Char(string='Competitor Product', readonly=True)
    brand = fields.Char(string='Brand', readonly=True)
    source = fields.Char(string='Source', readonly=True)
    url = fields.Char(string='Link', readonly=True)
    capture_date = fields.Date(string='Captured On', readonly=True)
    price_sar = fields.Float(string='Price (SAR)', digits=(12, 2), readonly=True,
                             help="Shelf price of the pack, in SAR.")
    size = fields.Float(string='Size', digits=(12, 3), readonly=True)
    size_uom = fields.Selection([('L', 'L'), ('units', 'Units')], string='Unit', readonly=True)
    price_per_unit = fields.Float(string='Price per L/Unit (SAR)', digits=(12, 2), readonly=True)
    origin = fields.Char(string='Origin', readonly=True, help="local, imported or unknown (from the data only).")
    source_channel = fields.Char(string='Channel', readonly=True,
                                 help="For prices captured in Odoo: retail, ecommerce or b2b.")
    is_reference = fields.Boolean(string='Saudi Reference', readonly=True,
                                  help="Saudi reference price: an in-store price in KSA or a product made in KSA.")
    sets_min = fields.Boolean(string='Sets Market Min', readonly=True)
    sets_max = fields.Boolean(string='Sets Market Max', readonly=True)
    in_ceiling = fields.Boolean(string='In Ceiling', readonly=True,
                                help="Part of the set of rows the price ceiling (p75 B2C, p60 B2B) is computed from.")
