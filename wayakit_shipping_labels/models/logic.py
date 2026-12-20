"""Pure rules of the shipping labels (no Odoo import: tests/test_label_logic.py runs them
standalone)."""

# The order label always fits ONE 4x6 page: the batch PDF pairs page i with picking i.
# Measured with wkhtmltopdf: 9 one-line rows fit, 7 under the KAUST band; the second
# barcode (VALIDATE, 2-step delivery, Andrea 2026-12-15) takes ~3 rows.
MAX_LABEL_ROWS = 6
MAX_LABEL_ROWS_KAUST = 4
MAX_NAME_CHARS = 38
# 4x6 inches in PDF points (72 pt per inch); Salla's Aramex waybill is 295 x 432.
LABEL_W_PT, LABEL_H_PT = 288.0, 432.0
SIZE_TOLERANCE = 0.12
# Waybill download: biggest PDF accepted, tries before Ops get an activity.
MAX_WAYBILL_BYTES = 2 * 1024 * 1024
MAX_DOWNLOAD_TRIES = 4
RETRY_MINUTES = (5, 30, 120)
# Labels only for orders from this date (system parameter, set at install to 3 days
# before): old forgotten deliveries are never swept into the first batch.
FROM_DATE_PARAM = "wayakit_shipping_labels.from_date"
FROM_DATE_DAYS_BACK = 3
# Values of the system parameter wayakit_shipping_labels.barcode_value.
BARCODE_MODES = ("picking", "order", "tracking")
DEFAULT_BARCODE_MODE = "picking"
# Barcode app command (stock_barcode, Odoo 17): scanned on an open delivery it presses
# Validate. Code 2 of the box label, scanned at dispatch after code 1 (the WH/OUT).
VALIDATE_COMMAND = "O-BTN.validate"
# Variant attributes shown under each product on Picking Operations (English names, in
# this order). A product with some of them but no Scent gets an orange "not assigned".
CHIP_ATTRIBUTES = ("Volumen", "Scent", "Type")
REQUIRED_CHIP = "Scent"
MISSING_CHIP_TEXT = "not assigned"
# Companies whose Picking Operations show the chips (system parameter, comma-separated
# ids; default KSA). Mexico's sheet is not changed.
CHIP_COMPANIES_PARAM = "wayakit_shipping_labels.variant_chip_company_ids"
DEFAULT_CHIP_COMPANIES = "1"


def text(value):
    if value is None or value is False:
        return ""
    return " ".join(str(value).split())


def sort_key(date_order, name):
    """Batch order: oldest order first, then the picking name. Missing date last."""
    return (date_order is None or date_order is False, date_order or 0, text(name))


def classify(is_kaust, has_waybill):
    """Where a picking without a printed label stands: "kaust" (order label only, never
    a waybill), "ready" (waybill downloaded) or "waiting" (no waybill yet)."""
    if is_kaust:
        return "kaust"
    return "ready" if has_waybill else "waiting"


def short_name(name, max_chars=MAX_NAME_CHARS):
    """One line on the label: longer names end in an ellipsis."""
    name = text(name)
    return name if len(name) <= max_chars else name[:max_chars - 1].rstrip() + "\u2026"


def label_rows(lines, max_rows=MAX_LABEL_ROWS):
    """lines = [(sku, name, qty)] in move order, same product merged. ->
    (rows shown, number of products left out, total quantity of all lines)."""
    merged = []
    index = {}
    for sku, name, qty in lines:
        key = (text(sku), text(name))
        try:
            qty = float(qty or 0)
        except (TypeError, ValueError):
            qty = 0.0
        if key in index:
            merged[index[key]][2] += qty
        else:
            index[key] = len(merged)
            merged.append([key[0], key[1], qty])
    total = sum(r[2] for r in merged)
    if len(merged) <= max_rows:
        return [tuple(r) for r in merged], 0, total
    shown = merged[:max_rows - 1]
    return [tuple(r) for r in shown], len(merged) - len(shown), total


def fmt_qty(qty):
    """3.0 -> "3", 2.5 -> "2.5"."""
    try:
        qty = float(qty)
    except (TypeError, ValueError):
        return ""
    return str(int(qty)) if qty.is_integer() else ("%.2f" % qty).rstrip("0").rstrip(".")


def is_4x6(width_pt, height_pt):
    """A page is a 4x6 label (portrait or landscape), within SIZE_TOLERANCE."""
    try:
        w, h = sorted((abs(float(width_pt)), abs(float(height_pt))))
    except (TypeError, ValueError):
        return False
    return abs(w - LABEL_W_PT) <= LABEL_W_PT * SIZE_TOLERANCE \
        and abs(h - LABEL_H_PT) <= LABEL_H_PT * SIZE_TOLERANCE


def barcode_value(mode, picking_name, order_name, tracking):
    """What our label's Code128 holds: the delivery (default, scanned in the Odoo app),
    the sales order or the Aramex tracking number. Falls back to the delivery name."""
    mode = text(mode).lower() or DEFAULT_BARCODE_MODE
    value = {"picking": picking_name, "order": order_name,
             "tracking": tracking}.get(mode, picking_name)
    return text(value) or text(picking_name)


def pdf_ok(content, max_bytes=MAX_WAYBILL_BYTES):
    """A downloaded waybill is kept only if it is a PDF and not too big."""
    return isinstance(content, (bytes, bytearray)) and 0 < len(content) <= max_bytes \
        and bytes(content[:1024]).lstrip().startswith(b"%PDF")


def retry_minutes(tries):
    """Minutes before the next download try after `tries` failures, None = give up."""
    if tries >= MAX_DOWNLOAD_TRIES:
        return None
    return RETRY_MINUTES[min(max(tries, 1), len(RETRY_MINUTES)) - 1]


def variant_chips(values):
    """[(attribute, value)] of a variant -> [(attribute, value, missing)] in
    CHIP_ATTRIBUTES order. Scent missing is flagged only when the product has another
    chip attribute (a variant product): accessories without attributes show nothing."""
    found = {}
    for attribute, value in values or ():
        attribute, value = text(attribute), text(value)
        if attribute in CHIP_ATTRIBUTES and value and attribute not in found:
            found[attribute] = value
    if not found:
        return []
    chips = []
    for attribute in CHIP_ATTRIBUTES:
        if attribute in found:
            chips.append((attribute, found[attribute], False))
        elif attribute == REQUIRED_CHIP:
            chips.append((attribute, MISSING_CHIP_TEXT, True))
    return chips


def company_ids(value, default=DEFAULT_CHIP_COMPANIES):
    """"1, 3" -> {1, 3}; garbage is skipped; None -> the default."""
    raw = default if value is None else value
    out = set()
    for part in text(raw).split(","):
        part = part.strip()
        if part.isdigit():
            out.add(int(part))
    return out


# Picking Operations (Andrea, 2026-12-20): Odoo prints only the reserved move lines, so a
# product without stock vanished from the sheet (and a delivery with no stock printed no
# product at all). The sheet now lists them too, with this legend, so Ops know what to make.
WITHOUT_STOCK_TEXT = "without the stock"


def missing_qty(demand, reserved, rounding=0.01):
    """Quantity of a move still without stock: demand - reserved, 0 when covered.
    Rounded to the unit of measure's rounding so 0.999999 reserved of 1 is not short."""
    try:
        demand, reserved = float(demand or 0), float(reserved or 0)
        rounding = float(rounding or 0.01)
    except (TypeError, ValueError):
        return 0.0
    short = demand - reserved
    if short < rounding / 2.0:
        return 0.0
    return round(round(short / rounding) * rounding, 6)
