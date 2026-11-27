# Copyright (c) 2026, itsupport.online and contributors
# For license information, please see license.txt

"""Site-wide options of the sync.

Everything that belongs to one company -- credentials, sandbox switch, import
start date, the automation switch -- lives in Qonto Organization. What is left
here applies to every organization alike.
"""

import frappe
from frappe import _
from frappe.model.document import Document

DEFAULT_OVERLAP_DAYS = 3
DEFAULT_LOG_RETENTION_DAYS = 90


class QontoSettings(Document):
	def validate(self):
		overlap = self.whole_number("overlap_days")
		self.overlap_days = DEFAULT_OVERLAP_DAYS if overlap is None or overlap < 0 else overlap

		retention = self.whole_number("log_retention_days")
		self.log_retention_days = DEFAULT_LOG_RETENTION_DAYS if not retention or retention < 0 else retention

	def whole_number(self, fieldname: str) -> int | None:
		"""The field as an int; None when empty, a message when it is not a number.

		Frappe casts Int fields only after validate, so a value sent over the
		REST API arrives here as it was typed. Text would otherwise end in a
		TypeError and an HTTP 500 instead of a validation message.
		"""
		value = self.get(fieldname)
		if value is None or (isinstance(value, str) and not value.strip()):
			return None
		try:
			number = float(value)
		except (TypeError, ValueError):
			number = None
		if number is None or not number.is_integer():
			frappe.throw(
				_("{0} must be a whole number of days, not {1}.").format(
					frappe.bold(_(self.meta.get_label(fieldname))), frappe.bold(value)
				),
				title=_("Invalid value"),
			)
		return int(number)


def overlap_days() -> int:
	"""Days re-read before the last successful import (deduplication makes it safe)."""
	value = frappe.db.get_single_value("Qonto Settings", "overlap_days")
	return DEFAULT_OVERLAP_DAYS if value is None else max(int(value), 0)


def log_retention_days() -> int:
	value = frappe.db.get_single_value("Qonto Settings", "log_retention_days")
	return int(value) if value else DEFAULT_LOG_RETENTION_DAYS
