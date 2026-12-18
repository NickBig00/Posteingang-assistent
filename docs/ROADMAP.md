# ROADMAP – Posteingangs-Assistent (Demo V1)

Jeder Meilenstein wird einzeln umgesetzt, auf eigenem Branch, mit Pull Request. Abhaken erst, wenn alle Akzeptanzkriterien erfüllt und Tests grün sind.

---

## [x] M0 – Projektgerüst

- Projektstruktur (`app/`, `app/llm/`¹, `app/rules/`, `profiles/`, `prompts/`, `samples/`, `tests/`, `docs/`)
- `pyproject.toml` mit uv, ruff, pytest
- FastAPI-App mit Health-Endpoint und leerer Startseite
- `.gitignore` inkl. `.env`, `.env.example` ohne echte Werte
- GitHub Action: ruff + pytest bei jedem Push und PR
- README mit Kurzbeschreibung und lokalem Start

**Akzeptanz:** `uv run pytest` und `uv run ruff check` laufen grün, lokal und in GitHub Actions. App startet und Health-Endpoint antwortet.

¹ Heute `app/core/llm/` (modularer Monolith, siehe `CLAUDE.md`).

## [x] M1 – Datenmodell und Audit-Log

- SQLModel-Modelle gemäß SPEC Abschnitt 6, SQLite
- `AuditEntry` technisch unveränderlich (kein Update/Delete über die Anwendung)
- Hilfsfunktion zum Schreiben von Audit-Einträgen

**Akzeptanz:** Tests für Anlegen, Statusübergänge und Unveränderlichkeit des Audit-Logs.

## [x] M2 – Synthetische Beispieldaten

- 20–30 fiktive Eingänge für das Fitnessstudio-Profil: `.eml`-Dateien und einige PDFs, über alle Dokumenttypen verteilt, inkl. schwieriger Fälle (unklare Kündigung, fehlende Mitgliedsnummer, Mischformen)
- Fiktive Mitglieder- und Vertragsdaten als Seed
- `labels.json` mit erwartetem Typ und erwarteten Feldern
- Sicherstellen, dass alle Daten erkennbar fiktiv sind (z. B. Domains `@example.com`)

**Akzeptanz:** Datensatz vollständig gelabelt; Test prüft, dass jede Beispieldatei ein Label hat.

## [x] M3 – Eingang und Normalisierung

- Upload für `.eml`, PDF, PNG/JPG
- Import aller Beispieldaten per Befehl und per Button
- Textextraktion aus E-Mail-Body, Anhängen und PDFs

**Akzeptanz:** Alle Beispieldateien werden importiert und liefern nicht-leeren Text. Tests vorhanden.

## [x] M4 – Branchenprofil und LLM-Interface

- YAML-Schema für Profile + `profiles/fitness.yaml` gemäß SPEC Abschnitt 4
- Profil-Loader mit Validierung
- LLM-Interface, `FakeProvider` und ein echter Provider (per Umgebungsvariable wählbar)
- Prompt-Dateien mit Versionsnummer

**Akzeptanz:** Ungültige Profile werden mit klarer Fehlermeldung abgelehnt. Tests laufen ausschließlich mit `FakeProvider`.

## [x] M5 – Klassifizierung und Extraktion

- Klassifizierung mit Konfidenz, Extraktion der Felder je Typ
- Pydantic-Validierung, ein Retry bei ungültiger Ausgabe, danach `needs_manual_review`
- Audit-Eintrag für jeden LLM-Schritt

**Akzeptanz:** Pipeline läuft für alle Beispieldaten durch. Audit-Einträge vollständig.

## [x] M6 – Regelprüfung

- Regel-Engine (reiner Python-Code), Regeln per Profil konfiguriert
- Regeln aus SPEC: Kündigungsfrist und frühestmögliches Vertragsende, Pflichtfelder, Zeitraum Vertragspause, Rechnungs-Plausibilität
- Ergebnis je Regel mit Begründung

**Akzeptanz:** Umfangreiche Unit-Tests inkl. Grenzfälle (Monatsenden, Schaltjahre, fehlende Daten).

## [x] M7 – Vorschläge und Antwortentwürfe

- Aktionsvorschlag je Typ aus dem Profil
- Antwortentwurf auf Basis der Vorlagen, Regelergebnisse fließen ein (z. B. berechnetes Vertragsende)
- Kennzeichnung als KI-Vorschlag

**Akzeptanz:** Jeder verarbeitete Eingang hat einen Vorschlag oder ist `needs_manual_review`.

## [x] M8 – Oberfläche mit Freigabe

- Posteingang, Detailansicht, Audit-Ansicht gemäß SPEC Abschnitt 9
- Freigeben, Bearbeiten, Verwerfen; keine Ausführung ohne Freigabe
- Hinweise zur KI-Nutzung in der UI

**Akzeptanz:** Kompletter Durchlauf in der UI möglich: Beispieldaten laden → prüfen → freigeben. Test, dass ohne Freigabe nichts ausgeführt wird.

## [x] M9 – Evaluation

- Skript, das die Pipeline gegen `labels.json` misst und einen Bericht erzeugt (Genauigkeit je Typ, Feld-Trefferquote, Fehlerliste)

**Akzeptanz:** Bericht wird erzeugt; Ergebnis im PR dokumentiert.

## [x] M10 – Löschkonzept und Datenschutz-Funktionen

- Konfigurierbare Aufbewahrungsdauer, Löschfunktion je Eingang
- Audit behält nach Löschung nur Hashes und Metadaten
- Prüfung, dass keine personenbezogenen Daten in Anwendungs-Logs landen

**Akzeptanz:** Tests für Löschung und Log-Inhalte.

## [x] M11 – IMAP-Anbindung

- Abruf aus einem Test-Postfach per IMAP (Zugangsdaten nur per Umgebungsvariable)

**Akzeptanz:** Neue Mails im Test-Postfach erscheinen im Posteingang.

## [x] M12 – Zweites Branchenprofil „Handwerksbetrieb“

- Neues Profil inkl. Beispieldaten und Labels, ohne Änderungen am Kern-Code

**Akzeptanz:** Profil per Konfiguration umschaltbar; Evaluation läuft für beide Profile.

---

## Offene Punkte für einen Echtbetrieb

Bewusste Vereinfachungen der Demo, die vor einem produktiven Einsatz gelöst werden müssen:

- [x] **Anmeldung und CSRF-Schutz:** erledigt mit `docs/ROADMAP_pilot.md` P1 (Konten mit Rollen `admin`/`editor`, Argon2id, serverseitige Sitzungen, CSRF-Token, echte Benutzernamen in Review und Audit).
- [x] **Migrationen:** erledigt mit `docs/ROADMAP_pilot.md` P2 (Alembic, `docs/MIGRATIONS.md`); Schemaänderungen brauchen kein Löschen der Datenbank mehr.
- [ ] **PostgreSQL:** Die Unveränderlichkeit des Audit-Logs ist auf Datenbankebene nur für SQLite (Trigger) umgesetzt; für PostgreSQL braucht es ein Gegenstück (Trigger oder Rechteentzug für UPDATE/DELETE). Der Pilot läuft mit SQLite.

---

## Ausbaustufe Echtbetrieb Posteingang (Planung Dezember 2026, noch nicht begonnen)

Aus der Planung übernommen (`docs/ENTSCHEIDUNGEN.md`, Abschnitt 2). Der Posteingang ist im
Pilot ausgeschaltet; diese Stufe beginnt erst nach dem Social-Media-Pilot. Vorher sind die
offenen Fragen in `docs/ENTSCHEIDUNGEN.md` (Abschnitt 9) zu klären. `docs/SPEC.md` beschreibt
diese Stufe noch nicht; Änderungen daran schlägt der jeweilige PR vor. Reihenfolge: erst der
Schutz der Daten (Anbieter, Vorfilter, Pseudonymisierung), dann die Funktionen.

## [x] M13 – KI-Anbieter für Echtbetrieb: Claude über AWS Bedrock (EU-Region)

- Neuer Anbieter im LLM-Interface (`app/core/llm/`), wählbar per `LLM_PROVIDER`, Region per
  Umgebungsvariable; nur EU-Regionen zulässig
- Start-Prüfung: Posteingang mit Kundendaten nur mit diesem Anbieter
- Fehlermeldungen und Audit wie bei den bestehenden Anbietern

**Akzeptanz:** Tests nur mit Fake/Stub; Start-Prüfung lehnt Nicht-EU-Regionen ab.

Umgesetzt (Dezember 2026): `LLM_PROVIDER=bedrock`, `app/core/llm/bedrock_provider.py` und
`bedrock_config.py`. Zusätzlich zur Region muss das Modell ein EU-Inferenzprofil sein (`eu.`),
weil eine einfache Modellkennung über den globalen Endpunkt außerhalb der EU laufen kann;
London und Zürich zählen nicht als EU. Offen: vor dem ersten Echtbetrieb im Smoke-Test prüfen,
dass der Bedrock-Endpunkt `bedrock-mantle` in der gewählten Region das EU-Profil annimmt und
`output_config.effort` akzeptiert (ein Test-Aufruf mit synthetischem Text).

## [x] M14 – Mailabruf ohne Änderung am Original-Postfach

Entscheidung des Product Owners (Dezember 2026, `docs/ENTSCHEIDUNGEN.md` 2): Der Abruf darf den
Gelesen-Status im Original-Postfach nicht ändern.

- Abruf weiter mit `BODY.PEEK[]`; kein `STORE +FLAGS (\Seen)` mehr, keine anderen Flags,
  kein Verschieben oder Löschen
- Auswahl neuer Mails nicht mehr über `UNSEEN`, sondern über die UID: verarbeitete Mails werden
  je Postfach mit `UIDVALIDITY` und UID in der eigenen Datenbank gemerkt (Alembic-Migration);
  ändert sich `UIDVALIDITY`, verhindert der bestehende Inhalts-Hash Dubletten
- Auch vom Nutzer bereits gelesene Mails werden abgerufen

**Akzeptanz:** Test mit Stub-Client, dass der Abruf keinen `STORE`-Befehl sendet und nur
`BODY.PEEK` nutzt; Test, dass eine bereits verarbeitete UID beim nächsten Lauf nicht erneut
importiert wird und neue UIDs ankommen; Migration getestet.

Umgesetzt (Dezember 2026): Ordner nur lesend (`EXAMINE`), `UID SEARCH ALL`, `BODY.PEEK[]`;
Merker `ImapProcessedUid` (Migration `0003`) mit pseudonymer Postfach-Kennung. Annahmen und die
offene Frage zum ersten Lauf: `docs/ENTSCHEIDUNGEN.md` 8.4.

## [x] M15 – Mehrere Postfächer

- Abruf aus mehreren Postfächern (Start: Info, Fitness, Rechnung); Postfach als Merkmal jedes
  Eingangs, Filter in der Liste
- Physio-, persönliche und private Postfächer sind ausgeschlossen
- UID-Merker aus M14 je Postfach

**Akzeptanz:** Tests für Abruf je Postfach, Zuordnung und dass nichts im Postfach geändert,
gelöscht oder verschoben wird.

Umgesetzt (Dezember 2026): `IMAP_MAILBOXES` mit Zugangsdaten je Postfach, nur `info`,
`fitness`, `rechnung` zulässig; Physio-, persönliche und private Postfächer werden abgelehnt.
Postfach-Spalte und Filter in der Liste (Migration `0004`). Dazu ein Stichtag für den ersten
Abruf (Standard: letzte 30 Tage, `IMAP_SINCE`). Annahmen: `docs/ENTSCHEIDUNGEN.md` 8.5.

## [x] M16 – OAuth-Anbindung Microsoft 365 (nur falls nötig)

- Nur, wenn die Postfächer des Kunden bei Microsoft 365 liegen (dort kein IMAP mit Passwort)
- Anmeldung per OAuth, Token nur auf dem Server, nie im Repository

**Akzeptanz:** Tests mit Stub; Anleitung zur Einrichtung in `docs/DEPLOYMENT.md`.

Umgesetzt (Dezember 2026), vorsorglich, solange der Anbieter der Postfächer offen ist:
`IMAP_AUTH=m365` (gemeinsam oder je Postfach) meldet sich per OAuth-Client-Credentials-Flow und
SASL XOAUTH2 an `outlook.office365.com` an; Zugangsdaten der App nur aus der Umgebung
(`M365_TENANT_ID`, `M365_CLIENT_ID`, `M365_CLIENT_SECRET`), das Zugriffstoken nur im
Arbeitsspeicher. Keine Änderung am Datenmodell, daher keine Migration. Einrichtung:
`docs/DEPLOYMENT.md`, Abschnitt „Postfächer bei Microsoft 365 (OAuth)“. Annahmen:
`docs/ENTSCHEIDUNGEN.md` 8.6.

## [x] M17 – Vorfilter Gesundheitsdaten vor jedem KI-Aufruf

- Deterministische Prüfung vor jedem KI-Aufruf; Mails mit Gesundheitsbezug gehen nicht an die
  KI, sondern in die manuelle Bearbeitung
- Vorschlag „ins Physio-Postfach verschieben“ (ausgeführt nur nach Freigabe durch einen Menschen)
- Audit-Eintrag ohne Inhalt

**Akzeptanz:** Gelabelter synthetischer Testsatz; Test, dass bei Treffer kein KI-Aufruf erfolgt.

## [x] M18 – Pseudonymisierung als zweite Sicherung

- Muster per Regeln (z. B. Telefon, IBAN, E-Mail), Namen per lokalem Modell plus Abgleich mit der
  Mitgliederliste; Rückübersetzung nur in der Anwendung
- Eigene Evaluation (Erkennungsrate, Fehlalarme) mit Bericht unter `docs/evaluation/`

**Akzeptanz:** Bericht erzeugt; Tests, dass pseudonymisierte Daten an das LLM gehen.

Umgesetzt (Dezember 2026): `app/core/pseudonymization.py` ersetzt E-Mail, Telefon, IBAN und
Namen (regelbasierte lokale Namenserkennung plus Mitgliederliste) vor jedem KI-Aufruf des
Posteingangs durch Platzhalter; zurückübersetzt wird nur in der Anwendung. Bericht:
`docs/evaluation/pseudonymisierung.md`. Annahmen und offene Fragen (statistisches Namensmodell,
Anschriften, OCR-Bilder): `docs/ENTSCHEIDUNGEN.md` 8.8.

## [x] M19 – Überblick: Kategorie und Relevanz

- Kategorie mit Unterkategorien (Vorschlag: Mitglieder, Finanzen, Lieferanten und Partner,
  Behörden und Versicherungen, Physio-Hinweis, Werbung und Newsletter, Sonstiges; endgültig mit
  der Büro-Mitarbeiterin festlegen)
- Relevanz: heute / diese Woche / nur Info / unwichtig; harte Dringlichkeit (Fristen, Mahnungen)
  per Code, die KI nur Kategorie und Ton
- Werbung in eigener Ansicht; nichts wird ohne menschliche Zustimmung gelöscht oder verschoben

**Akzeptanz:** Tests für die deterministische Dringlichkeit; Evaluation der Einstufung.

Umgesetzt (Dezember 2026): Kategorien mit Unterkategorien im Profil; die KI liefert Kategorie,
Unterkategorie und Ton im Klassifizierungs-Aufruf (`classify_v3`, Migration `0005`). Relevanz
per Code beim Anzeigen (Mahnungen, Fristen, Notfall-Stichwörter des Profils), Filter nach
Relevanz und Kategorie, eigene Ansicht für Werbung und Newsletter. Testsatz
`samples/relevance/cases.json`, Evaluation um Kategorie und Relevanz erweitert. Annahmen:
`docs/ENTSCHEIDUNGEN.md` 8.9.

## [x] M20 – Tagesübersicht, Zuständigkeit und Korrekturen

- Tagesübersicht am Morgen über alle angebundenen Postfächer
- Vorschlag der Zuständigkeit (Inhaber oder Büro)
- Korrekturen der Einstufung speichern und für Verbesserungen auswerten

**Akzeptanz:** Zahlen stimmen mit der Liste überein (Tests); Korrekturen im Audit.

Umgesetzt (Dezember 2026): Seite `/inbox/tagesuebersicht` mit den offenen Eingängen je
Relevanz, je Postfach und je Zuständigkeit; jede Zahl verlinkt auf die Liste mit genau diesen
Filtern und wird mit denselben Funktionen berechnet (`app/inbox/triage.py`, Test über alle
Links). Zuständigkeit als Vorschlag per Code aus dem Profil (`responsible` je Kategorie oder
Unterkategorie, `default_responsible`; Mahnungen immer Inhaber), Filter `?zustaendig=`.
Korrekturen von Kategorie, Unterkategorie, Ton und Zuständigkeit in der Detailansicht, getrennt
vom KI-Ergebnis gespeichert (Tabelle `classificationcorrection`, Migration `0006`), je Feld ein
Audit-Eintrag; Auswertung unter `/inbox/korrekturen` und mit `python -m app.cli corrections`.
Annahmen: `docs/ENTSCHEIDUNGEN.md` 8.10.

## [x] M21 – Rechnungsprüfung auf extrahierten Feldern

Entscheidung des Product Owners (Dezember 2026, `docs/ENTSCHEIDUNGEN.md` 2). Kann unabhängig von
M13–M20 umgesetzt werden.

- Profile (Fitness, Handwerk) extrahieren zusätzlich `netto`, `umsatzsteuer`, `steuersatz`,
  optional `positionen` (Liste von Beträgen)
- `invoice_totals` rechnet nur mit extrahierten Feldern (Positionen = Netto, Netto + Steuer =
  Brutto, zulässiger Steuersatz); die Muster (`*_patterns`) im Profil entfallen
- **Deterministische Gegenprobe:** Jeder extrahierte Betrag muss im ausgelesenen Text vorkommen,
  mit Formatvarianten (z. B. `362,00`, `362.00`, `362`, `1.362,00`, `1362,00`, mit oder ohne
  `€`/`EUR`). Fehlt einer, ist das Ergebnis „nicht prüfbar“ (Warnung) mit Nennung des Felds
- Beträge bleiben deterministischer Code; die KI liefert nur die Felder

**Akzeptanz:** Tests für Formatvarianten, fehlenden Betrag im Text („nicht prüfbar“), PDFs mit
getrennter Beschriftung und Betrag, XRechnung; Evaluation beider Profile unverändert oder besser.

Umgesetzt (Dezember 2026): Felder `netto`, `umsatzsteuer`, `steuersatz` und `positionen` (neuer
Feldtyp `decimal_list`) in beiden Profilen; `invoice_totals` rechnet nur mit diesen Feldern,
die Muster entfallen. Vorher prüft `app/inbox/rules/amounts.py`, ob jeder Betrag in einer
üblichen Schreibweise im Text steht; sonst Warnung „nicht prüfbar“ mit Nennung des Felds. Tests:
`tests/test_invoice_amounts.py`, `tests/test_rules.py`, `tests/test_invoice_pipeline.py`
(PDF mit getrennter Beschriftung, Beispiel-PDF, XRechnung). Evaluation (Fake): Klassifizierung,
Status und bisherige Feldtreffer unverändert. Keine Migration (Felder liegen als JSON vor).
Annahmen: `docs/ENTSCHEIDUNGEN.md` 8.11.

### Später (ohne Meilenstein)

- Senden aus dem Tool
- Postfach aufräumen
- Mailverläufe
- Physio-Postfach mit zusätzlicher Absicherung (Gesundheitsdaten, Schweigepflicht)
- Persönliche geschäftliche Postfächer, nur mit ausdrücklicher Zustimmung der Betroffenen
- OCR für Bild-Anhänge in E-Mails (Annahme aus PR #16)
