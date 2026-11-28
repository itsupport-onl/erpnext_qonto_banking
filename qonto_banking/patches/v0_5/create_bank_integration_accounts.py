"""Give every bank account the 0.4 sync fed its own Bank Integration Account.

Up to 0.4 the Qonto account id lived in ERPNext's `Bank Account.integration_id`
and the cursor in `last_integration_date`, fields that every banking
integration shares. From 0.5 both live in Bank Integration Account. An
installation that is already importing must carry on where it stopped, so
this patch creates the row for every bank account that carries an
`integration_id` and belongs to a company with a Qonto Organization, with the
cursor taken over.

The old fields are left as they are: the app no longer reads them, and
clearing a field ERPNext owns is a decision for the operator. Running the
patch twice changes nothing.
"""

import frappe

PROVIDER = "Qonto"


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

	doc = frappe.get_doc(
		{
			"doctype": "Bank Integration Account",
			"bank_account": account.name,
			"provider": PROVIDER,
			"connection_doctype": "Qonto Organization",
			"connection": organization.name,
			"external_account_id": account.integration_id,
			"last_sync_date": account.last_integration_date,
			"active": 1,
		}
	)
	doc.insert(ignore_permissions=True)
	return doc.name
