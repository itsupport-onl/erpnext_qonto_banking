"""Shared test fixtures.

Not named test_*.py on purpose: the Frappe test runner must not collect this
module as a test file.
"""

import frappe
from frappe.tests.utils import FrappeTestCase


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

	def iter_transactions(self, bank_account_id, settled_at_from=None, status="completed"):
		self.calls.append({"bank_account_id": bank_account_id, "settled_at_from": settled_at_from})
		yield from self.transactions

	def get_organization(self):
		self.calls.append({"organization": True})
		return self.organization


class QontoTestCase(FrappeTestCase):
	"""Fixtures for tests that need a company bank account linked to Qonto."""

	def setUp(self):
		# Derive the company from an existing bank ledger account: the company
		# created by the setup wizard has no bank accounts at all.
		sample = frappe.db.get_value(
			"Account",
			{"account_type": "Bank", "is_group": 0},
			["name", "company", "parent_account"],
			as_dict=True,
		)
		self.company = sample.company

		# FrappeTestCase rolls back per class, not per test, so records survive
		# between the tests of one class. Everything gets a unique name.
		self.prefix = frappe.generate_hash(length=8)

		# ERPNext allows a ledger account to back only one Bank Account, so each
		# test needs its own.
		self.gl_account = (
			frappe.get_doc(
				{
					"doctype": "Account",
					"account_name": f"Qonto Test {self.prefix}",
					"parent_account": sample.parent_account,
					"company": self.company,
					"account_type": "Bank",
					"is_group": 0,
					"account_currency": "EUR",
				}
			)
			.insert()
			.name
		)

		if not frappe.db.exists("Bank", "Qonto Test Bank"):
			frappe.get_doc({"doctype": "Bank", "bank_name": "Qonto Test Bank"}).insert()

		# Written straight to the Singles table: saving the document runs the
		# guard that refuses to enable importing while accounts are incomplete,
		# which is exercised in its own tests.
		frappe.db.set_single_value("Qonto Settings", "enabled", 1)
		frappe.db.set_single_value("Qonto Settings", "sync_start_date", "2026-01-01")
		frappe.db.set_single_value("Qonto Settings", "company", self.company)

	def txn(self, suffix: str = "1", **overrides) -> dict:
		overrides.setdefault("id", f"{self.prefix}-{suffix}")
		return transaction(**overrides)

	def make_bank_account(self, suffix: str = "1", with_gl_account=True, last_date=None):
		"""Create a Bank Account linked to a Qonto account.

		with_gl_account=False models the state right after linking: ERPNext
		refuses a company account without a ledger account, so such a record can
		only exist with is_company_account unset.
		"""
		integration_id = f"{self.prefix}-{suffix}"
		doc = frappe.get_doc(
			{
				"doctype": "Bank Account",
				"account_name": f"Qonto {integration_id}",
				"bank": "Qonto Test Bank",
				"is_company_account": 1 if with_gl_account else 0,
				"company": self.company,
				"integration_id": integration_id,
			}
		)
		if with_gl_account:
			doc.account = self.gl_account
		if last_date:
			doc.last_integration_date = last_date

		doc.insert()
		return doc
