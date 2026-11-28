### Upgrading from 0.4

Up to 0.4 the Qonto account id and the import cursor lived in two ERPNext fields that every
banking integration shares. `bench migrate` creates a **Bank Integration Account** for each
bank account the Qonto sync fed, with id and cursor, so the import carries on where it
stopped. Because Plaid writes the same fields, an account is switched on only where the data
proves Qonto fed it: a sync log of a run that reached Qonto, or transactions with Qonto's
ids. Every other account gets its Bank Integration Account switched off and an Error Log
entry; open it, and tick **Imports transactions** if it is a Qonto account or delete it if
another integration owns the bank account. The old fields are left as they are.

# Qonto Banking for ERPNext

[![CI](https://github.com/itsupport-onl/erpnext_qonto_banking/actions/workflows/ci.yml/badge.svg)](https://github.com/itsupport-onl/erpnext_qonto_banking/actions/workflows/ci.yml)
[![License: AGPL v3](https://img.shields.io/badge/license-AGPL--3.0-blue.svg)](license.txt)
[![ERPNext v15 and v16](https://img.shields.io/badge/ERPNext-v15%20%7C%20v16-0089ff.svg)](https://erpnext.com)
[![Commercial support](https://img.shields.io/badge/commercial%20support-itsupport.online-1f883d.svg)](https://itsupport.online/)

Your [Qonto](https://qonto.com) transactions land in ERPNext by themselves, ready for
reconciliation — no CSV exports, no MT940 files, no manual upload every morning.

Built and maintained by **[itsupport.online](https://itsupport.online/)** — ERPNext,
network and IT security specialists from Berlin. Free to use forever;
[commercial support](#commercial-support) is there when you want someone else to run it.

> **Status: pre-1.0.** The app imports real transactions from the production Qonto API
> and its behaviour is covered by tests. It has not been through a month-end close, and
> no version has been tagged. Please read
> [Warranty and liability](#warranty-and-liability) before relying on it.

## What changes for you

Today someone downloads a statement from Qonto and imports it into ERPNext, on a rhythm
that depends on whoever remembers. With this app, completed Qonto transactions appear as
`Bank Transaction` records within the hour, every hour, and your team opens the **Bank
Reconciliation Tool** to a list that is already current.

Everything after that is unchanged. The app hands you the bank side of the reconciliation
and stops there.

## What it will never do

This is the important half, because it is what you are being asked to trust.

- **It never books anything.** No Journal Entries, no Payment Entries, no automatic
  matching, no guessing at accounts. Every posting decision stays with your team.
- **It cannot move money.** The Qonto API key is used for reading only. The app has no
  code that could initiate a transfer, and Qonto issues read-scoped keys for this.
- **It sends nothing anywhere.** Transactions go from Qonto into your own ERPNext. No
  third-party service, no analytics, no telemetry.
- **It does not delete or change what is already there.** It only inserts transactions
  it has not seen before.

## What you decide before it runs

Four decisions, none of which the software can make for you.

| Decision | Why it matters |
|---|---|
| **Which ledger account** each Qonto account posts to | This is the account your bank balance reconciles against. One ledger account per bank account — ERPNext does not allow sharing |
| **Which currency** that ledger account is kept in | It must match the Qonto account. ERPNext refuses to book a EUR transaction into an account kept in another currency, and the import will fail loudly rather than convert anything |
| **From which date** to import | The first import starts here. Choose the beginning of the period you still need to reconcile, not the account opening date |
| **Which company** each Qonto account belongs to | Every company with its own Qonto account gets its own **Qonto Organization**. A bank account is only ever synced with the organization of its own company |
| **Who may see the credentials** | Qonto Organization and Qonto Settings are restricted to *System Manager* and *Accounts Manager*. The organization holds the API credentials |

Until the first two are done, the automatic import refuses to switch on and tells you
which accounts are still incomplete. That is deliberate: a half-configured import that
silently produces nothing is worse than one that says why.

## Everyday operation

Once running, there is nothing to do. What to look at when you want to check:

- **Qonto Sync Log** — one entry per run and account, newest first, with counts of new,
  skipped and failed transactions. Entries older than 90 days are removed automatically.
  A run is `Success`, `Partial` (some transactions failed) or `Failed`.
- **Import transactions automatically** — the switch on each Qonto Organization. Turning
  it off pauses that company's import without touching credentials or configuration, for
  instance while closing a period. Manual runs remain possible while it is off.
- **Last sync** on the organization shows when one of its accounts was last processed.

Skipped transactions are normal: every run re-reads the last three days (the overlap window
in Qonto Settings), so late-settling transactions are not missed. Anything already imported
is recognised by its Qonto transaction id and ignored, so nothing is ever duplicated.

## Where each field comes from

Useful when a description reads oddly or a reference is missing.

| In ERPNext | From Qonto |
|---|---|
| Date | `settled_at`, converted from UTC to your site's timezone before the day is taken |
| Deposit / Withdrawal | `amount`, placed on the side given by `side` (credit or debit) |
| Description | `label`, with the Qonto `note` appended on a second line when present |
| Reference Number | `reference` — often empty; Qonto does not require it |
| Party Name | `clean_counterparty_name`, falling back to `label` |
| Party IBAN | Only present for transfers and direct debits, never for card payments |
| Transaction Type | `operation_type` (`card`, `transfer`, `direct_debit`, `qonto_fee`, …) |

Only transactions Qonto reports as **completed** are imported. Pending authorisations are
ignored until they settle.

## Reconciliation

Imported transactions appear in the **Bank Reconciliation Tool** like any other bank feed:
match them against Payment Entries, Sales or Purchase Invoices, or create the
counter-booking from there. This app intentionally stays out of that step.

## When something looks wrong

Start at the **Qonto Sync Log** list.

| What you see | What it means |
|---|---|
| The import cannot be switched on | A linked account has no ledger account yet, or nothing is linked at all. The message names the accounts |
| `Failed`, one message about currencies | The ledger account is kept in a different currency than the Qonto account. Assign a matching one — *Test Connection* lists every mismatch |
| `Partial` | Some transactions could not be imported; the details name them, the full trace is in **Error Log**. The cursor stays put, so the next run retries them |
| `Failed`, credentials rejected | Wrong or revoked API key. Qonto answers 401 |
| `Failed`, no Qonto Organization for a company | The bank account belongs to a company that has no Qonto Organization yet. Create one, or move the bank account to the right company |
| No log entries at all | The scheduler is not running (your administrator: `bench doctor`), or no account carries a Qonto id |
| Everything skipped, nothing new | Normal. The three-day overlap re-read transactions that were already there |
| `Partial`, "without id" or "no settlement date" | Qonto sent a transaction without its id or without `settled_at`. It is not imported: without an id it could not be recognised again, without a date it belongs to no period. The run retries it; if it persists, ask Qonto support |

The app never writes credentials to its own logs (but see the note on developer mode under
[Data protection and credentials](#data-protection-and-credentials)). If you attach a log
to a support request, still check it for IBANs, counterparty names and amounts first.

## Data protection and credentials

- **What is fetched:** the transactions of the bank accounts you linked, including
  counterparty names and IBANs. That is personal data under the GDPR, and it stays in
  your ERPNext — the app has no other destination.
- **Where the API key lives:** in an encrypted Password field on your site. It is not
  shown again after saving, does not appear in logs, error reports or exports, and is
  never written to this repository. See [SECURITY.md](SECURITY.md).
- **Revoking access:** delete the key in the Qonto app. The next run fails with a clear
  message; nothing already imported is affected.
- **Never run production with `developer_mode` on.** With developer mode switched on,
  Frappe writes the local variables of a failing request into the **Error Log**, and that
  includes the submitted form. Saving a Qonto Organization that fails for an unrelated
  reason (a mistyped company, say) can then leave the API secret key there in plain text.
  This is Frappe's behaviour, not something the app logs; the app's own log entries never
  contain credentials. If developer mode was on while you entered a key, check the Error
  Log, delete such entries and consider rotating the key in the Qonto app.

## Setup

For whoever administers your ERPNext.

**Requirements:** Frappe Framework and ERPNext **v15 or v16** — both are exercised by CI
on every change — plus a Qonto Business account with an API key. Python comes with your
Frappe installation and is not a separate decision (v15 runs on 3.10–3.14, v16 requires
3.14). No third-party Python dependencies beyond what Frappe ships.

```bash
bench get-app https://github.com/itsupport-onl/erpnext_qonto_banking.git
bench --site <your-site> install-app qonto_banking
bench --site <your-site> migrate
```

Then create a **Qonto Organization** — the **Qonto Banking** entry on the apps screen,
the search bar (`Ctrl + G`) or `/app/qonto-organization/new` — for the company that owns
the Qonto account. The company cannot be changed afterwards; another company gets its own
organization:

1. Pick the **Company**. One organization per company; the record is named after it.
2. **Enter the API login and secret key** from the Qonto app
   (*Settings → Integrations and Partnerships → API key*).
3. Set **Import transactions from**.
4. Optional: tick **Use Qonto's test environment** and add the sandbox token to rehearse
   the whole setup against Qonto's sandbox.
5. **Test Connection** — reports the organization, how many accounts Qonto knows about,
   and any account whose ledger currency does not match. The button saves the form for
   you if needed.
6. **Link Bank Accounts** — matches Qonto accounts to ERPNext `Bank Account` records of
   this company by their Qonto account id, then by IBAN (only accounts no other source
   imports into), and creates what is missing with the company set. Every link is a
   **Bank Integration Account**: it records which Qonto account feeds which bank account
   and how far the import has got. The summary lists every account with its currency.
7. Open each new **Bank Account**, pick an **Account** from the chart of accounts *in
   that currency*, and tick **Is Company Account**. ERPNext refuses a company bank
   account without a ledger account, which is why new ones start incomplete.
8. Tick **Import transactions automatically**.

**Qonto Settings** (`/app/qonto-settings`) holds what applies to every organization: the
overlap window and how long sync logs are kept. The defaults are fine to start with.

### Several companies on one site

Each company with its own Qonto account gets its own Qonto Organization with its own
credentials, start date and switch. The boundary is the bank account's **Company**: a bank
account is synced with the organization of that company and never with another one's, and
a company without an organization is reported in the sync log rather than served with
someone else's key. A Qonto account can be linked to one company only; linking it a second
time from another organization is refused.

To run one company by hand:

```bash
bench --site <your-site> execute qonto_banking.sync.sync_all --kwargs "{'company': 'Your Company'}"
```

### Upgrading from 0.3 or earlier

Credentials used to live in Qonto Settings, one set per site. `bench migrate` moves them
into a Qonto Organization for the company whose bank accounts are linked to Qonto (falling
back to the old *Company for new bank accounts* field), keeps the automation switch as it
was, and removes the secret from the old place. Nothing needs to be re-entered. If linked
bank accounts belong to several companies the patch leaves everything untouched and writes
an Error Log entry, because it cannot know which company the key belongs to — create the
organizations by hand in that case.

Before handing over to the scheduler, run it once by hand and compare the result against
a real statement:

```bash
bench --site <your-site> execute qonto_banking.sync.sync_all
```

A manual run works while the automatic import is still off. Start with a narrow **Import
transactions from** window so the result can be checked line by line, then widen it —
re-running never duplicates anything.

## Use by AI assistants (MCP)

ERPNext 16 ships an MCP server through which an assistant such as Claude Desktop reads and
changes documents and calls whitelisted methods, over the same REST v2 paths the web form
uses and as the user the API key belongs to. The app needs nothing of its own for that:
every action of **Qonto Organization** is a whitelisted method that answers with a result
object, and the form buttons do nothing more than call those methods. The user behind the
API key needs the role **Accounts Manager** or **System Manager**.

| Task | MCP tool | What runs behind it |
|---|---|---|
| Read a company's setup | `get_document` Qonto Organization | Password fields come back masked |
| Create the setup for a company | `create_document` Qonto Organization | `company` is the name; one per company |
| Change settings, set credentials | `update_document` Qonto Organization | Saves like the form, with the same guard when switching the import on; Password fields can be written and are never read back |
| Where does this company stand? | `call_document_method` `status` | Switch, credentials present, start date, last sync, linked bank accounts with cursor and running jobs, setup problems in plain text, last five sync-log rows, count of failed runs. Read-only |
| Test the connection | `call_document_method` `test_connection` | Like the button: organization name, account count, currency warnings |
| Take over bank accounts from Qonto | `call_document_method` `link_bank_accounts` | Like the button: creates or matches bank accounts of this company only. POST, write permission |
| Import now | `call_document_method` `sync_now` | Queues one background job per complete bank account of the company, also while the switch is off; result afterwards through `status` or the log. POST, write permission |
| Logs, transactions, accounts | `list_documents` Qonto Sync Log (filter `company`), Bank Transaction, Bank Integration Account (filter `provider` = Qonto, `company`) | Standard lists |
| Site-wide options | `get_document` / `update_document` Qonto Settings | Overlap window, log retention |
| Field descriptions | `get_doctype_schema` | For forms and checks |

Reading a method's result over the API needs read permission on the organization. The two
actions that change something, `link_bank_accounts` and `sync_now`, accept POST only and
insist on write permission themselves, whichever endpoint calls them. The guard that switches the import back off while a bank
account is incomplete reports through the server messages of the save; `status` lists the
same problems as plain sentences. The test suite calls every method as an Accounts Manager
through the same checks the REST endpoint applies, so an action that only works for
Administrator cannot slip in.

## How the import works

| Step | Behaviour |
|---|---|
| Trigger | Hourly, for every Qonto Organization whose switch is on, one background job per bank account of that company. A job still running is not started twice, and the worker itself holds a lock per bank account, so a manual run and a scheduled one cannot import the same window at once |
| Credentials | Those of the Qonto Organization of the bank account's company — no other |
| Cursor | **Imported Up To** of the bank account's Bank Integration Account minus the overlap window (3 days by default); the first run uses the organization's **Import transactions from** |
| Filter | Qonto `status=completed` only, sorted `settled_at:asc`, 100 per page. Anything the server sends with another status is ignored, not imported |
| Dedup | Skip if a `Bank Transaction` with the same `transaction_id` exists — the overlap costs nothing |
| Errors | Per-transaction isolation: one bad record is logged and skipped, the rest import, the run ends `Partial`. A transaction without an id or without `settled_at` counts as such an error, never as already imported |
| Cursor advance | Only after a clean run, so a failed transaction cannot slide out of the window unnoticed |
| Result | `Bank Transaction` inserted and submitted, status `Unreconciled` |

The full algorithm and the DocType definitions are in [SPEC.md](SPEC.md).

## Screenshots

_To be added (`docs/screenshots/`)._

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

See [CONTRIBUTING.md](CONTRIBUTING.md) for conventions and the test strategy. Tests always
mock the Qonto API — they never touch the real service.

## Roadmap

| Phase | Scope |
|---|---|
| 1 (MVP) | Scheduled transaction sync into `Bank Transaction` — **done, pre-1.0** |
| 1.1 | Several companies on one site, one Qonto Organization each — **done (0.4)** |
| 2 | Attachments and receipts from Qonto |
| 3 | Webhooks instead of polling |
| 4 | Auto-matching rules and Qonto labels |

Out of scope for now: OAuth.

## Commercial support

This app is free software and stays that way — install it, run it, fork it, no strings
attached. Bug reports and pull requests are handled here in the repository, free of
charge (see [CONTRIBUTING.md](CONTRIBUTING.md)).

If you would rather not run it yourself, the people who build it can do it for you.
**[itsupport.online](https://itsupport.online/)** is an IT service provider from Berlin
working on ERPNext, networks and IT security:

| Service | What that means |
|---|---|
| **Installation & onboarding** | Bench installation, Qonto API setup, mapping of bank and ledger accounts on your site |
| **Hosting & operations** | Managed ERPNext, updates, backups, monitoring, scheduler health |
| **Custom development** | Roadmap features pulled forward, extra fields, other banks, tailored matching logic |
| **Support & training** | Reconciliation questions, migration away from manual statement imports |

**Get in touch:** [itsupport.online](https://itsupport.online/) ·
<tickets@itsupport.onl> · +49 (0)30 2359 0378 1

## License

[AGPL-3.0](license.txt) — © Coozinha UG (haftungsbeschränkt), Berlin, trading as
[itsupport.online](https://itsupport.online/), and contributors.

Legal notice / Impressum: <https://itsupport.online/impressum/>

## Warranty and liability

This program is free software: you can redistribute it and/or modify it under the terms
of the GNU Affero General Public License as published by the Free Software Foundation,
either version 3 of the License, or (at your option) any later version.

This program is distributed in the hope that it will be useful, but **WITHOUT ANY
WARRANTY**; without even the implied warranty of **MERCHANTABILITY** or **FITNESS FOR A
PARTICULAR PURPOSE**. See the GNU Affero General Public License for more details —
sections 15 and 16 of [license.txt](license.txt) carry the full disclaimer of warranty
and limitation of liability.

You should have received a copy of the GNU Affero General Public License along with this
program. If not, see <https://www.gnu.org/licenses/>.

### What this means in practice

This app touches accounting data. It only creates `Bank Transaction` records — it never
books anything, never posts to a ledger, and has no write access to your bank account.
Even so:

- **Check what it imports.** Amounts, dates, debit/credit sides and duplicates are your
  responsibility to verify. Your bank statement is the authoritative record, not what
  this app wrote into ERPNext.
- **Reconciliation decisions stay with you** and your accountant. The app deliberately
  makes none of them.
- **This is not tax or accounting advice.** Whether a booking is correct under the rules
  of your jurisdiction is not something software can answer for you.
- **Rehearse against the Qonto sandbox first**, and against a copy of your site before
  you point it at production data.

Using it is your decision and your risk. If you want someone to carry part of that risk
contractually, that is what a support agreement is for — see
[Commercial support](#commercial-support).

## Trademarks

This project is not affiliated with, endorsed by, or sponsored by Qonto (Olinda SA) or
Frappe Technologies. "Qonto", "ERPNext" and "Frappe" are trademarks of their respective
owners and are used here only to describe what the software interoperates with.
