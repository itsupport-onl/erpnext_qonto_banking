"""The 0.4 patch moves the single set of credentials into a Qonto Organization.

Existing installations ran with one Qonto account in Qonto Settings. After the
upgrade the sync must carry on for the same company, with the same secret,
without anybody re-entering anything -- and the secret must be gone from the
old place.
"""

from unittest.mock import patch as mock_patch

import frappe
from frappe.utils.password import get_decrypted_password, set_encrypted_password

from qonto_banking.patches.v0_4 import move_credentials_to_qonto_organization as patch
from qonto_banking.patches.v0_5 import create_bank_integration_accounts as link_patch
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

	The site may carry real linked accounts of other companies; the tests only
	look at the accounts they create.
	"""

	def old_style_account(self, suffix: str, company=None, last_date=None):
		"""A bank account as 0.4 left it: Qonto id and cursor in ERPNext's fields."""
		company = company or self.company
		doc = frappe.get_doc(
			{
				"doctype": "Bank Account",
				"account_name": f"Old style {self.prefix}-{suffix}",
				"bank": "Qonto Test Bank",
				"company": company,
				"is_company_account": 0,
				"integration_id": f"{self.prefix}-{suffix}",
				"last_integration_date": last_date,
			}
		).insert()
		return doc

	def link_of(self, bank_account: str):
		name = frappe.db.get_value(
			"Bank Integration Account", {"bank_account": bank_account, "provider": "Qonto"}
		)
		return frappe.get_doc("Bank Integration Account", name) if name else None

	def test_takes_over_id_and_cursor(self):
		account = self.old_style_account("take", last_date="2026-06-20")

		link_patch.execute()

		link = self.link_of(account.name)
		self.assertIsNotNone(link)
		self.assertEqual(link.external_account_id, f"{self.prefix}-take")
		self.assertEqual(str(link.last_sync_date), "2026-06-20")
		self.assertTrue(link.active)
		self.assertEqual(
			(link.connection_doctype, link.connection), ("Qonto Organization", self.organization.name)
		)
		self.assertEqual(
			frappe.db.get_value("Bank Account", account.name, "integration_id"),
			f"{self.prefix}-take",
			"ERPNext's field is left to the operator",
		)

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

		link_patch.execute()

		self.assertEqual(self.link_of(account.name).connection, other_organization.name)
