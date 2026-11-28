"""Everything an operator can do must be reachable as a whitelisted method.

ERPNext 16 ships an MCP server that reads and writes documents and calls
whitelisted document methods over the REST API, as the user the API key
belongs to. These tests walk that path for every action of Qonto Organization
as an Accounts Manager -- not Administrator, who is allowed everything and
would hide a missing permission.
"""

from contextlib import contextmanager
from unittest.mock import patch

import frappe
from frappe.utils.password import remove_encrypted_password

from qonto_banking.api.client import QontoClient
from qonto_banking.qonto_banking.doctype.qonto_organization.qonto_organization import QontoOrganization
from qonto_banking.tests.fixtures import FakeClient, QontoTestCase

ACCOUNTS_MANAGER = "qonto-accounts-manager@example.com"

# Every action of the DocType with the HTTP method a client has to use for it.
# A new action belongs here, or an MCP client cannot reach it.
ACTIONS = {"status": "GET", "test_connection": "GET", "link_bank_accounts": "POST", "sync_now": "POST"}

# What the REST v2 document-method endpoint checks per HTTP method.
PERMISSION_FOR_HTTP_METHOD = {"GET": "read", "POST": "write"}

READER_ROLE = "Qonto Test Reader"
READER = "qonto-reader@example.com"

# Valid IBAN - ERPNext checks the checksum.
IBAN = "NL91ABNA0417164300"


def accounts_manager() -> str:
	if not frappe.db.exists("User", ACCOUNTS_MANAGER):
		frappe.get_doc(
			{
				"doctype": "User",
				"email": ACCOUNTS_MANAGER,
				"first_name": "Qonto Accounts Manager",
				"send_welcome_email": 0,
				"roles": [{"role": "Accounts Manager"}],
			}
		).insert(ignore_permissions=True)
	return ACCOUNTS_MANAGER


@contextmanager
def as_user(user: str):
	previous = frappe.session.user
	frappe.set_user(user)
	try:
		yield
	finally:
		frappe.set_user(previous)


def api_call(name: str, method: str, http_method: str):
	"""What the REST v2 document-method endpoint does, minus HTTP.

	frappe.api.v2.execute_doc_method loads the document, checks that the
	method is whitelisted and allows the HTTP method, checks read (GET) or
	write (POST) permission and runs the method. The MCP server sits on top
	of exactly this.
	"""
	doc = frappe.get_doc("Qonto Organization", name)
	doc.is_whitelisted(method)
	fn = getattr(QontoOrganization, method)
	if http_method not in frappe.allowed_http_methods_for_whitelisted_func[fn]:
		# frappe.handler.is_valid_http_method, which reads the method off the request.
		raise frappe.PermissionError(f"{method} does not allow {http_method}")
	doc.check_permission(PERMISSION_FOR_HTTP_METHOD[http_method])
	return doc.run_method(method)


def reader() -> str:
	"""A user who may read Qonto Organizations and nothing else."""
	if not frappe.db.exists("Role", READER_ROLE):
		frappe.get_doc({"doctype": "Role", "role_name": READER_ROLE}).insert(ignore_permissions=True)
	if not frappe.db.exists("Custom DocPerm", {"parent": "Qonto Organization", "role": READER_ROLE}):
		frappe.permissions.add_permission("Qonto Organization", READER_ROLE, 0, ptype="read")
	if not frappe.db.exists("User", READER):
		frappe.get_doc(
			{
				"doctype": "User",
				"email": READER,
				"first_name": "Qonto Reader",
				"send_welcome_email": 0,
				"roles": [{"role": READER_ROLE}],
			}
		).insert(ignore_permissions=True)
	frappe.clear_cache(user=READER)
	return READER


class TestActionsAsAccountsManager(QontoTestCase):
	def setUp(self):
		super().setUp()
		self.user = accounts_manager()

	def test_every_action_is_whitelisted(self):
		for method in ACTIONS:
			with self.subTest(method=method):
				self.assertIn(getattr(QontoOrganization, method), frappe.whitelisted, method)

	def test_no_action_is_missing_from_this_list(self):
		"""A whitelisted method nobody wrote a test for would be an untested MCP surface."""
		whitelisted = {
			name
			for name, attr in vars(QontoOrganization).items()
			if callable(attr) and attr in frappe.whitelisted
		}
		self.assertEqual(whitelisted, set(ACTIONS))

	def test_status_reads_without_guessing(self):
		account = self.make_bank_account()
		with as_user(self.user):
			result = api_call(self.organization.name, "status", ACTIONS["status"])

		self.assertEqual(result["company"], self.company)
		self.assertTrue(result["enabled"])
		self.assertIn(account.name, [row["bank_account"] for row in result["bank_accounts"]])
		self.assertTrue(
			all(row["complete"] for row in result["bank_accounts"] if row["bank_account"] == account.name)
		)
		for key in ("credentials_present", "last_sync", "setup_problems", "last_log_rows", "failed_log_rows"):
			self.assertIn(key, result)
		self.assertNotIn("api_secret_key", str(result))

	def test_status_names_setup_problems_in_plain_text(self):
		remove_encrypted_password("Qonto Organization", self.organization.name, "api_secret_key")
		self.make_bank_account(suffix="bare", with_gl_account=False)
		with as_user(self.user):
			problems = api_call(self.organization.name, "status", ACTIONS["status"])["setup_problems"]

		self.assertTrue(any("secret key" in p for p in problems), problems)
		self.assertTrue(any(f"{self.prefix}-bare" in p for p in problems), problems)
		self.assertFalse(any("<" in p for p in problems), "no HTML in an API answer")

	def test_test_connection_answers_with_a_message(self):
		client = FakeClient(
			organization={"organization": {"name": "ACME SAS", "bank_accounts": [{"id": "a"}]}}
		)
		with as_user(self.user), patch.object(QontoClient, "from_organization", side_effect=client.factory()):
			result = api_call(self.organization.name, "test_connection", ACTIONS["test_connection"])

		self.assertEqual(result["organization"], "ACME SAS")
		self.assertIn("ACME SAS", result["message"])
		self.assertEqual(client.built_for, [self.organization.name])

	def test_link_bank_accounts_creates_as_accounts_manager(self):
		"""Includes the Bank record, which ERPNext reserves for System Manager."""
		frappe.delete_doc("Bank", "Qonto", force=True, ignore_permissions=True)
		qonto_account = {
			"id": f"{self.prefix}-mcp",
			"name": f"MCP {self.prefix}",
			"iban": IBAN,
			"currency": "EUR",
		}
		client = FakeClient(organization={"organization": {"name": "ACME", "bank_accounts": [qonto_account]}})

		with as_user(self.user), patch.object(QontoClient, "from_organization", side_effect=client.factory()):
			result = api_call(self.organization.name, "link_bank_accounts", ACTIONS["link_bank_accounts"])

		self.assertEqual(len(result["created"]), 1)
		self.assertIn("1 created", result["message"])
		doc = frappe.get_doc("Bank Account", result["created"][0]["name"])
		self.assertEqual(doc.company, self.company)
		self.assertEqual(doc.owner, self.user)

	def test_sync_now_queues_the_companys_complete_accounts(self):
		complete = self.make_bank_account(suffix="ok")
		incomplete = self.make_bank_account(suffix="bare", with_gl_account=False)

		with as_user(self.user), patch("qonto_banking.sync.frappe.enqueue") as enqueue:
			with patch("qonto_banking.sync.is_job_enqueued", return_value=False):
				result = api_call(self.organization.name, "sync_now", ACTIONS["sync_now"])

		self.assertIn(complete.name, result["enqueued"])
		self.assertIn(incomplete.name, result["incomplete"])
		self.assertIn("queued", result["message"])
		enqueued = [call.kwargs["bank_account"] for call in enqueue.call_args_list]
		self.assertIn(complete.name, enqueued)
		self.assertNotIn(incomplete.name, enqueued)

	def test_sync_now_reports_a_running_import(self):
		account = self.make_bank_account(suffix="busy")
		with as_user(self.user), patch("qonto_banking.sync.frappe.enqueue") as enqueue:
			with patch("qonto_banking.sync.is_job_enqueued", return_value=True):
				result = api_call(self.organization.name, "sync_now", ACTIONS["sync_now"])

		self.assertIn(account.name, result["running"])
		enqueue.assert_not_called()

	def test_credentials_can_be_set_over_the_document_api(self):
		"""What `update_document` does: write the Password field, never read it back."""
		secret = f"secret-{self.prefix}"
		with as_user(self.user):
			doc = frappe.get_doc("Qonto Organization", self.organization.name)
			doc.check_permission("write")
			doc.api_login = f"login-{self.prefix}"
			doc.api_secret_key = secret
			doc.save()

		reloaded = frappe.get_doc("Qonto Organization", self.organization.name)
		self.assertEqual(reloaded.get_password("api_secret_key"), secret)
		self.assertEqual(reloaded.as_dict()["api_secret_key"], "*" * len(secret), "masked in the document")

	def test_a_user_without_the_role_is_refused(self):
		if not frappe.db.exists("User", "qonto-nobody@example.com"):
			frappe.get_doc(
				{
					"doctype": "User",
					"email": "qonto-nobody@example.com",
					"first_name": "Nobody",
					"send_welcome_email": 0,
				}
			).insert(ignore_permissions=True)

		for method, http_method in ACTIONS.items():
			with self.subTest(method=method), as_user("qonto-nobody@example.com"):
				with self.assertRaises(frappe.PermissionError):
					api_call(self.organization.name, method, http_method)


class TestWritingActionsNeedWritePermission(QontoTestCase):
	"""A user who may only read an organization must not start jobs or change bank accounts.

	REST v2 derives the permission from the HTTP method, so a GET passes with
	read permission; the classic document-method endpoint checks read only.
	Both paths end in the method, so the method has to insist on write itself.
	"""

	def setUp(self):
		super().setUp()
		self.reader = reader()
		self.manager = accounts_manager()

	def test_writing_actions_refuse_get(self):
		"""Even an Accounts Manager cannot start them with a GET."""
		for method in ("sync_now", "link_bank_accounts"):
			with self.subTest(method=method), as_user(self.manager):
				with patch("qonto_banking.sync.frappe.enqueue") as enqueue:
					with self.assertRaises(frappe.PermissionError):
						api_call(self.organization.name, method, "GET")
				enqueue.assert_not_called()

	def test_reader_can_read_status_but_not_import(self):
		self.make_bank_account(suffix="ro")
		with as_user(self.reader):
			result = api_call(self.organization.name, "status", "GET")
			self.assertEqual(result["company"], self.company)

			# The classic endpoint (frappe.handler.run_doc_method) checks read
			# permission, then runs the method: the method has to refuse.
			doc = frappe.get_doc("Qonto Organization", self.organization.name)
			with patch("qonto_banking.sync.frappe.enqueue") as enqueue:
				with self.assertRaises(frappe.PermissionError):
					doc.sync_now()
			enqueue.assert_not_called()

	def test_reader_cannot_link_bank_accounts(self):
		client = FakeClient(
			organization={
				"organization": {"name": "ACME", "bank_accounts": [{"id": f"{self.prefix}-ro", "iban": IBAN}]}
			}
		)
		with (
			as_user(self.reader),
			patch.object(QontoClient, "from_organization", side_effect=client.factory()),
		):
			doc = frappe.get_doc("Qonto Organization", self.organization.name)
			with self.assertRaises(frappe.PermissionError):
				doc.link_bank_accounts()

		self.assertEqual(client.built_for, [], "refused before Qonto is even asked")
		self.assertFalse(
			frappe.db.exists("Bank Integration Account", {"external_account_id": f"{self.prefix}-ro"})
		)
