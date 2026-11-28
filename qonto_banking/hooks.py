app_name = "qonto_banking"
app_title = "Qonto Banking"
app_publisher = "itsupport.online"
app_description = "Sync Qonto Business bank transactions into ERPNext Bank Transactions"
app_email = "tickets@itsupport.onl"
app_license = "agpl-3.0"
# Shown on the desk home, in the app switcher and wherever Frappe needs a mark for the app
app_logo_url = "/assets/qonto_banking/images/logo.svg"

required_apps = ["erpnext"]

# Apps screen
# -----------
# Frappe 16 opens on the apps screen and lists only apps that declare this hook;
# the shipped Desktop Icon shows up only in the retiring "Desktop Icons" mode.
# Frappe 15 reads the same hook for its app switcher. The route is the list of
# Qonto Organizations: Frappe 16 forwards /app/... to /desk/..., and Frappe 15
# leads an /app/ route that is no workspace to the app's own workspace.
add_to_apps_screen = [
	{
		"name": app_name,
		"logo": app_logo_url,
		"title": app_title,
		"route": "/app/qonto-organization",
		"has_permission": "qonto_banking.apps.has_app_permission",
	}
]

# Testing
# -------
# Frappe runs before_tests hooks only for the app under test, so ERPNext's own
# hook does not fire for us. Without it the test runner cannot build test records
# for our DocTypes: they link to Company and Bank Account, and creating those
# pulls in ERPNext master data (warehouse types, default company) that a plain
# install-app does not create.
#
# This used to point at erpnext.setup.utils.before_tests directly. ERPNext v16
# removed that function, so the indirection is what keeps one code base running
# on both versions -- see qonto_banking/tests/bootstrap.py.
before_tests = "qonto_banking.tests.bootstrap.before_tests"

# Scheduled tasks
# ---------------
# scheduled_sync only runs Qonto Organizations whose "Import transactions
# automatically" switch is on, so installing the app does not start fetching
# anything by itself.
scheduler_events = {
	"hourly": ["qonto_banking.sync.scheduled_sync"],
	"daily": ["qonto_banking.sync.cleanup_sync_logs"],
}

# Includes in <head>
# ------------------
# app_include_css = "/assets/qonto_banking/css/qonto_banking.css"
# app_include_js = "/assets/qonto_banking/js/qonto_banking.js"

# Document Events
# ---------------
doc_events = {
	"Bank Account": {
		# No second feed through ERPNext's own integration_id while a Bank
		# Integration Account actively imports into the account.
		"validate": (
			"qonto_banking.qonto_banking.doctype.bank_integration_account.bank_integration_account"
			".validate_bank_account"
		),
	},
}

# Fixtures
# --------
# fixtures = []
