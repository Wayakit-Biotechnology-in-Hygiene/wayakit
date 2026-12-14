def post_init_hook(env):
    """Tag the Amazon orders that already exist when the module is installed."""
    env["sale.order"]._wk_backfill_amazon_tag()
