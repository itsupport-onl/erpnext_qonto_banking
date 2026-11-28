from unittest.mock import patch

import frappe

from qonto_banking.api.client import QontoClient
from qonto_banking.qonto_banking.doctype.qonto_organization.qonto_organization import QontoOrganization
from qonto_banking.tests.fixtures import FakeClient, QontoTestCase, make_organization, second_company

# Valid IBANs - ERPNext checks the checksum.
IBAN_A = "DE89370400440532013000"
IBAN_B = "FR1420041010050500013M02606"
IBAN_C = "GB82WEST12345698765432"


def organization(*bank_accounts, name="ACME SAS") -> dict:
	return {"organization": {"name": name, "bank_accounts": list(bank_accounts)}}


class TestOneOrganizationPerCompany(QontoTestCase):
	def test_company_is_the_name(self):
		self.assertEqual(self.organization.name, self.company)

	def test_second_organization_for_the_same_company_is_refused(self):
		with self.assertRaises(frappe.DuplicateEntryError):
			frappe.get_doc({"doctype": "Qonto Organization", "company": self.company}).insert()

	def test_secret_is_read_through_get_password(self):
		"""The secret must round-trip through the encrypted store, never through the row."""
		secret = f"secret-{self.prefix}"
		doc = frappe.get_doc("Qonto Organization", self.organization.name)
		doc.api_secret_key = secret
		doc.save()

		self.assertEqual(
			frappe.get_doc("Qonto Organization", doc.name).get_password("api_secret_key"), secret
		)
		stored = frappe.db.get_value("Qonto Organization", doc.name, "api_secret_key")
		self.assertNotEqual(stored, secret, "a Password field must not store the plain value")

	def test_company_cannot_be_changed(self):
		"""Frappe would put the old company back silently; the user must hear about it."""
		doc = frappe.get_doc("Qonto Organization", self.organization.name)
		doc.company = second_company()
		with self.assertRaises(frappe.CannotChangeConstantError):
			doc.save()

		self.assertEqual(
			frappe.db.get_value("Qonto Organization", self.organization.name, "company"), self.company
		)

	def test_company_cannot_be_changed_over_the_rest_api(self):
		"""PATCH /api/v2/document/Qonto Organization/<name>, as an MCP client sends it."""
		from frappe.api import v2

		previous = frappe.local.form_dict
		frappe.local.form_dict = frappe._dict(company=second_company())
		try:
			with self.assertRaises(frappe.CannotChangeConstantError):
				v2.update_doc("Qonto Organization", self.organization.name)
		finally:
			frappe.local.form_dict = previous

	def test_saving_with_the_same_company_still_works(self):
		doc = frappe.get_doc("Qonto Organization", self.organization.name)
		doc.api_login = f"login-{self.prefix}"
		doc.save()
		self.assertEqual(doc.company, self.company)

	def test_unreadable_start_date_is_a_validation_message(self):
		"""Not a database error and an HTTP 500."""
		for value in ("not-a-date", "2026-13-45"):
			with self.subTest(value=value):
				doc = frappe.get_doc("Qonto Organization", self.organization.name)
				doc.sync_start_date = value
				with self.assertRaises(frappe.ValidationError):
					doc.save()

	def test_start_date_as_text_is_stored_as_a_date(self):
		doc = frappe.get_doc("Qonto Organization", self.organization.name)
		doc.sync_start_date = "2026-02-01"
		doc.save()
		self.assertEqual(
			str(frappe.db.get_value("Qonto Organization", doc.name, "sync_start_date")), "2026-02-01"
		)


class TestEnableGuard(QontoTestCase):
	"""Importing may only be armed once every linked account of the company can be booked.

	The guard must never block the save. Linking reads the secret through
	get_password() and therefore needs a stored document, so an organization
	that cannot be saved is an organization that can never be completed.
	"""

	def doc(self):
		return frappe.get_doc("Qonto Organization", self.organization.name)

	def with_linked(self, *accounts):
		"""Pretend these are the linked accounts of the company.

		Patching beats deleting: a test must never touch bank accounts that
		belong to a real setup on the same site.
		"""
		return patch.object(QontoOrganization, "linked_accounts", lambda self: list(accounts))

	def test_credentials_save_even_though_importing_stays_off(self):
		doc = self.doc()
		doc.enabled = 1
		doc.api_login = f"login-{self.prefix}"

		with self.with_linked():
			doc.save()

		self.assertEqual(
			frappe.db.get_value("Qonto Organization", doc.name, "api_login"), f"login-{self.prefix}"
		)
		self.assertFalse(frappe.db.get_value("Qonto Organization", doc.name, "enabled"))

	def test_reason_names_the_missing_link_step_and_the_company(self):
		with self.with_linked():
			reason = self.doc().why_not_ready()
		self.assertIn("Link Bank Accounts", reason)
		self.assertIn(self.company, reason)

	def test_stays_off_while_an_account_has_no_ledger_account(self):
		incomplete = frappe._dict(name=f"Qonto {self.prefix} - Qonto", account=None)

		doc = self.doc()
		doc.enabled = 1
		with self.with_linked(incomplete):
			doc.save()
			reason = doc.why_not_ready()

		self.assertFalse(frappe.db.get_value("Qonto Organization", doc.name, "enabled"))
		self.assertIn(incomplete.name, reason)

	def test_allows_when_every_account_is_complete(self):
		complete = frappe._dict(name=f"Qonto {self.prefix} - Qonto", account=self.gl_account)

		doc = self.doc()
		doc.enabled = 1
		with self.with_linked(complete):
			doc.save()

		self.assertTrue(frappe.db.get_value("Qonto Organization", doc.name, "enabled"))

	def test_switching_off_is_always_allowed(self):
		"""You must be able to stop the import even while things are broken."""
		incomplete = frappe._dict(name=f"Qonto {self.prefix} - Qonto", account=None)

		doc = self.doc()
		doc.enabled = 0
		with self.with_linked(incomplete):
			doc.save()

		self.assertFalse(frappe.db.get_value("Qonto Organization", doc.name, "enabled"))

	def test_only_the_companys_own_accounts_count(self):
		"""An incomplete account of another company must not hold this one back."""
		other = second_company()
		make_organization(other)
		self.make_bank_account(suffix="theirs", with_gl_account=False, company=other)
		self.make_bank_account(suffix="mine")

		doc = self.doc()
		doc.enabled = 1
		doc.save()

		self.assertTrue(frappe.db.get_value("Qonto Organization", doc.name, "enabled"))


class TestTestConnection(QontoTestCase):
	def connect(self, *accounts) -> dict:
		client = FakeClient(organization=organization(*accounts))
		with patch.object(QontoClient, "from_organization", side_effect=client.factory()):
			result = frappe.get_doc("Qonto Organization", self.organization.name).test_connection()
		self.assertEqual(client.built_for, [self.organization.name])
		return result

	def test_reports_organization_and_account_count(self):
		result = self.connect({"id": "a"}, {"id": "b"})

		self.assertEqual(result["organization"], "ACME SAS")
		self.assertEqual(result["accounts"], 2)
		self.assertEqual(result["warnings"], [])

	def test_warns_when_the_ledger_currency_differs(self):
		"""The trap that makes every transaction fail to import."""
		account = self.make_bank_account(suffix="usd")  # ledger account is EUR

		result = self.connect({"id": account.external_account_id, "currency": "USD"})

		self.assertEqual(len(result["warnings"]), 1)
		self.assertIn(account.name, result["warnings"][0])
		self.assertIn("USD", result["warnings"][0])
		self.assertIn("EUR", result["warnings"][0])

	def test_no_warning_when_the_currencies_match(self):
		account = self.make_bank_account(suffix="eur")
		result = self.connect({"id": account.external_account_id, "currency": "EUR"})
		self.assertEqual(result["warnings"], [])

	def test_no_warning_while_the_account_has_no_ledger_account(self):
		"""Nothing to compare yet - the missing account guard covers that case."""
		account = self.make_bank_account(suffix="bare", with_gl_account=False)
		result = self.connect({"id": account.external_account_id, "currency": "USD"})
		self.assertEqual(result["warnings"], [])


class TestLinkBankAccounts(QontoTestCase):
	def qonto_link(self, bank_account: str):
		name = frappe.db.get_value(
			"Bank Integration Account", {"bank_account": bank_account, "provider": "Qonto"}
		)
		return frappe.get_doc("Bank Integration Account", name) if name else None

	def link(self, *qonto_accounts, organization_name=None) -> dict:
		client = FakeClient(organization=organization(*qonto_accounts))
		with patch.object(QontoClient, "from_organization", side_effect=client.factory()):
			doc = frappe.get_doc("Qonto Organization", organization_name or self.organization.name)
			result = doc.link_bank_accounts()
		self.assertEqual(client.built_for, [doc.name])
		return result

	def test_creates_a_missing_account_for_the_organizations_company(self):
		integration_id = f"{self.prefix}-new"
		result = self.link(
			{"id": integration_id, "name": f"Main {self.prefix}", "iban": IBAN_A, "currency": "EUR"}
		)

		self.assertEqual(len(result["created"]), 1)
		self.assertEqual(result["created"][0]["currency"], "EUR", "the form shows it while linking")

		doc = frappe.get_doc("Bank Account", result["created"][0]["name"])
		self.assertEqual(doc.company, self.company)
		self.assertFalse(doc.integration_id, "ERPNext's shared field is left alone")
		link = self.qonto_link(doc.name)
		self.assertEqual(link.external_account_id, integration_id)
		self.assertEqual(
			(link.connection_doctype, link.connection), ("Qonto Organization", self.organization.name)
		)
		self.assertTrue(link.active)
		self.assertEqual(doc.iban, IBAN_A)
		self.assertEqual(doc.bank, "Qonto")
		self.assertFalse(doc.is_company_account, "ERPNext would require a ledger account")
		self.assertFalse(doc.account)

	def test_matches_an_existing_account_of_the_same_company_by_iban(self):
		existing = frappe.get_doc(
			{
				"doctype": "Bank Account",
				"account_name": f"House bank {self.prefix}",
				"bank": "Qonto Test Bank",
				"company": self.company,
				"iban": IBAN_B,
				"is_company_account": 0,
			}
		).insert()

		result = self.link({"id": f"{self.prefix}-iban", "name": "ignored", "iban": IBAN_B})

		self.assertEqual([entry["name"] for entry in result["linked"]], [existing.name])
		self.assertEqual(self.qonto_link(existing.name).external_account_id, f"{self.prefix}-iban")
		self.assertFalse(frappe.db.get_value("Bank Account", existing.name, "integration_id"))

	def test_does_not_take_over_an_account_another_provider_imports_into(self):
		"""Per bank account only one source imports transactions."""
		fed = frappe.get_doc(
			{
				"doctype": "Bank Account",
				"account_name": f"Other feed {self.prefix}",
				"bank": "Qonto Test Bank",
				"company": self.company,
				"iban": IBAN_B,
				"is_company_account": 0,
			}
		).insert()
		frappe.get_doc(
			{
				"doctype": "Bank Integration Account",
				"bank_account": fed.name,
				"provider": "Other Bank",
				"external_account_id": f"other-{self.prefix}",
				"active": 1,
			}
		).insert()

		with self.assertRaises(frappe.ValidationError) as ctx:
			self.link({"id": f"{self.prefix}-second", "name": "Qonto main", "iban": IBAN_B})

		self.assertIn("Other Bank", str(ctx.exception))
		self.assertIsNone(self.qonto_link(fed.name))

	def test_a_switched_off_link_counts_as_existing(self):
		account = self.make_bank_account(suffix="paused")
		frappe.db.set_value("Bank Integration Account", account.integration, "active", 0)

		result = self.link({"id": account.external_account_id, "name": "Paused", "iban": IBAN_A})

		self.assertEqual([entry["name"] for entry in result["existing"]], [account.name])
		self.assertEqual(result["created"], [])
		self.assertEqual(frappe.db.count("Bank Integration Account", {"bank_account": account.name}), 1)

	def test_does_not_take_over_an_account_of_another_integration(self):
		"""Review finding 2: `integration_id` is ERPNext's field, Plaid uses it too."""
		plaid = frappe.get_doc(
			{
				"doctype": "Bank Account",
				"account_name": f"Plaid bank {self.prefix}",
				"bank": "Qonto Test Bank",
				"company": self.company,
				"iban": IBAN_B,
				"integration_id": f"plaid-{self.prefix}",
				"is_company_account": 0,
			}
		).insert()

		with self.assertRaises(frappe.ValidationError) as ctx:
			self.link({"id": f"{self.prefix}-steal", "name": "Qonto main", "iban": IBAN_B})

		self.assertIn(plaid.name, str(ctx.exception))
		self.assertEqual(
			frappe.db.get_value("Bank Account", plaid.name, "integration_id"), f"plaid-{self.prefix}"
		)
		self.assertIsNone(self.qonto_link(plaid.name))

	def test_does_not_match_another_companys_account_by_iban(self):
		other = second_company()
		theirs = frappe.get_doc(
			{
				"doctype": "Bank Account",
				"account_name": f"Their bank {self.prefix}",
				"bank": "Qonto Test Bank",
				"company": other,
				"iban": IBAN_C,
				"is_company_account": 0,
			}
		).insert()

		result = self.link({"id": f"{self.prefix}-xiban", "name": f"Mine {self.prefix}", "iban": IBAN_C})

		self.assertEqual(result["linked"], [])
		self.assertEqual(len(result["created"]), 1)
		self.assertEqual(
			frappe.db.get_value("Bank Account", result["created"][0]["name"], "company"), self.company
		)
		self.assertIsNone(self.qonto_link(theirs.name))

	def test_recognises_an_already_linked_account(self):
		account = self.make_bank_account(suffix="known")
		result = self.link({"id": account.external_account_id, "name": "whatever"})

		self.assertEqual([entry["name"] for entry in result["existing"]], [account.name])
		self.assertEqual(result["created"], [])

	def test_refuses_a_qonto_account_linked_to_another_company(self):
		"""One Qonto account feeding two sets of books would double every transaction."""
		other = second_company()
		other_organization = make_organization(other)
		theirs = self.make_bank_account(suffix="shared", company=other)

		with self.assertRaises(frappe.ValidationError) as ctx:
			self.link({"id": theirs.external_account_id, "name": "Shared"})

		self.assertIn(theirs.name, str(ctx.exception))
		self.assertIn(other, str(ctx.exception))

		# The other way round it is simply the existing account.
		result = self.link(
			{"id": theirs.external_account_id, "name": "Shared"}, organization_name=other_organization.name
		)
		self.assertEqual([entry["name"] for entry in result["existing"]], [theirs.name])

	def test_creates_the_qonto_bank_once(self):
		self.link({"id": f"{self.prefix}-b1", "name": f"One {self.prefix}"})
		self.link({"id": f"{self.prefix}-b2", "name": f"Two {self.prefix}"})

		self.assertEqual(frappe.db.count("Bank", {"name": "Qonto"}), 1)

	def test_two_accounts_with_the_same_name_stay_addressable(self):
		result = self.link(
			{"id": f"{self.prefix}-x1", "name": f"Same {self.prefix}"},
			{"id": f"{self.prefix}-x2", "name": f"Same {self.prefix}"},
		)

		names = [entry["name"] for entry in result["created"]]
		self.assertEqual(len(names), 2)
		self.assertEqual(len(set(names)), 2)
