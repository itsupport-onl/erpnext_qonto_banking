"""The app's entry on Frappe's apps screen."""

import frappe


def has_app_permission() -> bool:
	"""Show the Qonto tile only to users who may open a Qonto Organization.

	Everyone else would land on a "not permitted" page.
	"""
	return bool(frappe.has_permission("Qonto Organization", "read"))
