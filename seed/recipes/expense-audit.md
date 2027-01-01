---
id: expense-audit
title: Checking receipts and expenses
triggers:
- expense
- receipt
- reimburse
- reimbursement
- spend
- spent
- cost
- invoice
- total
- budget
- claim
depends_on: []
referenced_by: []
---

1. List each matching receipt or invoice with its date, seller and amount before adding anything up.
2. Keep currencies separate. Never convert unless a file gives the rate.
3. Count each purchase once. An invoice and its receipt are the same purchase.
4. Compare against any spending rule or limit that was loaded.
5. Show the sum, not just the total.
6. If a receipt is missing or unreadable, say which one instead of estimating it.
