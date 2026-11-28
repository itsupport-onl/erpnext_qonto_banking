"""Give every bank account the 0.4 sync fed its own Bank Integration Account.

Up to 0.4 the Qonto account id lived in ERPNext's `Bank Account.integration_id`
and the cursor in `last_integration_date`, fields that every banking
integration shares. From 0.5 both live in Bank Integration Account. An
installation that is already importing must carry on where it stopped, so
this patch creates the row for every bank account that carries an
`integration_id` and belongs to a company with a Qonto Organization, with the
cursor taken over.

A set `integration_id` alone does not make a Qonto account: Plaid stores its
account id in the same field, and a company may run both. The row is switched
on only where the data proves that the Qonto sync fed the bank account; see
`proven_qonto_account`. Any other account gets its row switched off, id and
cursor included, and an Error Log entry asks the operator to check it and
switch it on or delete it.

The old fields are left as they are: the app no longer reads them, and
clearing a field ERPNext owns is a decision for the operator. Running the
patch twice changes nothing.
"""

import re

import frappe

PROVIDER = "Qonto"

# Qonto identifies bank accounts and transactions by UUIDs. Plaid's ids are
# long alphanumeric strings without dashes, so the shape alone tells them apart.
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE)

# How many of the newest Bank Transactions of an account are looked at for a Qonto id.
TRANSACTIONS_CHECKED = 20


def execute():
	frappe.reload_doc("qonto_banking", "doctype", "bank_integration_account")

	for organization in frappe.get_all("Qonto Organization", fields=["name", "company"]):
		for account in linked_accounts(organization.company):
			take_over(account, organization)


def linked_accounts(company: str) -> list:
	return frappe.get_all(
		"Bank Account",
		filters={"company": company, "integration_id": ["is", "set"]},
		fields=["name", "integration_id", "last_integration_date"],
		order_by="name",
	)


def take_over(account, organization) -> str | None:
	"""Create the row for one bank account; None when there is nothing to do."""
	if frappe.db.exists("Bank Integration Account", {"bank_account": account.name, "provider": PROVIDER}):
		return None

	taken = frappe.db.get_value(
		"Bank Integration Account",
		{"provider": PROVIDER, "external_account_id": account.integration_id},
		"bank_account",
	)
	if taken:
		frappe.log_error(
			title="Qonto: bank account not taken over",
			message=(
				f"Bank Account {account.name} carries the Qonto account id {account.integration_id},"
				f" which is already linked to {taken}. Check which bank account Qonto should feed"
				" and create the Bank Integration Account by hand."
			),
		)
		return None

	proven = proven_qonto_account(account)
	doc = frappe.get_doc(
		{
			"doctype": "Bank Integration Account",
			"bank_account": account.name,
			"provider": PROVIDER,
			"connection_doctype": "Qonto Organization",
			"connection": organization.name,
			"external_account_id": account.integration_id,
			"last_sync_date": account.last_integration_date,
			"active": 1 if proven else 0,
		}
	)
	doc.insert(ignore_permissions=True)

	if not proven:
		frappe.log_error(
			title="Qonto: bank account linked switched off",
			message=(
				f"Bank Account {account.name} carries the integration id {account.integration_id},"
				" but nothing shows that the Qonto sync fed this account: no Qonto Sync Log entry"
				" with status Success or Partial, and no Bank Transaction with a Qonto transaction"
				f" id. Its Bank Integration Account {doc.name} was created switched off. If this is"
				" a Qonto account, open it and tick 'Imports transactions'; if another integration"
				" owns the bank account, delete the Bank Integration Account."
			),
		)
	return doc.name


def proven_qonto_account(account) -> bool:
	"""Whether the data shows that the Qonto sync fed this bank account.

	The id must have Qonto's UUID shape, and one of two traces must exist:
	a Qonto Sync Log entry with status Success or Partial (only the Qonto
	sync writes them, and Success means Qonto accepted the account id), or a
	Bank Transaction of the account whose transaction id is a UUID, as the
	0.4 import booked them. The Qonto API itself cannot be asked here: a
	migration runs offline and may run before any credentials exist.
	"""
	if not UUID.match(account.integration_id or ""):
		return False

	if frappe.db.exists(
		"Qonto Sync Log", {"bank_account": account.name, "status": ["in", ["Success", "Partial"]]}
	):
		return True

	transaction_ids = frappe.get_all(
		"Bank Transaction",
		filters={"bank_account": account.name, "transaction_id": ["is", "set"]},
		pluck="transaction_id",
		order_by="creation desc",
		limit=TRANSACTIONS_CHECKED,
	)
	return any(UUID.match(transaction_id) for transaction_id in transaction_ids)
