"""Shared test fixtures.

Not named test_*.py on purpose: the Frappe test runner must not collect this
module as a test file.
"""

from contextlib import contextmanager

import frappe

from qonto_banking.tests.compat import BaseTestCase


def transaction(**overrides) -> dict:
	"""A completed Qonto transaction, shaped like the real API response."""
	base = {
		"id": "qonto-txn-1",
		"amount": 123.45,
		"side": "debit",
		"currency": "EUR",
		"settled_at": "2026-03-15T12:00:00.000Z",
		"label": "ACME GmbH",
		"clean_counterparty_name": "ACME GmbH",
		"reference": "INV-2026-0042",
		"operation_type": "transfer",
		"status": "completed",
	}
	base.update(overrides)
	return base


class FakeClient:
	"""Stands in for QontoClient and records how it was called."""

	def __init__(self, *transactions, organization=None):
		self.transactions = list(transactions)
		self.organization = organization or {"organization": {"name": "ACME", "bank_accounts": []}}
		self.calls = []
		# Names of the Qonto Organizations this client was built for, in order.
		self.built_for: list[str] = []

	def factory(self):
		"""A stand-in for QontoClient.from_organization that records the organization.

		The sync must build its client from the organization of the bank
		account's own company. Recording what it was handed is how the tests
		prove that one company's credentials never serve another.
		"""

		def from_organization(organization, session=None):
			self.built_for.append(getattr(organization, "name", organization))
			return self

		return from_organization

	def iter_transactions(self, bank_account_id, settled_at_from=None, status="completed"):
		self.calls.append({"bank_account_id": bank_account_id, "settled_at_from": settled_at_from})
		yield from self.transactions

	def get_organization(self):
		self.calls.append({"organization": True})
		return self.organization


SECOND_COMPANY = "Qonto Second Co"


def _test_company() -> str:
	"""The company these tests hang their accounts off.

	Any company will do -- the tests never assert on its name -- but one has to
	exist, and that is the bootstrap's job rather than something to paper over
	here. Saying so out loud beats the AttributeError further down that this
	used to produce.
	"""
	# Not the second company the two-company tests create: a test that ran
	# after one of those would otherwise pick it as "its own" company and the
	# two sides of the boundary would collapse into one.
	company = frappe.db.get_value(
		"Company", {"name": ["!=", SECOND_COMPANY]}, "name", order_by="creation asc"
	)
	if not company:
		raise RuntimeError(
			"No Company on the test site. The before_tests hook"
			" (qonto_banking.tests.bootstrap) should have created one."
		)
	return company


def _bank_parent_account(company: str) -> str:
	"""A group account to hang our own bank ledger under.

	Asks for the *group* rather than an existing bank ledger on purpose. Every
	chart of accounts creates the "Bank Accounts" group, but a ready-made ledger
	underneath it only appears when the setup wizard is given a `bank_account`
	argument -- which is exactly the incidental detail this fixture used to
	depend on, and exactly what stopped being there on v16.
	"""
	group = frappe.db.get_value(
		"Account", {"company": company, "account_type": "Bank", "is_group": 1}, "name"
	)
	if group:
		return group

	# A non-standard chart may not type its bank group; any asset group will do.
	return frappe.db.get_value("Account", {"company": company, "is_group": 1, "root_type": "Asset"}, "name")


def make_gl_account(company: str, prefix: str, currency: str = "EUR") -> str:
	return (
		frappe.get_doc(
			{
				"doctype": "Account",
				"account_name": f"Qonto Test {prefix}",
				"parent_account": _bank_parent_account(company),
				"company": company,
				"account_type": "Bank",
				"is_group": 0,
				"account_currency": currency,
			}
		)
		.insert()
		.name
	)


def make_organization(company: str, enabled: int = 1, sync_start_date="2026-01-01", login=None):
	"""The Qonto Organization of a company, created or brought to a known state.

	Written with db_set: saving the document runs the guard that refuses to
	enable importing while accounts are incomplete, which is exercised in its
	own tests and would otherwise flip `enabled` back off here.
	"""
	name = frappe.db.get_value("Qonto Organization", {"company": company})
	if not name:
		doc = frappe.get_doc({"doctype": "Qonto Organization", "company": company})
		doc.insert()
		name = doc.name

	frappe.db.set_value(
		"Qonto Organization",
		name,
		{
			"enabled": enabled,
			"sync_start_date": sync_start_date,
			"api_login": login or f"login-{company}",
		},
	)
	return frappe.get_doc("Qonto Organization", name)


def second_company() -> str:
	"""A second company with its own books, for the tests that keep companies apart.

	Creating a Company builds a chart of accounts, which is slow, so it is
	created once and reused for the rest of the run.
	"""
	if frappe.db.exists("Company", SECOND_COMPANY):
		return SECOND_COMPANY

	frappe.get_doc(
		{
			"doctype": "Company",
			"company_name": SECOND_COMPANY,
			"abbr": "QSC",
			"default_currency": "EUR",
			"country": "United States",
			"chart_of_accounts": "Standard",
		}
	).insert()
	return SECOND_COMPANY


class QontoTestCase(BaseTestCase):
	"""Fixtures for tests that need a company bank account linked to Qonto."""

	def setUp(self):
		self.company = _test_company()

		# The v15 base class rolls back per class rather than per test, so records
		# survive between the tests of one class. Giving everything a unique name
		# does not depend on which base class BaseTestCase resolved to, which is
		# what keeps these fixtures working on v15 and v16 alike.
		self.prefix = frappe.generate_hash(length=8)

		# ERPNext allows a ledger account to back only one Bank Account, so each
		# test needs its own.
		self.gl_account = make_gl_account(self.company, self.prefix)

		if not frappe.db.exists("Bank", "Qonto Test Bank"):
			frappe.get_doc({"doctype": "Bank", "bank_name": "Qonto Test Bank"}).insert()

		frappe.db.set_single_value("Qonto Settings", "overlap_days", 3)
		self.organization = make_organization(self.company)

	def txn(self, suffix: str = "1", **overrides) -> dict:
		overrides.setdefault("id", f"{self.prefix}-{suffix}")
		return transaction(**overrides)

	def extra_connection(self):
		"""A database connection of its own, as another worker or web process has.

		What the test's own connection inserted is invisible to it, and what it
		commits stays: tests clean up through the same connection.
		"""
		current = frappe.local.db
		frappe.connect()
		connection = frappe.local.db
		frappe.local.db = current
		self.addCleanup(connection.close)
		return connection

	@contextmanager
	def using(self, connection):
		current = frappe.local.db
		frappe.local.db = connection
		try:
			yield
		finally:
			frappe.local.db = current

	def make_bank_account(self, suffix: str = "1", with_gl_account=True, last_date=None, company=None):
		"""Create a Bank Account linked to a Qonto account through a Bank Integration Account.

		with_gl_account=False models the state right after linking: ERPNext
		refuses a company account without a ledger account, so such a record can
		only exist with is_company_account unset.

		The returned document carries two extra attributes for the tests:
		`external_account_id` (the Qonto account id) and `integration` (the
		name of the Bank Integration Account). ERPNext's own `integration_id`
		stays empty: the app no longer uses it.
		"""
		company = company or self.company
		external_account_id = f"{self.prefix}-{suffix}"
		doc = frappe.get_doc(
			{
				"doctype": "Bank Account",
				"account_name": f"Qonto {external_account_id}",
				"bank": "Qonto Test Bank",
				"is_company_account": 1 if with_gl_account else 0,
				"company": company,
			}
		)
		if with_gl_account:
			doc.account = (
				self.gl_account
				if company == self.company
				else make_gl_account(company, f"{self.prefix}-{suffix}")
			)
		doc.insert()

		doc.external_account_id = external_account_id
		doc.integration = link_to_qonto(doc.name, external_account_id, last_date=last_date)
		return doc

	def cursor(self, bank_account: str):
		"""The import cursor of the bank account's Qonto Bank Integration Account."""
		return frappe.db.get_value(
			"Bank Integration Account", {"bank_account": bank_account, "provider": "Qonto"}, "last_sync_date"
		)


def link_to_qonto(bank_account: str, external_account_id: str, last_date=None, active: int = 1) -> str:
	"""Create the Bank Integration Account that makes Qonto feed a bank account."""
	company = frappe.db.get_value("Bank Account", bank_account, "company")
	organization = frappe.db.get_value("Qonto Organization", {"company": company})
	doc = frappe.get_doc(
		{
			"doctype": "Bank Integration Account",
			"bank_account": bank_account,
			"provider": "Qonto",
			"connection_doctype": "Qonto Organization" if organization else None,
			"connection": organization,
			"external_account_id": external_account_id,
			"last_sync_date": last_date,
			"active": active,
		}
	)
	doc.insert(ignore_permissions=True)
	return doc.name
