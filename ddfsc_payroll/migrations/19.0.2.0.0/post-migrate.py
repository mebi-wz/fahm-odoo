"""Move loans created before the transaction ledger onto it.

Before 19.0.2.0.0 a disbursed loan created one approved one-off OTHER_DED payroll
component per installment, and an installment's state said whether it was paid.
Now the balance comes from ``ddfsc.loan.transaction`` and payroll deducts through
the LOAN_DED rule, so:
* every disbursed/closed loan gets its disbursement transaction;
* every paid installment gets the matching payroll or direct repayment transaction;
* OTHER_DED components of unpaid installments are cancelled (LOAN_DED takes over).
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {"tracking_disable": True})
    Loan = env["ddfsc.employee.loan"].with_context(active_test=False)
    Transaction = env["ddfsc.loan.transaction"]
    loans = Loan.search([("state", "in", ("disbursed", "closed")), ("transaction_ids", "=", False)])
    for loan in loans:
        Transaction.create({
            "loan_id": loan.id, "ledger_type": "disbursement", "amount": loan.amount,
            "date": loan.disbursement_date or loan.requested_date, "reference": loan.disbursement_reference,
            "note": "Migrated",
        })
        for line in loan.repayment_ids:
            if line.state == "paid":
                Transaction.create({
                    "loan_id": loan.id, "installment_id": line.id, "amount": line.total_due,
                    "ledger_type": "payroll_repayment" if line.paid_payslip_id else "direct_repayment",
                    "payslip_id": line.paid_payslip_id.id or False,
                    "date": line.paid_date or loan.settlement_date or line.due_date,
                    "reference": loan.settlement_reference if not line.paid_payslip_id else False,
                    "note": "Migrated",
                })
            elif line.component_id and line.component_id.state == "approved":
                line.component_id.write({"state": "cancelled"})
        loan.write({"approved_amount": loan.approved_amount or loan.amount})
    _logger.info("Loan ledger migration: %s loans moved to transactions.", len(loans))
