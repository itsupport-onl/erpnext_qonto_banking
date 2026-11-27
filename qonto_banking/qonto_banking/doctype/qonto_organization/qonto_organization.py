# Copyright (c) 2026, itsupport.online and contributors
# For license information, please see license.txt

"""One Qonto organization per company.

A site may run several companies, each with its own Qonto account. The record
holds that company's credentials and import settings, and everything that
talks to Qonto on behalf of a company -- the connection test, linking bank
accounts, the sync itself -- goes through the organization of that company
and no other.
"""

import frappe
from frappe import _
from frappe.model.document import Document

from qonto_banking.api.client import QontoClient

BANK_NAME = "Qonto"


def organization_for_company(company: str | None) -> str | None:
	"""Name of the Qonto Organization of this company, or None."""
	if not company:
		return None
	return frappe.db.get_value("Qonto Organization", {"company": company})


def linked_bank_accounts(company: str | None = None) -> list:
	"""Bank Accounts carrying a Qonto account id, optionally of one company."""
	filters = {"integration_id": ["is", "set"]}
	if company:
		filters["company"] = company
	return frappe.get_all(
		"Bank Account",
		filters=filters,
		fields=["name", "company", "account", "integration_id", "last_integration_date"],
		order_by="name",
	)


class QontoOrganization(Document):
	def validate(self):
		if self.enabled:
			self.refuse_to_arm_while_incomplete()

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

	def why_not_ready(self) -> str | None:
		"""Explain why importing cannot be armed yet, or None when it can.

		ERPNext does not allow a Bank Account to be a company account without a
		ledger account, so linked accounts start out incomplete. Importing into
		an incomplete account produces Bank Transactions nobody can reconcile.
		"""
		linked = self.linked_accounts()

		if not linked:
			return _(
				"No Qonto account of {0} is linked yet. Use <b>Link Bank Accounts</b>, give each"
				" account an entry from your chart of accounts, then switch the import on."
			).format(frappe.bold(self.company))

		incomplete = [account.name for account in linked if not account.account]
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
	# Buttons
	# ------------------------------------------------------------------

	@frappe.whitelist()
	def test_connection(self) -> dict:
		"""Ask Qonto who we are, and check the accounts while we are at it."""
		organization = self._fetch_organization()
		accounts = organization.get("bank_accounts") or []
		return {
			"organization": organization.get("name") or organization.get("slug") or "?",
			"accounts": len(accounts),
			"warnings": self.currency_warnings(accounts),
		}

	@frappe.whitelist()
	def link_bank_accounts(self) -> dict:
		"""Match Qonto accounts to Bank Accounts of this company, creating what is missing."""
		organization = self._fetch_organization()
		accounts = organization.get("bank_accounts") or []

		result = {"created": [], "linked": [], "existing": []}
		for qonto_account in accounts:
			outcome, name = self._link_one(qonto_account)
			result[outcome].append({"name": name, "currency": qonto_account.get("currency")})

		result["warnings"] = self.currency_warnings(accounts)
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

			bank_account = frappe.db.get_value(
				"Bank Account",
				{"integration_id": qonto_account.get("id"), "company": self.company},
				["name", "account"],
				as_dict=True,
			)
			if not bank_account or not bank_account.account:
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
		integration_id = qonto_account.get("id")

		known = frappe.db.get_value(
			"Bank Account", {"integration_id": integration_id}, ["name", "company"], as_dict=True
		)
		if known:
			if known.company != self.company:
				# Two companies cannot share one Qonto account: the sync would
				# book the same transactions into two sets of books.
				frappe.throw(
					_(
						"The Qonto account {0} is already linked to the bank account {1} of {2}."
						" A Qonto account can belong to one company only."
					).format(
						frappe.bold(qonto_account.get("name") or integration_id),
						frappe.bold(known.name),
						frappe.bold(known.company),
					)
				)
			return "existing", known.name

		iban = qonto_account.get("iban")
		if iban:
			by_iban = frappe.db.get_value("Bank Account", {"iban": iban, "company": self.company})
			if by_iban:
				frappe.db.set_value("Bank Account", by_iban, "integration_id", integration_id)
				return "linked", by_iban

		return "created", self._create_bank_account(qonto_account)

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
				"integration_id": qonto_account.get("id"),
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
			frappe.get_doc({"doctype": "Bank", "bank_name": BANK_NAME}).insert()
		return BANK_NAME

	@staticmethod
	def _account_name(qonto_account: dict, bank: str) -> str:
		base = qonto_account.get("name") or qonto_account.get("slug") or qonto_account.get("id")
		if not frappe.db.exists("Bank Account", f"{base} - {bank}"):
			return base

		# Two Qonto accounts may carry the same name; keep both addressable.
		suffix = (qonto_account.get("id") or "")[-6:]
		return f"{base} {suffix}".strip()
