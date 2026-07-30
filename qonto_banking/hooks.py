app_name = "qonto_banking"
app_title = "Qonto Banking"
app_publisher = "itsupport.online"
app_description = "Sync Qonto Business bank transactions into ERPNext Bank Transactions"
app_email = "jan.kube@itsupport.onl"
app_license = "agpl-3.0"

required_apps = ["erpnext"]

# Scheduled tasks
# ---------------
# Enable once sync.py exists (see SPEC.md section 7). Registering a scheduler
# event that points at a missing module makes every scheduler tick fail, so the
# entries stay commented out until Phase 1 lands.
#
# scheduler_events = {
# 	"hourly": ["qonto_banking.sync.scheduled_sync"],
# 	"daily": ["qonto_banking.sync.cleanup_sync_logs"],
# }

# Includes in <head>
# ------------------
# app_include_css = "/assets/qonto_banking/css/qonto_banking.css"
# app_include_js = "/assets/qonto_banking/js/qonto_banking.js"

# Document Events
# ---------------
# doc_events = {}

# Fixtures
# --------
# fixtures = []
