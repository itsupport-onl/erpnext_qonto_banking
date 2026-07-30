# Qonto Banking for ERPNext

[![CI](https://github.com/itsupport-onl/qonto_banking/actions/workflows/ci.yml/badge.svg)](https://github.com/itsupport-onl/qonto_banking/actions/workflows/ci.yml)
[![License: AGPL v3](https://img.shields.io/badge/license-AGPL--3.0-blue.svg)](license.txt)
[![ERPNext v15](https://img.shields.io/badge/ERPNext-v15-0089ff.svg)](https://erpnext.com)
[![Commercial support](https://img.shields.io/badge/commercial%20support-itsupport.online-1f883d.svg)](https://itsupport.online/)

Sync bank transactions from the [Qonto](https://qonto.com) Business API into ERPNext
`Bank Transaction` records, ready to be reconciled with ERPNext's built-in
**Bank Reconciliation Tool**.

Built and maintained by **[itsupport.online](https://itsupport.online/)** — ERPNext,
network and IT security specialists from Berlin. Free to use forever;
[commercial support](#commercial-support) is there when you want someone else to run it.

> **Status: early development.** This repository currently contains the app skeleton,
> the implementation spec ([SPEC.md](SPEC.md)) and the project memory for AI-assisted
> development ([CLAUDE.md](CLAUDE.md)). Phase 1 (MVP) is not implemented yet — do not
> use in production.

## What it does

- Fetches **completed** Qonto transactions per bank account on a schedule (hourly).
- Creates one submitted `Bank Transaction` per Qonto transaction, status `Unreconciled`.
- Deduplicates on the Qonto transaction `id` (stored in `Bank Transaction.transaction_id`),
  so overlapping sync windows and re-runs never create duplicates.
- Keeps a per-run audit trail in a `Qonto Sync Log` DocType.

## What it deliberately does not do

- **It never books anything.** No Journal Entries, no Payment Entries, no matching rules.
  Reconciliation stays in ERPNext core, where you can review every match.
- No write access towards Qonto — the integration is read-only on the banking side.

## Requirements

- Frappe Framework v15 (v16 compatibility is kept in mind)
- ERPNext v15
- Python 3.10+
- A Qonto Business account with an API key
  (Qonto app → *Settings → Integrations and Partnerships → API key*)

No third-party Python dependencies beyond what Frappe already ships.

## Installation

```bash
bench get-app https://github.com/itsupport-onl/qonto_banking.git
bench --site <your-site> install-app qonto_banking
bench --site <your-site> migrate
```

## Configuration

1. Open **Qonto Settings** (Single DocType, restricted to System Manager / Accounts Manager).
2. Enter the API **login** and **secret key** from the Qonto app. The secret is stored in an
   encrypted Password field — it is never written to logs, error reports or this repository.
3. Optional: enable **Sandbox Mode** and add the staging token to test against
   Qonto's sandbox instead of production.
4. Set **Sync Start Date** (lower bound for the very first import) and the **Company**.
5. Click **Test Connection** — it calls `GET /v2/organization` and reports the organization
   name and number of accounts.
6. Click **Link Bank Accounts** — matches Qonto accounts to ERPNext `Bank Account` records
   by `integration_id`, then by IBAN, and creates missing ones.
7. Open each linked **Bank Account** and set its GL **Account**. Accounts without a GL account
   are skipped by the sync (and reported in the sync log).
8. Tick **Enabled** to activate the scheduled sync.

Manual run for testing:

```bash
bench --site <your-site> execute qonto_banking.sync.sync_all
```

## How the sync works

| Step | Behaviour |
|---|---|
| Cursor | `Bank Account.last_integration_date` minus a 3-day overlap window; first run uses `sync_start_date` |
| Filter | Qonto `status=completed` only, sorted `settled_at:asc`, 100 per page |
| Dedup | Skip if a `Bank Transaction` with the same `transaction_id` already exists |
| Errors | Per-transaction isolation — one bad record never aborts the run; the run is logged as `Partial` |
| Result | `Bank Transaction` inserted and submitted, `Unreconciled` |

Field mapping and the full algorithm are documented in [SPEC.md](SPEC.md).

## Reconciliation

Imported transactions appear in **Bank Reconciliation Tool** like any other bank feed:
match them against Payment Entries, Sales/Purchase Invoices or create the counter-booking
from there. This app intentionally stays out of that step.

## Screenshots

_To be added once the UI exists (`docs/screenshots/`)._

## Development

```bash
bench --site dev.localhost install-app qonto_banking
bench --site dev.localhost set-config developer_mode 1   # required for DocType JSON export
bench --site dev.localhost migrate
bench --site dev.localhost run-tests --app qonto_banking
```

Install the pre-commit hooks before your first commit:

```bash
pip install pre-commit && pre-commit install
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for coding conventions and the test strategy.
Tests always mock the Qonto API — they never hit the real service.

## Security

Never commit credentials. API login, secret key, staging tokens and site credentials
belong into the Frappe site (encrypted Password fields / `site_config.json`), which is
excluded via `.gitignore`. To report a vulnerability, see [SECURITY.md](SECURITY.md).

## Roadmap

| Phase | Scope |
|---|---|
| 1 (MVP) | Scheduled transaction sync into `Bank Transaction` — *in progress* |
| 2 | Attachments / receipts from Qonto |
| 3 | Webhooks instead of polling |
| 4 | Auto-matching rules and Qonto labels |

Out of scope for now: multiple Qonto organizations, OAuth.

## Commercial support

This app is free software and stays that way — install it, run it, fork it, no strings
attached. Bug reports and pull requests are handled here in the repository, free of
charge (see [CONTRIBUTING.md](CONTRIBUTING.md)).

If you would rather not run it yourself, the people who build it can do it for you.
**[itsupport.online](https://itsupport.online/)** is an IT service provider from Berlin
working on ERPNext, networks and IT security:

| Service | What that means |
|---|---|
| **Installation & onboarding** | Bench installation, Qonto API setup, mapping of bank and GL accounts on your site |
| **Hosting & operations** | Managed ERPNext, updates, backups, monitoring, scheduler health |
| **Custom development** | Roadmap features pulled forward, extra fields, other banks, tailored matching logic |
| **Support & training** | Reconciliation questions, migration away from manual bank statement imports |

**Get in touch:** [itsupport.online](https://itsupport.online/) ·
<info@itsupport.onl> · +49 (0)30 2359 0378 1

Maintainer: Jan Kube, [itsupport.online](https://itsupport.online/).

## License

[AGPL-3.0](license.txt) — © Coozinha UG (haftungsbeschränkt), Berlin, trading as
[itsupport.online](https://itsupport.online/), and contributors.

Legal notice / Impressum: <https://itsupport.online/impressum/>

## Disclaimer

This project is not affiliated with, endorsed by, or sponsored by Qonto (Olinda SA)
or Frappe Technologies. "Qonto" and "ERPNext" are trademarks of their respective owners.
