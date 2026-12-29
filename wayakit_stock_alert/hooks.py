def post_init_hook(env):
    env["wk.stock.alert"]._wk_create_ksa_record()
