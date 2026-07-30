# Changelog

All notable changes to this project are documented here.
The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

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

[Unreleased]: https://github.com/itsupport-onl/qonto_banking/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/itsupport-onl/qonto_banking/releases/tag/v0.1.0
