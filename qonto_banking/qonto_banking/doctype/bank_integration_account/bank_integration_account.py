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

The rules are enforced twice. `validate` checks them and explains a refusal;
the database holds them when two transactions race: unique constraints on
(provider, external_account_id) and (bank_account, provider), and a row lock on
the Bank Account while a row is switched on, so that two activations for one
bank account run one after the other and the second one sees the first.

Lock order, everywhere: the Bank Account row first, then rows of this DocType.
A Bank Account save holds its own row (Frappe locks it before `validate`)
when the hook below reads the rows. Saving an existing row of this DocType
would reverse that, because Frappe locks the row being saved before any
controller code runs; `save` therefore locks the Bank Account before handing
over to Frappe, and `validate` locks it (again, same transaction) for inserts.
The same order on every path means neither side waits for the other while
holding what the other needs.
"""

import frappe
from frappe import _
from frappe.model.document import Document

UNIQUE_CONSTRAINTS = (
	# One account at the provider feeds one bank account.
	("provider", "external_account_id"),
	# One provider links a bank account once.
	("bank_account", "provider"),
)


class BankIntegrationAccount(Document):
	def save(self, *args, **kwargs):
		"""Lock the Bank Account before Frappe locks this row.

		For an existing document Frappe reads the stored row `for update`
		(`load_doc_before_save`) before `validate` runs, and no hook comes
		earlier. Without this, a save of this row would hold the row and then
		ask for the Bank Account, while a concurrent Bank Account save holds
		the Bank Account and asks for this row: a deadlock, which aborts one
		of the two saves. Locking the Bank Account first keeps the order the
		module docstring states. A new document has no row of its own yet, so
		`insert` needs nothing here.
		"""
		if not self.is_new() and self.bank_account:
			frappe.db.get_value("Bank Account", self.bank_account, "name", for_update=True)
		return super().save(*args, **kwargs)

	def validate(self):
		self.validate_connection()
		self.refuse_second_link_of_the_same_provider()
		self.refuse_duplicate_external_account()
		if self.active:
			bank_account = self.lock_bank_account()
			self.refuse_second_active_importer()
			self.refuse_bank_account_of_another_integration(bank_account.integration_id)

	def validate_connection(self):
		if self.connection and not self.connection_doctype:
			frappe.throw(_("Connection Type is required when a Connection is set."))
		if self.connection and not frappe.db.exists(self.connection_doctype, self.connection):
			frappe.throw(
				_("{0} {1} does not exist.").format(self.connection_doctype, frappe.bold(self.connection))
			)

	def refuse_second_link_of_the_same_provider(self):
		"""One provider links a bank account once; switch the row off instead of adding another.

		The unique constraint on (bank_account, provider) holds this when two
		inserts race; this check is there for the message.
		"""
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
		"""One account at the provider feeds one bank account; two would double every transaction.

		The unique constraint on (provider, external_account_id) holds this when
		two inserts race; this check is there for the message.
		"""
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

	def lock_bank_account(self):
		"""Hold the Bank Account row until this transaction ends.

		"Only one active importer per bank account" cannot be a unique
		constraint (inactive rows share the bank account), and an ordinary
		SELECT in a second transaction does not see what the first one has not
		committed. Locking the parent row serialises activations: the second
		transaction waits here, and the locking reads that follow return what
		the first one committed. The row comes back with its `integration_id`:
		read in the same locking statement, it is current, not the snapshot.
		"""
		return frappe.db.get_value(
			"Bank Account", self.bank_account, ["name", "integration_id"], as_dict=True, for_update=True
		)

	def refuse_second_active_importer(self):
		"""Two sources importing into one bank account would book every transaction twice."""
		other = frappe.db.get_value(
			"Bank Integration Account",
			{"bank_account": self.bank_account, "active": 1, "name": ["!=", self.name]},
			["name", "provider"],
			as_dict=True,
			for_update=True,
		)
		if other:
			frappe.throw(
				_(
					"{0} already imports transactions into the bank account {1} ({2})."
					" Only one integration may import into a bank account at a time;"
					" switch that one off first."
				).format(frappe.bold(other.provider), frappe.bold(self.bank_account), other.name)
			)

	def refuse_bank_account_of_another_integration(self, integration_id: str | None):
		"""ERPNext's own `integration_id` counts as a feed too.

		Plaid and other integrations store their account id there. A set id
		that is not this row's own account id means another integration owns
		the bank account, and switching this row on would give it a second
		feed. The id the 0.4 Qonto sync left behind equals `external_account_id`
		and passes. The value comes from the locking read in
		`lock_bank_account`; an ordinary read here could return an older
		snapshot and miss an id committed a moment ago.
		"""
		if owned_by_another_integration(integration_id, self.external_account_id):
			frappe.throw(
				_(
					"The bank account {0} is linked to another integration through ERPNext's own"
					" integration id ({1}). Clear that link first if {2} should feed this account."
				).format(
					frappe.bold(self.bank_account), frappe.bold(integration_id), frappe.bold(self.provider)
				)
			)


def owned_by_another_integration(integration_id: str | None, external_account_id: str | None) -> bool:
	"""Whether a Bank Account's ERPNext `integration_id` points at another integration's account."""
	return bool(integration_id) and integration_id != external_account_id


def validate_bank_account(doc, method=None):
	"""`doc_events` hook on Bank Account: no second feed through ERPNext's own field.

	Plaid links an existing bank account by saving its `integration_id` onto
	it. While a Bank Integration Account actively imports into the account,
	that would make two sources; the save is refused until that row is
	switched off. The row's own id (as the 0.4 Qonto sync left it) passes.

	The active row is read with a lock. An ordinary read would return this
	transaction's snapshot, fixed by its first SELECT, and miss an activation
	committed since; the locking read returns the current row. The Bank
	Account row is locked first (Frappe already holds it for a save of an
	existing document; this makes the order explicit), the same order the
	activation path uses, so the two never deadlock.
	"""
	if not doc.integration_id:
		return
	if doc.name:
		frappe.db.get_value("Bank Account", doc.name, "name", for_update=True)
	active = integration_of_bank_account(doc.name, for_update=True)
	if active and owned_by_another_integration(doc.integration_id, active.external_account_id):
		frappe.throw(
			_(
				"{0} imports transactions into the bank account {1} ({2}). Switch that off before"
				" linking the account to another integration (integration id {3})."
			).format(
				frappe.bold(active.provider),
				frappe.bold(doc.name),
				active.name,
				frappe.bold(doc.integration_id),
			)
		)


def on_doctype_update():
	"""Frappe calls this after syncing the DocType; the patch calls it for existing sites."""
	add_unique_constraints()


def add_unique_constraints():
	for fields in UNIQUE_CONSTRAINTS:
		frappe.db.add_unique("Bank Integration Account", list(fields))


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


def integration_of_bank_account(
	bank_account: str, provider: str | None = None, for_update: bool = False
) -> dict | None:
	"""The active integration row of a bank account, optionally only of one provider.

	`for_update` makes it a locking read: current rather than the transaction's
	snapshot, and held until the transaction ends. Lock the Bank Account row
	first (see the module docstring).
	"""
	filters = {"bank_account": bank_account, "active": 1}
	if provider:
		filters["provider"] = provider
	return frappe.db.get_value(
		"Bank Integration Account",
		filters,
		["name", "provider", "connection", "external_account_id", "last_sync_date"],
		as_dict=True,
		for_update=for_update,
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
