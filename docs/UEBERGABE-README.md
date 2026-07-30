# Übergabe an Claude Code — qonto_banking

Dieses Paket enthält alles, was Claude Code braucht, um Phase 1 (MVP) der
Qonto-Integration zu bauen:

- **CLAUDE.md** — Projektgedächtnis für Claude Code: Architektur-Entscheidungen,
  Qonto-API-Fakten, ERPNext-Integrationspunkte, Bench-Kommandos, Konventionen.
  Claude Code liest diese Datei bei jedem Start automatisch.
- **SPEC.md** — die Implementierungs-Spezifikation mit DocTypes, Sync-Algorithmus,
  Feld-Mapping, Tests und Abnahmekriterien.
- Das ausführliche Konzept (`konzept-qonto-erpnext-integration.md`) liegt zusätzlich
  im Claude-Projekt „ERPnext" — für Claude Code nicht nötig, CLAUDE.md + SPEC.md genügen.

## Voraussetzung: Frappe-Entwicklungsumgebung

Claude Code braucht eine laufende Bench mit ERPNext, damit es installieren, migrieren
und Tests ausführen kann. Falls noch nicht vorhanden, ist der Docker-Weg der schnellste:
https://github.com/frappe/frappe_docker (Ordner `development/`, VS-Code-Devcontainer)
oder klassisch `bench init` nach https://docs.frappe.io/framework/user/en/installation —
mit einer Dev-Site (z. B. `dev.localhost`), auf der ERPNext installiert ist.

## Schritte

1. App-Gerüst erzeugen (im Bench-Verzeichnis):

   ```bash
   bench new-app qonto_banking     # Title: Qonto Banking, License: AGPL-3.0
   bench --site dev.localhost install-app qonto_banking
   bench --site dev.localhost set-config developer_mode 1
   ```

2. `CLAUDE.md` und `SPEC.md` aus diesem Paket in das App-Verzeichnis kopieren
   (`frappe-bench/apps/qonto_banking/`) und committen.

3. Claude Code im App-Verzeichnis starten:

   ```bash
   cd apps/qonto_banking
   claude
   ```

4. Kickoff-Prompt einfügen (kannst du wörtlich übernehmen):

   > Lies CLAUDE.md und SPEC.md vollständig. Implementiere Phase 1 (MVP) gemäß
   > SPEC.md in dieser Reihenfolge: (1) DocTypes Qonto Settings und Qonto Sync Log,
   > (2) API-Client api/client.py mit Tests, (3) Sync-Worker sync.py mit Tests,
   > (4) hooks.py Scheduler-Einträge, (5) Buttons „Test Connection" und
   > „Link Bank Accounts", (6) README.md. Meine Dev-Site heißt dev.localhost.
   > Führe nach jedem Schritt bench --site dev.localhost migrate und die Tests aus.
   > Committe nach jedem abgeschlossenen Schritt. Halte dich strikt an die
   > Abnahmekriterien in SPEC.md Abschnitt 9 und frage nach, bevor du von der
   > Spec abweichst.

   (Site-Namen ggf. anpassen.)

5. Danach gegen die echte Welt testen: Qonto-API-Key aus der Qonto-App
   (*Settings → Integrations and Partnerships → API key*) in „Qonto Settings"
   eintragen, „Test Connection", „Link Bank Accounts", dann
   `bench --site dev.localhost execute qonto_banking.sync.sync_all`.
   Alternativ zuerst mit der Qonto-Sandbox (Developer Portal:
   https://developers.qonto.com/, Staging-Token in den Settings).

## Tipps für die Session

- Schrittweise abnehmen: nach jedem der sechs Schritte kurz Code und Testlauf
  anschauen, statt alles am Stück generieren zu lassen.
- Bei API-Detailfragen kann Claude Code die Qonto-Doku selbst nachlesen —
  der maschinenlesbare Index steht in CLAUDE.md (docs.qonto.com/llms.txt).
- Wenn das MVP steht: GitHub-Repo anlegen, pushen, und für Phase 2–4
  (Belege, Webhooks, Auto-Matching) einfach wieder hier andocken — das Konzept
  mit den Ausbaustufen liegt im Claude-Projekt.
