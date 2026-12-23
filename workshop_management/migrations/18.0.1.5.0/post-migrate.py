import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Set invoice_policy='order' on all storable/consumable products that are
    used in workshop Sales Orders but were left on the default 'delivery' policy.

    Workshop stock removal is now triggered at invoice-posting time, so ordered-
    quantity invoicing is the correct mode — the system will validate the outgoing
    picking for exactly the invoiced (= ordered) qty when the invoice is posted.
    """
    cr.execute("""
        UPDATE product_template
        SET invoice_policy = 'order'
        WHERE invoice_policy != 'order'
          AND type IN ('consu', 'product')
          AND id IN (
              SELECT DISTINCT pp.product_tmpl_id
              FROM product_product pp
              JOIN sale_order_line sol ON sol.product_id = pp.id
              JOIN sale_order so ON so.id = sol.order_id
              JOIN stock_warehouse sw ON sw.id = so.warehouse_id
              WHERE sw.is_workshop = TRUE
          )
    """)
    rowcount = cr.rowcount
    _logger.info(
        "workshop_management post-migrate 18.0.1.5.0: "
        "set invoice_policy=order on %d product template(s).",
        rowcount,
    )
