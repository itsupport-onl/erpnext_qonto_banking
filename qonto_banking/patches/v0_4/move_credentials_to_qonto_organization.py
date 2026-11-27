"""Move the single set of credentials from Qonto Settings into a Qonto Organization.

Up to 0.3 the app served one Qonto account per site: login, secret key,
sandbox token, start date and the automation switch all lived in the Single
DocType Qonto Settings. From 0.4 each company has its own Qonto Organization.
An installation that already had credentials must keep running without anyone
touching it, so this patch carries them over -- to the company whose bank
accounts are linked to Qonto, which is the company the sync was in fact
working for, and only if that is unambiguous.

It runs before the DocTypes are synced so the old Single values are still in
place; the new DocType is loaded explicitly first.
"""

import frappe
from frappe.utils.password import get_decrypted_password

SETTINGS = "Qonto Settings"
MOVED_FIELDS = (
	"enabled",
	"api_login",
	"api_secret_key",
	"sandbox_mode",
	"staging_token",
	"sync_start_date",
	"company",
)
SECRET_FIELDS = ("api_secret_key", "staging_token")


def execute():
	frappe.reload_doc("qonto_banking", "doctype", "qonto_organization")
	frappe.reload_doc("qonto_banking", "doctype", "qonto_sync_log")

	values = old_settings()
	if not values.get("api_login"):
		# Nothing was ever configured; there is nothing to carry over.
		return

	company = target_company(values.get("company"))
	if not company:
		frappe.log_error(
			title="Qonto: credentials not migrated",
			message=(
				"Qonto Settings holds an API login, but no company could be determined for it."
				" Create a Qonto Organization by hand and enter the credentials again."
			),
		)
		return

	if not frappe.db.exists("Qonto Organization", {"company": company}):
		organization = frappe.get_doc(
			{
				"doctype": "Qonto Organization",
				"company": company,
				"api_login": values.get("api_login"),
				"api_secret_key": get_decrypted_password(
					SETTINGS, SETTINGS, "api_secret_key", raise_exception=False
				),
				"sandbox_mode": frappe.utils.cint(values.get("sandbox_mode")),
				"staging_token": get_decrypted_password(
					SETTINGS, SETTINGS, "staging_token", raise_exception=False
				),
				"sync_start_date": values.get("sync_start_date") or None,
				"enabled": frappe.utils.cint(values.get("enabled")),
			}
		)
		# The guard that refuses to arm an incomplete setup is a UI courtesy;
		# here it would silently stop a production sync whose accounts are in
		# fact complete, only because the migration runs before anything else.
		organization.flags.ignore_validate = True
		organization.insert(ignore_permissions=True)

	forget_old_values()


def old_settings() -> dict:
	rows = frappe.db.sql(
		"select field, value from `tabSingles` where doctype=%s and field in %s",
		(SETTINGS, MOVED_FIELDS),
	)
	return {field: value for field, value in rows}


def target_company(settings_company: str | None) -> str | None:
	"""The company the credentials belong to.

	The bank accounts linked to Qonto say which company the sync was serving.
	When they all agree, that wins; the "Company for new bank accounts" field
	was only a default for linking and may never have been set.
	"""
	linked = linked_companies()
	if len(linked) == 1:
		return linked[0]
	if len(linked) > 1:
		# Several companies share one set of credentials. That cannot be
		# right, and guessing would hand one company's bank data to another.
		return None

	if settings_company and frappe.db.exists("Company", settings_company):
		return settings_company

	companies = frappe.get_all("Company", pluck="name")
	return companies[0] if len(companies) == 1 else None


def linked_companies() -> list[str]:
	"""Companies owning a Bank Account that carries a Qonto account id."""
	companies = frappe.get_all(
		"Bank Account",
		filters={"integration_id": ["is", "set"]},
		pluck="company",
		distinct=True,
	)
	return sorted({company for company in companies if company})


def forget_old_values() -> None:
	"""Remove the moved values, above all the secrets, from the old place."""
	frappe.db.delete("Singles", {"doctype": SETTINGS, "field": ["in", MOVED_FIELDS]})
	frappe.db.delete("__Auth", {"doctype": SETTINGS, "name": SETTINGS, "fieldname": ["in", SECRET_FIELDS]})
