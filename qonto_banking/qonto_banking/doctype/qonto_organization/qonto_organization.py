# Copyright (c) 2026, itsupport.online and contributors
# For license information, please see license.txt

"""One Qonto organization per company.

A site may run several companies, each with its own Qonto account. The record
holds that company's credentials and import settings, and everything that
talks to Qonto on behalf of a company -- the connection test, linking bank
accounts, the sync itself -- goes through the organization of that company
and no other.

Every action is a whitelisted method on the document and answers with a dict,
so an operator in the form and an MCP client over the REST API get the same
behaviour and the same result. The form buttons only call these methods.
"""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate

from qonto_banking.api.client import QontoClient
from qonto_banking.qonto_banking.doctype.bank_integration_account.bank_integration_account import (
	integration_accounts,
	integration_of_bank_account,
	integration_of_external_account,
)

BANK_NAME = "Qonto"
# The provider name under which this app links bank accounts in Bank Integration Account.
PROVIDER = "Qonto"


def organization_for_company(company: str | None) -> str | None:
	"""Name of the Qonto Organization of this company, or None."""
	if not company:
		return None
	return frappe.db.get_value("Qonto Organization", {"company": company})


def linked_bank_accounts(company: str | None = None) -> list:
	"""Bank Accounts with an active Qonto Bank Integration Account, optionally of one company.

	Each row: `name` (the Bank Account), `integration` (the Bank Integration
	Account), `company`, `account`, `external_account_id`, `last_sync_date`.
	"""
	return integration_accounts(PROVIDER, company)


def qonto_link(bank_account: str) -> dict | None:
	"""The active Qonto Bank Integration Account of a bank account, or None."""
	return integration_of_bank_account(bank_account, PROVIDER)


class QontoOrganization(Document):
	def validate(self):
		self.refuse_company_change()
		self.validate_start_date()
		if self.enabled:
			self.refuse_to_arm_while_incomplete()

	def refuse_company_change(self):
		"""Say no to a new company instead of letting Frappe drop it silently.

		The company is the record's name. Frappe puts a changed company back to
		the name before it checks `set_only_once`, so without this check a
		save -- in the form or over the REST API -- answers OK and keeps the
		old company. Moving credentials to another company means creating that
		company's own organization.
		"""
		before = self.get_doc_before_save()
		if not before or before.company == self.company:
			return

		frappe.throw(
			_(
				"The company of a Qonto Organization cannot be changed ({0} to {1})."
				" Create a Qonto Organization for {1} instead."
			).format(frappe.bold(before.company), frappe.bold(self.company)),
			frappe.CannotChangeConstantError,
			title=_("Company cannot be changed"),
		)

	def validate_start_date(self):
		"""Turn an unreadable start date into a message instead of a database error."""
		if not self.sync_start_date:
			return
		try:
			self.sync_start_date = getdate(self.sync_start_date)
		except (TypeError, ValueError, OverflowError):
			frappe.throw(
				_("'Import transactions from' is not a valid date: {0}").format(
					frappe.bold(self.sync_start_date)
				),
				title=_("Invalid Date"),
			)

	def refuse_to_arm_while_incomplete(self):
		"""Switch the import back off instead of refusing the save.

		Blocking the save would deadlock a fresh setup: linking accounts needs a
		saved document, because the secret is read through get_password() from
		the database rather than from the form. So the organization always
		saves, and only the automation refuses to come on.
		"""
		problem = self.why_not_ready()
		if not problem:
			return

		self.enabled = 0
		frappe.msgprint(problem, title=_("Import not switched on"), indicator="orange")

	def linked_accounts(self) -> list:
		"""Bank Accounts of this company carrying a Qonto account id.

		Its own method so tests can replace it instead of deleting rows that
		belong to somebody's real setup.
		"""
		return linked_bank_accounts(self.company)

	def incomplete_accounts(self) -> list[str]:
		"""Linked bank accounts of the company that have no ledger account yet."""
		return [account.name for account in self.linked_accounts() if not account.account]

	def setup_problems(self) -> list[str]:
		"""What still keeps this organization from importing, as plain sentences.

		ERPNext does not allow a Bank Account to be a company account without a
		ledger account, so linked accounts start out incomplete. Importing into
		an incomplete account produces Bank Transactions nobody can reconcile.
		"""
		problems = []
		if not self.api_login or not self.get_password("api_secret_key", raise_exception=False):
			problems.append(_("API login or secret key is missing."))
		if not self.sync_start_date:
			problems.append(_("'Import transactions from' is not set."))

		linked = self.linked_accounts()
		if not linked:
			problems.append(
				_(
					"No Qonto account of {0} is linked yet. Use Link Bank Accounts, give each"
					" account an entry from your chart of accounts, then switch the import on."
				).format(self.company)
			)
		for name in self.incomplete_accounts():
			problems.append(
				_(
					"Bank account {0} has no Account from the chart of accounts and no Is Company Account tick."
				).format(name)
			)
		return problems

	def why_not_ready(self) -> str | None:
		"""Explain, for the form, why importing cannot be armed yet; None when it can.

		Only the bank accounts decide here: missing credentials or a missing
		start date fail loudly on the first run and must not block the switch.
		"""
		linked = self.linked_accounts()

		if not linked:
			return _(
				"No Qonto account of {0} is linked yet. Use <b>Link Bank Accounts</b>, give each"
				" account an entry from your chart of accounts, then switch the import on."
			).format(frappe.bold(self.company))

		incomplete = self.incomplete_accounts()
		if not incomplete:
			return None

		links = "<br>".join(
			f"<a href='/app/bank-account/{frappe.utils.quoted(name)}'>{name}</a>" for name in incomplete
		)
		return (
			_(
				"These bank accounts still need an <b>Account</b> from your chart of"
				" accounts before transactions can be imported:"
			)
			+ f"<br><br>{links}<br><br>"
			+ _("Open each one, pick the account and tick <b>Is Company Account</b>.")
		)

	# ------------------------------------------------------------------
	# Actions: whitelisted methods, also the MCP surface
	# ------------------------------------------------------------------

	@frappe.whitelist()
	def status(self) -> dict:
		"""One call for an operator or an MCP client: where this company's import stands.

		Reads only. Credentials are reported as present or missing, never shown.
		"""
		from qonto_banking.sync import is_sync_running

		accounts = [
			{
				"bank_account": account.name,
				"account": account.account,
				"complete": bool(account.account),
				"integration": account.integration,
				"external_account_id": account.external_account_id,
				"last_sync_date": account.last_sync_date,
				"run_in_progress": is_sync_running(account.name),
			}
			for account in self.linked_accounts()
		]
		last_rows = frappe.get_all(
			"Qonto Sync Log",
			filters={"company": self.company},
			fields=[
				"name",
				"bank_account",
				"run_at",
				"status",
				"new_transactions",
				"skipped_existing",
				"errors",
				"details",
			],
			order_by="run_at desc",
			limit=5,
		)
		return {
			"company": self.company,
			"enabled": bool(self.enabled),
			"sandbox_mode": bool(self.sandbox_mode),
			"credentials_present": bool(
				self.api_login and self.get_password("api_secret_key", raise_exception=False)
			),
			"sync_start_date": self.sync_start_date,
			"last_sync": self.last_sync,
			"bank_accounts": accounts,
			"setup_problems": self.setup_problems(),
			"failed_log_rows": frappe.db.count(
				"Qonto Sync Log", {"company": self.company, "status": "Failed"}
			),
			"last_log_rows": last_rows,
		}

	@frappe.whitelist(methods=["POST"])
	def sync_now(self) -> dict:
		"""Queue a background import for every complete bank account of this company.

		Works while the automation switch is off, so a fresh setup can be
		tried before it is handed to the scheduler. The outcome lands in the
		Qonto Sync Log; `status` shows it.

		POST only, and the method checks the write permission itself: the
		REST endpoints check read permission for a GET and only read
		permission for the classic document-method call, so a user who may
		merely look at the organization could otherwise start imports.
		"""
		from qonto_banking.sync import enqueue_company

		self.check_permission("write")
		result = enqueue_company(self.company)
		if result["enqueued"]:
			message = _(
				"Import queued for {0} bank account(s). See the Qonto Sync Log for the result."
			).format(len(result["enqueued"]))
		elif result["running"]:
			message = _("An import is already running for every bank account of {0}.").format(self.company)
		else:
			message = _("Nothing to import: no complete bank account of {0} is linked to Qonto.").format(
				self.company
			)
		return {"message": message, **result}

	@frappe.whitelist()
	def test_connection(self) -> dict:
		"""Ask Qonto who we are, and check the accounts while we are at it."""
		organization = self._fetch_organization()
		accounts = organization.get("bank_accounts") or []
		name = organization.get("name") or organization.get("slug") or "?"
		warnings = self.currency_warnings(accounts)
		return {
			"organization": name,
			"accounts": len(accounts),
			"warnings": warnings,
			"message": _("Connected to {0}. Qonto reports {1} bank account(s).").format(name, len(accounts)),
		}

	@frappe.whitelist(methods=["POST"])
	def link_bank_accounts(self) -> dict:
		"""Match Qonto accounts to Bank Accounts of this company, creating what is missing.

		POST only and write permission required, for the same reason as
		`sync_now`: it changes Bank Accounts.
		"""
		self.check_permission("write")
		organization = self._fetch_organization()
		accounts = organization.get("bank_accounts") or []

		result = {"created": [], "linked": [], "existing": []}
		for qonto_account in accounts:
			outcome, name = self._link_one(qonto_account)
			result[outcome].append({"name": name, "currency": qonto_account.get("currency")})

		result["warnings"] = self.currency_warnings(accounts)
		result["message"] = _("{0} created, {1} matched by IBAN, {2} already linked.").format(
			len(result["created"]), len(result["linked"]), len(result["existing"])
		)
		return result

	def _fetch_organization(self) -> dict:
		payload = QontoClient.from_organization(self).get_organization()
		return payload.get("organization") or {}

	def currency_warnings(self, qonto_accounts: list) -> list[str]:
		"""Report accounts whose ledger currency does not match Qonto's.

		ERPNext refuses a Bank Transaction whose currency differs from the bank
		account's, so a mismatch means every single transaction fails to import.
		Saying so here is cheaper than letting the sync discover it.
		"""
		warnings = []
		for qonto_account in qonto_accounts:
			qonto_currency = qonto_account.get("currency")
			if not qonto_currency:
				continue

			bank_account = integration_of_external_account(PROVIDER, qonto_account.get("id"))
			if not bank_account or bank_account.company != self.company or not bank_account.account:
				continue

			ledger_currency = frappe.db.get_value("Account", bank_account.account, "account_currency")
			if ledger_currency and ledger_currency != qonto_currency:
				warnings.append(
					_("{0}: Qonto keeps this account in {1}, but {2} is in {3}.").format(
						bank_account.name, qonto_currency, bank_account.account, ledger_currency
					)
				)
		return warnings

	def _link_one(self, qonto_account: dict) -> tuple[str, str]:
		external_id = qonto_account.get("id")

		known = integration_of_external_account(PROVIDER, external_id)
		if known:
			if known.company != self.company:
				# Two companies cannot share one Qonto account: the sync would
				# book the same transactions into two sets of books.
				frappe.throw(
					_(
						"The Qonto account {0} is already linked to the bank account {1} of {2}."
						" A Qonto account can belong to one company only."
					).format(
						frappe.bold(qonto_account.get("name") or external_id),
						frappe.bold(known.name),
						frappe.bold(known.company),
					)
				)
			return "existing", known.name

		iban = qonto_account.get("iban")
		if iban:
			by_iban = frappe.db.get_value(
				"Bank Account",
				{"iban": iban, "company": self.company},
				["name", "integration_id"],
				as_dict=True,
			)
			if by_iban:
				self._refuse_account_fed_by_another_source(by_iban, iban)
				# The user must be allowed to change this very bank account,
				# not just the organization the action was called on.
				frappe.has_permission("Bank Account", "write", doc=by_iban.name, throw=True)
				self._create_link(by_iban.name, qonto_account)
				return "linked", by_iban.name

		bank_account = self._create_bank_account(qonto_account)
		self._create_link(bank_account, qonto_account)
		return "created", bank_account

	@staticmethod
	def _refuse_account_fed_by_another_source(bank_account, iban: str) -> None:
		"""Per bank account only one source imports transactions.

		Another provider's active Bank Integration Account says so directly.
		ERPNext's own `integration_id` is read as well: Plaid and other
		integrations store their account id there, and taking such an account
		over would quietly give it a second feed.
		"""
		other = integration_of_bank_account(bank_account.name)
		if other:
			frappe.throw(
				_(
					"The bank account {0} with IBAN {1} already imports transactions from {2} ({3})."
					" Switch that off first if Qonto should feed this account."
				).format(
					frappe.bold(bank_account.name), frappe.bold(iban), frappe.bold(other.provider), other.name
				)
			)
		if bank_account.integration_id:
			frappe.throw(
				_(
					"The bank account {0} with IBAN {1} is linked to another integration"
					" (integration id {2}). Clear that link first if Qonto should feed this account."
				).format(
					frappe.bold(bank_account.name),
					frappe.bold(iban),
					frappe.bold(bank_account.integration_id),
				)
			)

	def _create_link(self, bank_account: str, qonto_account: dict) -> str:
		"""The Bank Integration Account that makes this organization feed the bank account."""
		doc = frappe.get_doc(
			{
				"doctype": "Bank Integration Account",
				"bank_account": bank_account,
				"provider": PROVIDER,
				"connection_doctype": self.doctype,
				"connection": self.name,
				"external_account_id": qonto_account.get("id"),
				"active": 1,
			}
		)
		doc.insert()
		return doc.name

	def _create_bank_account(self, qonto_account: dict) -> str:
		bank = self._ensure_bank()
		account_name = self._account_name(qonto_account, bank)

		doc = frappe.get_doc(
			{
				"doctype": "Bank Account",
				"account_name": account_name,
				"bank": bank,
				"company": self.company,
				"iban": qonto_account.get("iban"),
				# Created incomplete on purpose: ERPNext rejects a company
				# account without a ledger account, and picking one is a chart
				# of accounts decision the user has to make.
				"is_company_account": 0,
			}
		)
		doc.insert()
		return doc.name

	@staticmethod
	def _ensure_bank() -> str:
		if not frappe.db.exists("Bank", BANK_NAME):
			# ERPNext lets only System Manager create a Bank. The record is a
			# by-product of linking, which an Accounts Manager may do, so it
			# is created on their behalf.
			frappe.get_doc({"doctype": "Bank", "bank_name": BANK_NAME}).insert(ignore_permissions=True)
		return BANK_NAME

	@staticmethod
	def _account_name(qonto_account: dict, bank: str) -> str:
		base = qonto_account.get("name") or qonto_account.get("slug") or qonto_account.get("id")
		if not frappe.db.exists("Bank Account", f"{base} - {bank}"):
			return base

		# Two Qonto accounts may carry the same name; keep both addressable.
		suffix = (qonto_account.get("id") or "")[-6:]
		return f"{base} {suffix}".strip()
