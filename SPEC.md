# SPEC — qonto_banking, Phase 1 (MVP)

Goal: hourly sync of Qonto bank transactions into ERPNext `Bank Transaction` records.
No booking logic — reconciliation stays in ERPNext core. Out of scope for Phase 1:
attachments/receipts (Phase 2), webhooks (Phase 3), auto-matching rules & labels (Phase 4),
OAuth. Several Qonto organizations on one site -- one per company -- are supported since 0.4
(section 2a).

## 1. App skeleton

Create with `bench new-app qonto_banking` (Title: "Qonto Banking", License: AGPL-3.0),
then `bench --site <site> install-app qonto_banking`.

Target layout inside the app package:

```
qonto_banking/
├─ hooks.py
├─ qonto_banking/doctype/
│  ├─ qonto_organization/      # one per company: credentials + import settings
│  ├─ qonto_settings/          # Single DocType, site-wide options only
│  └─ qonto_sync_log/
├─ api/client.py               # Qonto API wrapper
├─ patches/                    # data migrations (patches.txt)
├─ sync.py                     # scheduler entry points + sync worker + mapping
└─ tests/
```

## 2. DocType: Qonto Settings (Single)

Site-wide options only. Everything that belongs to one company lives in Qonto Organization
(section 2a); up to 0.3 the credentials were here, and the 0.4 patch moves them.

| Field | Type | Notes |
|---|---|---|
| `overlap_days` | Int | days re-read before the account's `last_sync_date` on every run; default 3 |
| `log_retention_days` | Int | Qonto Sync Log entries older than this are deleted daily; default 90 |

Permissions: System Manager + Accounts Manager only.

## 2a. DocType: Qonto Organization

One record per company that has its own Qonto account. Named after the company
(`autoname: field:company`), so a company can have at most one organization.

| Field | Type | Notes |
|---|---|---|
| `company` | Link → Company | required, unique, set only once |
| `enabled` | Check | switch for the scheduled sync of this company's accounts |
| `api_login` | Data | Qonto API login (slug) |
| `api_secret_key` | Password | read via `get_password()` |
| `sandbox_mode` | Check | use sandbox base URL |
| `staging_token` | Password | only relevant when sandbox_mode; sent as `X-Qonto-Staging-Token` |
| `sync_start_date` | Date | first-import lower bound (`settled_at_from`) for this company's accounts |
| `last_sync` | Datetime | read-only, stamped by the sync worker after every run |

Company boundary -- the one rule everything else follows from:

- A `Bank Account` is synced with the organization of **its own** `company`, found at run
  time by `Bank Account.company`. There is no other way to pick credentials. An account whose
  company has no organization fails its run with a message naming the company.
- **Link Bank Accounts** matches only bank accounts of the organization's company (by the
  Qonto account id in `Bank Integration Account`, then by `iban` within that company) and
  creates missing ones with `company` set to it. A Qonto account that is already linked to
  a bank account of another company is refused with an error, because one Qonto account
  feeding two sets of books would double every transaction.
- The enable guard looks only at the company's own linked accounts.

"Linked" means: the bank account has a `Bank Integration Account` row with provider
`Qonto` (section 2b). ERPNext's `Bank Account.integration_id` and `last_integration_date`
are not used since 0.5; they belong to every banking integration alike.

Actions are whitelisted methods on the DocType; the form buttons only call them, so an
MCP client over REST v2 (`/api/v2/document/Qonto Organization/<company>/method/<name>`)
gets the same behaviour. Every method answers with a dict that carries a `message`.

- **status** (read-only) — switch, credentials present, start date, last sync, linked bank
  accounts with cursor and running jobs, `setup_problems` as plain sentences, last five
  Qonto Sync Log rows of the company, count of failed runs. Never returns a secret.
- **sync_now** — queues a background job per complete bank account of the company,
  ignoring `enabled`; reports `enqueued`, `running`, `incomplete`.
- **Test Connection** — calls `GET /v2/organization`; shows org name + account count,
  or a clear error (401 → "check login/secret").
- **Link Bank Accounts** — fetches `bank_accounts[]` from `/v2/organization`. Per Qonto
  account: find the `Bank Integration Account` with provider Qonto and this account id
  (active or not → `existing`), else match a `Bank Account` by `iban` within the company
  and create its Bank Integration Account (`linked`), else create `Bank` ("Qonto") +
  `Bank Account` (name from Qonto `name`/`slug`, `iban`, `is_company_account=0`, `company`
  from the organization) plus its Bank Integration Account (`created`). The GL `account`
  link is left for the user to set manually; the sync must skip accounts without it and
  say so in the sync log. An IBAN match is refused with a message when another provider's
  Bank Integration Account actively imports into that bank account, or when ERPNext's
  `integration_id` is set (Plaid stores its account id there): per bank account only one
  source imports transactions.

`sync_now` and `link_bank_accounts` are whitelisted for POST only and call
`self.check_permission("write")` themselves: REST v2 checks read permission for a GET and
the classic document-method endpoint checks read only, so a read-only user could otherwise
start jobs or change bank accounts. The IBAN match additionally needs write permission on
the matched Bank Account. `status` and `test_connection` write nothing and stay readable.

Permissions: System Manager + Accounts Manager only -- the record holds the credentials.
The Bank record "Qonto" is created with `ignore_permissions` while linking, because ERPNext
reserves Bank for System Manager and an Accounts Manager must be able to link.

Migration (`patches/v0_4/move_credentials_to_qonto_organization.py`, pre-model-sync): reads
the old Single values straight from `tabSingles` and the secrets from `__Auth`, creates the
organization for the company whose bank accounts carry an `integration_id` (falling back to
the old `company` field, then to the only company on the site), then deletes the old values
and secrets. Linked accounts of several companies on one set of credentials are left
untouched and reported in the Error Log, because guessing could hand one company's bank
data to another.

## 2b. DocType: Bank Integration Account

The link between an ERPNext `Bank Account` and the integration that feeds it. ERPNext's
own `Bank Account.integration_id` / `last_integration_date` are shared with every banking
integration (Plaid uses them), so an app cannot tell its accounts from another app's and
two apps would fight over one cursor. This DocType keeps the interface state apart from the
bank account's master data. It is deliberately generic -- nothing in it names Qonto -- so
other banking apps can use it; whether it moves into a base app of its own is open.

Name: `format:{provider} {bank_account}`. Permissions: System Manager and Accounts Manager
read/write/create/delete, Accounts User read.

| Field | Type | Notes |
|---|---|---|
| `bank_account` | Link → Bank Account | required, set only once |
| `company` | Link → Company | fetched from the bank account, read-only |
| `provider` | Data | required, set only once; the app's name for itself, `Qonto` here |
| `active` | Check | default 1; "imports transactions" |
| `connection_doctype` | Link → DocType | the DocType holding the credentials (`Qonto Organization`) |
| `connection` | Dynamic Link | the record of that DocType the import runs with |
| `external_account_id` | Data | required; the account id at the provider (Qonto bank account UUID) |
| `last_sync_date` | Date | the import cursor: date of the last run without errors |

Rules, enforced in `validate`:

- One row per provider and bank account (a second one is a `DuplicateEntryError`; switch
  the existing one off instead).
- One `external_account_id` per provider: an account at the provider feeds one bank account.
- Per bank account only one row may be `active`. A second provider may be linked switched
  off; switching it on while the first imports is refused.
- A set `connection` needs a `connection_doctype` and must exist.
- An `active` row may not point at a bank account whose ERPNext `integration_id` is set
  to anything but this row's own `external_account_id`: another integration (Plaid) owns
  that account. The id the 0.4 Qonto sync left behind equals the row's id and passes. The
  `integration_id` is taken from the locking read of the Bank Account row, not from an
  ordinary read, so an id committed a moment ago is seen.
- The other direction is held by a `doc_events` hook on Bank Account (`validate`): saving
  an `integration_id` that is not the active row's own id is refused while a Bank
  Integration Account actively imports into the account (Plaid links an existing account
  that way). The hook reads the active row with a lock (`for update`), so an activation
  committed after the save's snapshot was fixed is still seen. Lock order on every path is
  Bank Account row first, then Bank Integration Account rows: Frappe locks the Bank Account
  before `validate` (the hook locks it explicitly as well); a save of an existing Bank
  Integration Account row locks the Bank Account in `save`, before Frappe locks the row
  itself (`load_doc_before_save`), since no hook runs earlier; an insert locks it in
  `validate`. So no two of these saves deadlock. The worker checks the same rule before every
  import (section 4, step 0).

The rules also hold at the database, where two transactions race past the existence
checks in `validate`: unique constraints on (`provider`, `external_account_id`) and
(`bank_account`, `provider`) (`frappe.db.add_unique` in `on_doctype_update`, and in
`patches/v0_5/add_bank_integration_account_constraints.py` for existing sites; a second
insert raises `UniqueValidationError`). "One active importer" cannot be a constraint, so
switching a row on first locks the Bank Account row (`for_update`) and then reads the
other rows of that bank account with `for_update` as well: a second activation waits for
the first and then sees what it committed, instead of its own older snapshot.

Lookups for the integrations live next to the controller: `integration_accounts(provider,
company, active_only)` joins the bank account (ledger account, company) onto the rows;
`integration_of_bank_account(bank_account, provider)` and
`integration_of_external_account(provider, id)` answer the two questions the sync and the
linking ask. The Qonto side (`linked_bank_accounts`, `qonto_link`, `PROVIDER`) sits in
`qonto_organization.py`.

Migration (`patches/v0_5/create_bank_integration_accounts.py`, post-model-sync): for every
company with a Qonto Organization, every Bank Account with an `integration_id` gets a row
with that id, `last_integration_date` as cursor and the organization as connection. A set
`integration_id` alone is no proof of Qonto (Plaid writes the same field), so the row is
switched on only when the id has Qonto's UUID shape and either a Qonto Sync Log entry with
status Success or Partial exists for the bank account (only the sync writes them; Success
means Qonto accepted the account id) or one of its newest Bank Transactions carries a UUID
`transaction_id` (as the 0.4 import booked them; Plaid's ids are not UUIDs). Any other
account gets its row switched off, id and cursor kept, and an Error Log entry asking the
operator to switch it on or delete it. The patch cannot ask the Qonto API: it runs offline,
possibly before any credentials exist. An id already linked elsewhere is reported in the
Error Log, not duplicated. The old fields are left as they are; the app no longer reads
them. Running twice is harmless.

## 3. API client (`api/client.py`)

Small class `QontoClient` on top of `requests.Session`:

- `QontoClient.from_organization(doc_or_name)` builds a client for one Qonto Organization;
  the constructor takes the values directly (keep it testable).
- Base URL from `sandbox_mode`; headers: `Authorization: {login}:{secret}`,
  plus `X-Qonto-Staging-Token` in sandbox mode.
- `get_organization()` → dict.
- `iter_transactions(bank_account_id, settled_at_from, status="completed")` →
  generator over transactions; iterates `page` until `meta.next_page` is null;
  `per_page=100`; `sort_by=settled_at:asc`.
- `settled_at_from` as a `date` means the start of that day in the site's timezone,
  rendered in UTC (`2026-01-01` on a Berlin site → `2025-12-31T23:00:00.000Z`); a naive
  datetime is site time, an aware one is converted.
- Timeouts (connect 10 s / read 30 s). Retry with exponential backoff on 429 and 5xx
  (max 3 attempts). Raise a custom `QontoApiError` (carrying status code + body) on
  other 4xx — including 422 `search_limit_reached`.
- Never log the secret key.

## 4. Sync worker (`sync.py`)

Entry points:

- `scheduled_sync()` — registered in `hooks.py` under `scheduler_events["hourly"]`.
  For each `Qonto Organization` with `enabled`, for each `Bank Account` of that company
  with an active Qonto `Bank Integration Account` and a set GL `account`:
  `frappe.enqueue("...sync.sync_bank_account", queue="long", bank_account=name)`.
- `sync_all(company=None)` — same loop but synchronous and ignoring `enabled`, for manual
  runs via `bench execute`; optionally restricted to one company.
- `sync_bank_account(bank_account: str)` — the worker:

0. Find the active Qonto `Bank Integration Account` of the bank account; none → `Failed`
   with a message, and no API call. A Bank Account whose ERPNext `integration_id` is set to
   anything but the link's own `external_account_id` was handed to another integration since
   the link was switched on → `Failed`, no API call. Then the `Qonto Organization` of
   `Bank Account.company`; none → `Failed` with a message naming the company, and no API call.
1. Compute `settled_at_from`: the link's `last_sync_date - overlap_days`, else the
   organization's `sync_start_date`, else fail with a clear message in the sync log. The
   client sends a date as midnight of that day in the site's timezone converted to UTC,
   because the imported transactions are dated by the site's day (section 5).
2. Iterate transactions (completed only) via the client. A transaction the server returns
   with another `status` anyway is ignored (neither imported nor counted).
3. For each: a missing `id` is an error (never an `exists` check on an empty id); skip if
   `frappe.db.exists("Bank Transaction", {"transaction_id": qonto_id})`; else build the doc
   (mapping below) -- a missing `settled_at` is an error -- `insert()`, `submit()`.
4. Per-transaction try/except: log the failure (`frappe.log_error` + counter),
   continue with the next transaction.
5. On success: set the link's `last_sync_date` = today (db_set, no full save).
6. Always write a `Qonto Sync Log` entry (also on failure) and stamp `last_sync` on the
   organization.

Concurrency guard, two layers: the enqueueing skips an account whose job is still
queued/running (`frappe.utils.background_jobs.is_job_enqueued` with a deterministic
`job_id`), and the worker itself holds a per-site, per-bank-account file lock
(`filelock`, shipped with Frappe, in the site's `locks` directory) from the first read to
the commit. The queue check cannot see a synchronous `sync_all`, and two runs that overlap
could both pass the duplicate check before either commits. A run that finds the lock taken
does nothing, writes no log and answers `{"status": "Skipped"}`. Once the lock is held
the worker ends the current database transaction (`frappe.db.commit()`, not in tests):
under MariaDB's REPEATABLE READ the first SELECT fixes the snapshot, and `sync_all` reads
organizations and accounts before it takes the lock, so an import that committed in
between would otherwise stay invisible to the duplicate check. Everything before the lock
is read-only.

## 5. Field mapping (Qonto transaction → Bank Transaction)

| Qonto | Bank Transaction | Rule |
|---|---|---|
| `id` | `transaction_id` | verbatim UUID |
| `settled_at` | `date` | date part, site timezone |
| `amount` if `side=credit` | `deposit` | absolute value |
| `amount` if `side=debit` | `withdrawal` | absolute value |
| `currency` | `currency` | |
| `label` (+ `note` appended if set) | `description` | `label` — Qonto's counterparty/subject line; append note separated by newline |
| `reference` | `reference_number` | may be null |
| `clean_counterparty_name`, fallback `label` | `bank_party_name` | |
| counterparty IBAN from `transfer`/`income` sub-object | `bank_party_iban` | only if present |
| `operation_type` | `transaction_type` | truncate to 50 chars |
| — | `bank_account` | the ERPNext Bank Account being synced |

## 6. DocType: Qonto Sync Log

Read-only list, newest first. Fields: `bank_account` (Link), `company` (Link),
`from_date` (Datetime),
`run_at` (Datetime), `status` (Select: Success/Partial/Failed), `new_transactions` (Int),
`skipped_existing` (Int), `errors` (Int), `details` (Small Text — first error messages).
Auto-delete entries older than `log_retention_days` (daily scheduler task).

## 7. hooks.py

```python
scheduler_events = {
    "hourly": ["qonto_banking.sync.scheduled_sync"],
    "daily": ["qonto_banking.sync.cleanup_sync_logs"],
}
```

## 8. Tests (tests/)

Mock `QontoClient` / HTTP layer. Required cases:

1. Mapping: credit → deposit, debit → withdrawal, note appended, missing reference ok,
   operation_type truncation, counterparty IBAN from sub-object.
2. Dedup: same transaction twice → one Bank Transaction. Lock: two overlapping runs book a
   transaction once; the run that finds the lock taken does nothing. Snapshot: taking the
   lock ends the transaction outside tests and not when the lock is taken; with two real
   connections, a read before another import's commit misses the row until the transaction
   ends.
3. Cursor: overlap window applied; first run uses `sync_start_date`; account without
   GL account is skipped; the cursor lives in the Bank Integration Account, never in
   `Bank Account.last_integration_date`; an account without an active link fails without
   an API call, whatever ERPNext's `integration_id` says.
4. Pagination: client follows `meta.next_page` until null.
5. Error isolation: one raising transaction → run continues, log says Partial.
6. Settings: sync disabled → scheduled_sync does nothing.
7. Companies: two companies with one organization each; the sync of one company's account
   never builds a client from the other's organization; `sync_all(company=...)` and the
   scheduler respect the boundary; an account whose company has no organization fails
   without any API call.
8. Patch: the 0.3 credentials end up in the organization of the company whose accounts are
   linked, secrets decrypt, old values and secrets are gone, running twice is harmless.
   The 0.5 patch gives every bank account with an `integration_id` in a company with an
   organization a Bank Integration Account with id and cursor, switched on only with a
   Success/Partial sync log or a booked UUID transaction id and a UUID account id (a Failed
   log, a Plaid-shaped id or Plaid transaction ids are no proof); unproven accounts are
   switched off and reported; an id already linked elsewhere is reported, not duplicated;
   running twice is harmless.
10. Bank Integration Account: fields, nothing Qonto-specific, one active importer per bank
    account, one row per provider and bank account, one external id per provider (both
    also with `validate` bypassed, through the unique constraints), switching on locks the
    Bank Account and reads the other rows `for update` while a switched-off row locks
    nothing, a bank account with another integration's `integration_id` cannot be switched
    on while the 0.4 sync's own id passes, the `integration_id` is read in the locking
    statement and never by an ordinary read, saving a foreign `integration_id` onto a bank
    account with an active row is refused, the hook reads the active row with a lock and
    locks the Bank Account first (two real connections: an activation committed after the
    save's snapshot was fixed is refused), saving an existing row locks the Bank Account
    before its own row (two connections saving link and Bank Account at once, interleaved
    for the worst case, both succeed), an IBAN match never takes over an account
    another source feeds. Worker: an active Qonto link whose bank account later got a
    foreign `integration_id` fails before the API call; the sync's own id passes.
9. MCP surface: every whitelisted method of Qonto Organization is called as an Accounts
   Manager through the checks of the REST v2 document-method endpoint (whitelisted, read or
   write permission); the list of methods in the test must match the DocType; a user
   without the role is refused; credentials can be written and come back masked.

## 9. Acceptance criteria (Definition of Done)

- [ ] `bench --site <site> run-tests --app qonto_banking` passes.
- [ ] Fresh install: settings filled → Test Connection ok → Link Bank Accounts creates/links
      accounts → manual `sync_all` imports transactions visible in the Bank Transaction list
      as Unreconciled, correct amounts/sides/dates.
- [ ] Second run imports 0 new (dedup proven), sync log shows counts.
- [ ] Transactions reconcile normally in the Bank Reconciliation Tool.
- [ ] No secret ever appears in logs, error logs, or tracebacks.
- [ ] README.md (English): what it does, screenshots placeholder, install via
      `bench get-app`, setup steps, how reconciliation works, AGPL-3.0 license file.

## 10. Architecture

The app follows ERPNext's own Plaid integration
(`erpnext/erpnext_integrations/doctype/plaid_settings/plaid_settings.py`):
settings DocType → scheduler hook → `frappe.enqueue` per bank account → API fetch →
map → insert. Two deliberate departures: errors are isolated per transaction instead of
aborting the run, and the cursor only advances after a run without errors. A third one
since 0.4: credentials are not a site-wide single but one `Qonto Organization` per company,
and the worker picks them by the bank account's company. A fourth since 0.5: the account id
at the provider and the cursor live in `Bank Integration Account` (section 2b), not in
ERPNext's `integration_id` / `last_integration_date`, which Plaid shares.

## 11. Qonto API reference

What the client depends on. Verified against the live API in July 2026.

- Base URL: `https://thirdparty.qonto.com`
- Sandbox: `https://thirdparty-sandbox.staging.qonto.co`, plus header
  `X-Qonto-Staging-Token: <token>`
- Auth header: `Authorization: {login}:{secret-key}` — the raw pair. **Not** HTTP Basic,
  not base64 encoded.
- `GET /v2/organization` → 200 with `organization.bank_accounts[]` (`id`, `iban`, `bic`,
  `currency`, `balance`, `name`, `status`, `main`); 401 on bad credentials. Doubles as
  the connection test.
- `GET /v2/transactions` requires `bank_account_id` (or `iban`). Filters: `status[]`
  (default completed), `settled_at_from`/`to`, `updated_at_from`/`to`, `side`
  (credit|debit), `operation_type[]`. Sort: `sort_by=settled_at:asc`. Pagination:
  `page`, `per_page` (max 100); `meta.next_page` is null on the last page.
  **Requesting a page beyond the last one answers 422, not an empty list.**
- Transaction fields used: `id`, `amount`, `side`, `currency`, `settled_at`, `label`,
  `clean_counterparty_name`, `note`, `reference`, `operation_type`, `status`, plus the
  type-specific sub-objects `transfer` / `income`, which may carry the counterparty IBAN.
- Rate limit: 1000 requests per 10 seconds per IP — far above what a sync needs, but 429
  is retried with backoff anyway.
- More than 10 000 results without narrow filters answers 422 `search_limit_reached`.
  The time-window cursor prevents it; the client reports it with a message pointing at
  the date range.
- Documentation is published as fetchable markdown: index at
  <https://docs.qonto.com/llms.txt>, append `.md` to any documentation page URL.
