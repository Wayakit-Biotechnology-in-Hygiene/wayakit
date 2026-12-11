# -*- coding: utf-8 -*-

from odoo import models, fields, api
from odoo.exceptions import ValidationError
from markupsafe import Markup
import base64
import csv
import io
import logging
import re

_logger = logging.getLogger(__name__)


class ProductMaster(models.Model):
    _name = 'product.master'
    _inherit = ['product.price.change.mixin']
    _description = 'Master Product Table'

    create_date = fields.Datetime(string="Creation Date")
    external_id = fields.Char(string='External ID')
    product_id = fields.Char(string='Product ID', required=True)
    product_name = fields.Char(string='Product Name', required=True)
    label_product_name = fields.Char(string='Label Product Name', required=True)

    status = fields.Selection([
        ('active', 'Active'),
        ('inactive', 'Inactive')
    ], string='Status', default='active')
    master_product = fields.Boolean(string='Master Product')
    uploaded_in_odoo = fields.Boolean(string='Uploaded in Odoo')
    notes = fields.Text(string='Notes')

    formula_code = fields.Many2one('product.formula.code', string='Formula Code')

    moq = fields.Float(string='MOQ')

    order_unit = fields.Char(string='Order Unit')
    presentation = fields.Char(string='Presentation')
    scent = fields.Selection([
        ('rose_musk', 'Rose musk'),
        ('unscented', 'Unscented'),
        ('jasmine', 'Jasmine'),
        ('baby_scent', 'Baby scent'),
        ('not_applicable', 'Attribute not applicable')
    ], string='Scent')
    type = fields.Selection([
        ('not_applicable', 'Attribute not applicable'),
        ('new', 'New'),
        ('refill', 'Refill (only liquid)')
    ], string='Type')

    link_to_product_mockup = fields.Char(string='Link to Product Mockup')

    volume_liters = fields.Float(string='Volume (Liters)')
    pack_quantity_units = fields.Integer(string='Pack Quantity (Units)')

    type_of_product_id = fields.Many2one('product.classification', string='Type of Product', required=True)

    category = fields.Char(
        string='Category',
        related='type_of_product_id.category',
        store=True,
        readonly=True
    )
    generic_product_type = fields.Char(
        string='Generic Product Type',
        related='type_of_product_id.generic_product_type',
        store=True,
        readonly=True
    )
    subindustry_id = fields.Many2one(
        'product.subindustry',
        string='Sub-Industry',
        related='type_of_product_id.subindustry_id',
        store=True,
        readonly=True
    )
    industry_id = fields.Many2one(
        'product.industry',
        string='Industry',
        related='type_of_product_id.industry_id',
        store=True,
        readonly=True
    )
    description = fields.Text(string='Description')
    dilution_rate = fields.Float(string='Dilution Rate', digits=(12, 2),
                                 help="Factor to multiply the liquid cost. Leave at 0.0 or 1.0 to apply no change.")

    bottle_cost = fields.Float(string='Bottle', required=True)
    label_cost = fields.Float(string='Label', required=True)
    liquid_cost = fields.Float(string='Liquid',
                               compute='_compute_liquid_cost',
                               store=True,
                               readonly=True)
    microfibers_cost = fields.Float(string='Microfibers', required=True)
    plastic_bag_cost = fields.Float(string='Plastic Bag', required=True)
    labor_cost = fields.Float(string='Labor', required=True)
    shipping_cost = fields.Float(string='Shipping', required=True)
    other_costs = fields.Float(string='Other Costs', required=True)

    unit_cost_sar = fields.Float(string='Unit Cost (SAR)',
                                 compute='_compute_unit_cost_sar',
                                 store=True)

    ecommerce_data_html = fields.Html(
        string='Ecommerce Price',
        compute='_compute_ecommerce_data',
        store=False,
        help="Price fetched from Odoo Ecommerce with direct link to product form. If not found, infers product with same category."
    )

    ai_last_updated = fields.Datetime(string='Last AI Update Trigger')

    is_ai_pricing_active = fields.Boolean(
        string='Is AI Pricing Active',
        compute='_compute_pricing_list',
        store=True,
        help="Technical field to indicate if the current pricing is based on AI or Traditional rules."
    )

    ai_market_min = fields.Float(string='Market Min', compute='_compute_ai_predicted_price')
    ai_competitor_ids = fields.Many2many('product.price.suggestion.competitor', string='Competitors Used',
                                         compute='_compute_ai_competitor_ids')
    ai_competitor_count = fields.Integer(string='Competitors Listed', compute='_compute_ai_competitor_ids')
    ai_market_max = fields.Float(string='Market Max', compute='_compute_ai_predicted_price')
    is_box_8_4 = fields.Boolean(compute='_compute_is_box_8_4', store=True)

    dilution_rate_ml = fields.Float(
        string='Dilution Rate (ml/L)',
        help="Milliliters of concentrated product needed to make 1L of ready-to-use mixture."
    )

    dilution_ratio = fields.Float(
        string='Ratio (1:X)',
        compute='_compute_dilution_data',
        store=True,
        help="Example: If 20ml/L, Ratio is 1:50 (1000/20)"
    )
    total_diluted_liters = fields.Float(
        string='Total Yield (Liters)',
        compute='_compute_dilution_data',
        store=True,
        help="Total liters of ready-to-use product that this container produces."
    )

    diluted_price_spark = fields.Float(string='Spark Diluted P/L', compute='_compute_dilution_data', store=True)
    diluted_price_flow = fields.Float(string='Flow Diluted P/L', compute='_compute_dilution_data', store=True)
    diluted_price_cycle = fields.Float(string='Cycle Diluted P/L', compute='_compute_dilution_data', store=True)
    diluted_price_stream = fields.Float(string='Stream Diluted P/L', compute='_compute_dilution_data', store=True)
    diluted_price_source = fields.Float(string='Source Diluted P/L', compute='_compute_dilution_data', store=True)

    dilution_recommendation_id = fields.Many2one(
        'product.dilution.recommendation',
        string='Usage Recommendation'
    )

    def _get_product_from_ext_id(self, ext_id):
        """Busca el registro en Odoo (Template o Product) y valida activo/publicado."""
        if not ext_id:
            return None

        imd_env = self.env['ir.model.data'].sudo()

        domain = []
        if '.' in ext_id:
            module, name = ext_id.split('.', 1)
            domain += [('module', '=', module), ('name', '=', name)]
        else:
            domain += [('name', '=', ext_id)]

        xml_id_rec = imd_env.search(domain, limit=1)

        if xml_id_rec:
            if xml_id_rec.model in ['product.template', 'product.product']:
                try:
                    record = self.env[xml_id_rec.model].sudo().browse(xml_id_rec.res_id)

                    # Validaciones de seguridad
                    if not record.exists():
                        return None
                    if not record.active:
                        return None

                    is_published = False
                    if xml_id_rec.model == 'product.product':
                        is_published = record.product_tmpl_id.is_published
                    else:
                        is_published = record.is_published

                    if not is_published:
                        return None

                    return record
                except Exception as e:
                    _logger.warning(f"Error fetching product: {e}")
                    return None
        return None

    def _get_variant_price(self, product_obj, target_vol_liters):
        """
        Busca el precio priorizando:
        1. Type = New
        2. Volume = Match Exacto (Flexible)
        3. Scent = Unscented (Prioridad)
        """
        if not product_obj:
            return 0.0, None

        if product_obj._name == 'product.product':
            return product_obj.lst_price, product_obj

        volume_match = None

        for variant in product_obj.product_variant_ids:
            if not variant.active:
                continue

            match_type = False
            match_vol = False
            is_unscented = False

            for ptav in variant.product_template_attribute_value_ids:
                attr_name = ptav.attribute_id.name.lower()
                val_name = ptav.name.lower()
                val_clean = val_name.replace(" ", "")

                if 'type' in attr_name and 'new' in val_name:
                    match_type = True

                if 'scent' in attr_name and 'unscented' in val_name:
                    is_unscented = True

                if 'volume' in attr_name:
                    if target_vol_liters == 0.7 and '700ml' in val_clean:
                        match_vol = True
                    elif target_vol_liters == 4.0 and '4l' in val_clean:
                        match_vol = True
                    elif target_vol_liters not in [0.7, 4.0]:
                        nums = re.findall(r"[-+]?\d*\.\d+|\d+", val_name)
                        if nums:
                            try:
                                v = float(nums[0])
                                v_l = v / 1000.0 if v >= 50 else v
                                if abs(v_l - target_vol_liters) < 0.05:
                                    match_vol = True
                            except:
                                pass

            if match_type and match_vol:
                if is_unscented:
                    return variant.lst_price, variant

                if not volume_match:
                    volume_match = variant

        if volume_match:
            return volume_match.lst_price, volume_match

        return 0.0, None

    @api.depends('external_id', 'generic_product_type', 'volume_liters')
    def _compute_ecommerce_data(self):
        # Filtro de subindustrias permitidas
        allowed_subindustries = ['Home', 'Automotive', 'Pets']

        for record in self:
            found_object = None
            final_price = 0.0

            # 1. Intentar buscar el producto propio
            my_object = record._get_product_from_ext_id(record.external_id)

            if my_object:
                p, v_obj = record._get_variant_price(my_object, record.volume_liters)
                if p > 0:
                    final_price = p
                    found_object = v_obj if v_obj else my_object

            # 2. INTELIGENCIA DE PRECIOS
            if final_price == 0.0 and record.generic_product_type:

                base_domain = [
                    ('generic_product_type', '=', record.generic_product_type),
                    ('external_id', '!=', False),
                    ('type_of_product_id.subindustry_id.name', 'in', allowed_subindustries)
                ]

                if isinstance(record.id, int):
                    base_domain.append(('id', '!=', record.id))

                # A) Match Exacto de Volumen (Busca registros master con el mismo volumen)
                siblings = self.search(base_domain + [('volume_liters', '=', record.volume_liters)])
                for sibling in siblings:
                    sib_obj = record._get_product_from_ext_id(sibling.external_id)
                    p, v_obj = record._get_variant_price(sib_obj, record.volume_liters)
                    if p > 0:
                        final_price = p
                        found_object = v_obj
                        break

                # B) Volúmenes Grandes (Busca registros master grandes)
                if final_price == 0.0 and record.volume_liters >= 3.5:
                    siblings_large = self.search(base_domain + [('volume_liters', '>=', 3.5)],
                                                 order='volume_liters desc')
                    for sibling in siblings_large:
                        sib_obj = record._get_product_from_ext_id(sibling.external_id)
                        p, v_obj = record._get_variant_price(sib_obj, sibling.volume_liters)
                        if p > 0:
                            final_price = p
                            found_object = v_obj
                            break

                # C) Búsqueda Cruzada: Buscar en hermanos pequeños si tienen variante grande
                if final_price == 0.0 and record.volume_liters >= 3.5:
                    siblings_small = self.search(base_domain + [('volume_liters', '<', 3.5)])

                    # C-1) Buscar variante EXACTA (ej. 20L) dentro de productos pequeños
                    for sibling in siblings_small:
                        sib_obj = record._get_product_from_ext_id(sibling.external_id)
                        p, v_obj = record._get_variant_price(sib_obj, record.volume_liters)
                        if p > 0:
                            final_price = p
                            found_object = v_obj
                            break

                    # C-2) [NUEVO] Si busco algo muy grande (> 4.0L, ej 8.4L o 20L) y falló lo anterior,
                    # intento buscar la variante de 4.0L como punto medio antes de caer al 700ml.
                    if final_price == 0.0 and record.volume_liters > 4.0:
                        for sibling in siblings_small:
                            sib_obj = record._get_product_from_ext_id(sibling.external_id)
                            p, v_obj = record._get_variant_price(sib_obj, 4.0)
                            if p > 0:
                                final_price = p
                                found_object = v_obj
                                break

                # D) Fallback a 700ml (0.7L)
                if final_price == 0.0:
                    siblings_small = self.search(base_domain + [('volume_liters', '=', 0.7)])
                    for sibling in siblings_small:
                        sib_obj = record._get_product_from_ext_id(sibling.external_id)
                        p, v_obj = record._get_variant_price(sib_obj, 0.7)
                        if p > 0:
                            final_price = p
                            found_object = v_obj
                            break

            # 3. Construcción del HTML
            if found_object and final_price > 0:
                currency_symbol = found_object.currency_id.symbol or '$'

                model_name = found_object._name
                res_id = found_object.id
                url = f"/web#id={res_id}&model={model_name}&view_type=form"

                price_text = f"{currency_symbol} {final_price:,.2f}"

                html_content = f"""
                        <a href="{url}" target="_blank" 
                           style="color: #28a745; font-weight: bold; text-decoration: none;">
                           {price_text}
                        </a>
                    """
                record.ecommerce_data_html = Markup(html_content)
            else:
                record.ecommerce_data_html = Markup('<span style="color: #6c757d;">$ 0.00</span>')

    # =========================================================
    # LOGICA DE PRECIOS E INTELIGENCIA
    # =========================================================

    # 1. Configuración Manual (Delegada a Clasificación)
    manual_base_margin = fields.Float(
        string='Strategy Base Margin (0.7L)',
        related='type_of_product_id.base_margin_07',
        readonly=False,
    )

    # 2. Margen Efectivo (Calculado)
    base_prediction_margin = fields.Float(
        string='Applied Margin (%)',
        compute='_compute_pricing_list',
        store=True,
        digits=(12, 4),
        help="Final margin used for the operation(Margin Base + Margin per volume)."
    )

    # 3. AI Prediction & Profit
    ai_predicted_price = fields.Float(string='AI Prediction (Price)', compute='_compute_ai_predicted_price')
    ai_predicted_margin = fields.Float(string='AI Margin (%)', compute='_compute_ai_predicted_price')

    # 4. PRECIOS POR TIER (Editables para refresco en vivo)
    price_tier_spark = fields.Float(string='Spark Price (Tier 1)', compute='_compute_pricing_list', store=True,
                                    readonly=False)
    price_tier_flow = fields.Float(string='Flow Price (Tier 2)', compute='_compute_pricing_list', store=True,
                                   readonly=False)
    price_tier_cycle = fields.Float(string='Cycle Price (Tier 3)', compute='_compute_pricing_list', store=True,
                                    readonly=False)
    price_tier_stream = fields.Float(string='Stream Price (Tier 4)', compute='_compute_pricing_list', store=True,
                                     readonly=False)
    price_tier_source = fields.Float(string='Source Price (Tier 5)', compute='_compute_pricing_list', store=True,
                                     readonly=False)

    # 5. DETALLES POR TIER (Márgenes y Precio/Litro) - NUEVO
    # Margenes
    margin_tier_spark = fields.Float(string='Spark Margin', compute='_compute_pricing_list', store=True, digits=(12, 2))
    margin_tier_flow = fields.Float(string='Flow Margin', compute='_compute_pricing_list', store=True, digits=(12, 2))
    margin_tier_cycle = fields.Float(string='Cycle Margin', compute='_compute_pricing_list', store=True, digits=(12, 2))
    margin_tier_stream = fields.Float(string='Stream Margin', compute='_compute_pricing_list', store=True,
                                      digits=(12, 2))
    margin_tier_source = fields.Float(string='Source Margin', compute='_compute_pricing_list', store=True,
                                      digits=(12, 2))

    # Precio por Litro
    pl_tier_spark = fields.Float(string='Spark P/L', compute='_compute_pricing_list', store=True, digits=(12, 2))
    pl_tier_flow = fields.Float(string='Flow P/L', compute='_compute_pricing_list', store=True, digits=(12, 2))
    pl_tier_cycle = fields.Float(string='Cycle P/L', compute='_compute_pricing_list', store=True, digits=(12, 2))
    pl_tier_stream = fields.Float(string='Stream P/L', compute='_compute_pricing_list', store=True, digits=(12, 2))
    pl_tier_source = fields.Float(string='Source P/L', compute='_compute_pricing_list', store=True, digits=(12, 2))

    # --- FUNCIONES COMPUTE ---

    @api.depends('formula_code', 'formula_code.price_per_liter', 'volume_liters', 'dilution_rate')
    def _compute_liquid_cost(self):
        for record in self:
            # A. Calculamos el Costo Base (Fórmula * Litros)
            base_cost = 0.0
            if record.formula_code and record.volume_liters > 0:
                cost_liter = record.formula_code.price_per_liter
                base_cost = cost_liter * record.volume_liters

            # B. Aplicamos el Dilution Rate
            # Regla: Si es mayor a 0, multiplicamos. Si es 0, se queda igual.
            if record.dilution_rate > 0:
                record.liquid_cost = base_cost * record.dilution_rate
            else:
                record.liquid_cost = base_cost

    @api.depends('bottle_cost', 'label_cost', 'liquid_cost', 'microfibers_cost',
                 'plastic_bag_cost', 'labor_cost', 'shipping_cost', 'other_costs')
    def _compute_unit_cost_sar(self):
        for record in self:
            record.unit_cost_sar = (
                    record.bottle_cost +
                    record.label_cost +
                    record.liquid_cost +
                    record.microfibers_cost +
                    record.plastic_bag_cost +
                    record.labor_cost +
                    record.shipping_cost +
                    record.other_costs
            )

    def _family_domain(self):
        """Domain of the other SKUs of self's family: the same Type of Product, without self.

        A family (all sizes, scents and refills of one product) shares its Type of Product.
        Generic type + subindustry is not enough: several products share them, e.g. Home
        "Disinfectant and cleaner" covers the vegetable sanitizer (H3) and the surface
        disinfectant (H8), so the 4 L surface disinfectant used to be anchored on the
        vegetable sanitizer's 700 mL. None when self has no generic type (no family, as before).
        """
        self.ensure_one()
        if not self.generic_product_type or not self.type_of_product_id:
            return None
        domain = [('type_of_product_id', '=', self.type_of_product_id.id)]
        if self._origin.id:
            domain.append(('id', '!=', self._origin.id))
        return domain

    def _family_rank_key(self, candidates):
        """Sort key that orders family candidates: one with a price suggestion first, then active,
        then a normal SKU before a refill, then the oldest.

        It looks at whether a suggestion exists, not whether it is accepted: when the normal
        0.7 L has a suggestion out of range or under 30 % margin, it stays the anchor and the
        family goes to cost-plus (a valid refill does not hide it).
        """
        product_ids = [r.product_id for r in candidates if r.product_id]
        suggested = set(self.env['product.price.suggestion'].search(
            [('product_id_str', 'in', product_ids)]).mapped('product_id_str')) if product_ids else set()
        return lambda r: (r.product_id not in suggested, r.status != 'active', r.type == 'refill',
                          r._origin.id or float('inf'))

    def _get_sibling_record(self, target_vol):
        """The family's SKU of size target_vol (±0.05 L), same Type of Product, without self.

        Used for the 0.7 L gatekeeper and for the 4 L sibling of a 20 L. When several match
        (scents, refills, inactive base records), `_family_rank_key` picks one.
        """
        domain = self._family_domain()
        if domain is None:
            return None
        siblings = self.search(domain + [('volume_liters', '>=', target_vol - 0.05),
                                         ('volume_liters', '<=', target_vol + 0.05)], order='id')
        if len(siblings) <= 1:
            return siblings
        return min(siblings, key=self._family_rank_key(siblings))

    def _get_generic_sibling_record(self, target_vol):
        """The SKU of size target_vol (±0.05 L) found by the rule before v17.0.1.4.1: any SKU of
        the same generic type and subindustry (it may be another Type of Product), the oldest
        one, exactly as before. Ranking by suggestion (as v17.0.1.4.0 did) was tried in staging
        and anchored Healthcare 4 L / 20 L on 0.7 L prices so high that the derived price hit
        the 99 % cap (cost x 100).

        Only a fallback when the family's own SKU of that size has no valid AI price: the 0.7 L
        anchor and the 4 L a 20 L is derived from (see `_compute_pricing_list`).
        """
        self.ensure_one()
        if not self.generic_product_type:
            return self.browse()
        domain = [
            ('generic_product_type', '=', self.generic_product_type),
            ('volume_liters', '>=', target_vol - 0.05),
            ('volume_liters', '<=', target_vol + 0.05),
            ('type_of_product_id', '!=', False),
        ]
        if self._origin.id:
            domain.append(('id', '!=', self._origin.id))
        if self.type_of_product_id.subindustry_id:
            domain.append(('type_of_product_id.subindustry_id', '=',
                           self.type_of_product_id.subindustry_id.id))
        return self.search(domain, order='id', limit=1)

    def _get_family_records(self):
        """Sized SKUs of the same family (same Type of Product), without self."""
        domain = self._family_domain()
        if domain is None:
            return self.browse()
        return self.search(domain + [('volume_liters', '>', 0)], order='id')

    def _get_anchor_record(self):
        """The family's gatekeeper (anchor) and whether it is self.

        The 0.7 L SKU when the family has one (self when self is 0.7 L; else the 0.7 L sibling).
        A family without a 0.7 L SKU (Sports 300/500 mL, baby bottle foam wash 500 mL/4 L) is
        anchored on the SKU whose size is closest to 0.7 L (the smaller size on a tie in
        distance); among SKUs of that size, the order of `_family_rank_key`.
        """
        self.ensure_one()
        vol = self.volume_liters or 0.0
        if abs(vol - 0.7) < 0.05:
            return self, True
        rec_07 = self._get_sibling_record(0.7)
        if rec_07:
            return rec_07, False
        candidates = ([self] if vol > 0 else []) + list(self._get_family_records())
        if not candidates:
            return None, False
        rank = self._family_rank_key(candidates)
        anchor = min(candidates, key=lambda r: (round(abs(r.volume_liters - 0.7), 3),
                                                r.volume_liters, rank(r)))
        return anchor, anchor is self

    def _get_ai_suggestion(self, volume_liters):
        self.ensure_one()
        if not self.product_id:
            return 0.0, False

        suggestion = self.env['product.price.suggestion'].search([
            ('product_id_str', '=', self.product_id)
        ], limit=1, order='last_update_date desc')

        if not suggestion:
            return 0.0, False

        price = suggestion.suggested_price

        # 1. Validación Básica
        if price <= 0:
            return 0.0, False

        # 2. VALIDACIÓN DE RANGOS DE MERCADO (CRÍTICO)
        # Si el precio está fuera de rango, la predicción NO ES ACEPTADA.
        if suggestion.market_min_found > 0 and price < suggestion.market_min_found:
            return 0.0, False  # Rechazada por estar muy barata

        if suggestion.market_max_found > 0 and price > suggestion.market_max_found:
            return 0.0, False  # Rechazada por estar muy cara

        # 3. Validación de Margen Mínimo (Safety Net)
        if self.unit_cost_sar > 0:
            margin = 1.0 - (self.unit_cost_sar / price)
            if margin < 0.30:
                return 0.0, False  # Rechazada por margen riesgoso

        # Si pasa todo, es una predicción ACEPTADA
        return price, True

    @api.depends('unit_cost_sar', 'volume_liters', 'type_of_product_id',
                 'manual_base_margin',
                 'type_of_product_id.base_margin_07',
                 'type_of_product_id.variance_box',
                 'type_of_product_id.variance_4l',
                 'type_of_product_id.variance_20l',
                 'ai_predicted_price',
                 'ai_last_updated')
    def _compute_pricing_list(self):
        for record in self:
            cost = record.unit_cost_sar
            vol = record.volume_liters or 1.0

            record.is_ai_pricing_active = False

            # Limpiar valores previos
            record.price_tier_spark = 0.0
            record.price_tier_flow = 0.0
            record.price_tier_cycle = 0.0
            record.price_tier_stream = 0.0
            record.price_tier_source = 0.0

            # Si no hay costo, no podemos calcular nada con seguridad
            if not cost:
                # Resetear metadata visual
                record.margin_tier_spark = 0.0;
                record.pl_tier_spark = 0.0
                record.margin_tier_flow = 0.0;
                record.pl_tier_flow = 0.0
                record.margin_tier_cycle = 0.0;
                record.pl_tier_cycle = 0.0
                record.margin_tier_stream = 0.0;
                record.pl_tier_stream = 0.0
                record.margin_tier_source = 0.0;
                record.pl_tier_source = 0.0
                record.base_prediction_margin = 0.0
                continue

            # =========================================================
            # PASO 1: EVALUAR "CONDICIÓN MADRE" (El Gatekeeper 0.7L)
            # =========================================================
            use_smart_mode = False

            # Identificar el ancla de la familia: el 0.7L (self o un hermano) o, si la familia
            # no tiene 0.7L, el tamaño más cercano a 0.7L (p. ej. 500 mL o 300 mL)
            rec_07, is_anchor = record._get_anchor_record()
            anchor_is_07 = bool(rec_07) and abs(rec_07.volume_liters - 0.7) < 0.05

            # Validar IA del 0.7L
            price_ai_07 = 0.0
            has_valid_ai_07 = False

            if rec_07:
                # Checa existencia, rango de mercado y margen >= 30%
                price_ai_07, has_valid_ai_07 = rec_07._get_ai_suggestion(rec_07.volume_liters)

            # Respaldo (regla anterior a v17.0.1.4.1): si el 0.7L de la propia familia no tiene
            # IA válida (sin sugerencia, o rechazada por rango de mercado o margen), se usa el
            # 0.7L del mismo tipo genérico y subindustria (el más antiguo; puede ser de otro
            # Type of Product). Si ese tampoco es válido, la familia queda en cost-plus.
            anchor_borrowed = False
            if not has_valid_ai_07 and not is_anchor and anchor_is_07:
                generic_07 = record._get_generic_sibling_record(0.7)
                if generic_07:
                    p_generic, valid_generic = generic_07._get_ai_suggestion(generic_07.volume_liters)
                    if valid_generic:
                        rec_07, price_ai_07, has_valid_ai_07 = generic_07, p_generic, True
                        anchor_borrowed = True

            # Galón, caja o bidón con IA propia válida
            is_big = (3.5 <= vol <= 5.0) or (8.0 <= vol <= 9.0) or vol >= 18.0
            own_ai_valid = is_big and record._get_ai_suggestion(vol)[1]

            # DECISIÓN GLOBAL: ¿Modo Inteligente o Tradicional?
            # Un 4L / 20L / caja con IA propia válida usa su precio aunque el 0.7L no tenga IA
            use_smart_mode = has_valid_ai_07 or own_ai_valid

            record.is_ai_pricing_active = use_smart_mode

            # =========================================================
            # PASO 2: CALCULAR PRECIOS (Dos Ramas)
            # =========================================================

            tier1_price = 0.0
            tier1_margin = 0.0

            # --- CÁLCULO DEL TIER 1 (MODO INTELIGENTE) ---
            # Un precio derivado (4L / 20L sin IA propia) cuyo margen llega al tope de 99 %
            # (precio = costo x 100) no se usa: ese tamaño queda en cost-plus.
            derived_capped = False
            if use_smart_mode:
                # Aquí calculamos el Tier 1 (Spark) primero y bajamos

                # --- A. CALCULO DEL TIER 1 SEGÚN ENVASE ---

                # 1. Caso ancla (0.7L, o el tamaño más cercano si la familia no tiene 0.7L):
                #    ya validado y obtenido en el Gatekeeper
                if is_anchor:
                    tier1_price = price_ai_07

                # 2. Caso 8.4L (La Caja) -> Copia x12 del 0.7L (de su familia con IA válida;
                #    con un 0.7L prestado, primero su propia IA)
                elif (8.0 <= vol <= 9.0 and anchor_is_07 and has_valid_ai_07
                      and not (anchor_borrowed and own_ai_valid)):
                    # Usamos el precio unitario del 0.7L (Tier 1) * 12
                    tier1_price = price_ai_07 * 12.0

                # 3. Caso 4L (Galón)
                elif 3.5 <= vol <= 5.0:
                    p_ai, valid_ai = record._get_ai_suggestion(vol)
                    if valid_ai:
                        # Prioridad 1: IA Propia
                        tier1_price = p_ai
                    else:
                        # Fallback: Margen 0.7L + Varianza 4L
                        # Margen real del 0.7L (Tier 1 AI)
                        m_07 = 1.0 - (rec_07.unit_cost_sar / price_ai_07)
                        variance = record.type_of_product_id.variance_4l if record.type_of_product_id else 0.15
                        target_m = m_07 + variance
                        if target_m >= 0.99:
                            derived_capped = True
                        else:
                            tier1_price = cost / (1.0 - target_m)

                # 4. Caso 20L (Bidón)
                elif vol >= 18.0:
                    p_ai, valid_ai = record._get_ai_suggestion(vol)

                    if valid_ai:
                        # Prioridad 1: IA Propia
                        tier1_price = p_ai
                    else:
                        # Buscar hermano de 4L para Prioridad 2
                        rec_4l = record._get_sibling_record(4.0)

                        # Validar si el hermano de 4L tiene IA válida (llamando a la funcion, NO asumiendo)
                        # Ojo: aquí _get_ai_suggestion ya valida rango y margen del 4L
                        p_ai_4l, valid_ai_4l = 0.0, False
                        if rec_4l:
                            p_ai_4l, valid_ai_4l = rec_4l._get_ai_suggestion(4.0)
                        if not valid_ai_4l:
                            # Respaldo (regla anterior a v17.0.1.4.1): el 4L del mismo tipo
                            # genérico y subindustria (el más antiguo)
                            generic_4l = record._get_generic_sibling_record(4.0)
                            if generic_4l:
                                p_generic_4l, valid_generic_4l = generic_4l._get_ai_suggestion(4.0)
                                if valid_generic_4l:
                                    rec_4l, p_ai_4l, valid_ai_4l = generic_4l, p_generic_4l, True

                        if valid_ai_4l:
                            # Prioridad 2: Derivar de 4L
                            # Margen efectivo del 4L (usando su IA)
                            m_4l = 1.0 - (rec_4l.unit_cost_sar / p_ai_4l)

                            # Calcular el "salto" de varianza.
                            v_4l = record.type_of_product_id.variance_4l
                            v_20l = record.type_of_product_id.variance_20l
                            delta_variance = v_20l - v_4l

                            target_m = m_4l + delta_variance
                            if target_m >= 0.99:
                                derived_capped = True
                            else:
                                tier1_price = cost / (1.0 - target_m)
                        else:
                            # Prioridad 3: Derivar de 0.7L (Fallback final)
                            m_07 = 1.0 - (rec_07.unit_cost_sar / price_ai_07)
                            variance = record.type_of_product_id.variance_20l if record.type_of_product_id else 0.20
                            target_m = m_07 + variance
                            if target_m >= 0.99:
                                derived_capped = True
                            else:
                                tier1_price = cost / (1.0 - target_m)

                # Default (otros tamaños: 20 mL, 300 mL, 500 mL...). Cada producto usa su propia
                # IA si es válida (rango de mercado y margen >= 30%), tenga o no la familia un
                # 0.7L; si no es válida, costo + margen base (como antes)
                else:
                    p_ai, valid_ai = record._get_ai_suggestion(vol)
                    if valid_ai:
                        tier1_price = p_ai
                    else:
                        base = record.type_of_product_id.base_margin_07 or 0.30
                        tier1_price = cost / (1.0 - base)

                if derived_capped:
                    use_smart_mode = False
                    record.is_ai_pricing_active = False

            # --- RAMA A: MODO TRADICIONAL (COST PLUS) ---
            # (Se usa si falla la IA del 0.7L o su margen es < 30%)
            if not use_smart_mode:
                # Lógica original: Base Margin + Varianza -> Tier 5 -> Tier 1
                base = record.type_of_product_id.base_margin_07 if record.type_of_product_id else 0.30

                added_margin = 0.0
                if record.type_of_product_id and vol > 0:
                    if 8.0 <= vol <= 9.0:
                        added_margin = record.type_of_product_id.variance_box
                    elif 3.5 <= vol <= 5.0:
                        added_margin = record.type_of_product_id.variance_4l
                    elif vol >= 18.0:
                        added_margin = record.type_of_product_id.variance_20l

                effective_margin = base + added_margin  # Margen Base (Source)

                # Definir Extras (Deltas hacia arriba)
                # Tiers: Source(Base), Stream, Cycle, Flow, Spark(Top)
                if (0.6 <= vol <= 0.8) or (8.0 <= vol <= 9.0):
                    extras = [0.25, 0.15, 0.10, 0.05]  # [Spark, Flow, Cycle, Stream]
                elif 3.5 <= vol <= 5.0:
                    extras = [0.08, 0.06, 0.04, 0.02]
                else:
                    extras = [0.04, 0.03, 0.02, 0.01]

                def calc_price_up(c, m_target):
                    if m_target >= 0.99: m_target = 0.99
                    return c / (1.0 - m_target)

                # Calcular Tiers Ascendentes
                record.price_tier_source = calc_price_up(cost, effective_margin)  # Base
                record.price_tier_stream = calc_price_up(cost, effective_margin + extras[3])
                record.price_tier_cycle = calc_price_up(cost, effective_margin + extras[2])
                record.price_tier_flow = calc_price_up(cost, effective_margin + extras[1])
                record.price_tier_spark = calc_price_up(cost, effective_margin + extras[0])

            # --- RAMA B: MODO INTELIGENTE (TARGET PRICING) ---
            else:
                # --- B. ASIGNACIÓN DE TIER 1 Y BAJADA (TARGET PRICING) ---

                # Asignar Tier 1 (Spark)
                record.price_tier_spark = tier1_price

                # Calcular margen real del Tier 1 obtenido para usar como ancla de bajada
                if tier1_price > 0:
                    tier1_margin = 1.0 - (cost / tier1_price)
                else:
                    tier1_margin = 0.0

                # Definir Deltas de BAJADA (cuánto restamos al margen del Tier 1)
                # Basado en la inversa de los extras tradicionales para mantener consistencia visual

                if (0.6 <= vol <= 0.8) or (8.0 <= vol <= 9.0):
                    # Tradicional subía: [0.25, 0.15, 0.10, 0.05] vs Base 0
                    # Bajada desde 0.25:
                    drops = [0.10, 0.15, 0.20, 0.25]
                    # Spark-0.10=Flow(0.15); Spark-0.15=Cycle(0.10); Spark-0.20=Stream(0.05); Spark-0.25=Source(0)
                elif 3.5 <= vol <= 5.0:
                    # Tradicional subía: [0.08, 0.06, 0.04, 0.02]
                    # Bajada desde 0.08:
                    drops = [0.02, 0.04, 0.06, 0.08]
                else:
                    # Tradicional subía: [0.04, 0.03, 0.02, 0.01]
                    # Bajada desde 0.04:
                    drops = [0.01, 0.02, 0.03, 0.04]

                def calc_price_down(c, m_top, drop):
                    target = m_top - drop
                    # FLOOR 30%: Si baja de 0.30, se queda forzosamente en 0.30
                    if target < 0.30:
                        target = 0.30
                    return c / (1.0 - target)

                record.price_tier_flow = calc_price_down(cost, tier1_margin, drops[0])
                record.price_tier_cycle = calc_price_down(cost, tier1_margin, drops[1])
                record.price_tier_stream = calc_price_down(cost, tier1_margin, drops[2])
                record.price_tier_source = calc_price_down(cost, tier1_margin, drops[3])

            # =========================================================
            # CALCULO FINAL DE METADATA (Márgenes y P/L)
            # =========================================================
            # Esto aplica para ambas ramas (para llenar los campos informativos en la vista)

            def get_meta(p, c, v):
                if p <= 0: return 0.0, 0.0
                m = 1.0 - (c / p)
                pl = p / v if v > 0 else 0.0
                return m, pl

            record.margin_tier_spark, record.pl_tier_spark = get_meta(record.price_tier_spark, cost, vol)
            record.margin_tier_flow, record.pl_tier_flow = get_meta(record.price_tier_flow, cost, vol)
            record.margin_tier_cycle, record.pl_tier_cycle = get_meta(record.price_tier_cycle, cost, vol)
            record.margin_tier_stream, record.pl_tier_stream = get_meta(record.price_tier_stream, cost, vol)
            record.margin_tier_source, record.pl_tier_source = get_meta(record.price_tier_source, cost, vol)

            # Guardamos el margen efectivo aplicado en 'base_prediction_margin'
            # En modo inteligente es Spark (Tier 1), en tradicional es Source (Base) conceptualmente,
            # pero para estandarizar guardaremos el margen del Tier 1 (Spark) si hay IA, o el calculado base si no.
            if use_smart_mode:
                record.base_prediction_margin = record.margin_tier_spark
            else:
                # En modo tradicional, el "base_prediction_margin" solía ser el margen de entrada (0.30 + var)
                # Lo mantenemos así para referencia
                base = record.type_of_product_id.base_margin_07 if record.type_of_product_id else 0.30
                add_m = 0.0
                if record.type_of_product_id and vol > 0:
                    if 8.0 <= vol <= 9.0:
                        add_m = record.type_of_product_id.variance_box
                    elif 3.5 <= vol <= 5.0:
                        add_m = record.type_of_product_id.variance_4l
                    elif vol >= 18.0:
                        add_m = record.type_of_product_id.variance_20l
                record.base_prediction_margin = base + add_m

    @api.depends('product_id', 'ai_last_updated', 'unit_cost_sar')
    def _compute_ai_predicted_price(self):
        for record in self:
            record.ai_predicted_price = 0.0
            record.ai_predicted_margin = 0.0
            record.ai_market_min = 0.0
            record.ai_market_max = 0.0

            if not record.product_id:
                continue

            suggestion = self.env['product.price.suggestion'].search([
                ('product_id_str', '=', record.product_id)
            ], limit=1, order='last_update_date desc')

            if suggestion:
                record.ai_predicted_price = suggestion.suggested_price
                record.ai_market_min = suggestion.market_min_found
                record.ai_market_max = suggestion.market_max_found

                if suggestion.suggested_price > 0:
                    current_profit = suggestion.suggested_price - record.unit_cost_sar
                    record.ai_predicted_margin = current_profit / suggestion.suggested_price

    @api.depends('product_id', 'ai_last_updated')
    def _compute_ai_competitor_ids(self):
        """Competitor products behind each product's newest suggestion (one search for all records)."""
        product_ids = [pid for pid in self.mapped('product_id') if pid]
        latest = {}
        if product_ids:
            for suggestion in self.env['product.price.suggestion'].search(
                    [('product_id_str', 'in', product_ids)], order='last_update_date desc, id desc'):
                latest.setdefault(suggestion.product_id_str, suggestion)
        for record in self:
            suggestion = latest.get(record.product_id)
            lines = suggestion.competitor_ids if suggestion else self.env['product.price.suggestion.competitor']
            record.ai_competitor_ids = lines
            record.ai_competitor_count = len(lines)

    def _price_change_current(self):
        """Current price of each product: its newest `product.price.suggestion` (one search)."""
        product_ids = [pid for pid in self.mapped('product_id') if pid]
        latest = {}
        if product_ids:
            for suggestion in self.env['product.price.suggestion'].search(
                    [('product_id_str', 'in', product_ids)], order='last_update_date desc, id desc'):
                latest.setdefault(suggestion.product_id_str, suggestion)
        result = {}
        for record in self:
            suggestion = latest.get(record.product_id)
            result[record.id] = ((record.product_id, suggestion.suggested_price, suggestion.last_update_date)
                                 if suggestion else (record.product_id, 0.0, False))
        return result

    _rec_name = 'product_name'

    @api.model
    def _name_search(self, name='', args=None, operator='ilike', limit=100, order=None, name_get_uid=None):
        if args is None:
            args = []
        domain = args[:]
        if name:
            domain = ['|',
                      '|',
                      ('product_name', operator, name),
                      ('external_id', operator, name),
                      ('product_id', operator, name)
                      ] + domain

        return self._search(domain, limit=limit, order=order, access_rights_uid=name_get_uid)

    @api.depends('volume_liters')
    def _compute_is_box_8_4(self):
        for record in self:
            # Detectar rango 8.0 - 9.0
            record.is_box_8_4 = (8.0 <= record.volume_liters <= 9.0)

    @api.onchange('dilution_recommendation_id')
    def _onchange_dilution_recommendation(self):
        """Al elegir una recomendación del dropdown, se autocompleta el campo de ml."""
        if self.dilution_recommendation_id:
            self.dilution_rate_ml = self.dilution_recommendation_id.dilution_rate_ml

    @api.depends('dilution_rate_ml', 'volume_liters',
                 'price_tier_spark', 'price_tier_flow', 'price_tier_cycle',
                 'price_tier_stream', 'price_tier_source')
    def _compute_dilution_data(self):
        for rec in self:
            # 1. Calcular el Ratio (Ej: 1000 / 20ml = 50)
            if rec.dilution_rate_ml > 0:
                rec.dilution_ratio = 1000.0 / rec.dilution_rate_ml
            else:
                rec.dilution_ratio = 0.0

            # 2. Calcular Rendimiento Total (Ej: 4L de envase * 50 de ratio = 200 Litros diluidos)
            rec.total_diluted_liters = rec.volume_liters * rec.dilution_ratio

            # 3. Calcular Precios Diluidos (Precio del Envase / Litros Totales Diluidos)
            if rec.total_diluted_liters > 0:
                rec.diluted_price_spark = rec.price_tier_spark / rec.total_diluted_liters
                rec.diluted_price_flow = rec.price_tier_flow / rec.total_diluted_liters
                rec.diluted_price_cycle = rec.price_tier_cycle / rec.total_diluted_liters
                rec.diluted_price_stream = rec.price_tier_stream / rec.total_diluted_liters
                rec.diluted_price_source = rec.price_tier_source / rec.total_diluted_liters
            else:
                rec.diluted_price_spark = 0.0
                rec.diluted_price_flow = 0.0
                rec.diluted_price_cycle = 0.0
                rec.diluted_price_stream = 0.0
                rec.diluted_price_source = 0.0

    # --- Full recompute with a before/after report (used by the migrations) ---

    _RECOMPUTE_READ_FIELDS = ['product_id', 'product_name', 'status', 'volume_liters',
                              'is_ai_pricing_active', 'price_tier_spark']

    @api.model
    def _recompute_report_rows(self, before, after):
        """Records whose AI flag or Spark price changed, the biggest Spark change (%) first."""
        rows = []
        for rec_id, old in before.items():
            new = after[rec_id]
            old_spark, new_spark = old['price_tier_spark'] or 0.0, new['price_tier_spark'] or 0.0
            if (old['is_ai_pricing_active'] == new['is_ai_pricing_active']
                    and abs(new_spark - old_spark) < 0.005):
                continue
            pct = (new_spark - old_spark) / old_spark * 100.0 if old_spark else None
            rows.append({
                'id': rec_id, 'product_id': old['product_id'], 'product_name': old['product_name'],
                'status': old['status'], 'volume_liters': old['volume_liters'],
                'ai_before': old['is_ai_pricing_active'], 'ai_after': new['is_ai_pricing_active'],
                'spark_before': round(old_spark, 2), 'spark_after': round(new_spark, 2),
                'change_pct': round(pct, 1) if pct is not None else '',
            })
        # A Spark that was 0 before has no %, it goes first
        rows.sort(key=lambda r: -(abs(r['change_pct']) if r['change_pct'] != '' else float('inf')))
        return rows

    @api.model
    def _recompute_all_pricing(self, version):
        """Recompute the stored pricing of every product.master and report what changed.

        `_compute_pricing_list` does not depend on the siblings, so stored prices only change
        when something touches each record. The diluted prices (`_compute_dilution_data`) go
        too: a value set inside a compute does not trigger the fields that depend on it.
        The report goes to the server log (top 20) and to the attachment
        `price_intelligence_recompute_<version>.csv` (Settings > Technical > Attachments).
        """
        records = self.with_context(active_test=False).search([])
        before = {r['id']: r for r in records.read(self._RECOMPUTE_READ_FIELDS)}
        for field in self._fields.values():
            if field.compute in ('_compute_pricing_list', '_compute_dilution_data'):
                self.env.add_to_compute(field, records)
        self.env.flush_all()
        records.invalidate_recordset()
        after = {r['id']: r for r in records.read(self._RECOMPUTE_READ_FIELDS)}

        rows = self._recompute_report_rows(before, after)
        output = io.StringIO()
        writer = csv.DictWriter(output, fieldnames=['id', 'product_id', 'product_name', 'status',
                                                    'volume_liters', 'ai_before', 'ai_after',
                                                    'spark_before', 'spark_after', 'change_pct'])
        writer.writeheader()
        writer.writerows(rows)
        report_name = 'price_intelligence_recompute_%s.csv' % version
        self.env['ir.attachment'].create({
            'name': report_name,
            'type': 'binary',
            'mimetype': 'text/csv',
            'datas': base64.b64encode(output.getvalue().encode('utf-8')),
        })
        top = '\n'.join('%(product_id)s %(product_name)s: AI %(ai_before)s -> %(ai_after)s, '
                        'Spark %(spark_before)s -> %(spark_after)s (%(change_pct)s %%)' % r
                        for r in rows[:20])
        _logger.info('price_intelligence %s: recomputed %s product.master, %s changed '
                     '(%s now AI, %s now cost-plus); full report in attachment %s. Top 20:\n%s',
                     version, len(records), len(rows),
                     sum(1 for r in rows if r['ai_after'] and not r['ai_before']),
                     sum(1 for r in rows if r['ai_before'] and not r['ai_after']),
                     report_name, top)
        return rows
