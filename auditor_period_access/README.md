# Auditor Period Access (Odoo 19)

Read-only access to one accounting period for an auditor, and nothing else. LGPL-3.

1. Create a user for the auditor.
2. Settings > Users & Companies > Auditor Access > New: pick the user, the period and the end date.

The lock lives in `models/access_control.py` (models, rows, reports, menus) and `models/account.py`
(fields, searches, views). Both are allow-lists: what is not listed is refused.

Run the tests: `odoo -d test -i auditor_period_access --test-tags /auditor_period_access --stop-after-init`

Tested on Odoo 19 Community. Not yet tested on Enterprise.
