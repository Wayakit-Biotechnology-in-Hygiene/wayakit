"""Standalone tests (no Odoo): python3 wayakit_shipping_labels/tests/test_label_logic.py"""
import ast
import os
import sys
import importlib.util
from xml.etree import ElementTree

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
spec = importlib.util.spec_from_file_location("logic", os.path.join(ROOT, "models", "logic.py"))
logic = importlib.util.module_from_spec(spec)
spec.loader.exec_module(logic)


def src(rel):
    return open(os.path.join(ROOT, rel), encoding="utf-8").read()


def test_classify():
    assert logic.classify(True, False) == "kaust"
    assert logic.classify(True, True) == "kaust"      # KAUST never gets a waybill
    assert logic.classify(False, True) == "ready"
    assert logic.classify(False, False) == "waiting"


def test_sort_key_oldest_first_missing_last():
    from datetime import datetime
    rows = [(datetime(2026, 12, 15), "WH/OUT/3"), (None, "WH/OUT/1"),
            (datetime(2026, 12, 14), "WH/OUT/9"), (datetime(2026, 12, 14), "WH/OUT/2")]
    got = [r[1] for r in sorted(rows, key=lambda r: logic.sort_key(*r))]
    assert got == ["WH/OUT/2", "WH/OUT/9", "WH/OUT/3", "WH/OUT/1"], got


def test_label_rows_merge_and_total():
    rows, more, total = logic.label_rows([("A", "Cleaner 1 L", 3), ("B", "Hand wash", 2),
                                          ("A", "Cleaner 1 L", 1), ("C", "x", "2.5")])
    assert rows == [("A", "Cleaner 1 L", 4.0), ("B", "Hand wash", 2.0), ("C", "x", 2.5)]
    assert more == 0 and total == 8.5


def test_label_rows_cap_keeps_total():
    lines = [("S%02d" % i, "P%d" % i, 2) for i in range(15)]
    rows, more, total = logic.label_rows(lines)
    assert len(rows) == logic.MAX_LABEL_ROWS - 1 and more == 15 - len(rows), (len(rows), more)
    assert total == 30
    n = logic.MAX_LABEL_ROWS
    rows, more, _t = logic.label_rows(lines[:n])
    assert len(rows) == n and more == 0
    k = logic.MAX_LABEL_ROWS_KAUST
    rows, more, _t = logic.label_rows(lines[:k + 2], k)
    assert len(rows) == k - 1 and more == 3
    assert logic.label_rows([]) == ([], 0, 0)
    assert logic.label_rows([("A", "x", None), ("B", "y", "bad")])[2] == 0


def test_short_name():
    assert logic.short_name("Hand wash 500 mL") == "Hand wash 500 mL"
    long = "Pet Urine Odor Remover Enzymatic Spray Lavender 700 mL"
    got = logic.short_name(long)
    assert len(got) == logic.MAX_NAME_CHARS and got.endswith("\u2026"), got


def test_fmt_qty():
    assert logic.fmt_qty(3.0) == "3" and logic.fmt_qty(2.5) == "2.5"
    assert logic.fmt_qty(1.25) == "1.25" and logic.fmt_qty("x") == ""


def test_is_4x6():
    assert logic.is_4x6(295, 432)          # Salla's Aramex waybill
    assert logic.is_4x6(432, 295)          # landscape
    assert logic.is_4x6(288, 432)
    assert not logic.is_4x6(612, 792)      # Letter
    assert not logic.is_4x6(595, 842)      # A4
    assert not logic.is_4x6(288, 576)      # 4x8
    assert not logic.is_4x6("x", 1)


def test_barcode_value():
    assert logic.barcode_value("", "WH/OUT/1", "S1", "123") == "WH/OUT/1"
    assert logic.barcode_value("order", "WH/OUT/1", "S1", "123") == "S1"
    assert logic.barcode_value("TRACKING", "WH/OUT/1", "S1", "123") == "123"
    assert logic.barcode_value("tracking", "WH/OUT/1", "S1", False) == "WH/OUT/1"
    assert logic.barcode_value("weird", "WH/OUT/1", "S1", "123") == "WH/OUT/1"


def test_pdf_ok():
    assert logic.pdf_ok(b"%PDF-1.4\n...")
    assert logic.pdf_ok(b"\n  %PDF-1.7")
    assert not logic.pdf_ok(b"<html>")
    assert not logic.pdf_ok(b"")
    assert not logic.pdf_ok("%PDF")
    assert not logic.pdf_ok(b"%PDF" + b"0" * 10, max_bytes=5)


def test_retry_minutes():
    assert logic.retry_minutes(1) == 5
    assert logic.retry_minutes(2) == 30
    assert logic.retry_minutes(3) == 120
    assert logic.retry_minutes(4) is None and logic.retry_minutes(9) is None


def test_python_compiles():
    for rel in ("hooks.py", "models/sale_order.py", "models/stock_picking.py", "models/label_batch.py",
                "models/label_print.py", "models/logic.py", "__manifest__.py"):
        ast.parse(src(rel), rel)


def test_manifest_files_exist_and_xml_parses():
    manifest = ast.literal_eval(src("__manifest__.py"))
    for rel in manifest["data"]:
        path = os.path.join(ROOT, rel)
        assert os.path.exists(path), rel
        if rel.endswith(".xml"):
            ElementTree.parse(path)
    assert "salla_connector" in manifest["depends"]
    assert os.path.exists(os.path.join(ROOT, "static", "description", "icon.png"))


def test_safety_static():
    so = src("models/sale_order.py")
    # the link is checked against the allow-list right before the request
    assert "mapping.is_allowed_label_url(url)" in so
    assert "allow_redirects=False" in so and "timeout=DOWNLOAD_TIMEOUT" in so
    assert "logic.pdf_ok(content)" in so and '"public": False' in so
    # never the URL in a log line
    for line in so.splitlines():
        if "_logger." in line:
            assert "url" not in line.lower(), line
    batch = src("models/label_batch.py")
    assert "mergeScaledTranslatedPage" not in batch and "mergePage" not in batch
    assert "FOR UPDATE" in batch
    picking = src("models/stock_picking.py")
    assert '("return_id", "=", False)' in picking
    assert '"pickup"' in picking
    assert "_wk_from_date_domain()" in picking
    assert "MAX_DOWNLOAD_TRIES" in picking          # label alone after the download gave up
    assert ("state", "=", "sale") and '("salla_is_kaust", "=", False)' in so
    assert '{"wk_label_printed": False}' in so          # re-issued waybill
    assert "if not reissued:" in so and 'context.get("salla_waybill_reissued")' in so
    assert "ORDER BY id FOR UPDATE" in batch
    rep = src("report/order_label.xml")
    assert '<div class="article">' in rep              # charset: minimal_layout wraps it
    assert rep.index('<div class="article">') < rep.index("<style>")   # only the article is kept
    assert 'dir="ltr"' in rep and "body.container" in rep and "page-break-before" in rep
    assert "post_init_hook" in src("__manifest__.py")


def test_variant_chips():
    chips = logic.variant_chips([("Type", "New"), ("Volumen", "500 mL"), ("Scent", "Lavender")])
    assert chips == [("Volumen", "500 mL", False), ("Scent", "Lavender", False),
                     ("Type", "New", False)], chips
    # variant product without scent -> orange "not assigned", in place
    chips = logic.variant_chips([("Volumen", "1 L"), ("Type", "Refill")])
    assert chips[1] == ("Scent", logic.MISSING_CHIP_TEXT, True), chips
    # no chip attribute (accessory) -> nothing, not even the missing scent
    assert logic.variant_chips([("Size", "M")]) == []
    assert logic.variant_chips([]) == [] and logic.variant_chips(None) == []
    # other attributes ignored, empty values ignored
    assert logic.variant_chips([("Pack", "x6"), ("Scent", ""), ("Volumen", "5 L")]) == [
        ("Volumen", "5 L", False), ("Scent", logic.MISSING_CHIP_TEXT, True)]


def test_company_ids():
    assert logic.company_ids(None) == {1}
    assert logic.company_ids("1, 3,x,") == {1, 3}
    assert logic.company_ids("") == set()


def test_box_label_and_two_step_static():
    rep = src("report/order_label.xml")
    assert "o._wk_validate_barcode_src()" in rep and "VALIDATE" in rep
    assert logic.VALIDATE_COMMAND == "O-BTN.validate"
    picking = src("models/stock_picking.py")
    assert "move_orig_ids.picking_id" in picking and "move_dest_ids.picking_id" in picking
    assert "_wk_ops_pickings()" in src("models/label_batch.py")
    letter = src("report/picking_letter.xml")
    assert "o._wk_variant_chips(ml.product_id)" in letter
    # missing parameter: get_param gives False, the default must be passed explicitly
    assert "CHIP_COMPANIES_PARAM, logic.DEFAULT_CHIP_COMPANIES)" in picking
    assert "ml.product_id.display_name" in letter


def test_missing_qty():
    assert logic.missing_qty(5, 0) == 5.0           # nothing reserved
    assert logic.missing_qty(5, 3) == 2.0           # partly reserved
    assert logic.missing_qty(5, 5) == 0.0           # covered
    assert logic.missing_qty(5, 7) == 0.0           # over-reserved never negative
    assert logic.missing_qty(1, 0.999999) == 0.0    # float noise under the UoM rounding
    assert logic.missing_qty(2.5, 1, 0.5) == 1.5
    assert logic.missing_qty(None, None) == 0.0 and logic.missing_qty("x", 1) == 0.0


def test_without_stock_static():
    letter = src("report/picking_letter.xml")
    assert ">without the stock<" in letter and logic.WITHOUT_STOCK_TEXT == "without the stock"
    assert "o._wk_without_stock_lines()" in letter
    # the table also renders when nothing is reserved
    assert "(o.move_line_ids and o.move_ids_without_package) or wk_without_stock" in letter
    # our note goes BEFORE Odoo's line: after it would split its t-if / t-else
    i = letter.index("report_picking_without_stock")
    assert "contains(@t-if, 'no_reserved_product')]\" position=\"before\"" in letter[i:]
    assert "contains(@t-if, 'no_reserved_product')]\" position=\"after\"" not in letter[i:]
    picking = src("models/stock_picking.py")
    assert "move.move_orig_ids" in picking               # WH/OUT after a PICK: not a shortage
    assert "_wk_sheet_extras()" in picking               # KSA only, Mexico unchanged


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in tests:
        fn()
        print(fn.__name__, "OK")
    print("all passed (%d)" % len(tests))
