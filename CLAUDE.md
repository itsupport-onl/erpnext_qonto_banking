# CLAUDE.md — qonto_banking

Frappe app that syncs bank transactions from the Qonto Business API into ERPNext
`Bank Transaction` records for reconciliation via the built-in Bank Reconciliation Tool.

Full implementation spec: **SPEC.md** (read it before writing code).

## Core decisions (do not change without asking)

- The app **never books anything itself**. It only creates `Bank Transaction` docs
  (submitted, status `Unreconciled`). Booking happens in ERPNext's Bank Reconciliation Tool.
- Only Qonto transactions with `status=completed` are imported.
- Deduplication key: Qonto transaction `id` → `Bank Transaction.transaction_id`
  (check `frappe.db.exists` before insert).
- Sync cursor: `Bank Account.last_integration_date` minus a 3-day overlap window
  (dedup makes the overlap safe). First import starts at `sync_start_date` from settings.
- Architecture pattern follows ERPNext's Plaid integration
  (`erpnext/erpnext_integrations/doctype/plaid_settings/plaid_settings.py`):
  Settings DocType → scheduler hook → `frappe.enqueue` per bank account → API fetch → map → insert.

## Qonto Business API — facts

- Base URL (production): `https://thirdparty.qonto.com`
- Sandbox: `https://thirdparty-sandbox.staging.qonto.co` + header `X-Qonto-Staging-Token: <token>`
- Auth header (NOT HTTP Basic, NOT base64): `Authorization: {login}:{secret-key}`
- Connection test: `GET /v2/organization` → 200 ok / 401 bad credentials.
  Response contains `organization.bank_accounts[]` with `id`, `iban`, `bic`, `currency`,
  `balance`, `name`, `status`, `main`.
- Transactions: `GET /v2/transactions` — requires `bank_account_id` (or `iban`).
  Filters: `status[]` (default completed), `settled_at_from/to`, `updated_at_from/to`,
  `side` (credit|debit), `operation_type[]`. Sort: `sort_by=settled_at:asc`.
  Pagination: `page`, `per_page` (max 100); response `meta.next_page` is null on last page.
  Paging past the last page returns **422**, not an empty list.
- Transaction fields used: `id`, `amount`, `side`, `currency`, `settled_at`, `label`,
  `clean_counterparty_name`, `note`, `reference`, `operation_type`, `status`,
  type-specific sub-objects `transfer`/`income` (may contain counterparty IBAN).
- Rate limits: 1000 req / 10 s per IP (irrelevant for us, but retry on 429 with backoff).
- >10 000 results without narrow filters → 422 `search_limit_reached`; our time-window
  cursor prevents this, but handle it defensively.
- Docs are mirrored as fetchable markdown: index at https://docs.qonto.com/llms.txt
  (append `.md` to doc page URLs).

## ERPNext integration points (v15+)

- `Bank Transaction` (submittable): `date`, `deposit`, `withdrawal`, `currency`,
  `description`, `reference_number`, `transaction_id`, `transaction_type` (max 50 chars),
  `bank_account`, `bank_party_name`, `bank_party_iban`. Insert then `submit()`.
- `Bank Account`: `integration_id` (unique, stores Qonto bank_account UUID),
  `last_integration_date`, `iban`, `bank`, `account` (GL account, user-chosen).
- Secrets: store as Password field; read only via `doc.get_password("api_secret_key")`.
- Background jobs: `frappe.enqueue(..., queue="long")`. Scheduler via
  `scheduler_events = {"hourly": [...]}` in `hooks.py`.
- Errors: `frappe.log_error(title=..., message=...)`; per-run summary goes to the
  `Qonto Sync Log` DocType (see SPEC.md).

## Dev environment & commands

Assumes a working frappe-bench with ERPNext installed on a dev site (adjust site name):

```bash
bench start                                      # run dev server (separate terminal)
bench --site dev.localhost install-app qonto_banking
bench --site dev.localhost migrate               # after DocType/hooks changes
bench --site dev.localhost run-tests --app qonto_banking
bench --site dev.localhost console               # REPL with frappe initialized
bench --site dev.localhost execute qonto_banking.sync.sync_all   # manual sync trigger
bench --site dev.localhost set-config developer_mode 1           # DocType JSON export
```

Developer mode must be ON so DocType changes are written to JSON files in the app.

## Conventions

- Python ≥ 3.10, Frappe/ERPNext v15 compatibility (keep v16 in mind, no v15-only APIs).
- No external dependencies beyond what Frappe ships (`requests` is available).
- Code, docstrings, commit messages: English. License: AGPL-3.0.
- Tests: `frappe.tests.utils.FrappeTestCase`; mock the Qonto API with `unittest.mock`
  — never hit the real API in tests. Test at minimum: field mapping, dedup,
  cursor/overlap logic, pagination, error isolation (one bad transaction must not
  abort the run).
