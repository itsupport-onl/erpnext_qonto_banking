# Copyright (c) 2026, itsupport.online and contributors
# For license information, please see license.txt

"""Site-wide options of the sync.

Everything that belongs to one company -- credentials, sandbox switch, import
start date, the automation switch -- lives in Qonto Organization. What is left
here applies to every organization alike.
"""

import frappe
from frappe.model.document import Document

DEFAULT_OVERLAP_DAYS = 3
DEFAULT_LOG_RETENTION_DAYS = 90


class QontoSettings(Document):
	def validate(self):
		if self.overlap_days is None or self.overlap_days < 0:
			self.overlap_days = DEFAULT_OVERLAP_DAYS
		if not self.log_retention_days or self.log_retention_days < 0:
			self.log_retention_days = DEFAULT_LOG_RETENTION_DAYS


def overlap_days() -> int:
	"""Days re-read before the last successful import (deduplication makes it safe)."""
	value = frappe.db.get_single_value("Qonto Settings", "overlap_days")
	return DEFAULT_OVERLAP_DAYS if value is None else max(int(value), 0)


def log_retention_days() -> int:
	value = frappe.db.get_single_value("Qonto Settings", "log_retention_days")
	return int(value) if value else DEFAULT_LOG_RETENTION_DAYS
