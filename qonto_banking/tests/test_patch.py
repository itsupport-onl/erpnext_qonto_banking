"""The 0.4 patch moves the single set of credentials into a Qonto Organization.

Existing installations ran with one Qonto account in Qonto Settings. After the
upgrade the sync must carry on for the same company, with the same secret,
without anybody re-entering anything -- and the secret must be gone from the
old place.
"""

import uuid
from unittest.mock import patch as mock_patch

import frappe
from frappe.utils.password import get_decrypted_password, set_encrypted_password

from qonto_banking.patches.v0_4 import move_credentials_to_qonto_organization as patch
from qonto_banking.patches.v0_5 import create_bank_integration_accounts as link_patch
from qonto_banking.qonto_banking.doctype.qonto_organization.qonto_organization import linked_bank_accounts
from qonto_banking.tests.fixtures import QontoTestCase, make_organization, second_company

SETTINGS = "Qonto Settings"


class TestMoveCredentials(QontoTestCase):
	def setUp(self):
		super().setUp()
		# The fixtures create an organization for the company; the patch must
		# find none, as on a site that is upgrading.
		frappe.db.delete("Qonto Organization", {"company": self.company})
		self.old_values(api_login=None, company=None, enabled=None, sync_start_date=None, sandbox_mode=None)

	def old_values(self, **values):
		"""Write values the way the old Single DocType stored them."""
		for field, value in values.items():
			frappe.db.delete("Singles", {"doctype": SETTINGS, "field": field})
			if value is not None:
				frappe.db.sql(
					"insert into `tabSingles` (doctype, field, value) values (%s, %s, %s)",
					(SETTINGS, field, value),
				)

	def linked(self, *companies):
		"""Tell the patch which companies own linked bank accounts.

		The site the tests run on may carry a real setup with linked accounts
		of yet another company, which would make every migration ambiguous.
		"""
		return mock_patch.object(patch, "linked_companies", return_value=sorted(companies))

	def old_secrets(self, api_secret_key=None, staging_token=None):
		for field, value in (("api_secret_key", api_secret_key), ("staging_token", staging_token)):
			frappe.db.delete("__Auth", {"doctype": SETTINGS, "name": SETTINGS, "fieldname": field})
			if value:
				set_encrypted_password(SETTINGS, SETTINGS, value, field)

	def migrated(self, company=None):
		name = frappe.db.get_value("Qonto Organization", {"company": company or self.company})
		return frappe.get_doc("Qonto Organization", name) if name else None

	def test_credentials_move_to_the_company_of_the_linked_accounts(self):
		self.make_bank_account(suffix="linked")
		self.old_values(
			api_login=f"login-{self.prefix}", enabled=1, sync_start_date="2026-02-01", sandbox_mode=1
		)
		self.old_secrets(api_secret_key=f"secret-{self.prefix}", staging_token=f"token-{self.prefix}")

		with self.linked(self.company):
			patch.execute()

		org = self.migrated()
		self.assertIsNotNone(org)
		self.assertEqual(org.api_login, f"login-{self.prefix}")
		self.assertEqual(org.get_password("api_secret_key"), f"secret-{self.prefix}")
		self.assertEqual(org.get_password("staging_token"), f"token-{self.prefix}")
		self.assertEqual(str(org.sync_start_date), "2026-02-01")
		self.assertTrue(org.sandbox_mode)
		self.assertTrue(org.enabled, "a running import must keep running after the upgrade")

	def test_linked_accounts_win_over_the_old_company_field(self):
		"""The old Company field was only a default for linking and could point elsewhere."""
		other = second_company()
		self.make_bank_account(suffix="linked")
		self.old_values(api_login=f"login-{self.prefix}", company=other)

		with self.linked(self.company):
			patch.execute()

		self.assertIsNotNone(self.migrated(self.company))
		self.assertIsNone(self.migrated(other))

	def test_old_company_field_decides_when_nothing_is_linked(self):
		self.old_values(api_login=f"login-{self.prefix}", company=self.company)

		with self.linked():
			patch.execute()

		self.assertIsNotNone(self.migrated())

	def test_nothing_configured_creates_nothing(self):
		with self.linked(self.company):
			patch.execute()
		self.assertIsNone(self.migrated())

	def test_old_values_and_secrets_are_removed(self):
		self.make_bank_account(suffix="linked")
		self.old_values(api_login=f"login-{self.prefix}", enabled=1)
		self.old_secrets(api_secret_key=f"secret-{self.prefix}")

		with self.linked(self.company):
			patch.execute()

		rows = frappe.db.sql(
			"select field from `tabSingles` where doctype=%s and field in %s",
			(SETTINGS, patch.MOVED_FIELDS),
		)
		self.assertEqual(rows, ())
		self.assertIsNone(get_decrypted_password(SETTINGS, SETTINGS, "api_secret_key", raise_exception=False))

	def test_runs_twice_without_harm(self):
		self.make_bank_account(suffix="linked")
		self.old_values(api_login=f"login-{self.prefix}")
		self.old_secrets(api_secret_key=f"secret-{self.prefix}")

		with self.linked(self.company):
			patch.execute()
			patch.execute()

		self.assertEqual(frappe.db.count("Qonto Organization", {"company": self.company}), 1)
		self.assertEqual(self.migrated().get_password("api_secret_key"), f"secret-{self.prefix}")

	def test_ambiguous_companies_are_left_for_a_human(self):
		"""Accounts of two companies on one set of credentials: guessing could leak bank data."""
		other = second_company()
		self.make_bank_account(suffix="mine")
		self.make_bank_account(suffix="theirs", company=other)
		self.old_values(api_login=f"login-{self.prefix}", company=self.company)
		self.old_secrets(api_secret_key=f"secret-{self.prefix}")

		with self.linked(self.company, other):
			patch.execute()

		self.assertIsNone(self.migrated(self.company))
		self.assertIsNone(self.migrated(other))
		self.assertEqual(
			get_decrypted_password(SETTINGS, SETTINGS, "api_secret_key", raise_exception=False),
			f"secret-{self.prefix}",
			"the secret stays where it was until someone sorts this out",
		)


class TestCreateBankIntegrationAccounts(QontoTestCase):
	"""The 0.5 patch gives every bank account the 0.4 sync fed a Bank Integration Account.

	A set `integration_id` alone proves nothing: Plaid writes the same field.
	Only an account the data shows the Qonto sync fed is switched on (review
	point 1). The site may carry real linked accounts of other companies; the
	tests only look at the accounts they create.
	"""

	def old_style_account(self, suffix: str, company=None, last_date=None, integration_id=None):
		"""A bank account as 0.4 left it: Qonto id and cursor in ERPNext's fields."""
		company = company or self.company
		doc = frappe.get_doc(
			{
				"doctype": "Bank Account",
				"account_name": f"Old style {self.prefix}-{suffix}",
				"bank": "Qonto Test Bank",
				"company": company,
				"is_company_account": 0,
				"integration_id": integration_id or str(uuid.uuid4()),
				"last_integration_date": last_date,
			}
		).insert()
		return doc

	def sync_log(self, account, status="Success"):
		"""A run of the 0.4 sync for this account, as it wrote it."""
		frappe.get_doc(
			{
				"doctype": "Qonto Sync Log",
				"bank_account": account.name,
				"company": account.company,
				"run_at": "2026-06-20 03:00:00",
				"status": status,
				"new_transactions": 0,
				"skipped_existing": 0,
				"errors": 0 if status == "Success" else 1,
			}
		).insert(ignore_permissions=True)

	def booked_transaction(self, account, transaction_id):
		"""A Bank Transaction as an import left it; the patch reads only its id."""
		frappe.db.sql(
			"insert into `tabBank Transaction` (name, bank_account, transaction_id, docstatus)"
			" values (%s, %s, %s, 1)",
			(f"QONTO-PATCH-{self.prefix}-{transaction_id[:8]}", account.name, transaction_id),
		)

	def link_of(self, bank_account: str):
		name = frappe.db.get_value(
			"Bank Integration Account", {"bank_account": bank_account, "provider": "Qonto"}
		)
		return frappe.get_doc("Bank Integration Account", name) if name else None

	def reported_switched_off(self, bank_account: str) -> bool:
		return bool(
			frappe.db.exists(
				"Error Log",
				{"method": "Qonto: bank account linked switched off", "error": ["like", f"%{bank_account}%"]},
			)
		)

	def test_takes_over_id_and_cursor(self):
		account = self.old_style_account("take", last_date="2026-06-20")
		self.sync_log(account)

		link_patch.execute()

		link = self.link_of(account.name)
		self.assertIsNotNone(link)
		self.assertEqual(link.external_account_id, account.integration_id)
		self.assertEqual(str(link.last_sync_date), "2026-06-20")
		self.assertTrue(link.active)
		self.assertEqual(
			(link.connection_doctype, link.connection), ("Qonto Organization", self.organization.name)
		)
		self.assertEqual(
			frappe.db.get_value("Bank Account", account.name, "integration_id"),
			account.integration_id,
			"ERPNext's field is left to the operator",
		)
		self.assertFalse(self.reported_switched_off(account.name))

	def test_a_partial_run_is_proof_as_well(self):
		account = self.old_style_account("partial")
		self.sync_log(account, status="Partial")
		link_patch.execute()
		self.assertTrue(self.link_of(account.name).active)

	def test_a_booked_qonto_transaction_is_proof_too(self):
		"""Sync logs are pruned after the retention window; the booked transactions stay."""
		account = self.old_style_account("booked")
		self.booked_transaction(account, str(uuid.uuid4()))
		link_patch.execute()
		self.assertTrue(self.link_of(account.name).active)

	def test_without_proof_the_link_is_created_switched_off(self):
		account = self.old_style_account("unproven", last_date="2026-06-20")

		link_patch.execute()

		link = self.link_of(account.name)
		self.assertIsNotNone(link, "id and cursor are kept for the operator to check")
		self.assertFalse(link.active)
		self.assertEqual(link.external_account_id, account.integration_id)
		self.assertEqual(str(link.last_sync_date), "2026-06-20")
		self.assertTrue(self.reported_switched_off(account.name))
		self.assertNotIn(
			account.name,
			[row.name for row in linked_bank_accounts(self.company)],
			"a switched-off link is not imported",
		)

	def test_a_failed_run_is_no_proof(self):
		"""The 0.4 sync tried every account with an integration_id, Plaid's included, and failed on those."""
		account = self.old_style_account("failed")
		self.sync_log(account, status="Failed")
		link_patch.execute()
		self.assertFalse(self.link_of(account.name).active)

	def test_transactions_of_another_integration_are_no_proof(self):
		account = self.old_style_account("plaidtxn")
		self.booked_transaction(account, f"plaid{self.prefix}txn")
		link_patch.execute()
		self.assertFalse(self.link_of(account.name).active)

	def test_an_id_without_qontos_shape_is_never_switched_on(self):
		"""Plaid's account ids are long alphanumeric strings; Qonto's are UUIDs."""
		account = self.old_style_account("plaid", integration_id=f"plaid{self.prefix}account")
		self.sync_log(account)  # even a log cannot make a Plaid id a Qonto account
		link_patch.execute()
		self.assertFalse(self.link_of(account.name).active)

	def test_runs_twice_without_harm(self):
		account = self.old_style_account("twice")
		link_patch.execute()
		link_patch.execute()
		self.assertEqual(frappe.db.count("Bank Integration Account", {"bank_account": account.name}), 1)

	def test_leaves_accounts_of_a_company_without_organization_alone(self):
		other = second_company()
		frappe.db.delete("Qonto Organization", {"company": other})
		account = self.old_style_account("orphan", company=other)

		link_patch.execute()

		self.assertIsNone(self.link_of(account.name))

	def test_an_id_already_linked_elsewhere_is_reported_not_duplicated(self):
		linked = self.make_bank_account(suffix="held")
		stray = self.old_style_account("stray")
		frappe.db.set_value("Bank Account", stray.name, "integration_id", linked.external_account_id)

		link_patch.execute()

		self.assertIsNone(self.link_of(stray.name))
		self.assertEqual(
			frappe.db.count("Bank Integration Account", {"external_account_id": linked.external_account_id}),
			1,
		)

	def test_second_company_gets_its_own_connection(self):
		other = second_company()
		other_organization = make_organization(other)
		account = self.old_style_account("theirs", company=other)
		self.sync_log(account)

		link_patch.execute()

		link = self.link_of(account.name)
		self.assertEqual(link.connection, other_organization.name)
		self.assertTrue(link.active)
