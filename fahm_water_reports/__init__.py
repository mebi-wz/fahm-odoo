from . import models
from . import wizard
from . import controllers


def post_init_hook(env):
    """Give every existing warehouse its Promotion operation."""
    env["stock.warehouse"].search([])._fahm_ensure_promotion_type()
