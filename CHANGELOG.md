# Changelog

All notable changes to this project are documented here.
The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.5.0] - 2026-11-30

### Added
- DocType **Bank Integration Account**: links a Bank Account to the integration that feeds
  it, with provider, connection (Qonto Organization), the account id at the provider and
  the import cursor (**Imported Up To**). Per bank account only one entry may import
  transactions; one provider links a bank account once; one account at the provider feeds
  one bank account. Nothing in it is Qonto-specific, so other banking apps can use it.
  Listed in the Qonto workspace and in the connections of Qonto Organization.
- Patch: every bank account the 0.4 sync fed (an `integration_id` in a company with a
  Qonto Organization) gets its Bank Integration Account with id and cursor, so the import
  carries on where it stopped. A set `integration_id` alone is no proof of Qonto, Plaid
  writes the same field: the entry is switched on only when the id has Qonto's UUID shape
  and a sync log of a run that reached Qonto or a booked transaction with a Qonto id
  exists for the bank account. Any other account gets its entry switched off, id and
  cursor kept, and an Error Log entry asking to switch it on or delete it. The old fields
  are left as they are.
- The Bank Integration Account rules hold at the database as well: unique constraints on
  provider and account id at the provider, and on bank account and provider (added on
  install and by a patch on existing sites), so two links created at the same moment cannot
  both pass. Switching an entry on locks the bank account for the moment, so two
  activations for one bank account run one after the other and the second one is refused.
  A bank account whose ERPNext `integration_id` another integration set cannot be switched
  on anywhere, not only through Link Bank Accounts; that id is read together with the lock,
  so one committed a moment earlier is seen. The reverse holds as well: while a Bank
  Integration Account actively imports into a bank account, ERPNext refuses to save another
  integration's id onto it (Plaid links an existing account that way), and the import stops
  before the API call should such an id get there anyway. That check reads the active row
  with a lock, so an activation committed while the save was already under way is seen too;
  Bank Account row first, then the link rows, the same order activation uses. Saving an
  existing Bank Integration Account locks the Bank Account before Frappe locks the row
  itself, so a link save and a Bank Account save running at once no longer deadlock.

### Changed
- The sync, Link Bank Accounts, Test Connection and `status` read and write Bank
  Integration Account instead of ERPNext's `Bank Account.integration_id` and
  `last_integration_date`. Those two fields are shared with Plaid, so every bank account of
  a company with an `integration_id` counted as a Qonto account, was queried with Qonto
  credentials and shared one cursor. A bank account whose `integration_id` another
  integration set is no longer imported and is never taken over by IBAN. `status` reports
  `integration`, `external_account_id` and `last_sync_date` per bank account instead of
  `last_integration_date`.
- `sync_now` and `link_bank_accounts` of Qonto Organization accept POST only and check the
  write permission themselves. Over REST v2 a GET is checked against read permission, and
  the classic document-method endpoint checks read only, so a user who could merely look at
  an organization was able to start imports and change bank accounts. Matching a bank
  account by IBAN also requires write permission on that bank account.

### Fixed
- Two imports of the same bank account could run at once: the queue check guards only the
  enqueueing, not a synchronous `sync_all` next to a scheduled job. Both could pass the
  duplicate check before either committed and book one Qonto transaction twice. The worker
  now holds a per-site, per-bank-account lock from the first read to the commit; a run
  that finds the lock taken does nothing and reports `Skipped` instead of writing a log.
  Once it holds the lock the worker ends its database transaction, because a manual
  `sync_all` reads the accounts before taking the lock and the database would otherwise
  keep showing it the state from before another import's commit.
- The first import asked Qonto for transactions from midnight UTC of the start date, while
  the imported transactions are dated by the site's day. On a Berlin site a transaction
  settled at 00:30 on the start date (23:30 UTC the day before) was missing. The window now
  starts at midnight in the site's timezone, converted to UTC, in summer and winter time.
- Link Bank Accounts overwrote the `integration_id` of a bank account that matched by IBAN
  but was already linked to another integration (ERPNext's Plaid integration uses the same
  field). Such an account is now refused with a message naming it, as is one another
  provider's Bank Integration Account actively imports into.
- Qonto Sync Log entries are created by the sync only and never changed afterwards, also
  for Administrator over REST or the MCP server, who bypasses role permissions. Deleting
  stays with System Manager and the daily retention clean-up.

## [0.4.1] - 2026-11-27

Follow-up to the acceptance test on ERPNext 16.

### Added
- Entry on the apps screen (`add_to_apps_screen` in `hooks.py`): "Qonto Banking" with the
  app logo, opening the list of Qonto Organizations. Frappe 16 starts on that screen and
  lists only apps that declare the hook; the shipped desktop icon shows up only in the
  retiring "Desktop Icons" mode. Shown to users who may read a Qonto Organization.
- README: never run production with `developer_mode` on; Frappe then writes the submitted
  form, including a secret key, into the Error Log when a save fails.

### Fixed
- A transaction without `settled_at` was imported as a Bank Transaction without a date.
  It is now an error of that one transaction; the run carries on and ends `Partial`.
- A transaction without an `id` was counted as "skipped", because the duplicate check
  matched any Bank Transaction without an id. It is now an error, never skipped.
- A transaction the server returns with a status other than `completed`, despite the
  request filter, is ignored instead of imported.
- Changing the company of a Qonto Organization (in the form or over the REST API) was
  answered with success and silently discarded. It is now refused with a message.
- Text in the number fields of Qonto Settings and an unreadable "Import transactions
  from" date ended in an HTTP 500. Both are now validation messages.
- Qonto Sync Log is reachable in the ERPNext 16 desk again (list, form, workspace
  shortcut and the *Sync* group in the connections of Qonto Organization): the
  DocType-level `read_only` flag removed it from the desk router. `in_create` keeps the
  New button away; the permissions still grant no create or write.

## [0.4.0] - 2026-11-27

One ERPNext site, several companies, each with its own Qonto account. Credentials
moved from the site-wide Qonto Settings into one **Qonto Organization** per company;
existing installations are migrated by a patch and keep running unchanged.

### Added
- DocType `Qonto Organization`: one record per company (the company is the record's
  name, so there can be only one) with API login, secret key, sandbox switch and token,
  import start date, the "Import transactions automatically" switch and a read-only
  "Last sync" stamp. Same roles as the settings (System Manager, Accounts Manager), since
  it holds the credentials. **Test Connection** and **Link Bank Accounts** moved here.
- Company boundary in the sync: a bank account is synced with the organization of its
  own company and no other. `sync_all(company=...)` runs one company; the scheduler
  runs every organization whose switch is on. An account whose company has no
  organization fails its run with a message naming the company, without any API call.
- Linking refuses a Qonto account that is already linked to a bank account of another
  company, and matches by IBAN only within the organization's company.
- `Qonto Sync Log` carries the company of the bank account, for filtering.
- Qonto Settings: the overlap window (default 3 days) and the sync-log retention
  (default 90 days) are now settings instead of constants.
- Patch `move_credentials_to_qonto_organization`: carries login, secret key, sandbox
  settings, start date and the automation switch into a Qonto Organization for the
  company whose bank accounts are linked to Qonto, then removes the old values and
  secrets from the settings. Ambiguous setups (linked accounts of several companies)
  are left alone and reported in the Error Log.
- MCP surface: every action of Qonto Organization is a whitelisted document method
  that answers with a result object, so ERPNext 16's MCP server (and any REST v2
  client) can do what the form does. New methods `status` (read-only: switch,
  credentials present, last sync, linked accounts, setup problems in plain text, last
  log rows) and `sync_now` (queues the company's import, also while the switch is off);
  `test_connection` and `link_bank_accounts` now carry a `message`. The Bank record
  "Qonto" is created on behalf of an Accounts Manager, whom ERPNext would otherwise
  stop at that step. README section "Use by AI assistants (MCP)".
- Workspace "Qonto": shortcut and card link to Qonto Organizations.
- Tests: two companies with one organization each, patch migration, settings-driven
  overlap and retention, and every whitelisted method called as an Accounts Manager
  through the checks of the REST v2 document-method endpoint.

### Changed
- `QontoClient.from_settings()` is now `QontoClient.from_organization(doc_or_name)`.
- Qonto Settings keeps only site-wide options; the form links to the organizations.

### Removed
- Credential, company and start-date fields on Qonto Settings (moved, see above).

### Added
- "All Apps" breadcrumb (link to `/desk`) in front of the Qonto Settings title; Frappe 16 shows
  only the title for a Single DocType, leaving no way back to the desk home. German translation
  file with the label.

## [0.3.0] - 2026-11-26

### Added
- Shield logo (`app_logo_url`) and a desk tile "Qonto" on the Frappe v16 desk home:
  a public workspace "Qonto" (settings, sync log, bank accounts, bank transactions,
  reconciliation tool) and a shipped Desktop Icon that points at it.

## [0.2.0] - 2026-09-05

### Added

- Support for ERPNext and Frappe **v16** alongside v15. The runtime code needed
  no change — every Frappe API and every Bank Transaction / Bank Account field
  it touches exists unchanged in v16 — so this is about proving it and removing
  the two places where the test harness was pinned to v15.
- CI runs the suite against `version-15` and `version-16`. Python and Node moved
  into the matrix: the versions do not overlap (v15 wants Python >=3.10,<3.15
  and Node >=18, v16 narrows it to Python >=3.14,<3.15 and Node >=24).
- `qonto_banking/tests/compat.py`: one base test class for both versions. v16
  replaced `frappe.tests.utils.FrappeTestCase` with
  `frappe.tests.IntegrationTestCase`; the old name still resolves on v16 but
  only through a shim that announces its removal in v17.
- `qonto_banking/tests/bootstrap.py`: test-site setup for both versions.

### Changed

- The `before_tests` hook now points at `qonto_banking.tests.bootstrap`. It used
  to point straight at `erpnext.setup.utils.before_tests`, which ERPNext v16
  removed — on v16 the hook raised ImportError and no test could run. This was
  the only hard incompatibility in the app.
- Test fixtures create the ledger account they need under the "Bank Accounts"
  group instead of discovering an existing bank ledger. That ledger was never
  part of the chart of accounts — it only appeared because the v15 setup wizard
  happened to leave one behind — so the fixtures were resting on an accident
  that v16 no longer produces.
- Repository renamed to `erpnext_qonto_banking`. The Frappe app and Python
  package stay `qonto_banking`; `bench` reads the name from `pyproject.toml` and
  renames the folder to match, so `bench get-app` is unaffected. GitHub redirects
  the old URLs, so existing clones keep working.

## [0.1.0] - 2026-07-30

First release. The MVP is complete: Qonto transactions are imported into ERPNext
`Bank Transaction` records on a schedule, deduplicated, and left for reconciliation
in ERPNext's own Bank Reconciliation Tool. The app books nothing.

### Added

- Frappe v15 app skeleton (`qonto_banking` package, `hooks.py`, `pyproject.toml`).
- Implementation spec (`SPEC.md`), including the Qonto API reference.
- Open-source scaffolding: AGPL-3.0 license, README, contributing guide,
  security policy, code of conduct, issue/PR templates, CI and pre-commit setup.
- Smoke tests (`qonto_banking/tests/test_app.py`): app installation, hooks
  metadata, module registration and resolvability of all scheduler events.
- Maintainer attribution, status badges and a commercial support section in the
  README; copyright holder and legal notice made explicit.
- Warranty and liability section in the README, based on the AGPL-3.0 notice.
- DocTypes `Qonto Settings` (Single) and `Qonto Sync Log` per SPEC.md sections 2
  and 6, with tests guarding their field, permission and read-only invariants.
- `before_tests` hook so the test runner can build ERPNext-dependent test records.
- Help section in Qonto Settings linking to the setup guide, the issue tracker
  and commercial support.
- Qonto API client (`api/client.py`) per SPEC.md section 3: raw `login:secret`
  auth, sandbox support, pagination via `meta.next_page`, retry with exponential
  backoff on 429 and 5xx, `QontoApiError` carrying status code and body.
- Sync worker (`sync.py`) per SPEC.md sections 4 to 6: scheduler and manual entry
  points, cursor with a three-day overlap, deduplication on `transaction_id`,
  per-transaction error isolation, sync log per run, log retention cleanup.
- Plainer field labels and help texts in Qonto Settings.
- Scheduler events: hourly sync and daily sync-log cleanup (SPEC.md section 7).
- Buttons **Test Connection** and **Link Bank Accounts** in Qonto Settings, plus a
  guard that refuses to enable importing while a linked account has no ledger
  account.
- Currency checks: linking shows each Qonto account's currency, Test Connection
  reports accounts whose ledger currency differs, and the sync fails a run with
  one clear message instead of one error per transaction.

### Notes

- Verified against the production Qonto API: transactions imported, a second run
  imported nothing new, and no credential appeared in any log.
- Not yet exercised through a month-end close. Treat 0.1.0 as ready to evaluate,
  not as ready to depend on.

[Unreleased]: https://github.com/itsupport-onl/erpnext_qonto_banking/compare/v0.5.0...HEAD
[0.5.0]: https://github.com/itsupport-onl/erpnext_qonto_banking/compare/v0.4.1...v0.5.0
[0.4.1]: https://github.com/itsupport-onl/erpnext_qonto_banking/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/itsupport-onl/erpnext_qonto_banking/compare/v0.3.1...v0.4.0
[0.3.1]: https://github.com/itsupport-onl/erpnext_qonto_banking/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/itsupport-onl/erpnext_qonto_banking/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/itsupport-onl/erpnext_qonto_banking/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/itsupport-onl/erpnext_qonto_banking/releases/tag/v0.1.0
