import frappe

from qonto_banking.tests.compat import BaseTestCase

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
