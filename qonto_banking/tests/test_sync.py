from datetime import date
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from qonto_banking import sync
from qonto_banking.api.client import QontoApiError, QontoClient

ACCOUNT = frappe._dict(name="Qonto Test - QTB")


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
	def __init__(self, *transactions):
		self.transactions = list(transactions)
		self.calls = []

	def iter_transactions(self, bank_account_id, settled_at_from=None, status="completed"):
		self.calls.append({"bank_account_id": bank_account_id, "settled_at_from": settled_at_from})
		yield from self.transactions


class TestMapping(FrappeTestCase):
	"""SPEC.md section 5."""

	def test_credit_becomes_deposit(self):
		mapped = sync.map_transaction(transaction(side="credit", amount=50), ACCOUNT)
		self.assertEqual(mapped["deposit"], 50)
		self.assertEqual(mapped["withdrawal"], 0)

	def test_debit_becomes_withdrawal(self):
		mapped = sync.map_transaction(transaction(side="debit", amount=50), ACCOUNT)
		self.assertEqual(mapped["withdrawal"], 50)
		self.assertEqual(mapped["deposit"], 0)

	def test_amount_is_always_positive(self):
		"""Qonto reports the sign through side, but never trust a single source."""
		mapped = sync.map_transaction(transaction(side="debit", amount=-50), ACCOUNT)
		self.assertEqual(mapped["withdrawal"], 50)

	def test_note_is_appended_to_description(self):
		mapped = sync.map_transaction(transaction(note="Rechnung Februar"), ACCOUNT)
		self.assertEqual(mapped["description"], "ACME GmbH\nRechnung Februar")

	def test_description_without_note(self):
		self.assertEqual(sync.map_transaction(transaction(), ACCOUNT)["description"], "ACME GmbH")

	def test_missing_reference_is_allowed(self):
		self.assertIsNone(sync.map_transaction(transaction(reference=None), ACCOUNT)["reference_number"])

	def test_operation_type_is_truncated_to_fifty_chars(self):
		mapped = sync.map_transaction(transaction(operation_type="x" * 80), ACCOUNT)
		self.assertEqual(len(mapped["transaction_type"]), 50)

	def test_counterparty_name_falls_back_to_label(self):
		mapped = sync.map_transaction(transaction(clean_counterparty_name=None), ACCOUNT)
		self.assertEqual(mapped["bank_party_name"], "ACME GmbH")

	def test_iban_from_transfer_sub_object(self):
		mapped = sync.map_transaction(
			transaction(transfer={"counterparty_account_number": "DE02120300000000202051"}),
			ACCOUNT,
		)
		self.assertEqual(mapped["bank_party_iban"], "DE02120300000000202051")

	def test_iban_from_income_sub_object(self):
		mapped = sync.map_transaction(
			transaction(income={"counterparty_account_number": "FR1420041010050500013M02606"}),
			ACCOUNT,
		)
		self.assertEqual(mapped["bank_party_iban"], "FR1420041010050500013M02606")

	def test_iban_absent(self):
		self.assertIsNone(sync.map_transaction(transaction(), ACCOUNT)["bank_party_iban"])

	def test_transaction_id_is_taken_verbatim(self):
		mapped = sync.map_transaction(transaction(id="abc-123"), ACCOUNT)
		self.assertEqual(mapped["transaction_id"], "abc-123")


class TestSettledDate(FrappeTestCase):
	def test_midday_utc_keeps_its_date_in_any_timezone(self):
		self.assertEqual(sync.settled_date("2026-03-15T12:00:00.000Z"), date(2026, 3, 15))

	def test_offset_notation_is_understood(self):
		self.assertEqual(sync.settled_date("2026-03-15T12:00:00+00:00"), date(2026, 3, 15))

	def test_missing_timestamp(self):
		self.assertIsNone(sync.settled_date(None))


class SyncTestCase(FrappeTestCase):
	"""Shared fixtures: a company bank account linked to a Qonto account."""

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

		settings = frappe.get_single("Qonto Settings")
		settings.enabled = 1
		settings.sync_start_date = "2026-01-01"
		settings.save()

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


class TestSyncBankAccount(SyncTestCase):
	def test_imports_and_submits(self):
		account = self.make_bank_account()
		with patch.object(QontoClient, "from_settings", return_value=FakeClient(self.txn())):
			result = sync.sync_bank_account(account.name)

		self.assertEqual(result["status"], "Success")
		self.assertEqual(result["new"], 1)

		name = frappe.db.get_value("Bank Transaction", {"transaction_id": f"{self.prefix}-1"})
		doc = frappe.get_doc("Bank Transaction", name)
		self.assertEqual(doc.docstatus, 1, "Bank Transactions must be submitted")
		self.assertEqual(doc.status, "Unreconciled")
		self.assertEqual(doc.withdrawal, 123.45)

	def test_same_transaction_twice_creates_one_record(self):
		"""SPEC.md section 8, case 2: the overlap window must not duplicate."""
		account = self.make_bank_account()
		with patch.object(QontoClient, "from_settings", return_value=FakeClient(self.txn())):
			sync.sync_bank_account(account.name)
		with patch.object(QontoClient, "from_settings", return_value=FakeClient(self.txn())):
			second = sync.sync_bank_account(account.name)

		self.assertEqual(second["new"], 0)
		self.assertEqual(second["skipped"], 1)
		self.assertEqual(
			frappe.db.count("Bank Transaction", {"transaction_id": f"{self.prefix}-1"}),
			1,
		)

	def test_one_bad_transaction_does_not_abort_the_run(self):
		"""SPEC.md section 8, case 5."""
		account = self.make_bank_account()
		broken = self.txn("broken", currency="ZZZ")
		good = self.txn("good")

		with patch.object(QontoClient, "from_settings", return_value=FakeClient(broken, good)):
			result = sync.sync_bank_account(account.name)

		self.assertEqual(result["status"], "Partial")
		self.assertEqual(result["errors"], 1)
		self.assertEqual(result["new"], 1)
		self.assertTrue(frappe.db.exists("Bank Transaction", {"transaction_id": f"{self.prefix}-good"}))
		self.assertFalse(frappe.db.exists("Bank Transaction", {"transaction_id": f"{self.prefix}-broken"}))

	def test_cursor_uses_sync_start_date_on_first_run(self):
		account = self.make_bank_account()
		client = FakeClient()
		with patch.object(QontoClient, "from_settings", return_value=client):
			sync.sync_bank_account(account.name)

		self.assertEqual(client.calls[0]["settled_at_from"], date(2026, 1, 1))

	def test_cursor_applies_the_overlap_window(self):
		"""SPEC.md section 8, case 3: last_integration_date minus three days."""
		account = self.make_bank_account(last_date="2026-06-20")
		client = FakeClient()
		with patch.object(QontoClient, "from_settings", return_value=client):
			sync.sync_bank_account(account.name)

		self.assertEqual(client.calls[0]["settled_at_from"], date(2026, 6, 17))

	def test_cursor_advances_only_on_a_clean_run(self):
		account = self.make_bank_account(last_date="2026-06-20")
		with patch.object(
			QontoClient,
			"from_settings",
			return_value=FakeClient(self.txn("broken", currency="ZZZ")),
		):
			sync.sync_bank_account(account.name)

		unchanged = frappe.db.get_value("Bank Account", account.name, "last_integration_date")
		self.assertEqual(str(unchanged), "2026-06-20")

	def test_account_without_gl_account_is_skipped_and_logged(self):
		account = self.make_bank_account(suffix="no-gl", with_gl_account=False)
		with patch.object(QontoClient, "from_settings", return_value=FakeClient(self.txn())):
			result = sync.sync_bank_account(account.name)

		self.assertEqual(result["status"], "Failed")
		self.assertEqual(result["new"], 0)
		details = frappe.db.get_value("Qonto Sync Log", result["log"], "details")
		self.assertIn("account", details.lower())

	def test_api_failure_is_logged_not_raised(self):
		account = self.make_bank_account()
		client = FakeClient()
		client.iter_transactions = lambda *args, **kwargs: (_ for _ in ()).throw(
			QontoApiError("Qonto rejected the credentials.", status_code=401, body="nope")
		)

		with patch.object(QontoClient, "from_settings", return_value=client):
			result = sync.sync_bank_account(account.name)

		self.assertEqual(result["status"], "Failed")
		self.assertEqual(result["errors"], 1)

	def test_every_run_writes_a_log(self):
		account = self.make_bank_account()
		before = frappe.db.count("Qonto Sync Log")
		with patch.object(QontoClient, "from_settings", return_value=FakeClient()):
			sync.sync_bank_account(account.name)

		self.assertEqual(frappe.db.count("Qonto Sync Log"), before + 1)


class TestScheduledSync(SyncTestCase):
	def test_disabled_does_nothing(self):
		"""SPEC.md section 8, case 6."""
		self.make_bank_account()
		settings = frappe.get_single("Qonto Settings")
		settings.enabled = 0
		settings.save()

		with patch("qonto_banking.sync.frappe.enqueue") as enqueue:
			sync.scheduled_sync()

		enqueue.assert_not_called()

	def test_enabled_enqueues_one_job_per_account(self):
		account = self.make_bank_account()
		with patch("qonto_banking.sync.frappe.enqueue") as enqueue:
			with patch("qonto_banking.sync.is_job_enqueued", return_value=False):
				sync.scheduled_sync()

		# Other tests of this class may have left bank accounts behind, so look
		# at the call for this account rather than at the total count.
		enqueued = [call.kwargs["bank_account"] for call in enqueue.call_args_list]
		self.assertEqual(enqueued.count(account.name), 1)

		ours = next(c for c in enqueue.call_args_list if c.kwargs["bank_account"] == account.name)
		self.assertEqual(ours.kwargs["queue"], "long")
		self.assertIn(account.name, ours.kwargs["job_id"])

	def test_running_job_is_not_enqueued_twice(self):
		self.make_bank_account()
		with patch("qonto_banking.sync.frappe.enqueue") as enqueue:
			with patch("qonto_banking.sync.is_job_enqueued", return_value=True):
				sync.scheduled_sync()

		enqueue.assert_not_called()


class TestCleanup(SyncTestCase):
	def test_old_logs_are_deleted(self):
		account = self.make_bank_account()
		with patch.object(QontoClient, "from_settings", return_value=FakeClient()):
			result = sync.sync_bank_account(account.name)

		frappe.db.set_value("Qonto Sync Log", result["log"], "run_at", "2020-01-01 00:00:00")
		sync.cleanup_sync_logs()

		self.assertFalse(frappe.db.exists("Qonto Sync Log", result["log"]))
