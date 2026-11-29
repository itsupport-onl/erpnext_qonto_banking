import threading
from unittest.mock import patch

import frappe

from qonto_banking.qonto_banking.doctype.bank_integration_account.bank_integration_account import (
	BankIntegrationAccount,
	integration_of_bank_account,
	validate_bank_account,
)
from qonto_banking.tests.compat import BaseTestCase
from qonto_banking.tests.fixtures import QontoTestCase

SETTINGS_FIELDS = {
	"overlap_days": "Int",
	"log_retention_days": "Int",
}

ORGANIZATION_FIELDS = {
	"company": "Link",
	"enabled": "Check",
	"api_login": "Data",
	"api_secret_key": "Password",
	"sandbox_mode": "Check",
	"staging_token": "Password",
	"sync_start_date": "Date",
	"last_sync": "Datetime",
}

CREDENTIAL_FIELDS = ("api_login", "api_secret_key", "staging_token", "sandbox_mode", "company", "enabled")

INTEGRATION_ACCOUNT_FIELDS = {
	"bank_account": "Link",
	"company": "Link",
	"provider": "Data",
	"active": "Check",
	"connection_doctype": "Link",
	"connection": "Dynamic Link",
	"external_account_id": "Data",
	"last_sync_date": "Date",
}

SYNC_LOG_FIELDS = {
	"bank_account": "Link",
	"company": "Link",
	"from_date": "Datetime",
	"run_at": "Datetime",
	"status": "Select",
	"new_transactions": "Int",
	"skipped_existing": "Int",
	"errors": "Int",
	"details": "Small Text",
}


class TestQontoSettings(BaseTestCase):
	"""Guards the Qonto Settings DocType against SPEC.md section 2."""

	def test_is_single(self):
		self.assertTrue(frappe.get_meta("Qonto Settings").issingle)

	def test_fields(self):
		meta = frappe.get_meta("Qonto Settings")
		for fieldname, fieldtype in SETTINGS_FIELDS.items():
			with self.subTest(field=fieldname):
				df = meta.get_field(fieldname)
				self.assertIsNotNone(df, f"field {fieldname} is missing")
				self.assertEqual(df.fieldtype, fieldtype)

	def test_holds_nothing_that_belongs_to_one_company(self):
		"""Credentials moved to Qonto Organization in 0.4 and must not creep back."""
		meta = frappe.get_meta("Qonto Settings")
		for fieldname in CREDENTIAL_FIELDS:
			with self.subTest(field=fieldname):
				self.assertIsNone(meta.get_field(fieldname), f"{fieldname} belongs in Qonto Organization")

	def test_restricted_to_two_roles(self):
		roles = {p.role for p in frappe.get_meta("Qonto Settings").permissions}
		self.assertEqual(roles, {"System Manager", "Accounts Manager"})

	def test_text_in_a_number_field_is_a_validation_message(self):
		"""Not a TypeError and an HTTP 500."""
		for fieldname in ("overlap_days", "log_retention_days"):
			for value in ("abc", "2.5"):
				with self.subTest(field=fieldname, value=value):
					settings = frappe.get_doc("Qonto Settings")
					settings.set(fieldname, value)
					with self.assertRaises(frappe.ValidationError):
						settings.save()

	def test_numbers_as_text_are_accepted(self):
		settings = frappe.get_doc("Qonto Settings")
		settings.overlap_days = "5"
		settings.log_retention_days = " 30 "
		settings.save()
		self.assertEqual((settings.overlap_days, settings.log_retention_days), (5, 30))

	def test_empty_or_negative_numbers_fall_back_to_the_defaults(self):
		settings = frappe.get_doc("Qonto Settings")
		settings.overlap_days = None
		settings.log_retention_days = -1
		settings.save()
		self.assertEqual((settings.overlap_days, settings.log_retention_days), (3, 90))


class TestQontoOrganization(BaseTestCase):
	"""Guards the Qonto Organization DocType against SPEC.md section 2."""

	def test_is_not_single(self):
		self.assertFalse(frappe.get_meta("Qonto Organization").issingle)

	def test_fields(self):
		meta = frappe.get_meta("Qonto Organization")
		for fieldname, fieldtype in ORGANIZATION_FIELDS.items():
			with self.subTest(field=fieldname):
				df = meta.get_field(fieldname)
				self.assertIsNotNone(df, f"field {fieldname} is missing")
				self.assertEqual(df.fieldtype, fieldtype)

	def test_secrets_use_password_fields(self):
		"""Credentials must be encrypted at rest, never stored in a Data field."""
		meta = frappe.get_meta("Qonto Organization")
		for fieldname in ("api_secret_key", "staging_token"):
			with self.subTest(field=fieldname):
				self.assertEqual(meta.get_field(fieldname).fieldtype, "Password")

	def test_company_is_a_required_unique_link(self):
		field = frappe.get_meta("Qonto Organization").get_field("company")
		self.assertEqual(field.options, "Company")
		self.assertTrue(field.reqd)
		self.assertTrue(field.unique)

	def test_restricted_to_the_same_two_roles_as_the_settings(self):
		"""The record holds the API credentials, so it is as sensitive as the settings were."""
		roles = {p.role for p in frappe.get_meta("Qonto Organization").permissions}
		self.assertEqual(roles, {"System Manager", "Accounts Manager"})
		for perm in frappe.get_meta("Qonto Organization").permissions:
			with self.subTest(role=perm.role):
				self.assertTrue(perm.read and perm.write and perm.create)


class TestBankIntegrationAccount(QontoTestCase):
	"""The shared link between a Bank Account and the integration feeding it (SPEC.md section 2b)."""

	def test_fields(self):
		meta = frappe.get_meta("Bank Integration Account")
		for fieldname, fieldtype in INTEGRATION_ACCOUNT_FIELDS.items():
			with self.subTest(field=fieldname):
				df = meta.get_field(fieldname)
				self.assertIsNotNone(df, f"field {fieldname} is missing")
				self.assertEqual(df.fieldtype, fieldtype)

	def test_nothing_in_it_is_qonto_specific(self):
		"""Other banking apps are meant to use the same DocType."""
		meta = frappe.get_meta("Bank Integration Account")
		for df in meta.fields:
			with self.subTest(field=df.fieldname):
				self.assertNotIn("qonto", df.fieldname.lower())
				self.assertNotIn("qonto", (df.options or "").lower())

	def test_accounts_roles_may_manage_links(self):
		perms = {p.role: p for p in frappe.get_meta("Bank Integration Account").permissions}
		for role in ("System Manager", "Accounts Manager"):
			with self.subTest(role=role):
				self.assertTrue(perms[role].read and perms[role].write and perms[role].create)

	def bare_bank_account(self, suffix: str):
		return frappe.get_doc(
			{
				"doctype": "Bank Account",
				"account_name": f"Link test {self.prefix}-{suffix}",
				"bank": "Qonto Test Bank",
				"company": self.company,
				"is_company_account": 0,
			}
		).insert()

	def row(self, bank_account, provider="Qonto", external_id=None, active=1, insert=True):
		doc = frappe.get_doc(
			{
				"doctype": "Bank Integration Account",
				"bank_account": bank_account,
				"provider": provider,
				"external_account_id": external_id or f"{self.prefix}-{provider}",
				"active": active,
			}
		)
		return doc.insert() if insert else doc

	def test_company_is_taken_from_the_bank_account(self):
		account = self.bare_bank_account("company")
		self.assertEqual(self.row(account.name).company, self.company)

	def test_only_one_active_importer_per_bank_account(self):
		account = self.bare_bank_account("two")
		self.row(account.name, provider="Qonto")
		with self.assertRaises(frappe.ValidationError) as ctx:
			self.row(account.name, provider="Other Bank")
		self.assertIn("Qonto", str(ctx.exception))

	def test_a_second_provider_may_be_linked_switched_off(self):
		account = self.bare_bank_account("off")
		self.row(account.name, provider="Qonto")
		self.row(account.name, provider="Other Bank", active=0)
		self.assertEqual(frappe.db.count("Bank Integration Account", {"bank_account": account.name}), 2)

	def test_switching_the_second_one_on_is_refused_while_the_first_imports(self):
		account = self.bare_bank_account("swap")
		self.row(account.name, provider="Qonto")
		other = self.row(account.name, provider="Other Bank", active=0)
		other.active = 1
		with self.assertRaises(frappe.ValidationError):
			other.save()

	def test_one_provider_links_a_bank_account_once(self):
		account = self.bare_bank_account("twice")
		self.row(account.name, external_id=f"{self.prefix}-x")
		with self.assertRaises(frappe.DuplicateEntryError):
			self.row(account.name, external_id=f"{self.prefix}-y", active=0)

	def test_one_external_account_feeds_one_bank_account(self):
		first = self.bare_bank_account("ext1")
		second = self.bare_bank_account("ext2")
		self.row(first.name, external_id=f"{self.prefix}-same")
		with self.assertRaises(frappe.DuplicateEntryError) as ctx:
			self.row(second.name, external_id=f"{self.prefix}-same", active=0)
		self.assertIn(first.name, str(ctx.exception))

	def test_connection_must_exist(self):
		account = self.bare_bank_account("conn")
		doc = self.row(account.name, insert=False)
		doc.connection_doctype = "Qonto Organization"
		doc.connection = "No Such Company"
		with self.assertRaises(frappe.ValidationError):
			doc.insert()

	# Review point 3: the rules hold at the database too, not only in validate.

	def test_one_external_account_per_provider_holds_at_the_database(self):
		"""Two inserts racing both pass the check in validate; the unique constraint stops the second."""
		first = self.bare_bank_account("db1")
		second = self.bare_bank_account("db2")
		self.row(first.name, external_id=f"{self.prefix}-db")
		with (
			patch.object(BankIntegrationAccount, "validate"),
			self.assertRaises(frappe.UniqueValidationError),
		):
			self.row(second.name, external_id=f"{self.prefix}-db", active=0)

	def test_one_row_per_provider_and_bank_account_holds_at_the_database(self):
		"""Today the name (provider + bank account) collides first; the constraint stays should the naming change."""
		account = self.bare_bank_account("db3")
		self.row(account.name, external_id=f"{self.prefix}-p1")
		with (
			patch.object(BankIntegrationAccount, "validate"),
			self.assertRaises((frappe.DuplicateEntryError, frappe.UniqueValidationError)),
		):
			self.row(account.name, external_id=f"{self.prefix}-p2", active=0)

	def queries_of(self, action):
		queries = []
		original = frappe.db.sql

		def spy(query, *args, **kwargs):
			queries.append(str(query).lower())
			return original(query, *args, **kwargs)

		with patch.object(frappe.db, "sql", side_effect=spy):
			action()
		return queries

	def test_switching_on_locks_the_bank_account_and_reads_past_the_snapshot(self):
		"""Activations of one bank account run one after the other.

		The Bank Account row is locked first, so a second transaction waits; the
		check for another active importer is a locking read, which returns what
		the first transaction committed instead of this transaction's snapshot.
		"""
		account = self.bare_bank_account("lock")
		locking = [q for q in self.queries_of(lambda: self.row(account.name)) if "for update" in q]
		self.assertTrue(any("`tabbank account`" in q for q in locking), locking)
		self.assertTrue(any("`tabbank integration account`" in q and "active" in q for q in locking), locking)

	def test_a_switched_off_row_locks_nothing(self):
		account = self.bare_bank_account("free")
		queries = self.queries_of(lambda: self.row(account.name, active=0))
		self.assertFalse([q for q in queries if "for update" in q])

	def test_a_bank_account_of_another_integration_cannot_be_switched_on(self):
		"""ERPNext's own integration_id, set by Plaid, counts as a feed wherever a row is activated."""
		account = self.bare_bank_account("plaid")
		frappe.db.set_value("Bank Account", account.name, "integration_id", f"plaid-{self.prefix}")

		with self.assertRaises(frappe.ValidationError) as ctx:
			self.row(account.name)
		self.assertIn(account.name, str(ctx.exception))
		self.assertIn(f"plaid-{self.prefix}", str(ctx.exception))

		row = self.row(account.name, active=0)  # recording the link switched off is fine
		row.active = 1
		with self.assertRaises(frappe.ValidationError):
			row.save()

	def test_the_id_the_old_sync_left_behind_is_not_another_integration(self):
		"""Migrated accounts still carry the Qonto id in integration_id; that is this row's own id."""
		account = self.bare_bank_account("mine")
		frappe.db.set_value("Bank Account", account.name, "integration_id", f"{self.prefix}-mine")
		self.assertTrue(self.row(account.name, external_id=f"{self.prefix}-mine").active)

	def test_the_foreign_id_is_read_with_the_lock_never_by_an_ordinary_read(self):
		"""An ordinary read returns this transaction's snapshot and misses an id committed a moment ago."""
		account = self.bare_bank_account("fresh")
		reads = [
			q
			for q in self.queries_of(lambda: self.row(account.name))
			if "`tabbank account`" in q and "integration_id" in q and q.startswith("select")
		]
		self.assertTrue(reads, "the integration_id is read at all")
		for query in reads:
			with self.subTest(query=query):
				self.assertIn("for update", query)

	def test_saving_a_foreign_id_onto_a_fed_bank_account_is_refused(self):
		"""Plaid links an existing account by saving its id onto it; not while a row imports into it."""
		account = self.bare_bank_account("plaidlater")
		self.row(account.name, external_id=f"{self.prefix}-ours")

		account.integration_id = f"plaid-{self.prefix}"
		with self.assertRaises(frappe.ValidationError) as ctx:
			account.save()
		self.assertIn("Qonto", str(ctx.exception))
		self.assertIn(account.name, str(ctx.exception))

	def test_the_rows_own_id_may_be_saved_onto_the_bank_account(self):
		account = self.bare_bank_account("ownid")
		self.row(account.name, external_id=f"{self.prefix}-ours")
		account.integration_id = f"{self.prefix}-ours"
		account.save()
		self.assertEqual(
			frappe.db.get_value("Bank Account", account.name, "integration_id"), f"{self.prefix}-ours"
		)

	def test_a_switched_off_row_does_not_block_another_integration(self):
		account = self.bare_bank_account("paused")
		self.row(account.name, external_id=f"{self.prefix}-ours", active=0)
		account.integration_id = f"plaid-{self.prefix}"
		account.save()
		self.assertEqual(
			frappe.db.get_value("Bank Account", account.name, "integration_id"), f"plaid-{self.prefix}"
		)

	def test_the_hook_reads_the_active_row_with_a_lock(self):
		"""An ordinary read returns the snapshot and misses an activation committed a moment ago."""
		account = self.bare_bank_account("hooklock")
		account.integration_id = f"plaid-{self.prefix}"
		reads = [
			q
			for q in self.queries_of(lambda: validate_bank_account(account))
			if q.startswith("select") and "`tabbank integration account`" in q
		]
		self.assertTrue(reads, "the active row is looked up at all")
		for query in reads:
			with self.subTest(query=query):
				self.assertIn("for update", query)

	def test_the_hook_locks_the_bank_account_before_the_rows(self):
		"""Same lock order as activation: Bank Account first, then Bank Integration Account."""
		account = self.bare_bank_account("hookorder")
		account.integration_id = f"plaid-{self.prefix}"
		locking = [
			q
			for q in self.queries_of(lambda: validate_bank_account(account))
			if q.startswith("select") and "for update" in q
		]
		self.assertGreaterEqual(len(locking), 2)
		self.assertIn("`tabbank account`", locking[0])
		self.assertIn("`tabbank integration account`", locking[1])

	def test_saving_an_existing_row_locks_the_bank_account_before_its_own_row(self):
		"""Frappe locks the saved row before validate; the Bank Account has to come even earlier."""
		account = self.bare_bank_account("saveorder")
		row = self.row(account.name)
		locking = [q for q in self.queries_of(row.save) if q.startswith("select") and "for update" in q]
		self.assertGreaterEqual(len(locking), 2)
		self.assertIn("`tabbank account`", locking[0])
		self.assertIn("`tabbank integration account`", locking[1])
		self.assertNotIn("`tabbank integration account`", locking[0])


class TestBankAccountHookAcrossConnections(QontoTestCase):
	"""The Bank Account hook against a second connection's commit.

	A class of its own: the locking reads of the activation tests leave locks
	on the link table in the test connection until the class rolls back, and
	the writer below would wait on them.
	"""

	def remove_committed_row(self, connection, name):
		with self.using(connection):
			frappe.db.delete("Bank Integration Account", {"name": name})
			frappe.db.commit()

	def test_an_activation_committed_after_the_save_began_is_still_seen(self):
		"""Two real connections: the save's snapshot predates the activation, the hook refuses anyway.

		The saver's first read fixes its REPEATABLE READ snapshot while no row is
		active. Another connection then switches a row on and commits. An
		ordinary read in the saver still finds nothing; the hook's locking read
		finds the row and refuses the foreign id. The test's own connection
		stays out of it; the committed row is removed through the writer.
		"""
		saver, writer = self.extra_connection(), self.extra_connection()
		bank_account = f"HOOK-SNAPSHOT-{self.prefix}"
		row_name = f"Qonto {bank_account}"

		with self.using(saver):
			# The first statement of the save fixes the snapshot: no active row.
			self.assertIsNone(integration_of_bank_account(bank_account))

		with self.using(writer):
			frappe.db.sql(
				"""insert into `tabBank Integration Account`
				(name, bank_account, provider, external_account_id, active, creation, modified)
				values (%s, %s, 'Qonto', %s, 1, now(), now())""",
				(row_name, bank_account, f"{self.prefix}-late"),
			)
			frappe.db.commit()
		self.addCleanup(self.remove_committed_row, writer, row_name)

		with self.using(saver):
			self.assertIsNone(
				integration_of_bank_account(bank_account),
				"the snapshot predates the activation: an ordinary read would let the id through",
			)
			with self.assertRaises(frappe.ValidationError) as ctx:
				validate_bank_account(frappe._dict(name=bank_account, integration_id=f"plaid-{self.prefix}"))
			self.assertIn(row_name, str(ctx.exception))
			frappe.db.rollback()

	def committed_pair(self):
		"""A Bank Account and its active link, committed so that every connection sees them.

		Inserted with plain SQL through the writer: the test connection must not
		commit, and the documents need nothing but their names here. Removed
		again, with their Version rows, through the same connection.
		"""
		writer = self.extra_connection()
		bank_account = f"LOCKORDER-{self.prefix}"
		row_name = f"Qonto {bank_account}"
		external_id = f"{self.prefix}-pair"
		bank = f"{bank_account} Bank"
		with self.using(writer):
			frappe.db.sql(
				"""insert into `tabBank` (name, bank_name, docstatus, creation, modified, modified_by, owner)
				values (%s, %s, 0, now(), now(), 'Administrator', 'Administrator')""",
				(bank, bank),
			)
			frappe.db.sql(
				"""insert into `tabBank Account`
				(name, account_name, bank, is_company_account, docstatus, creation, modified, modified_by, owner)
				values (%s, %s, %s, 0, 0, now(), now(), 'Administrator', 'Administrator')""",
				(bank_account, bank_account, bank),
			)
			frappe.db.sql(
				"""insert into `tabBank Integration Account`
				(name, bank_account, provider, external_account_id, active, docstatus,
				 creation, modified, modified_by, owner)
				values (%s, %s, 'Qonto', %s, 1, 0, now(), now(), 'Administrator', 'Administrator')""",
				(row_name, bank_account, external_id),
			)
			frappe.db.commit()
		self.addCleanup(self.remove_committed_pair, writer, bank_account, row_name, bank)
		return bank_account, row_name, external_id

	def remove_committed_pair(self, connection, bank_account, row_name, bank):
		with self.using(connection):
			frappe.db.rollback()
			frappe.db.delete("Version", {"ref_doctype": "Bank Integration Account", "docname": row_name})
			frappe.db.delete("Version", {"ref_doctype": "Bank Account", "docname": bank_account})
			frappe.db.delete("Bank Integration Account", {"name": row_name})
			frappe.db.delete("Bank Account", {"name": bank_account})
			frappe.db.delete("Bank", {"name": bank})
			frappe.db.commit()

	def in_own_connection(self, work, failures):
		"""Run `work` in a thread with a Frappe context and connection of its own.

		`frappe.local` is thread-local, so a second thread is a second worker:
		own connection, own transaction, own locks.
		"""
		site, sites_path = frappe.local.site, frappe.local.sites_path

		def run():
			frappe.init(site, sites_path=sites_path)
			frappe.connect()
			frappe.set_user("Administrator")
			try:
				work()
				frappe.db.commit()
			except Exception as exc:  # reported to the test
				failures.append(exc)
				frappe.db.rollback()
			finally:
				frappe.destroy()

		thread = threading.Thread(target=run, name="link-saver")
		thread.start()
		return thread

	def test_saving_the_link_and_the_bank_account_at_once_does_not_deadlock(self):
		"""Both existing documents saved through save() on two connections, interleaved for the worst case.

		The link save is paused inside validate, after Frappe has locked the
		link row. Meanwhile the Bank Account save takes the Bank Account row
		and, through the hook, asks for the link row. Then the link save goes
		on. With the Bank Account locked after the link row this is a deadlock
		and InnoDB aborts one save (error 1213); with it locked first the Bank
		Account save simply waits for the link save to commit.
		"""
		bank_account, row_name, external_id = self.committed_pair()
		saver = self.extra_connection()
		paused, resume = threading.Event(), threading.Event()
		original_validate = BankIntegrationAccount.validate

		def pausing_validate(doc):
			paused.set()
			resume.wait(timeout=20)
			original_validate(doc)

		def save_link():
			frappe.get_doc("Bank Integration Account", row_name).save()

		failures = []
		with patch.object(BankIntegrationAccount, "validate", pausing_validate):
			thread = self.in_own_connection(save_link, failures)
			self.assertTrue(paused.wait(timeout=20), "the link save reached validate")
			threading.Timer(1.0, resume.set).start()
			with self.using(saver):
				account = frappe.get_doc("Bank Account", bank_account)
				account.integration_id = external_id  # the link's own id: the hook lets it through
				account.save()
				frappe.db.commit()
			thread.join(timeout=30)

		self.assertFalse(thread.is_alive(), "the link save finished")
		self.assertEqual(failures, [], f"the link save failed: {failures}")
		with self.using(saver):
			self.assertEqual(frappe.db.get_value("Bank Account", bank_account, "integration_id"), external_id)
			self.assertTrue(frappe.db.get_value("Bank Integration Account", row_name, "active"))


class TestQontoSyncLog(BaseTestCase):
	"""Guards the Qonto Sync Log DocType against SPEC.md section 6."""

	def test_fields(self):
		meta = frappe.get_meta("Qonto Sync Log")
		for fieldname, fieldtype in SYNC_LOG_FIELDS.items():
			with self.subTest(field=fieldname):
				df = meta.get_field(fieldname)
				self.assertIsNotNone(df, f"field {fieldname} is missing")
				self.assertEqual(df.fieldtype, fieldtype)

	def test_status_options(self):
		options = frappe.get_meta("Qonto Sync Log").get_field("status").options.split("\n")
		self.assertEqual(options, ["Success", "Partial", "Failed"])

	def test_bank_account_links_to_bank_account(self):
		field = frappe.get_meta("Qonto Sync Log").get_field("bank_account")
		self.assertEqual(field.options, "Bank Account")

	def test_company_links_to_company(self):
		self.assertEqual(frappe.get_meta("Qonto Sync Log").get_field("company").options, "Company")

	def test_newest_first(self):
		meta = frappe.get_meta("Qonto Sync Log")
		self.assertEqual(meta.sort_field, "run_at")
		self.assertEqual(meta.sort_order, "DESC")

	def test_fields_are_read_only(self):
		"""The log is written by the sync worker, not by hand."""
		meta = frappe.get_meta("Qonto Sync Log")
		for fieldname in SYNC_LOG_FIELDS:
			with self.subTest(field=fieldname):
				self.assertTrue(meta.get_field(fieldname).read_only, f"{fieldname} is editable")

	def test_doctype_is_reachable_in_the_desk_but_not_creatable(self):
		# A DocType-level read_only flag hides the DocType from the ERPNext 16 desk router.
		meta = frappe.get_meta("Qonto Sync Log")
		self.assertFalse(meta.read_only)
		self.assertTrue(meta.in_create)

	def test_no_role_may_write_or_create(self):
		for perm in frappe.get_meta("Qonto Sync Log").permissions:
			with self.subTest(role=perm.role):
				self.assertFalse(perm.write, f"{perm.role} must not write sync logs")
				self.assertFalse(perm.create, f"{perm.role} must not create sync logs")

	def test_only_system_manager_may_delete(self):
		"""Deleting a failed run would quietly destroy the audit trail."""
		for perm in frappe.get_meta("Qonto Sync Log").permissions:
			if perm.role != "System Manager":
				with self.subTest(role=perm.role):
					self.assertFalse(perm.delete, f"{perm.role} must not delete sync logs")

	def test_worker_can_still_insert(self):
		"""read_only guards the UI; the sync worker must remain able to write."""
		log = frappe.get_doc(
			{
				"doctype": "Qonto Sync Log",
				"run_at": frappe.utils.now_datetime(),
				"status": "Success",
				"new_transactions": 0,
			}
		)
		log.insert(ignore_permissions=True)
		self.assertTrue(frappe.db.exists("Qonto Sync Log", log.name))

	def _log(self):
		return frappe.get_doc(
			{
				"doctype": "Qonto Sync Log",
				"run_at": frappe.utils.now_datetime(),
				"status": "Success",
				"new_transactions": 0,
			}
		)

	def test_outside_insert_is_refused_even_for_administrator(self):
		# Administrator bypasses role permissions, also over REST and MCP.
		with self.assertRaises(frappe.PermissionError):
			self._log().insert()

	def test_entries_cannot_be_changed(self):
		log = self._log().insert(ignore_permissions=True)
		log.status = "Failed"
		with self.assertRaises(frappe.PermissionError):
			log.save(ignore_permissions=True)
		self.assertEqual(frappe.db.get_value("Qonto Sync Log", log.name, "status"), "Success")
