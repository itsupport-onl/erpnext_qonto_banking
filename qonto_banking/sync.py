"""Import Qonto transactions into ERPNext Bank Transactions.

This module creates Bank Transaction records and nothing else. It posts no
journal entries, matches nothing and moves no money -- reconciliation stays in
ERPNext's Bank Reconciliation Tool where a human can see every decision.

Credentials are per company: a Bank Account is synced with the Qonto
Organization of its own company, never with another one's.
"""

import hashlib
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any

import frappe
from filelock import FileLock, Timeout
from frappe import _
from frappe.utils import add_days, convert_utc_to_system_timezone, get_site_path, getdate, now_datetime, today
from frappe.utils.background_jobs import is_job_enqueued

from qonto_banking.api.client import QontoApiError, QontoClient
from qonto_banking.qonto_banking.doctype.bank_integration_account.bank_integration_account import (
	owned_by_another_integration,
)
from qonto_banking.qonto_banking.doctype.qonto_organization.qonto_organization import (
	linked_bank_accounts,
	organization_for_company,
	qonto_link,
)
from qonto_banking.qonto_banking.doctype.qonto_settings.qonto_settings import (
	log_retention_days,
	overlap_days,
)

MAX_LOGGED_ERRORS = 5
DETAILS_MAX_CHARS = 1000
TRANSACTION_TYPE_MAX_CHARS = 50

# Qonto puts the counterparty IBAN into a type-specific sub-object and does not
# use the same key everywhere, so look under all the names we know about.
IBAN_SUB_OBJECTS = ("transfer", "income")
IBAN_KEYS = ("counterparty_account_number", "counterparty_iban", "iban")


# --------------------------------------------------------------------------
# Entry points
# --------------------------------------------------------------------------


def scheduled_sync() -> None:
	"""Hourly scheduler hook. Only organizations with the automation switched on run."""
	for organization in get_organizations(enabled_only=True):
		enqueue_company(organization.company)


def enqueue_company(company: str) -> dict:
	"""Queue one background job per complete bank account of the company.

	Shared by the scheduler and the "Sync now" action, so both behave the
	same: an account without a ledger account gets a Failed log entry instead
	of a job, and an account whose job is still running is left alone.
	"""
	result = {"enqueued": [], "running": [], "incomplete": []}
	for account in linked_bank_accounts(company):
		if not account.account:
			_log_missing_gl_account(account)
			result["incomplete"].append(account.name)
			continue

		job_id = _job_id(account.name)
		if is_job_enqueued(job_id):
			# A previous run is still going. Skipping is safe: the next tick
			# picks the account up again.
			result["running"].append(account.name)
			continue

		frappe.enqueue(
			"qonto_banking.sync.sync_bank_account",
			queue="long",
			job_id=job_id,
			bank_account=account.name,
		)
		result["enqueued"].append(account.name)
	return result


def is_sync_running(bank_account: str) -> bool:
	return is_job_enqueued(_job_id(bank_account))


def sync_all(company: str | None = None) -> list[dict]:
	"""Synchronous run for `bench execute`, used for manual testing.

	Deliberately ignores the automation switch: you must be able to try a
	fresh setup before handing it to the scheduler. Pass a company to run only
	that company's accounts.
	"""
	results = []
	for organization in get_organizations(company=company):
		for account in linked_bank_accounts(organization.company):
			if not account.account:
				results.append(_log_missing_gl_account(account))
				continue
			results.append(sync_bank_account(account.name))
	return results


def get_organizations(enabled_only: bool = False, company: str | None = None) -> list[Any]:
	filters: dict[str, Any] = {}
	if enabled_only:
		filters["enabled"] = 1
	if company:
		filters["company"] = company
	return frappe.get_all(
		"Qonto Organization",
		filters=filters,
		fields=["name", "company", "enabled", "sync_start_date"],
		order_by="company",
	)


def get_linked_bank_accounts(company: str | None = None) -> list[Any]:
	"""Bank Accounts with an active Qonto Bank Integration Account, optionally of one company."""
	return linked_bank_accounts(company)


def sync_bank_account(bank_account: str) -> dict:
	"""Import one bank account with its company's credentials.

	Writes a Qonto Sync Log entry for every run. The one exception is a run
	that finds another import of the same account still going: it does nothing
	and reports `Skipped`, because two imports reading the same window at the
	same time could both pass the duplicate check before either has committed
	and book one Qonto transaction twice. The queue check in `enqueue_company`
	cannot see a synchronous `sync_all`, so the lock sits here, where every
	entry point ends up.
	"""
	try:
		with import_lock(bank_account):
			result = _sync_bank_account(bank_account)
			if not frappe.flags.in_test:
				# The lock is only worth something if what it protected is
				# visible before it is released: a run that comes right
				# after must see the committed Bank Transactions in its
				# duplicate check. Frappe would commit after the job anyway,
				# but after the lock is gone.
				frappe.db.commit()
			return result
	except Timeout:
		return {
			"bank_account": bank_account,
			"status": "Skipped",
			"message": _("Another import of {0} is still running; nothing was done.").format(bank_account),
		}


@contextmanager
def import_lock(bank_account: str):
	"""Hold the import lock of one bank account; raises `filelock.Timeout` when it is taken.

	A file lock in the site's locks directory, like Frappe's own
	`frappe.utils.synchronization.filelock`, but without the Error Log entry
	Frappe writes on every failed attempt: here an overlap is expected now and
	then and is reported in the result, not an error.
	"""
	digest = hashlib.sha1(bank_account.encode("utf-8")).hexdigest()[:16]  # - not a secret
	path = get_site_path("locks", f"qonto_sync_{digest}.lock")
	with FileLock(path, timeout=0):
		_refresh_snapshot()
		yield


def _refresh_snapshot() -> None:
	"""End the current database transaction once the lock is held.

	Under MariaDB's REPEATABLE READ the first SELECT of a transaction fixes
	the snapshot every later SELECT sees. `sync_all` reads organizations and
	accounts before it takes the lock, so an import that committed in between
	would be invisible to the duplicate check and its transactions booked a
	second time. Everything before the lock is read-only, or already meant to
	be committed, so ending the transaction loses nothing. Not in tests: the
	test connection is rolled back at the end, and a commit would make the
	fixtures permanent.
	"""
	if frappe.flags.in_test:
		return
	frappe.db.commit()


def _sync_bank_account(bank_account: str) -> dict:
	account = frappe.get_doc("Bank Account", bank_account)

	counts = {"new": 0, "skipped": 0, "errors": 0}
	errors: list[str] = []

	if not account.account:
		return _log_missing_gl_account(account)

	link = qonto_link(bank_account)
	if not link:
		return _write_log(
			account,
			None,
			"Failed",
			counts,
			_(
				"Bank account {0} has no active Bank Integration Account for Qonto."
				" Use Link Bank Accounts in the Qonto Organization of {1}, or switch the existing link on."
			).format(bank_account, account.company),
		)

	if owned_by_another_integration(account.integration_id, link.external_account_id):
		# The bank account was handed to another integration after the Qonto
		# link was switched on (Plaid saves its id onto the account). Two
		# sources would book every transaction twice, so Qonto stops here,
		# before asking the API. The account is read inside the lock, after
		# the snapshot refresh, so this sees the current value.
		return _write_log(
			account,
			None,
			"Failed",
			counts,
			_(
				"Bank account {0} is linked to another integration through ERPNext's own integration id"
				" ({1}); Qonto imports nothing into it. Clear that id, or switch the Qonto Bank"
				" Integration Account off."
			).format(bank_account, account.integration_id),
		)

	organization_name = organization_for_company(account.company)
	if not organization_name:
		return _write_log(
			account,
			None,
			"Failed",
			counts,
			_("No Qonto Organization for company {0}. Create one before importing.").format(account.company),
		)
	organization = frappe.get_doc("Qonto Organization", organization_name)

	from_date = _from_date(link, organization)
	if not from_date:
		return _write_log(
			account,
			None,
			"Failed",
			counts,
			_("No start date. Set 'Import transactions from' in the Qonto Organization of {0}.").format(
				account.company
			),
		)

	ledger_currency = frappe.db.get_value("Account", account.account, "account_currency")

	try:
		client = QontoClient.from_organization(organization)
		for transaction in client.iter_transactions(link.external_account_id, settled_at_from=from_date):
			mismatch = _currency_mismatch(transaction, ledger_currency, account)
			if mismatch:
				# Every transaction would fail the same way. One clear line in
				# the log beats a few hundred identical ERPNext errors.
				counts["errors"] += 1
				frappe.log_error(title=f"Qonto: currency mismatch on {bank_account}", message=mismatch)
				return _write_log(account, from_date, "Failed", counts, mismatch, organization)

			_import_one(transaction, account, counts, errors)
	except QontoApiError as exc:
		counts["errors"] += 1
		errors.append(str(exc))
		frappe.log_error(
			title=f"Qonto sync failed for {bank_account}",
			message=f"{exc}\n\nHTTP {exc.status_code}\n{exc.body or ''}",
		)
		return _write_log(account, from_date, "Failed", counts, "\n".join(errors), organization)

	if counts["errors"]:
		# Leave the cursor where it is. A transaction that failed must be
		# retried on the next run rather than silently drop out of the window.
		status = "Partial"
	else:
		status = "Success"
		frappe.db.set_value(
			"Bank Integration Account", link.name, "last_sync_date", today(), update_modified=False
		)

	return _write_log(account, from_date, status, counts, "\n".join(errors), organization)


def cleanup_sync_logs() -> None:
	"""Daily scheduler hook: drop sync logs older than the retention window.

	No explicit commit: the scheduler commits after a successful job, and
	committing here would also make a caller's uncommitted work permanent.
	"""
	cutoff = add_days(today(), -log_retention_days())
	frappe.db.delete("Qonto Sync Log", {"run_at": ["<", cutoff]})


# --------------------------------------------------------------------------
# Import of a single transaction
# --------------------------------------------------------------------------


def _import_one(transaction: dict, account: Any, counts: dict, errors: list[str]) -> None:
	"""Import one transaction. A failure here must never abort the run."""
	if not is_completed(transaction):
		# The request already asks Qonto for completed transactions only. Should
		# the server send anything else regardless, it is not ours to book: a
		# pending amount may still change or vanish. It is neither new nor
		# already imported, so it is not counted; once it settles it comes
		# back with status completed and a settled_at inside the window.
		return

	transaction_id = transaction.get("id")

	frappe.db.savepoint("qonto_transaction")
	try:
		if not transaction_id:
			# Without an id there is no deduplication: an exists() check on an
			# empty transaction_id would match every Bank Transaction that has
			# none, and the transaction would be counted as already imported.
			raise ValueError(_("Qonto sent a transaction without an id."))

		if frappe.db.exists("Bank Transaction", {"transaction_id": transaction_id}):
			counts["skipped"] += 1
			return

		values = map_transaction(transaction, account)
		if not values["date"]:
			# ERPNext does not insist on a date, but a Bank Transaction without
			# one belongs to no period and cannot be reconciled.
			raise ValueError(_("Qonto sent no settlement date (settled_at)."))

		doc = frappe.get_doc(values)
		doc.insert()
		doc.submit()
		counts["new"] += 1
	except Exception as exc:
		frappe.db.rollback(save_point="qonto_transaction")
		counts["errors"] += 1
		label = transaction_id or _("(without id)")
		if len(errors) < MAX_LOGGED_ERRORS:
			errors.append(f"{label}: {exc}")
		frappe.log_error(
			title=f"Qonto: transaction {label} could not be imported",
			message=frappe.get_traceback(),
		)


def is_completed(transaction: dict) -> bool:
	"""False only for a transaction that says it is in another state than completed.

	A transaction without a status is taken as completed: that is what the
	request filtered for, and refusing it would silently drop the whole import
	should Qonto ever leave the field out.
	"""
	status = transaction.get("status")
	return not status or status == "completed"


def _currency_mismatch(transaction: dict, ledger_currency: str | None, account: Any) -> str | None:
	"""Explain a currency clash before it turns into a wall of errors."""
	currency = transaction.get("currency")
	if not currency or not ledger_currency or currency == ledger_currency:
		return None

	return _(
		"Qonto reports this account in {0}, but the account {1} is kept in {2}."
		" ERPNext cannot book a {0} transaction there. Assign an account in {0}"
		" to the bank account {3}, then run the import again."
	).format(currency, account.account, ledger_currency, account.name)


def map_transaction(transaction: dict, account: Any) -> dict:
	"""Map a Qonto transaction onto a Bank Transaction (SPEC.md section 5)."""
	amount = abs(float(transaction.get("amount") or 0))
	is_credit = transaction.get("side") == "credit"

	return {
		"doctype": "Bank Transaction",
		"bank_account": account.name,
		"transaction_id": transaction.get("id"),
		"date": settled_date(transaction.get("settled_at")),
		"deposit": amount if is_credit else 0,
		"withdrawal": 0 if is_credit else amount,
		"currency": transaction.get("currency"),
		"description": _description(transaction),
		"reference_number": transaction.get("reference"),
		"transaction_type": (transaction.get("operation_type") or "")[:TRANSACTION_TYPE_MAX_CHARS],
		"bank_party_name": transaction.get("clean_counterparty_name") or transaction.get("label"),
		"bank_party_iban": counterparty_iban(transaction),
	}


def settled_date(settled_at: str | None):
	"""Date part of a Qonto timestamp, in the site's timezone.

	Qonto reports UTC. Booking a late-evening UTC transaction on the wrong day
	would put it in the wrong period, so the conversion is not optional.
	"""
	if not settled_at:
		return None

	text = settled_at.strip()
	if text.endswith("Z"):
		text = f"{text[:-1]}+00:00"

	parsed = datetime.fromisoformat(text)
	if parsed.tzinfo:
		parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)

	return getdate(convert_utc_to_system_timezone(parsed))


def counterparty_iban(transaction: dict) -> str | None:
	for sub_object in IBAN_SUB_OBJECTS:
		details = transaction.get(sub_object) or {}
		if not isinstance(details, dict):
			continue
		for key in IBAN_KEYS:
			value = details.get(key)
			if value:
				return value
	return None


def _description(transaction: dict) -> str:
	parts = [transaction.get("label") or "", transaction.get("note") or ""]
	return "\n".join(part for part in parts if part)


# --------------------------------------------------------------------------
# Cursor and logging
# --------------------------------------------------------------------------


def _from_date(link: Any, organization: Any):
	"""Cursor of the Bank Integration Account minus the overlap, else the organization's start date."""
	if link.last_sync_date:
		return add_days(getdate(link.last_sync_date), -overlap_days())
	if organization.sync_start_date:
		return getdate(organization.sync_start_date)
	return None


def _job_id(bank_account: str) -> str:
	return f"qonto_sync::{bank_account}"


def _log_missing_gl_account(account: Any) -> dict:
	return _write_log(
		account,
		None,
		"Failed",
		{"new": 0, "skipped": 0, "errors": 0},
		_("No account set on the Bank Account, so transactions cannot be booked later."),
	)


def _write_log(
	account: Any,
	from_date: Any,
	status: str,
	counts: dict,
	details: str = "",
	organization: Any = None,
) -> dict:
	run_at = now_datetime()
	log = frappe.get_doc(
		{
			"doctype": "Qonto Sync Log",
			"bank_account": account.name,
			"company": account.company,
			"from_date": from_date,
			"run_at": run_at,
			"status": status,
			"new_transactions": counts["new"],
			"skipped_existing": counts["skipped"],
			"errors": counts["errors"],
			"details": (details or "")[:DETAILS_MAX_CHARS] or None,
		}
	)
	log.insert(ignore_permissions=True)

	if organization is not None:
		frappe.db.set_value(
			"Qonto Organization", organization.name, "last_sync", run_at, update_modified=False
		)

	return {
		"bank_account": account.name,
		"company": account.company,
		"status": status,
		"log": log.name,
		**counts,
	}
