from contextlib import contextmanager
from datetime import date
from unittest.mock import patch

import frappe
from filelock import Timeout

from qonto_banking import sync
from qonto_banking.api.client import QontoApiError, QontoClient
from qonto_banking.tests.compat import BaseTestCase
from qonto_banking.tests.fixtures import (
	FakeClient,
	QontoTestCase,
	link_to_qonto,
	make_gl_account,
	make_organization,
	second_company,
	transaction,
)

ACCOUNT = frappe._dict(name="Qonto Test - QTB")


class TestMapping(BaseTestCase):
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


class TestSettledDate(BaseTestCase):
	def test_midday_utc_keeps_its_date_in_any_timezone(self):
		self.assertEqual(sync.settled_date("2026-03-15T12:00:00.000Z"), date(2026, 3, 15))

	def test_offset_notation_is_understood(self):
		self.assertEqual(sync.settled_date("2026-03-15T12:00:00+00:00"), date(2026, 3, 15))

	def test_missing_timestamp(self):
		self.assertIsNone(sync.settled_date(None))


class TestSyncBankAccount(QontoTestCase):
	def failing_on(self, suffix: str):
		"""Make exactly one transaction blow up during mapping.

		What is under test is the isolation - savepoint, counters, carrying on -
		not which ERPNext validation happens to reject a malformed record.
		"""
		original = sync.map_transaction

		def flaky(transaction, account):
			if str(transaction.get("id", "")).endswith(f"-{suffix}"):
				raise ValueError("unmappable transaction")
			return original(transaction, account)

		return patch.object(sync, "map_transaction", side_effect=flaky)

	def test_imports_and_submits(self):
		account = self.make_bank_account()
		with patch.object(QontoClient, "from_organization", return_value=FakeClient(self.txn())):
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
		with patch.object(QontoClient, "from_organization", return_value=FakeClient(self.txn())):
			sync.sync_bank_account(account.name)
		with patch.object(QontoClient, "from_organization", return_value=FakeClient(self.txn())):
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
		broken = self.txn("broken")
		good = self.txn("good")

		with patch.object(QontoClient, "from_organization", return_value=FakeClient(broken, good)):
			with self.failing_on("broken"):
				result = sync.sync_bank_account(account.name)

		self.assertEqual(result["status"], "Partial")
		self.assertEqual(result["errors"], 1)
		self.assertEqual(result["new"], 1)
		self.assertTrue(frappe.db.exists("Bank Transaction", {"transaction_id": f"{self.prefix}-good"}))
		self.assertFalse(frappe.db.exists("Bank Transaction", {"transaction_id": f"{self.prefix}-broken"}))

	def test_cursor_uses_sync_start_date_on_first_run(self):
		account = self.make_bank_account()
		client = FakeClient()
		with patch.object(QontoClient, "from_organization", return_value=client):
			sync.sync_bank_account(account.name)

		self.assertEqual(client.calls[0]["settled_at_from"], date(2026, 1, 1))

	def test_cursor_applies_the_overlap_window(self):
		"""SPEC.md section 8, case 3: the cursor of the Bank Integration Account minus three days."""
		account = self.make_bank_account(last_date="2026-06-20")
		client = FakeClient()
		with patch.object(QontoClient, "from_organization", return_value=client):
			sync.sync_bank_account(account.name)

		self.assertEqual(client.calls[0]["settled_at_from"], date(2026, 6, 17))

	def test_cursor_advances_only_on_a_clean_run(self):
		account = self.make_bank_account(last_date="2026-06-20")
		with patch.object(
			QontoClient,
			"from_organization",
			return_value=FakeClient(self.txn("broken")),
		):
			with self.failing_on("broken"):
				sync.sync_bank_account(account.name)

		self.assertEqual(str(self.cursor(account.name)), "2026-06-20")

	def test_overlap_window_comes_from_settings(self):
		account = self.make_bank_account(last_date="2026-06-20")
		frappe.db.set_single_value("Qonto Settings", "overlap_days", 7)
		client = FakeClient()
		with patch.object(QontoClient, "from_organization", return_value=client):
			sync.sync_bank_account(account.name)

		self.assertEqual(client.calls[0]["settled_at_from"], date(2026, 6, 13))

	def test_last_sync_is_stamped_on_the_organization(self):
		account = self.make_bank_account()
		frappe.db.set_value("Qonto Organization", self.organization.name, "last_sync", None)
		with patch.object(QontoClient, "from_organization", return_value=FakeClient()):
			sync.sync_bank_account(account.name)

		self.assertTrue(frappe.db.get_value("Qonto Organization", self.organization.name, "last_sync"))

	def test_log_carries_the_company(self):
		account = self.make_bank_account()
		with patch.object(QontoClient, "from_organization", return_value=FakeClient()):
			result = sync.sync_bank_account(account.name)

		self.assertEqual(frappe.db.get_value("Qonto Sync Log", result["log"], "company"), self.company)

	def test_account_without_a_qonto_link_fails_without_an_api_call(self):
		"""The Bank Integration Account decides what Qonto feeds, not ERPNext's integration_id."""
		account = self.make_bank_account(suffix="unlinked")
		frappe.delete_doc(
			"Bank Integration Account", account.integration, force=True, ignore_permissions=True
		)
		# A set integration_id of another integration must not make it a Qonto account.
		frappe.db.set_value("Bank Account", account.name, "integration_id", f"plaid-{self.prefix}")
		client = FakeClient(self.txn("unlinked"))

		with patch.object(QontoClient, "from_organization", side_effect=client.factory()):
			result = sync.sync_bank_account(account.name)

		self.assertEqual(result["status"], "Failed")
		self.assertEqual(client.built_for, [])
		self.assertIn(
			"Bank Integration Account", frappe.db.get_value("Qonto Sync Log", result["log"], "details")
		)
		self.assertFalse(frappe.db.exists("Bank Transaction", {"transaction_id": f"{self.prefix}-unlinked"}))

	def test_switched_off_link_is_not_imported(self):
		account = self.make_bank_account(suffix="off")
		frappe.db.set_value("Bank Integration Account", account.integration, "active", 0)
		client = FakeClient(self.txn("off"))

		with patch.object(QontoClient, "from_organization", side_effect=client.factory()):
			result = sync.sync_bank_account(account.name)
			self.assertNotIn(account.name, [row.name for row in sync.get_linked_bank_accounts(self.company)])

		self.assertEqual(result["status"], "Failed")
		self.assertEqual(client.built_for, [])

	def test_cursor_lives_in_the_bank_integration_account(self):
		account = self.make_bank_account(suffix="cur")
		with patch.object(QontoClient, "from_organization", return_value=FakeClient(self.txn("cur"))):
			sync.sync_bank_account(account.name)

		self.assertEqual(str(self.cursor(account.name)), frappe.utils.today())
		self.assertIsNone(
			frappe.db.get_value("Bank Account", account.name, "last_integration_date"),
			"ERPNext's shared cursor field is left alone",
		)

	def test_account_without_gl_account_is_skipped_and_logged(self):
		account = self.make_bank_account(suffix="no-gl", with_gl_account=False)
		with patch.object(QontoClient, "from_organization", return_value=FakeClient(self.txn())):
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

		with patch.object(QontoClient, "from_organization", return_value=client):
			result = sync.sync_bank_account(account.name)

		self.assertEqual(result["status"], "Failed")
		self.assertEqual(result["errors"], 1)

	def test_currency_mismatch_fails_the_run_once(self):
		"""ERPNext rejects every transaction in the wrong currency, so say it once."""
		account = self.make_bank_account()  # ledger account is EUR
		client = FakeClient(self.txn("a", currency="USD"), self.txn("b", currency="USD"))

		with patch.object(QontoClient, "from_organization", return_value=client):
			result = sync.sync_bank_account(account.name)

		self.assertEqual(result["status"], "Failed")
		self.assertEqual(result["errors"], 1, "one message, not one per transaction")
		self.assertEqual(result["new"], 0)

		details = frappe.db.get_value("Qonto Sync Log", result["log"], "details")
		self.assertIn("USD", details)
		self.assertIn("EUR", details)

	def test_every_run_writes_a_log(self):
		account = self.make_bank_account()
		before = frappe.db.count("Qonto Sync Log")
		with patch.object(QontoClient, "from_organization", return_value=FakeClient()):
			sync.sync_bank_account(account.name)

		self.assertEqual(frappe.db.count("Qonto Sync Log"), before + 1)

	def test_transaction_without_settlement_date_is_an_error(self):
		"""A Bank Transaction without a date belongs to no period; it must not be booked."""
		account = self.make_bank_account()
		undated = self.txn("undated", settled_at=None)
		good = self.txn("good")

		with patch.object(QontoClient, "from_organization", return_value=FakeClient(undated, good)):
			result = sync.sync_bank_account(account.name)

		self.assertEqual(result["status"], "Partial")
		self.assertEqual((result["new"], result["skipped"], result["errors"]), (1, 0, 1))
		self.assertFalse(frappe.db.exists("Bank Transaction", {"transaction_id": f"{self.prefix}-undated"}))
		self.assertTrue(frappe.db.exists("Bank Transaction", {"transaction_id": f"{self.prefix}-good"}))
		self.assertIn(
			f"{self.prefix}-undated", frappe.db.get_value("Qonto Sync Log", result["log"], "details")
		)
		self.assertIsNone(self.cursor(account.name), "the cursor must stay put so the transaction is retried")

	def test_transaction_without_id_is_an_error_never_skipped(self):
		"""An empty id must not match the Bank Transactions that have no id either."""
		account = self.make_bank_account()
		# A Bank Transaction without transaction_id, as one entered by hand would be.
		manual = frappe.get_doc(sync.map_transaction(self.txn("manual"), account))
		manual.transaction_id = None
		manual.insert()

		without_id = [self.txn("a", id=None), self.txn("b", id="")]
		good = self.txn("good")
		before = frappe.db.count("Bank Transaction", {"bank_account": account.name})

		with patch.object(QontoClient, "from_organization", return_value=FakeClient(*without_id, good)):
			result = sync.sync_bank_account(account.name)

		self.assertEqual(result["status"], "Partial")
		self.assertEqual((result["new"], result["skipped"], result["errors"]), (1, 0, 2))
		self.assertEqual(frappe.db.count("Bank Transaction", {"bank_account": account.name}), before + 1)
		self.assertIn("(without id)", frappe.db.get_value("Qonto Sync Log", result["log"], "details"))

	def test_transaction_that_is_not_completed_is_not_imported(self):
		"""The request filters on completed; a pending one from the server is ignored anyway."""
		account = self.make_bank_account()
		pending = self.txn("pending", status="pending", settled_at=None)
		declined = self.txn("declined", status="declined")
		good = self.txn("good")

		with patch.object(QontoClient, "from_organization", return_value=FakeClient(pending, declined, good)):
			result = sync.sync_bank_account(account.name)

		self.assertEqual(result["status"], "Success")
		self.assertEqual((result["new"], result["skipped"], result["errors"]), (1, 0, 0))
		for suffix in ("pending", "declined"):
			with self.subTest(status=suffix):
				self.assertFalse(
					frappe.db.exists("Bank Transaction", {"transaction_id": f"{self.prefix}-{suffix}"})
				)

	def test_transaction_without_status_counts_as_completed(self):
		"""What the request asked for; dropping it would empty the import if Qonto omitted the field."""
		account = self.make_bank_account()
		txn = self.txn()
		del txn["status"]

		with patch.object(QontoClient, "from_organization", return_value=FakeClient(txn)):
			result = sync.sync_bank_account(account.name)

		self.assertEqual(result["new"], 1)


class TestImportLock(QontoTestCase):
	"""Two imports of one account must never run at the same time (review finding 1).

	The queue check only guards enqueueing; a synchronous `sync_all` and a
	scheduled job could otherwise both pass the duplicate check before either
	commits and book the same Qonto transaction twice.
	"""

	class OverlappingClient(FakeClient):
		"""Starts a second import of the same account while the first one is reading."""

		def __init__(self, bank_account, *transactions):
			super().__init__(*transactions)
			self.bank_account = bank_account
			self.inner_result = None

		def iter_transactions(self, bank_account_id, settled_at_from=None, status="completed"):
			if self.inner_result is None:
				self.inner_result = {}  # guard against recursing a third time
				self.inner_result = sync.sync_bank_account(self.bank_account)
			yield from super().iter_transactions(bank_account_id, settled_at_from, status)

	def test_overlapping_runs_book_a_transaction_once(self):
		account = self.make_bank_account(suffix="lock")
		client = self.OverlappingClient(account.name, self.txn("lock"))

		with patch.object(QontoClient, "from_organization", return_value=client):
			outer = sync.sync_bank_account(account.name)

		self.assertEqual(outer["status"], "Success")
		self.assertEqual(outer["new"], 1)
		self.assertEqual(client.inner_result["status"], "Skipped")
		self.assertNotIn("log", client.inner_result, "a skipped run is not a run and writes no log")
		self.assertEqual(
			frappe.db.count("Bank Transaction", {"transaction_id": f"{self.prefix}-lock", "docstatus": 1}), 1
		)
		self.assertEqual(frappe.db.count("Qonto Sync Log", {"bank_account": account.name}), 1)

	def test_skipped_run_touches_nothing(self):
		account = self.make_bank_account(suffix="held")
		client = FakeClient(self.txn("held"))

		with sync.import_lock(account.name):
			with patch.object(QontoClient, "from_organization", return_value=client):
				result = sync.sync_bank_account(account.name)

		self.assertEqual(result["status"], "Skipped")
		self.assertIn(account.name, result["message"])
		self.assertEqual(client.calls, [], "Qonto is not asked while another run holds the lock")
		self.assertFalse(frappe.db.exists("Bank Transaction", {"transaction_id": f"{self.prefix}-held"}))
		self.assertFalse(self.cursor(account.name))

	def test_lock_is_released_after_a_failed_run(self):
		account = self.make_bank_account(suffix="rel")
		failing = FakeClient()
		failing.iter_transactions = lambda *a, **k: (_ for _ in ()).throw(
			QontoApiError("boom", status_code=500)
		)

		with patch.object(QontoClient, "from_organization", return_value=failing):
			self.assertEqual(sync.sync_bank_account(account.name)["status"], "Failed")
		with patch.object(QontoClient, "from_organization", return_value=FakeClient(self.txn("rel"))):
			self.assertEqual(sync.sync_bank_account(account.name)["status"], "Success")

	def test_locks_are_per_bank_account(self):
		first = self.make_bank_account(suffix="a")
		# ERPNext lets a ledger account back one Bank Account only, so the
		# second one needs its own.
		second = frappe.get_doc(
			{
				"doctype": "Bank Account",
				"account_name": f"Qonto {self.prefix}-b",
				"bank": "Qonto Test Bank",
				"is_company_account": 1,
				"company": self.company,
				"account": make_gl_account(self.company, f"{self.prefix}-b"),
			}
		).insert()
		link_to_qonto(second.name, f"{self.prefix}-b")

		with sync.import_lock(first.name):
			with patch.object(QontoClient, "from_organization", return_value=FakeClient(self.txn("b"))):
				self.assertEqual(sync.sync_bank_account(second.name)["status"], "Success")


class TestScheduledSync(QontoTestCase):
	def test_disabled_does_nothing(self):
		"""SPEC.md section 8, case 6."""
		account = self.make_bank_account()
		frappe.db.set_value("Qonto Organization", self.organization.name, "enabled", 0)

		with patch("qonto_banking.sync.frappe.enqueue") as enqueue:
			with patch("qonto_banking.sync.is_job_enqueued", return_value=False):
				sync.scheduled_sync()

		# The site may carry other companies' organizations; only ours must stay quiet.
		enqueued = [call.kwargs["bank_account"] for call in enqueue.call_args_list]
		self.assertNotIn(account.name, enqueued)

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


class TestTwoCompanies(QontoTestCase):
	"""Each company's bank accounts are synced with that company's credentials, never another's."""

	def setUp(self):
		super().setUp()
		self.other_company = second_company()
		self.other_organization = make_organization(self.other_company)

	def test_bank_account_uses_the_organization_of_its_own_company(self):
		account = self.make_bank_account(suffix="other", company=self.other_company)
		client = FakeClient(self.txn("other"))

		with patch.object(QontoClient, "from_organization", side_effect=client.factory()):
			result = sync.sync_bank_account(account.name)

		self.assertEqual(result["status"], "Success")
		self.assertEqual(result["company"], self.other_company)
		self.assertEqual(client.built_for, [self.other_organization.name])

	def test_sync_all_never_crosses_companies(self):
		mine = self.make_bank_account(suffix="mine")
		theirs = self.make_bank_account(suffix="theirs", company=self.other_company)
		client = FakeClient()

		# Record which account each client was built for. Accounts left behind by
		# other tests may fail before a client is built, so a positional pairing of
		# results and clients is not reliable on a shared site.
		built: dict[str, str] = {}
		current: dict[str, str] = {}
		single = sync.sync_bank_account
		factory = client.factory()

		def tracking_sync(name, *args, **kwargs):
			current["account"] = name
			return single(name, *args, **kwargs)

		def tracking_factory(organization, *args, **kwargs):
			built[current["account"]] = getattr(organization, "name", organization)
			return factory(organization, *args, **kwargs)

		with (
			patch.object(QontoClient, "from_organization", side_effect=tracking_factory),
			patch.object(sync, "sync_bank_account", side_effect=tracking_sync),
		):
			results = sync.sync_all()

		by_account = {r["bank_account"]: r for r in results}
		self.assertEqual(by_account[mine.name]["company"], self.company)
		self.assertEqual(by_account[theirs.name]["company"], self.other_company)

		# Each account's client is built for the organization of that account's company.
		self.assertEqual(built[mine.name], self.organization.name)
		self.assertEqual(built[theirs.name], self.other_organization.name)

	def test_sync_all_for_one_company_leaves_the_other_alone(self):
		mine = self.make_bank_account(suffix="mine")
		theirs = self.make_bank_account(suffix="theirs", company=self.other_company)
		client = FakeClient()

		with patch.object(QontoClient, "from_organization", side_effect=client.factory()):
			results = sync.sync_all(company=self.other_company)

		# Earlier tests of this class leave accounts of both companies behind,
		# so look at membership rather than at the whole list.
		synced = [r["bank_account"] for r in results]
		self.assertIn(theirs.name, synced)
		self.assertNotIn(mine.name, synced)
		self.assertEqual({r["company"] for r in results}, {self.other_company})
		self.assertEqual(set(client.built_for), {self.other_organization.name})

	def test_scheduler_skips_a_company_whose_import_is_off(self):
		mine = self.make_bank_account(suffix="mine")
		theirs = self.make_bank_account(suffix="theirs", company=self.other_company)
		frappe.db.set_value("Qonto Organization", self.other_organization.name, "enabled", 0)

		with patch("qonto_banking.sync.frappe.enqueue") as enqueue:
			with patch("qonto_banking.sync.is_job_enqueued", return_value=False):
				sync.scheduled_sync()

		enqueued = [call.kwargs["bank_account"] for call in enqueue.call_args_list]
		self.assertIn(mine.name, enqueued)
		self.assertNotIn(theirs.name, enqueued)

	def test_company_without_organization_fails_with_a_clear_message(self):
		account = self.make_bank_account(suffix="orphan", company=self.other_company)
		frappe.delete_doc("Qonto Organization", self.other_organization.name, force=True)
		client = FakeClient(self.txn("orphan"))

		with patch.object(QontoClient, "from_organization", side_effect=client.factory()):
			result = sync.sync_bank_account(account.name)

		self.assertEqual(result["status"], "Failed")
		self.assertEqual(client.built_for, [], "no credentials may be used at all")
		details = frappe.db.get_value("Qonto Sync Log", result["log"], "details")
		self.assertIn("Qonto Organization", details)
		self.assertIn(self.other_company, details)


class TestCleanup(QontoTestCase):
	def test_old_logs_are_deleted(self):
		account = self.make_bank_account()
		with patch.object(QontoClient, "from_organization", return_value=FakeClient()):
			result = sync.sync_bank_account(account.name)

		frappe.db.set_value("Qonto Sync Log", result["log"], "run_at", "2020-01-01 00:00:00")
		sync.cleanup_sync_logs()

		self.assertFalse(frappe.db.exists("Qonto Sync Log", result["log"]))

	def test_retention_comes_from_settings(self):
		account = self.make_bank_account()
		with patch.object(QontoClient, "from_organization", return_value=FakeClient()):
			result = sync.sync_bank_account(account.name)

		frappe.db.set_value(
			"Qonto Sync Log", result["log"], "run_at", frappe.utils.add_days(frappe.utils.today(), -30)
		)
		frappe.db.set_single_value("Qonto Settings", "log_retention_days", 90)
		sync.cleanup_sync_logs()
		self.assertTrue(frappe.db.exists("Qonto Sync Log", result["log"]), "30 days old, kept for 90")

		frappe.db.set_single_value("Qonto Settings", "log_retention_days", 7)
		sync.cleanup_sync_logs()
		self.assertFalse(frappe.db.exists("Qonto Sync Log", result["log"]))


class TestSnapshotRefresh(QontoTestCase):
	"""The lock protects nothing a run read before it took the lock (review point 2).

	Under MariaDB's REPEATABLE READ the first SELECT of a transaction fixes the
	snapshot. `sync_all` lists organizations and accounts before the lock, so
	an import that committed in between stays invisible to the duplicate check
	unless the transaction is ended once the lock is held.
	"""

	def test_taking_the_lock_ends_the_transaction_outside_tests(self):
		account = self.make_bank_account(suffix="snap")
		with patch.dict(frappe.local.flags, {"in_test": False}), patch.object(frappe.db, "commit") as commit:
			with sync.import_lock(account.name):
				commit.assert_called_once()

	def test_a_taken_lock_commits_nothing(self):
		account = self.make_bank_account(suffix="taken")
		with sync.import_lock(account.name):
			with (
				patch.dict(frappe.local.flags, {"in_test": False}),
				patch.object(frappe.db, "commit") as commit,
			):
				with self.assertRaises(Timeout), sync.import_lock(account.name):
					pass
		commit.assert_not_called()

	def test_in_tests_the_lock_leaves_the_transaction_alone(self):
		"""A commit here would make every fixture permanent."""
		account = self.make_bank_account(suffix="keep")
		with patch.object(frappe.db, "commit") as commit, sync.import_lock(account.name):
			pass
		commit.assert_not_called()

	def extra_connection(self):
		"""A database connection of its own, as another worker process has."""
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

	def remove_committed(self, connection, name):
		with self.using(connection):
			frappe.db.delete("Bank Transaction", {"name": name})
			frappe.db.commit()

	def test_a_read_before_the_lock_hides_what_another_import_committed(self):
		"""Two real connections: the early reader misses the other's commit until it ends its transaction.

		The test's own connection stays out of it, because a commit there would
		keep the fixtures; the row the writer commits is removed the same way.
		"""
		reader, writer = self.extra_connection(), self.extra_connection()
		name = f"QONTO-SNAPSHOT-{self.prefix}"
		transaction_id = f"{self.prefix}-snapshot"

		with self.using(reader):
			# What sync_all does before it takes the lock.
			frappe.get_all("Qonto Organization", limit=1)

		with self.using(writer):
			# The other import books the transaction and commits.
			frappe.db.sql(
				"insert into `tabBank Transaction` (name, transaction_id, docstatus) values (%s, %s, 1)",
				(name, transaction_id),
			)
			frappe.db.commit()
		self.addCleanup(self.remove_committed, writer, name)

		with self.using(reader):
			self.assertFalse(
				frappe.db.exists("Bank Transaction", {"transaction_id": transaction_id}),
				"the snapshot predates the other import's commit: the duplicate check would miss it",
			)
			frappe.db.commit()  # what import_lock does once it holds the lock
			self.assertTrue(frappe.db.exists("Bank Transaction", {"transaction_id": transaction_id}))


class TestBankAccountHandedToAnotherIntegration(QontoTestCase):
	"""An active Qonto link does not keep importing once the bank account belongs to Plaid.

	ERPNext's Plaid link saves its id onto an existing Bank Account. The hook on
	Bank Account refuses that while Qonto imports, but an id that got there
	anyway (set directly, or before the hook existed) must stop the import.
	"""

	def test_import_stops_before_the_api_call(self):
		account = self.make_bank_account(suffix="handed")
		frappe.db.set_value("Bank Account", account.name, "integration_id", f"plaid-{self.prefix}")
		client = FakeClient(self.txn("handed"))

		with patch.object(QontoClient, "from_organization", return_value=client):
			result = sync.sync_bank_account(account.name)

		self.assertEqual(result["status"], "Failed")
		self.assertEqual(client.calls, [], "Qonto is not asked")
		self.assertFalse(frappe.db.exists("Bank Transaction", {"transaction_id": f"{self.prefix}-handed"}))
		self.assertFalse(self.cursor(account.name), "the cursor is not moved")
		log = frappe.get_doc("Qonto Sync Log", result["log"])
		self.assertIn(f"plaid-{self.prefix}", log.details)

	def test_the_links_own_id_in_the_old_field_is_fine(self):
		"""Migrated accounts still carry the Qonto id in integration_id."""
		account = self.make_bank_account(suffix="own")
		frappe.db.set_value("Bank Account", account.name, "integration_id", account.external_account_id)
		client = FakeClient(self.txn("own"))

		with patch.object(QontoClient, "from_organization", return_value=client):
			result = sync.sync_bank_account(account.name)

		self.assertEqual(result["status"], "Success")
		self.assertEqual(result["new"], 1)
