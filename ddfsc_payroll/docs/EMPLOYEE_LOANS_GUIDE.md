# Employee Loans and Purchase Advances

Menus: **Payroll → Loans & Advances** (HR, Payroll, Finance), **Employees → My Loans & Advances**
(every employee, own records only), **Payroll → Configuration → Loan & Advance Categories**.

## Set up once
1. Open each category (two are created: *Staff Loan*, *Purchase Advance*) and set the limits:
   amounts, repayment period, payroll deduction limit (% of basic), shortfall policy, approval route.
2. Advances: settlement period (days) and what it counts from (disbursement, purchase or return
   date), reminder days, who gets escalations, and whether an overdue advance blocks new ones.
   Changing these later does not move deadlines of advances already disbursed.
3. Optional accounting: payment journal + employee receivable account (+ expense / write-off
   accounts). With these set, disbursements, cash repayments, approved receipts and write-offs post
   journal entries. Payroll deductions are booked by the payslip entry: set the accounts on the
   salary rules **Loan Repayment (LOAN_DED)** and **Purchase Advance Recovery (ADV_REC)**.
4. Payroll → Configuration → Settings → *Final payroll recovery limit* (default 33.33% of basic,
   Proclamation 1156/2019 Art. 59 — confirm with Legal).

## Loans (interest-free)
Request → Manager → HR → Finance (route per category). Before Finance approval, enter the
installments (any amounts and dates) or press *Propose Equal Installments*; they must add up to the
loan amount. Finance records the disbursement date and payment reference.

Each payslip deducts the installments due in its month (plus any overdue), up to the category's
limit. If less than due is deducted, the rest is added to the next installment or becomes a new one.
An installment is never deducted twice; refunding or cancelling a payslip reverses its deductions.
To change an approved schedule use **Change Schedule** — Finance authorizes it and the old schedule
is kept.

## Purchase advances
After disbursement the employee adds receipts (with the scanned receipt) under *Receipts*;
Finance approves or rejects each one. Unused money: **Record Settlement → Return of Unused Funds**.
Finance can also choose **Payroll Recovery** (spread over N months). The advance is *Settled* only
when nothing is left. Late advances turn *Overdue*, the employee gets reminders and the escalation
user gets an activity. **Extend Deadline** needs a reason and is kept in the History tab.

## Write-off
Record Settlement → Write-off, with a reason and an attached document. A different Finance user
must approve it.

## Employee leaving
When a departure date is set, every open loan/advance is flagged and Finance gets an activity.
Create an **Exit Settlement**: choose final payroll recovery, manual settlement or both; amounts
above the recovery limit need a written reason. Print the *Liability Statement*. Whatever is not
recovered stays on the loan until Finance settles or writes it off.

## Balance
The outstanding balance is always calculated from the Transactions tab (disbursement minus
deductions, repayments, approved receipts, returns and write-offs). Transactions cannot be edited
or deleted; corrections are made by reversal.
