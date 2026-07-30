# Changelog

All notable changes to this project are documented here.
The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Frappe v15 app skeleton (`qonto_banking` package, `hooks.py`, `pyproject.toml`).
- Implementation spec (`SPEC.md`) and project memory (`CLAUDE.md`).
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

### Notes

- Phase 1 (MVP): scheduled sync of Qonto transactions into `Bank Transaction`
  is specified but not implemented yet.

[Unreleased]: https://github.com/itsupport-onl/qonto_banking/commits/main
