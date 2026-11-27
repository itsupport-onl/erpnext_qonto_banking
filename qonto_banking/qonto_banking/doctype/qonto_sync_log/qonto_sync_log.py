# Copyright (c) 2026, itsupport.online and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class QontoSyncLog(Document):
	"""One row per sync run of a bank account, written by qonto_banking.sync only.

	The permissions grant no create or write, but Administrator bypasses permissions, also
	over REST and the MCP server. The controller therefore enforces the rule itself: a row
	is created only by the sync (``sync._write_log`` inserts with ``ignore_permissions``)
	and never changed afterwards. Deleting stays with the permissions (System Manager) and
	the daily retention clean-up.
	"""

	def before_insert(self):
		if not self.flags.ignore_permissions:
			frappe.throw(_("Qonto Sync Log entries are written by the sync only."), frappe.PermissionError)

	def validate(self):
		if not self.is_new():
			frappe.throw(_("Qonto Sync Log entries cannot be changed."), frappe.PermissionError)
