# Copyright (c) 2026, itsupport.online and contributors
# For license information, please see license.txt

"""The link between an ERPNext Bank Account and the integration that feeds it.

ERPNext's own `Bank Account.integration_id` and `last_integration_date` are
shared with every banking integration (Plaid uses them too), so an app cannot
tell its accounts from another app's, and two apps would fight over one
cursor. This DocType keeps the interface state apart from the bank account's
master data: provider, connection, the account id at the provider and the
import cursor. One row per provider and bank account; per bank account only
one row may actively import transactions.

Named and shaped so that other banking apps can use it as well. Nothing in
here knows about Qonto; the Qonto side lives in Qonto Organization and sync.
"""

import frappe
from frappe import _
from frappe.model.document import Document


class BankIntegrationAccount(Document):
	def validate(self):
		self.validate_connection()
		self.refuse_second_link_of_the_same_provider()
		self.refuse_duplicate_external_account()
		if self.active:
			self.refuse_second_active_importer()

	def validate_connection(self):
		if self.connection and not self.connection_doctype:
			frappe.throw(_("Connection Type is required when a Connection is set."))
		if self.connection and not frappe.db.exists(self.connection_doctype, self.connection):
			frappe.throw(
				_("{0} {1} does not exist.").format(self.connection_doctype, frappe.bold(self.connection))
			)

	def refuse_second_link_of_the_same_provider(self):
		"""One provider links a bank account once; switch the row off instead of adding another."""
		other = frappe.db.get_value(
			"Bank Integration Account",
			{"bank_account": self.bank_account, "provider": self.provider, "name": ["!=", self.name]},
		)
		if other:
			frappe.throw(
				_("{0} already links the bank account {1} ({2}).").format(
					frappe.bold(self.provider), frappe.bold(self.bank_account), other
				),
				frappe.DuplicateEntryError,
			)

	def refuse_duplicate_external_account(self):
		"""One account at the provider feeds one bank account; two would double every transaction."""
		other = frappe.db.get_value(
			"Bank Integration Account",
			{
				"provider": self.provider,
				"external_account_id": self.external_account_id,
				"name": ["!=", self.name],
			},
			["name", "bank_account"],
			as_dict=True,
		)
		if other:
			frappe.throw(
				_("The {0} account {1} is already linked to the bank account {2} ({3}).").format(
					frappe.bold(self.provider),
					frappe.bold(self.external_account_id),
					frappe.bold(other.bank_account),
					other.name,
				),
				frappe.DuplicateEntryError,
			)

	def refuse_second_active_importer(self):
		"""Two sources importing into one bank account would book every transaction twice."""
		other = frappe.db.get_value(
			"Bank Integration Account",
			{"bank_account": self.bank_account, "active": 1, "name": ["!=", self.name]},
			["name", "provider"],
			as_dict=True,
		)
		if other:
			frappe.throw(
				_(
					"{0} already imports transactions into the bank account {1} ({2})."
					" Only one integration may import into a bank account at a time;"
					" switch that one off first."
				).format(frappe.bold(other.provider), frappe.bold(self.bank_account), other.name)
			)


# ----------------------------------------------------------------------
# Lookups for the integrations
# ----------------------------------------------------------------------


def integration_accounts(provider: str, company: str | None = None, active_only: bool = True) -> list:
	"""The bank accounts a provider feeds, with what the import needs to know about them.

	Each row carries `name` (the Bank Account), `integration` (this DocType's
	row), `company`, `account` (the ledger account), `external_account_id`,
	`last_sync_date` and `active`.
	"""
	link = frappe.qb.DocType("Bank Integration Account")
	bank_account = frappe.qb.DocType("Bank Account")
	query = (
		frappe.qb.from_(link)
		.join(bank_account)
		.on(link.bank_account == bank_account.name)
		.select(
			bank_account.name.as_("name"),
			link.name.as_("integration"),
			bank_account.company,
			bank_account.account,
			link.external_account_id,
			link.last_sync_date,
			link.active,
		)
		.where(link.provider == provider)
		.orderby(bank_account.name)
	)
	if company:
		query = query.where(bank_account.company == company)
	if active_only:
		query = query.where(link.active == 1)
	return query.run(as_dict=True)


def integration_of_bank_account(bank_account: str, provider: str | None = None) -> dict | None:
	"""The active integration row of a bank account, optionally only of one provider."""
	filters = {"bank_account": bank_account, "active": 1}
	if provider:
		filters["provider"] = provider
	return frappe.db.get_value(
		"Bank Integration Account",
		filters,
		["name", "provider", "connection", "external_account_id", "last_sync_date"],
		as_dict=True,
	)


def integration_of_external_account(provider: str, external_account_id: str) -> dict | None:
	"""Where an account at the provider is linked, active or not."""
	if not external_account_id:
		return None
	rows = integration_accounts(provider, active_only=False)
	for row in rows:
		if row.external_account_id == external_account_id:
			return row
	return None
