"""Pure rules (no Odoo import) so tests/test_mapping.py can run them without a database."""

NOT_NOON = "not_noon"
OK = "ok"


def noon_order_status(has_tag, state, amount_total, client_ref, country_code):
    """Is this sale order a Noon sale to invoice automatically?

    A Noon order is a KSA sale order carrying the tag "Noon Order KSA" (put by hand by the person
    who enters the order). Returns NOT_NOON (no tag: never touched, no note), OK, or a short
    English reason why a tagged order is not invoiced (posted as a note on the order).
    """
    if not has_tag:
        return NOT_NOON
    if (country_code or "").upper() != "SA":
        return "the order is not in the Saudi company"
    if state != "sale":
        return "the order is not confirmed"
    if not amount_total or amount_total <= 0:
        return "the order total is zero"
    if not (client_ref or "").strip():
        return "the Noon order number (Customer Reference) is empty"
    return OK
