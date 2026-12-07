# -*- coding: utf-8 -*-
from odoo import models, fields, _

from .price_change_logic import price_change


class ProductPriceChangeMixin(models.AbstractModel):
    """Previous price vs current price, with dates, from the price suggestion history.

    Shared by `product.master` and `product.price.suggestion`. The previous price is the most
    recent history row with a price different from the current one (see `price_change_logic`).
    All fields are computed, not stored. Models using the mixin implement `_price_change_current()`.
    """
    _name = 'product.price.change.mixin'
    _description = 'Previous price vs current price'

    curr_price_date = fields.Datetime(string='Current Price Date', compute='_compute_price_change')
    prev_price = fields.Float(string='Previous Price (SAR)', digits=(12, 2), compute='_compute_price_change')
    prev_price_date = fields.Datetime(string='Previous Price Date', compute='_compute_price_change')
    price_diff = fields.Float(string='Change (SAR)', digits=(12, 2), compute='_compute_price_change')
    price_diff_pct = fields.Float(string='Change (%)', digits=(12, 4), compute='_compute_price_change')
    price_trend = fields.Char(string='Trend', compute='_compute_price_change')
    price_history_count = fields.Integer(string='Price History Runs', compute='_compute_price_change')

    def _price_change_current(self):
        """Returns {record id: (product id string, current price, current date)}."""
        raise NotImplementedError

    def _compute_price_change(self):
        current = self._price_change_current()
        product_ids = {key for key, _price, _date in current.values() if key}
        history = {key: [] for key in product_ids}
        if product_ids:
            rows = self.env['product.price.suggestion.history'].sudo().search_read(
                [('product_id_str', 'in', list(product_ids))],
                ['product_id_str', 'suggested_price', 'original_create_date', 'create_date'],
                order='original_create_date desc, id desc')
            for row in rows:
                history[row['product_id_str']].append(
                    (row['suggested_price'], row['original_create_date'] or row['create_date']))
        for record in self:
            key, price, date = current.get(record.id, (False, 0.0, False))
            result = price_change(price, history.get(key, [])) if key and price else price_change(0.0, [])
            record.curr_price_date = date or False
            record.prev_price = result['prev_price']
            record.prev_price_date = result['prev_date']
            record.price_diff = result['diff']
            record.price_diff_pct = result['diff_pct']
            record.price_trend = result['trend']
            record.price_history_count = result['count']

    def _price_change_product_id(self):
        """The product id string (`product.master.product_id`) of this record."""
        self.ensure_one()
        return self._price_change_current().get(self.id, (False,))[0]

    def action_open_price_history(self):
        """Opens the suggestion history of this product, newest first."""
        self.ensure_one()
        product_id = self._price_change_product_id()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Price History: %s', product_id or ''),
            'res_model': 'product.price.suggestion.history',
            'view_mode': 'tree,form',
            'domain': [('product_id_str', '=', product_id or False)],
            'context': {'create': False, 'edit': False, 'delete': False},
        }
