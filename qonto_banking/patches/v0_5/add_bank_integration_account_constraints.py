"""Hold the Bank Integration Account rules at the database as well.

`validate` checks that one account at the provider feeds one bank account and
that one provider links a bank account once, but two transactions inserting at
the same time both pass an ordinary existence check. Unique constraints on
(provider, external_account_id) and (bank_account, provider) make the second
insert fail. `on_doctype_update` adds them on a fresh install and whenever the
DocType is synced; this patch adds them on sites that already carry the table.
Adding an existing constraint changes nothing.
"""

from qonto_banking.qonto_banking.doctype.bank_integration_account.bank_integration_account import (
	add_unique_constraints,
)


def execute():
	add_unique_constraints()
