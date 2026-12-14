from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Quality control moved to the OCA engine through fahm_water_quality.

    * remove the former built-in check tables and sequence (databases where they
      were still part of this module),
    * recompute QC statuses of orders and treatment batches from inspections.
    """
    cr.execute("""
        DROP TABLE IF EXISTS fahm_water_qc_check_line CASCADE;
        DROP TABLE IF EXISTS fahm_water_qc_check CASCADE;
        DROP TABLE IF EXISTS fahm_water_qc_parameter CASCADE;
    """)
    cr.execute("DELETE FROM ir_sequence WHERE code = 'fahm.water.qc.check'")
    cr.execute("DELETE FROM ir_model_data WHERE model = 'ir.sequence' AND name = 'seq_fahm_water_qc_check'")

    env = api.Environment(cr, SUPERUSER_ID, {})
    productions = env["mrp.production"].search([])
    env.add_to_compute(productions._fields["fahm_qc_state"], productions)
    treatments = env["fahm.water.treatment"].search([])
    env.add_to_compute(treatments._fields["qc_state"], treatments)
    env.flush_all()
