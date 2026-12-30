# ENTSCHEIDUNGEN

Diese Datei sammelt die Entscheidungen des Product Owners an einer Stelle. Grundlage ist der
Planungsstand aus Gesprächen außerhalb des Repositorys, abgeglichen am 16.12.2026 mit Code,
`docs/SPEC.md`, `docs/SPEC_social.md`, den ROADMAP-Dateien, `CLAUDE.md`, dem Git-Verlauf und den
PR-Beschreibungen (#1–#49).

Regeln für diese Datei:

- Das Repository ist die einzige Quelle der Wahrheit. Hat das Repository eine Entscheidung schon
  anders umgesetzt, gilt das Repository; die Änderung steht unten mit Grund.
- Jede neue Entscheidung kommt hierher und, falls sie Arbeit auslöst, als Meilenstein in die
  passende ROADMAP.
- Keine echten Personennamen, Zugangsdaten oder Kundendaten in diesem Repository.

Kennzeichnung: **umgesetzt** (mit Fundstelle), **offen** (mit Meilenstein), **geändert** (Repo
weicht vom Planungsstand ab, Repo gilt), **entschieden** (Widerspruch, den der Product Owner am 16.12.2026 entschieden hat, Abschnitt 7; spätere Entscheidungen in Abschnitt 8).

Rollen beim Pilotkunden: **Inhaber** und **Büro-Mitarbeiterin** (arbeitet hauptsächlich mit dem
System). Im System sind beide Konten mit der Rolle `editor`; `admin` ist der Betreiber
(`docs/ROADMAP_pilot.md` P1).

---

## 1. Architektur und Grundsätze

- Ein Repository, **modularer Monolith** mit `core`, `inbox`, `social`; keine Microservices.
  **Umgesetzt** (S0, PR #20; `CLAUDE.md`).
- Branchen- und Markenprofile liegen in Konfiguration. **Echte Kundenprofile liegen nicht im
  Repository**, sondern auf dem Server (Pfad per Umgebungsvariable `BRAND_PROFILES_DIR`).
  **Umgesetzt** (S1, P3; `deploy/profiles/README.md`).
- Der Fake-Provider dient nur Tests und Entwicklung. **Teilweise umgesetzt:** Im Produktivbetrieb
  verweigert die Start-Prüfung `LLM_PROVIDER=fake` (P3, `app/core/production.py`); in der
  Entwicklung zeigt die Kopfzeile „Demo · nur synthetische Daten“ und die Seite „Einstellungen“
  den Anbieter. Ein eigener, deutlicher Hinweis „Fake-Anbieter aktiv“ fehlt. **Offen:**
  `docs/ROADMAP_social.md`, Offene Punkte.
- Das **Postfach bleibt immer das Original**. Fällt das Tool aus, arbeitet der Kunde wie bisher
  weiter. **Entschieden (7.2):** Der Mailabruf ändert den Gelesen-Status im Original-Postfach
  nicht. **Umgesetzt:** M14 (Abschnitt 8.4).

## 2. Posteingang (nicht im Pilot)

Der Posteingang ist im Pilot ausgeschaltet (`MODULES=social`, P3). Alles in diesem Abschnitt ist
für eine spätere Ausbaustufe; die Meilensteine stehen in `docs/ROADMAP.md`, Abschnitt
„Ausbaustufe Echtbetrieb Posteingang“.

**Postfächer des Pilotkunden** (Info, Fitness, Rechnung, Physio, zwei persönliche geschäftliche,
private):

- Start: **Info, Fitness, Rechnung**. **Offen:** M15 (heute nur ein Postfach per `IMAP_*`).
- **Physio vorerst nicht** (Gesundheitsdaten, Schweigepflicht); spätere Stufe mit zusätzlicher
  Absicherung. **Offen:** spätere Ausbaustufe.
- Persönliche geschäftliche Postfächer: nur später und nur mit ausdrücklicher Zustimmung der
  Betroffenen. **Offen:** spätere Ausbaustufe.
- Private Postfächer: nie.

**Schutz vor Gesundheitsdaten in den angebundenen Postfächern:**

- Vorfilter vor jedem KI-Aufruf: Mails mit Gesundheitsbezug gehen nicht an die KI, sondern in die
  manuelle Bearbeitung, mit Vorschlag „ins Physio-Postfach verschieben“. **Umgesetzt:** M17
  (Abschnitt 8.7).
- Pseudonymisierung als zweite Sicherung (Muster per Regeln, Namen per lokalem Modell plus
  Abgleich mit Mitgliederliste), mit eigener Evaluation. **Umgesetzt** (M18, Abschnitt 8.8);
  ein statistisches lokales Namensmodell ist offen.
- Prüfen, ob im Rechnungspostfach Post von Krankenkassen oder Abrechnungsstellen landet.
  **Offen:** Frage an den Kunden (Abschnitt 9).

**Überblick bei ca. 50 Mails pro Tag über mehrere Postfächer** (größter Hebel, vor
Antwortentwürfen):

- Kategorie mit Unterkategorien, z. B. Mitglieder (Kündigung, Pause, Probetraining, Frage,
  Beschwerde), Finanzen (Rechnung, Mahnung, Rücklastschrift), Lieferanten und Partner, Behörden
  und Versicherungen, Physio-Hinweis, Werbung und Newsletter, Sonstiges. **Offen:** M19.
- Relevanz: heute / diese Woche / nur Info / unwichtig. Harte Dringlichkeit (Fristen, Mahnungen)
  berechnet Code, die KI nur Kategorie und Ton. **Offen:** M19.
- Tagesübersicht am Morgen, Vorschlag der Zuständigkeit (Inhaber oder Büro). **Offen:** M20.
- Nichts wird gelöscht oder verschoben ohne menschliche Zustimmung; Werbung nur in eigener
  Ansicht. **Offen:** M19/M20 (Grundsatz „Mensch in der Schleife“ gilt schon, `CLAUDE.md`).
- Korrekturen der Einstufung werden gespeichert und für Verbesserungen ausgewertet. **Offen:** M20.
- Kategorien werden mit der Büro-Mitarbeiterin festgelegt. **Offen:** Frage (Abschnitt 9).

**Weitere Entscheidungen:**

- Rechnungen: Profil extrahiert zusätzlich `netto`, `umsatzsteuer`, `steuersatz`, optional
  `positionen`; `invoice_totals` stützt sich nur auf extrahierte Felder (Befund: echte PDFs trennen
  Beschriftung und Betrag). Dazu eine deterministische Gegenprobe: Jeder extrahierte Betrag muss
  im ausgelesenen Text vorkommen (Formatvarianten wie `362,00` / `362.00` berücksichtigen), sonst
  Hinweis „nicht prüfbar“. **Entschieden (7.3)**, **umgesetzt:** M21 (8.11).
- OCR für Scans per Vision-Modell über das LLM-Interface. **Umgesetzt** (PR #16,
  `prompts/ocr_v1.md`). `docs/SPEC.md` §11 führt OCR noch als offene Entscheidung (Vorschlag in
  `docs/STATUS.md`). Bild-Anhänge in E-Mails werden noch nicht per OCR gelesen (Annahme aus PR #16).
- Senden aus dem Tool, Postfach aufräumen und Mailverläufe: spätere Meilensteine. **Offen:**
  `docs/ROADMAP.md`, „Später“.
- Bei Microsoft 365 ist IMAP mit Passwort nicht möglich, eine OAuth-Anbindung ist nötig.
  **Umgesetzt:** M16 (Abschnitt 8.6), vorsorglich; ob die Postfächer bei Microsoft 365 liegen,
  ist weiter offen (Abschnitt 9).
- KI im Echtbetrieb mit Kundendaten: **Claude über AWS Bedrock in einer EU-Region** (laut Planung
  bietet die direkte Anthropic-API keine EU-Verarbeitung). **Umgesetzt:** M13
  (`LLM_PROVIDER=bedrock`, Abschnitt 8.3). `docs/SPEC.md` §5 und §11 nennen den Anbieter noch
  als offen (Vorschlag in `docs/STATUS.md`).

## 3. Social Media

- **Kein automatisches Veröffentlichen.** **Umgesetzt** (`CLAUDE.md`, SPEC_social §2 und §12).
  **Geändert** am 30.12.2026 (Abschnitt 8.14): Ein Mensch kann einen freigegebenen Beitrag direkt
  aus der App posten oder für einen Zeitpunkt einplanen. Ohne seinen Klick geht nichts online.
- **Geändert:** Veröffentlicht und eingeplant wird **direkt in Instagram, Facebook bzw. LinkedIn**
  mit deren Planungsfunktion, **nicht über die Meta Business Suite**. Das Tool liefert „Text
  kopieren“, JPEG-Download und den Vermerk „eingeplant (extern)“ auf Status `scheduled`.
  **Umgesetzt** (U4, PR #25/#26; SPEC_social §12; `docs/KURZANLEITUNG_SOCIAL.md`).
- KI-Bilder optional (OpenAI), standardmäßig aus, Schutzregeln laut SPEC_social §13.5.
  **Umgesetzt** (B1–B9). Im Social-Pilot von Anfang an eingeschaltet (Abschnitt 8.1). **Geändert:** Hinweise zu Bildern werden nur aufgelistet und müssen nicht
  bestätigt werden; nur ein Mitgliedername im Bild-Prompt braucht die Einwilligung (PR #37,
  November 2026).
- **Geändert:** „Text kommt nur über Vorlagen ins Bild“ gilt nicht mehr. Das Bildmodell darf Text
  im KI-Bild zeichnen; die Oberfläche weist darauf hin, dass es Buchstaben und Zahlen verfälschen
  kann. Fakten gehören bevorzugt in die geprüfte Info-Grafik („Text aufs Bild“, per Code
  gezeichnet). Selbst geschriebener Text auf dem Bild wird nicht geprüft, außer auf
  Mitgliedernamen. (SPEC_social §13.7 und §14.1; PR #28, #37.) Die frühere „Grafik aus Vorlage“
  ist in der Info-Grafik aufgegangen (U6).
- Mitgliedernamen im Beitrag sind ein Fehler, der sich nur mit bestätigter Einwilligung aufheben
  lässt. **Umgesetzt** (PR #21/#22, SPEC_social §6, `CLAUDE.md`).
- Evaluation mit OpenAI. **Geändert (neuere Messung):** Der Planungsstand nannte
  Gesundheitsversprechen 14/14, Personen 8/8, Fakten 94,7 %. Nach den Korrekturen aus PR #22
  (Fakten-Retry, `post_assess_v2`) ergab der neue Lauf am 03.11.2026: Fakten 100 %,
  Gesundheitsversprechen 15/15, Personen 8/8, keine Fehlalarme
  (`docs/evaluation/social_fitness_openai.md`, PR #24).
- Folgerung: Begriffslisten **nicht** erweitern; fehlende Fakten → ein automatischer Neuversuch,
  danach manuelle Prüfung. **Umgesetzt** (Fakten-Retry, PR #22). Offen bleibt der Umgang mit
  weichen Gesundheitsaussagen (`docs/ROADMAP_social.md`, Offene Punkte).
- Handwerk vorerst ausgelassen (Begriffsliste und Evaluation offen). **Übereinstimmend** mit
  `docs/ROADMAP_social.md` (Offene Punkte).
- Nächste Erweiterung nach den laufenden Meilensteinen: **Medienbibliothek** (Fotos
  verschlagworten, Einwilligung je Person, Auswahl im Entwurf und als Vorlagen-Hintergrund,
  Widerruf mit Liste betroffener Beiträge). **Offen:** B11 in `docs/ROADMAP_social.md`.

## 4. Pilot

- **Zuerst nur das Social-Media-Modul** beim Pilotkunden, Posteingang ausgeschaltet.
  **Umgesetzt** (P3, `MODULES=social`).
- Pilot kostendeckend, befristet (2–3 Monate), Freigabe jedes Beitrags durch den Kunden.
  Vertragliche Rahmenbedingung, nicht Teil des Codes; die Freigabe jedes Beitrags erzwingt die
  App (SPEC_social §5).
- Hosting: **kleiner virtueller Server bei einem deutschen Hoster**, Docker mit HTTPS-Proxy
  (Caddy), SQLite plus Migrationen (Alembic), tägliche verschlüsselte Backups außerhalb des
  Servers (restic). **Umgesetzt** (P2, P4, P5; `docs/DEPLOYMENT.md`).
- KI-Anbieter im Social-Pilot: **OpenAI für Text und Bilder, ein Anbieter**, mit Ausgabenlimit.
  Die Evaluation mit OpenAI (`docs/evaluation/social_fitness_openai.md`) bleibt die Referenz.
  **Entschieden (7.1)** und **umgesetzt** in `.env.production.example` und `docs/DEPLOYMENT.md`
  (16.12.2026). Der Code unterstützt weiter `anthropic`; für den Posteingang ist später Bedrock vorgesehen (M13).
- Fahrplan `docs/ROADMAP_pilot.md` (Login, Migrationen, Produktivkonfiguration, Deployment,
  Backups, Überwachung, Kennzahlen, Übergabe). **Umgesetzt** (P1–P8, PR #41–#48).
- Pilot-Kennzahlen: Anzahl Beiträge, Anteil unverändert freigegeben, Zeit bis Freigabe,
  KI-Kosten. **Umgesetzt** (P7, Admin-Ansicht; zusätzlich Anzahl Briefings und
  Bild-Erzeugungen).

## 5. Weitere Entscheidungen, die nur im Repository standen

Zur Vollständigkeit; Einzelheiten in den genannten Dateien.

- Kennzeichnung „KI-Vorschlag“ wird bei der Freigabe aus dem Antworttext entfernt (PR #15/#16,
  `CLAUDE.md`).
- Neu verarbeiten und Wiedereröffnen im Posteingang mit Audit (PR #16).
- Ein Bild je Briefing für alle Kanäle; Schritt „Bild“ über den Kanal-Reitern (U6, U9).
- Anlässe, Pflichtangaben und Kampagnenplan je Markenprofil (`industry_overrides`, B10).
- Demo-Hinweis in der Kopfzeile im Produktivbetrieb ausgeblendet (P3, Dezember 2026).
- PostgreSQL erst bei mehreren Kunden (`docs/ROADMAP_pilot.md`, Rahmen).

## 6. Änderungsprotokoll dieses Abgleichs (16.12.2026)

| Punkt im Planungsstand | Stand im Repository (gilt) | Grund, soweit erkennbar |
|---|---|---|
| Veröffentlichen über die Meta Business Suite | Direkt in Instagram, Facebook, LinkedIn; keine Business Suite | Entscheidung des Product Owners, November 2026 (PR #26, #40; ROADMAP_pilot) |
| Text kommt nur über Vorlagen ins Bild | Bildmodell darf Text zeichnen (Hinweis in der Oberfläche); Fakten bevorzugt über die Info-Grafik | Entscheidung nach dem ersten Praxistest, November 2026 (PR #27/#28, SPEC_social §13.7) |
| Schutzregeln für KI-Bilder blockieren | Bild-Hinweise werden nur aufgelistet, ohne Bestätigung | Entscheidung des Product Owners, November 2026 (PR #37) |
| Evaluation: Fakten 94,7 %, Gesundheit 14/14 | Fakten 100 %, Gesundheit 15/15, Personen 8/8 | Neuer Lauf nach Fakten-Retry und `post_assess_v2` (PR #22, #24) |
| Fake-Provider deutlich angezeigt | Produktivbetrieb verweigert `fake`; Anzeige nur indirekt | Absicherung über die Start-Prüfung (P3); eigener Hinweis bleibt offen |

## 7. Entschiedene Widersprüche (16.12.2026)

Beim Abgleich waren drei Punkte widersprüchlich; der Product Owner hat sie am 16.12.2026
entschieden.

1. **KI-Anbieter im Social-Pilot.** Vorher: Planung OpenAI, `.env.production.example`
   `LLM_PROVIDER=anthropic`. **Entscheidung:** OpenAI für Text und Bilder, ein Anbieter; die
   OpenAI-Evaluation bleibt die Referenz. Konfigurationsvorlage und `docs/DEPLOYMENT.md` sind
   angepasst.
2. **Gelesen-Status im Original-Postfach.** Vorher: Der IMAP-Abruf liest ungelesene Mails und
   setzt danach `\Seen`. **Entscheidung:** Der Abruf darf den Gelesen-Status nicht ändern. Abruf
   mit `BODY.PEEK`, verarbeitete Mails per UID in der eigenen Datenbank merken, Test dafür.
   Meilenstein M14 in `docs/ROADMAP.md`.
3. **Rechnungsprüfung.** Vorher: Beträge per Muster (Regex) aus dem Text, nur `betrag`
   extrahiert. **Entscheidung:** `invoice_totals` stützt sich auf die extrahierten Felder; dazu
   die Gegenprobe, dass jeder extrahierte Betrag in Formatvarianten im Text vorkommt, sonst
   „nicht prüfbar“. Meilenstein M21 in `docs/ROADMAP.md`.

## 8. Entscheidungen ab 17.12.2026

1. **KI-Bilder im Social-Pilot von Anfang an (17.12.2026).** Vorher: KI-Bilder erst nach einer
   Freigabe durch den Kunden einschalten (`docs/DEPLOYMENT.md`, Kostenbremse). **Entscheidung
   des Product Owners:** KI-Bilder sind beim Pilotkunden ab dem Start eingeschaltet
   (`IMAGE_GENERATION_ENABLED=true`, `IMAGE_PROVIDER=openai`, derselbe Schlüssel wie für Text).
   Die Schutzregeln (SPEC_social §13.5), die Kennzeichnung „KI-generiert“ und die Freigabe jedes
   Beitrags durch einen Menschen gelten unverändert. Code ändert sich dadurch nicht.

   **Annahmen (Vorschlag, im Smoke-Test zu bestätigen, keine Entscheidung):**

   | Einstellung | Wert | Begründung |
   |---|---|---|
   | `IMAGE_MODEL` | `gpt-image-2` | unterstützt die Parameter, die der Anbieter-Code sendet (`quality=medium`, Größen 1024×1024 und 1024×1536); die Preise der neueren Varianten 2.5 und 2.6 sind gleich, ihre Parameter weichen teils ab. Vor dem Start mit `python -m app.cli image-models` prüfen, ob das Konto es anbietet |
   | `IMAGE_VARIANTS` | `2` | spart ein Drittel gegenüber 3 |
   | `IMAGE_MAX_PER_POST` | `3` | Empfehlung aus `docs/DEPLOYMENT.md` |
   | `IMAGE_MAX_PER_DAY` | `10` | ein kleiner Betrieb plant wenige Beiträge pro Woche |
   | `IMAGE_COST_PER_IMAGE_EUR` | `0.05` | grobe Schätzung für mittlere Qualität; mit der ersten Monatsrechnung abgleichen |
   | Ausgabenlimit beim Anbieter | 50 € pro Monat, Warnungen bei 50 % und 80 % | liegt über der Bildbremse, damit die App zuerst bremst |

   Obergrenze für Bilder pro Monat nach der Formel in `docs/DEPLOYMENT.md`:
   10 × 30 × 2 × 0,05 € = 30 €. Voraussetzung beim Anbieter: Die Organisation muss für die
   Bildmodelle verifiziert sein; vorher meldet die App beim Erzeugen den Grund des Anbieters, und
   eigene Fotos oder Info-Grafiken gehen weiter.

2. **Mehrere Handlungsaufforderungen je Bereich, Auswahl je Beitrag (17.12.2026).** Vorher:
   Das Markenprofil kannte je Marke und je Bereich genau eine Handlungsaufforderung
   (`call_to_action`), die jeder Entwurf übernahm. Anlass: Der Pilotkunde möchte im Bereich
   Fitness zwei Aufforderungen abwechselnd nutzen. **Entscheidung des Product Owners:** Die
   Handlungsaufforderung wird beim Erstellen eines Briefings (auch einer Kampagne) ausgewählt.
   Umsetzung:
   - `call_to_action` darf in Marke und Bereich ein Text (wie bisher) oder eine Liste von
     höchstens 5 Texten sein; bestehende Profile gelten unverändert. Der Bereich ersetzt die
     Marke als Ganzes; der erste Eintrag ist vorausgewählt.
   - Das Formular zeigt eine Auswahl nur, wenn der Bereich mehr als eine Aufforderung hat. Die
     Auswahl muss aus der Liste des Bereichs stammen (deterministische Prüfung).
   - Die gewählte Aufforderung wird am Briefing gespeichert (Migration `0002`) und auf der
     Briefing-Seite angezeigt. Ältere Briefings ohne Auswahl nutzen weiter die erste.

   **Annahmen (konservativ, offen zur Bestätigung):** Kein automatisches Abwechseln, ein Mensch
   wählt je Beitrag. Kein Freitext im Formular, nur Texte aus dem Markenprofil. Eine gespeicherte
   Auswahl bleibt gültig, auch wenn sie später aus dem Profil gestrichen wird, weil ein Mensch sie
   gewählt hat. In `docs/SPEC_social.md` Abschnitt 4.2 heißt das Feld noch
   „Standard-Handlungsaufforderung“; eine Anpassung ist im PR vorgeschlagen, nicht vorgenommen.

3. **Claude über AWS Bedrock in der EU für den Posteingang (M13, 18.12.2026).** Umsetzung der
   Entscheidung aus Abschnitt 2. Nick hat den Posteingang am 18.12.2026 wieder aufgenommen;
   M13 ist der erste Meilenstein der Ausbaustufe. **Vom Product Owner am 18.12.2026 bestätigt**
   (PR #53), insbesondere die Beschränkung auf EU-Mitgliedstaaten und auf EU-Inferenzprofile.
   Das AWS-Konto legt der Betreiber an.

   | Punkt | Annahme | Grund |
   |---|---|---|
   | Zulässige Regionen | nur AWS-Regionen in EU-Mitgliedstaaten: `eu-central-1`, `eu-west-1`, `eu-west-3`, `eu-north-1`, `eu-south-1`, `eu-south-2` | London (`eu-west-2`) und Zürich (`eu-central-2`) tragen das Präfix `eu-`, liegen aber außerhalb der EU |
   | Modellkennung | nur EU-Inferenzprofile (Präfix `eu.`), Standard `eu.anthropic.claude-opus-5-5` | eine einfache Kennung kann laut Anthropic-Dokumentation über den globalen Endpunkt in allen Regionen laufen |
   | Endpunkt | aus der geprüften Region abgeleitet; `ANTHROPIC_BEDROCK_MANTLE_BASE_URL` wird ignoriert | keine Umgehung der EU-Prüfung über die Umgebung |
   | Start-Prüfung | im Produktivbetrieb mit Modul `inbox` nur `LLM_PROVIDER=bedrock`; gilt dann auch für Social, weil es nur einen Text-Anbieter gibt | Kundendaten nie an andere Anbieter |
   | Social-Pilot | unverändert OpenAI (7.1), solange `MODULES=social` | Entscheidung 7.1 bleibt gültig |
   | Ausweichmodell bei Ablehnung | keins (`LLM_FALLBACK` wirkt bei Bedrock nicht) | Bedrock bietet die serverseitige Funktion nicht; Ablehnung → manuelle Prüfung |
   | Zugang | Bedrock-API-Schlüssel (`AWS_BEARER_TOKEN_BEDROCK`) oder AWS-Zugangsschlüssel oder `AWS_PROFILE` | AWS empfiehlt kurzlebige Zugangsdaten; bei einem deutschen Hoster ohne AWS-Rolle ist ein eingeschränkter IAM-Nutzer der wahrscheinliche Weg |

4. **Mailabruf ohne Änderung am Original-Postfach (M14, 18.12.2026).** Umsetzung der
   Entscheidung 7.2. Der Abruf öffnet den Ordner nur lesend (`EXAMINE`), liest mit
   `BODY.PEEK[]` und sendet weder `STORE` noch `COPY`, `MOVE` oder `EXPUNGE`. Neue Mails werden
   nicht mehr über `UNSEEN`, sondern über die UID gefunden: verarbeitete UIDs stehen je Postfach
   mit `UIDVALIDITY` in der Tabelle `imapprocesseduid` (Migration `0003`). Auch vom Nutzer
   bereits gelesene Mails werden abgerufen.

   **Annahmen (konservativ, offen zur Bestätigung):**

   | Punkt | Annahme | Grund |
   |---|---|---|
   | Postfach-Kennung im Merker | SHA-256 aus Host, Port, Benutzer und Ordner, nicht der Login selbst | keine Zugangs- oder Personendaten in der Datenbank; M15 kann einen lesbaren Postfach-Namen ergänzen |
   | Wann eine UID gemerkt wird | nach dem Import, bei einer Dublette (Inhalts-Hash) und bei einer zu großen Mail | zu große Mails nicht bei jedem Lauf neu herunterladen |
   | Fehlgeschlagener Abruf einer Mail | nicht gemerkt, beim nächsten Lauf erneut versucht | keine Mail geht verloren |
   | Server ohne `UIDVALIDITY` | Abruf bricht mit Meldung ab | ohne `UIDVALIDITY` ist eine UID nicht verlässlich |
   | Gelöschte Eingänge (Aufbewahrungsfrist, Löschung von Hand) | werden nicht erneut abgerufen, solange `UIDVALIDITY` gleich bleibt | Löschung soll wirken; ändert sich `UIDVALIDITY`, kämen sie erneut (der Inhalts-Hash ist dann weg) |
   | Erster Lauf | ruft **alle** Mails des Ordners ab, auch alte | so steht es in M14; eine Begrenzung (z. B. nur ab einem Datum) ist als offene Frage notiert |

5. **Mehrere Postfächer und Stichtag für den ersten Abruf (M15, 18.12.2026).** Der Abruf liest
   mehrere Postfächer (`IMAP_MAILBOXES=info,fitness,rechnung`, Zugangsdaten je Postfach als
   `IMAP_<NAME>_USER` und `IMAP_<NAME>_PASSWORD`). Jeder Eingang trägt den Namen seines
   Postfachs (Spalte `inboxitem.mailbox`, Migration `0004`); die Liste lässt sich danach filtern.
   Der UID-Merker aus 8.4 gilt je Postfach. Der erste Abruf eines Postfachs holt nur Mails ab
   einem Stichtag; das beantwortet die offene Frage aus 8.4. **Vom Product Owner am 18.12.2026
   bestätigt** (PR #55): die drei Postfächer, der Ausschluss und 30 Tage als Standard-Stichtag.
   Dass jeder Login ein Rollen-Postfach ist, bestätigt der Betreiber bei der Einrichtung.

   **Vorgaben:**

   | Punkt | Annahme | Grund |
   |---|---|---|
   | Zulässige Postfächer | nur `info`, `fitness`, `rechnung` (fest im Code, `ALLOWED_MAILBOX_NAMES`) | jedes weitere Postfach ist eine eigene Entscheidung mit eigenem PR, keine Einstellung |
   | Ausschluss | Physio-, persönliche und private Postfächer werden abgelehnt, wenn Name, Teil des Logins vor dem `@` oder Ordner „physio“, „privat“, „persönlich“/„persoenlich“ oder „personal“ enthalten | deterministische zweite Sicherung; die Domain wird nicht geprüft, weil sie beim Kunden „physio“ enthalten kann |
   | Folge eines Ausschlusses | die ganze IMAP-Konfiguration gilt als ungültig, es wird kein Postfach abgerufen; die Meldung nennt den Postfach-Namen, nie den Login | lieber gar nicht abrufen als versehentlich das falsche Postfach |
   | Persönliche Adresse unter Rollen-Namen (z. B. `info` mit dem Login einer Person) | kann der Code nicht sicher erkennen; der Betreiber bestätigt bei der Einrichtung, dass jeder Login ein Rollen-Postfach ist | Namen von Personen sind nicht deterministisch prüfbar |
   | Zugangsdaten | je Postfach eigene; ein gemeinsames `IMAP_PASSWORD` gilt nur im Einzel-Modus aus M11 | kein versehentliches Anmelden mit fremden Zugangsdaten |
   | Einzel-Modus aus M11 (nur `IMAP_HOST`, `IMAP_USER`, …) | bleibt gültig und heißt Postfach `info` | bestehende Einrichtungen laufen weiter |
   | Stichtag Standard | erster Abruf: Mails der letzten **30 Tage** (`IMAP_SINCE_DAYS`, Standard 30) | deckt laufende Vorgänge eines Monats (Kündigungen, Rechnungen mit Zahlungsziel) ab, ohne Jahre an Altpost zu holen; Datensparsamkeit |
   | Stichtag fest | `IMAP_SINCE=JJJJ-MM-TT` (gemeinsam oder je Postfach `IMAP_<NAME>_SINCE`) gilt immer und ersetzt den gespeicherten Stichtag | der Betreiber kann bewusst früher oder später beginnen |
   | Stichtag gespeichert | wird beim ersten Abruf je Postfach in `imapmailboxstate` gespeichert und bei jedem weiteren Abruf genutzt | fällt der Abruf eine Weile aus, geht keine Mail verloren; auch nach geänderter `UIDVALIDITY` kommt keine Altpost |
   | Vergleich | IMAP `SEARCH SINCE` nach Eingangsdatum auf dem Server, tagesgenau | so vom Standard vorgesehen; alte Mails werden gar nicht erst heruntergeladen |
   | Ein Postfach nicht erreichbar | die anderen werden trotzdem abgerufen, die Meldung nennt das Postfach | ein Ausfall blockiert nicht den ganzen Posteingang |
   | Gleiche Mail in zwei Postfächern | der Inhalts-Hash verhindert eine Dublette; der Eingang behält das Postfach des ersten Abrufs | wie bisher (8.4) |

6. **Anmeldung an Postfächern bei Microsoft 365 per OAuth (M16, 18.12.2026).** Exchange Online
   nimmt IMAP mit Passwort nicht mehr an. Mit `IMAP_AUTH=m365` (gemeinsam oder je Postfach als
   `IMAP_<NAME>_AUTH`) meldet sich der Assistent als App an: Er holt bei Entra ID ein
   Zugriffstoken (OAuth-Client-Credentials-Flow, Bereich
   `https://outlook.office365.com/.default`) und meldet sich damit per SASL `XOAUTH2` am
   IMAP-Server an. Alles aus 8.4 und 8.5 gilt unverändert (nur lesend, UID-Merker, Ausschluss,
   Stichtag). Einrichtung: `docs/DEPLOYMENT.md`. M16 ist vorsorglich umgesetzt; ob der Kunde
   Microsoft 365 nutzt, ist weiter offen (Abschnitt 9). **Vom Product Owner am 18.12.2026
   bestätigt** (PR #56): Anmeldung als App mit geheimem Clientschlüssel.

   **Vorgaben:**

   | Punkt | Annahme | Grund |
   |---|---|---|
   | Verfahren | Anmeldung als App (Client Credentials, Berechtigung `IMAP.AccessAsApp`), nicht im Namen einer Person (delegiert mit Browser-Anmeldung) | kein Refresh-Token, das gespeichert und geschützt werden müsste; keine Anmeldeseite in der App; die Postfächer sind Rollen-Postfächer, keine Personen |
   | Welche Postfächer die App sieht | nur die vom Administrator des Kunden je Postfach freigegebenen (`Add-MailboxPermission`); die Anleitung gibt nur `info`, `fitness`, `rechnung` frei und zeigt die Prüfung | Microsoft vergibt den IMAP-Zugriff der App je Postfach; der Ausschluss aus 8.5 bleibt zusätzlich im Code |
   | Umfang der Freigabe | `FullAccess`, weil Exchange für IMAP keine reine Leseberechtigung kennt; der Assistent selbst ändert nichts (8.4) | so von Microsoft vorgesehen; die Sicherung gegen Änderungen liegt im Code |
   | Speicherung des Tokens | nur im Arbeitsspeicher des laufenden Prozesses, je Satz Zugangsdaten einmal, Erneuerung 5 Minuten vor Ablauf; nie in Datenbank, Datei, Log oder Fehlermeldung | „Token nur auf dem Server, nie im Repository“ (M16); nach einem Neustart wird einfach ein neues geholt |
   | Zugangsdaten der App | `M365_TENANT_ID`, `M365_CLIENT_ID` (beide als GUID geprüft) und `M365_CLIENT_SECRET` nur aus der Umgebung; Ablauf des Schlüssels höchstens 12 Monate | geprüfte IDs, damit die Token-Adresse nicht über die Umgebung verbogen werden kann |
   | Zertifikat statt geheimem Schlüssel | noch nicht unterstützt | Microsoft empfiehlt Zertifikate; bräuchte eine zusätzliche Bibliothek für signierte Anfragen; bei Bedarf eigener Schritt |
   | Empfänger des Tokens | nur `outlook.office365.com` mit SSL; jeder andere Host wird bei der Konfiguration und noch einmal vor dem Senden abgelehnt | das Token darf nie an einen fremden Server gehen |
   | Anmelde-Endpunkt | fest `login.microsoftonline.com` (globale Microsoft-Cloud) | nationale Clouds (z. B. China, US-Regierung) sind für den Kunden nicht relevant |
   | Fehlermeldungen | nennen nur den OAuth-Fehlercode (z. B. `invalid_client`), nicht die Beschreibung von Microsoft | die Beschreibung enthält IDs des Mandanten |
   | Gemischter Betrieb | je Postfach wählbar (Passwort oder `m365`) | falls nur ein Teil der Postfächer bei Microsoft liegt |
   | Datenmodell | unverändert, keine Migration; die Postfach-Kennung (8.4) bleibt der Hash aus Host, Port, Adresse und Ordner | beim Wechsel von einem anderen Anbieter zu Microsoft ändert sich der Host, die Mails kommen dann ab dem Stichtag erneut, der Inhalts-Hash verhindert Dubletten |

7. **Gesundheits-Vorfilter vor jedem KI-Aufruf (M17, 18.12.2026).** Bevor ein Eingang an die
   KI geht, prüft deterministischer Code Text (mit Betreff) und Dateinamen auf Gesundheitsbezug
   (`app/inbox/health_filter.py`, Version `health_filter_v1`). Bei einem Treffer gibt es keinen
   KI-Aufruf: kein Typ, keine Felder, kein Entwurf. Der Eingang geht in die manuelle Prüfung mit
   dem Vorschlag „Ins Physio-Postfach verschieben“, den ein Mensch freigeben oder verwerfen muss.
   Jede Prüfung erzeugt einen Audit-Eintrag ohne Inhalt. Keine Migration nötig. **Vom Product
   Owner am 18.12.2026 freigegeben** (PR #57).

   **Vorgaben:**

   | Punkt | Annahme | Grund |
   |---|---|---|
   | Prüfverfahren | Liste von Wortstämmen (Krankheit, Arzt, Attest, Therapie, Physio, Verletzung, Schwangerschaft, Behinderung, chronische und psychische Erkrankungen, Infekte, einige englische Begriffe) | deterministisch und nachvollziehbar; kein KI-Aufruf, um zu entscheiden, ob die KI die Mail sehen darf |
   | Abwägung | auf Erkennungsrate ausgelegt; Fehlalarme werden in Kauf genommen (z. B. „Gesundheitskurs“ im Newsletter, „Rezept der Woche“, Signatur mit „Physiotherapie“) | ein Fehlalarm kostet Handarbeit, ein Durchrutscher schickt Gesundheitsdaten an die KI |
   | „Krankenkasse“ | gilt als Treffer | Schreiben von Krankenkassen können Gesundheitsdaten enthalten (offene Frage an den Kunden, Abschnitt 9) |
   | E-Mail-Adressen und Links | werden vor der Prüfung entfernt | die Domain des Kunden oder eines Absenders kann „physio“ enthalten (wie in 8.5) |
   | Audit-Eintrag | Schritt `health_filter`, Modell `regel`, nur Filter-Version und Ergebnis (`treffer`/`kein_treffer`); der Eingabe-Hash wird aus Schritt und Eingangs-Nummer gebildet, nicht aus dem Text | „ohne Inhalt“ laut ROADMAP; schon der gefundene Begriff (z. B. „schwanger“) wäre ein Gesundheitsdatum |
   | Gefundene Begriffe | werden nirgends gespeichert oder geloggt, auch nicht in der Oberfläche | wie oben; die Bearbeiterin liest das Original |
   | Vorschlag „verschieben“ | wird als Vorschlag ohne KI-Kennzeichnung gespeichert (Regel, keine KI); Freigabe und „Als verschoben markieren“ setzen nur den Status, das Verschieben selbst macht der Mensch im Mailprogramm | der Abruf ändert das Original-Postfach nie (7.2, 8.4), und das Physio-Postfach ist nicht angebunden (8.5) |
   | Eingang ohne Text | eine Mail aus dem Postfach ohne Text geht nicht an die Texterkennung, sondern in die manuelle Prüfung | ohne Text kann der Vorfilter nicht prüfen |
   | Hochgeladene Scans (Bild, PDF ohne Text) | Dateiname wird vor der Texterkennung geprüft, der erkannte Text vor Klassifizierung und Entwurf; das Bild selbst geht an die Texterkennung | ein Mensch hat die Datei bewusst hochgeladen; Mails aus dem Postfach betrifft das nicht, Bild-Anhänge werden dort nicht erkannt |
   | Neu verarbeiten | prüft erneut zuerst mit dem Vorfilter; ein Treffer bleibt ein Treffer, eine Freigabe an die KI „trotzdem“ gibt es nicht | ein Mensch soll Gesundheitsdaten nicht per Knopf an die KI geben können |
   | Aufbewahrung | Eingänge mit Treffer folgen der normalen Aufbewahrungsfrist; sofortiges Löschen nach „verschoben“ ist nicht umgesetzt | Löschen ist nicht umkehrbar; offene Frage an den Product Owner |
   | Testsatz | `samples/health_filter/cases.json`: 35 Fälle mit Gesundheitsbezug, 27 ohne (davon 3 bewusst in Kauf genommene Fehlalarme) | Akzeptanz M17; Ergebnis v1: 35/35 erkannt, 0 unerwartete Fehlalarme |

8. **Pseudonymisierung vor jedem KI-Aufruf des Posteingangs (M18, 18.12.2026).** Zweite
   Sicherung nach dem Gesundheits-Vorfilter (M17). Der Posteingangs-Client
   (`app/inbox/llm/client.py`) ersetzt vor Klassifizierung, Extraktion und Antwortentwurf
   E-Mail-Adressen, Telefonnummern, IBANs und Namen durch Platzhalter wie `[NAME_1]`
   (`app/core/pseudonymization.py`). Die Zuordnung Platzhalter → Original bleibt nur im
   Arbeitsspeicher der Anwendung; die Antwort der KI wird dort zurückübersetzt, bevor sie geprüft
   und gespeichert wird. Der Audit-Eintrag nennt nur die Anzahl ersetzter Werte je Typ. Neue
   Prompt-Versionen `extract_v3` und `draft_v2` erklären der KI die Platzhalter; die
   Klassifizierung nutzt `classify_v3` aus M19, das den Hinweis schon enthält.
   Evaluation: `docs/evaluation/pseudonymisierung.md` (`python -m app.cli
   evaluate-pseudonymization`, synthetischer Testsatz `samples/pseudonymization/cases.json`).

   **Annahmen (konservativ, offen zur Bestätigung):**

   | Punkt | Annahme | Grund |
   |---|---|---|
   | „Lokales Modell“ für Namen | regelbasierte Namenserkennung in der Anwendung (Anrede „Herr/Frau“, „mein Name ist“, Begrüßung, Absender-Zeile, Formularfeld „Name:“, Name nach Grußformel) hinter dem Interface `NameRecognizer`; kein statistisches Modell | ein statistisches Modell (z. B. spaCy oder Flair, deutsch) braucht ein Modell-Download auf dem Server, Speicher und eine eigene Prüfung; als offene Frage notiert. Die Evaluation zeigt die Lücke: Namen ohne Kontext im Fließtext werden nur über die Mitgliederliste erkannt |
   | Mitgliederliste | exakter Abgleich des vollen Namens aus der Tabelle `member`, nicht einzelner Vor- oder Nachnamen | Nachnamen wie „Beispiel“ oder „Demo“ sind auch normale Wörter; „Herr/Frau Nachname“ fängt die Regel ab |
   | Was ersetzt wird | E-Mail, Telefon (deutsche Formate, mind. 7 Ziffern), IBAN (Länderkürzel + Prüfziffern + 11–30 Zeichen, ohne Prüfsummen-Test), Namen | eine falsche Prüfziffer soll die Nummer trotzdem schützen; Fehlalarme kosten nur Qualität, nicht Datenschutz |
   | Was nicht ersetzt wird | Mitgliedsnummer, Rechnungs- und Auftragsnummern, Beträge, Datumsangaben, Postleitzahl und Straße | die Regeln und die Extraktion brauchen sie; eine Mitgliedsnummer allein ist beim Anbieter keiner Person zuzuordnen. Adressen sind eine mögliche Erweiterung (offene Frage) |
   | OCR (Vision-Modell) | das Bild oder PDF selbst geht unverändert an die KI; der erkannte Text wird bei allen weiteren Aufrufen pseudonymisiert | ein Bild lässt sich nicht deterministisch schwärzen; Scans sind im Echtbetrieb selten (Mails mit Text) |
   | Unbekannter Platzhalter in der Antwort | gilt als ungültige Ausgabe: einmal neu versuchen, dann manuelle Prüfung | keine Reparatur (CLAUDE.md); die KI hat dann etwas erfunden |
   | Abschalten | nicht möglich, gilt immer für den Posteingang | zweite Sicherung soll nicht versehentlich fehlen |
   | Social-Media-Modul | unverändert, nicht pseudonymisiert | Briefings enthalten keine Mitgliederdaten; dort prüft schon die Namensprüfung (SPEC_social) |
   | Gleiche Werte | bekommen innerhalb eines Aufrufs denselben Platzhalter, auch über Vorlage und Dokument hinweg | der Antwortentwurf bleibt stimmig |

9. **Überblick mit Kategorie und Relevanz (M19, 18.12.2026, Annahmen, offen für den Product
   Owner).** Die KI schlägt
   bei der Klassifizierung zusätzlich Kategorie, Unterkategorie und Ton vor (ein Aufruf,
   Prompt `classify_v3`, Spalten in `classification`, Migration `0005`). Die Relevanz (Heute,
   Diese Woche, Nur Info, Unwichtig) berechnet deterministischer Code beim Anzeigen
   (`app/inbox/relevance.py`), damit eine Frist ohne Neuverarbeitung von „Diese Woche“ auf
   „Heute“ rückt. Werbung und Newsletter stehen in einer eigenen Ansicht; nichts wird gelöscht
   oder verschoben.

   **Annahmen:**

   | Punkt | Annahme | Grund |
   |---|---|---|
   | Kategorien | Vorschlag aus der Roadmap im Profil (`categories`), mit Unterkategorien; endgültig mit der Büro-Mitarbeiterin | Branche gehört in die Konfiguration, nicht in den Code (SPEC 4) |
   | Ein KI-Aufruf | Kategorie und Ton kommen mit dem Dokumenttyp im selben Aufruf | kein zusätzlicher Datenfluss; Gesundheits-Vorfilter (M17) und Pseudonymisierung (M18) gelten damit automatisch |
   | Ungültige Kategorie | unbekannte Kategorie oder Unterkategorie, fehlender Ton: Ausgabe ungültig, ein Retry, sonst manuelle Prüfung | Regel „nicht reparieren“ aus CLAUDE.md |
   | Harte Dringlichkeit (Code) | Mahnung, Zahlungserinnerung, Inkasso, Mahnbescheid, „letzte Erinnerung“ → Heute; Frist (Datum nach „spätestens“, „fällig“, „Frist“, „zahlbar“, „bis zum“ mit Zahlungs-/Antwortbezug; „innerhalb von N Tagen“ ab Eingang) ≤ 1 Tag oder abgelaufen → Heute, ≤ 7 Tage → Diese Woche | Roadmap: Fristen und Mahnungen per Code |
   | Notfall-Stichwörter | Profil-Liste `urgent_keywords` (Handwerk: Notfall, Rohrbruch, Wasserschaden …) → Heute, per Code | ein Heizungsausfall ist ohne Frist dringend; die KI darf allein nicht „Heute“ setzen |
   | Werktage | „innerhalb von 5 Werktagen“ zählt als 5 Kalendertage | das frühere Datum ist die strengere Annahme |
   | Rolle der KI | Ton „dringlich“ und „anliegen“ → Diese Woche, „info“ → Nur Info, „werbung“ oder Werbe-Kategorie → Unwichtig; die KI senkt nie eine harte Dringlichkeit und hebt nie auf „Heute“ | Roadmap: die KI nur Kategorie und Ton |
   | Untergrenze | Eingänge in manueller Prüfung, noch nicht verarbeitete und nicht eingestufte sind mindestens „Diese Woche“ | nichts, was ein Mensch ansehen muss, verschwindet unter „Unwichtig“ |
   | Werbe-Ansicht | nur Werbe-Kategorie und Relevanz „Unwichtig“; Mahnungen, Fristen und manuelle Prüfung bleiben im Posteingang | eine als Werbung getarnte Mahnung bleibt sichtbar |
   | Abgeschlossene Eingänge | erledigt und verworfen haben keine Relevanz | nichts mehr zu tun |
   | Zeitzone | „Heute“ ist der Kalendertag in Europe/Berlin | wie die übrige Oberfläche |
   | Evaluation | Kategorie und Relevanz am Eingangstag in den Beispiel-Labels; dazu ein Testsatz `samples/relevance/cases.json` für die harte Dringlichkeit (27 Fälle) | Akzeptanz M19 |

10. **Tagesübersicht, Zuständigkeit und Korrekturen (M20, 18.12.2026, Annahmen, offen für
   den Product Owner).** Die Seite „Tagesübersicht“ (`/inbox/tagesuebersicht`, Knopf im
   Posteingang) zeigt die offenen Eingänge aller Postfächer je Relevanz, je Postfach und je
   Zuständigkeit sowie die Liste „Heute zu erledigen“. Jede Zahl ist ein Link auf die Liste
   mit genau diesen Filtern und wird mit denselben Funktionen berechnet wie die Liste. Die
   Zuständigkeit (Inhaber oder Büro) schlägt deterministischer Code aus dem Profil vor. Ein
   Mensch kann Kategorie, Unterkategorie, Ton und Zuständigkeit korrigieren; die Korrektur
   wird neben dem KI-Ergebnis gespeichert (Migration `0006`), im Audit protokolliert und
   unter `/inbox/korrekturen` ausgewertet.

   **Annahmen:**

   | Punkt | Annahme | Grund |
   |---|---|---|
   | „Am Morgen“ | eine Seite in der App, die man morgens öffnet; kein E-Mail-Versand und keine Push-Nachricht | nichts verlässt die App ohne Freigabe; Datensparsamkeit |
   | Startseite | bleibt unverändert, der Posteingang verlinkt die Tagesübersicht | die Kacheln der Startseite zählen nach Status; eine zweite Zählweise dort wäre doppelt |
   | Welche Eingänge zählen | nur offene (erledigt und verworfen haben keine Relevanz), Werbung und Newsletter getrennt | wie die Liste aus M19 |
   | Eingänge ohne Postfach (Upload) | eigene Zeile „Ohne Postfach“, Filter `?mailbox=ohne` | jede Zahl braucht eine passende Liste |
   | Zuständigkeit | Vorschlag per Code: Mahnung (Regel aus M19) → Inhaber; sonst `responsible` der Unterkategorie, dann der Kategorie, sonst `default_responsible` (Büro) | Zuständigkeit ist Organisation, keine KI-Aufgabe; die KI liefert nur die Kategorie |
   | Vorschlag in den Profilen | Inhaber: Behörden und Versicherungen, Mahnungen, Lob und Kritik, Kooperationen (Fitness); Behörden, Mahnungen, Reklamationen, Bewerbungen (Handwerk); alles andere Büro | Vorschlag; endgültig mit der Büro-Mitarbeiterin (offene Frage) |
   | Wirkung der Zuständigkeit | nur Anzeige und Filter; nichts wird zugewiesen, weitergeleitet oder benachrichtigt | Mensch in der Schleife |
   | Was korrigiert werden kann | Kategorie, Unterkategorie, Ton und Zuständigkeit; nicht die Relevanz selbst | die Relevanz rechnet der Code aus Kategorie, Ton, Fristen und Mahnungen neu; eine Korrektur kann eine Frist oder Mahnung nie unter „Heute“ drücken |
   | Speicherung | eigene Tabelle `classificationcorrection` mit Profil-Schlüsseln (keine Inhalte); das KI-Ergebnis in `classification` bleibt unverändert; es gilt die jüngste Korrektur je Feld, ältere sind als ersetzt markiert | Nachvollziehbarkeit: KI-Vorschlag und menschliche Entscheidung bleiben getrennt |
   | Kennzeichnung | korrigierte Werte tragen „von Mensch korrigiert“ statt „KI-Vorschlag“ | ab dann verantwortet der Mensch den Wert |
   | Audit | je geändertem Feld ein Eintrag `correct_categorisation` (Mensch, Feld, alter und neuer Schlüssel); unveränderte Felder erzeugen nichts | Akzeptanz M20; Eingriffe von Menschen in die KI-Verarbeitung werden protokolliert |
   | Status | eine Korrektur ändert keinen Status und löst nichts aus | Mensch in der Schleife |
   | Wer darf korrigieren | jeder angemeldete Benutzer, wie bei Freigabe und Neu verarbeiten | gleiche Regel wie die übrigen Eingriffe |
   | Neu verarbeiten und Löschen | Korrekturen bleiben für die Auswertung erhalten, werden aber vom Eingang gelöst (`item_id` und `classification_id` leer) und gelten nicht für das neue KI-Ergebnis | SQLite kann IDs wiederverwenden; eine neue Einstufung prüft der Mensch neu |
   | Auswertung | je Feld: ursprünglicher Vorschlag → aktuelle Korrektur, Anzahl; Korrekturquote je KI-Kategorie; ab 2 gleichen Korrekturen der Hinweis „Profil prüfen“. Eine Korrektur, die zum Vorschlag zurückkehrt, zählt nicht | Grundlage, um Beschreibungen und Stichwörter im Profil zu verbessern; das Profil ändert sich nie automatisch |
   | Wer korrigiert hat | steht nur im Audit, nicht in der Korrektur-Tabelle | Datensparsamkeit; die Auswertung braucht keine Personen |

11. **Rechnungsprüfung auf extrahierten Feldern (M21, 18.12.2026, Annahmen, offen für den
   Product Owner).** Umsetzung von 7.3. Die Muster (`*_patterns`) im Profil entfallen.

   | Punkt | Umsetzung | Begründung |
   |---|---|---|
   | Neue Felder (Fitness, Handwerk) | `netto`, `umsatzsteuer`, `steuersatz` (Prozent, z. B. `19.00`), `positionen` (neuer Feldtyp `decimal_list`, Liste von Nettobeträgen); alle optional, `betrag` bleibt Pflicht | Akzeptanz M21; optional, weil Kleinbetragsrechnungen Netto und Steuer nicht immer getrennt ausweisen |
   | Gegenprobe | jeder extrahierte Betrag (`betrag`, `netto`, `umsatzsteuer`, jede Position) und der Steuersatz muss im ausgelesenen Text stehen; Schreibweisen `1.362,00`, `1362,00`, `1362.00`, `1,362.00`, `1 362,00`, `1362`, `362,5`, mit oder ohne `€`/`EUR`; ein Betrag zählt nicht, wenn er nur Teil einer größeren Zahl ist (`362,00` in `1.362,00`) | Entscheidung 7.3; deterministischer Code (`app/inbox/rules/amounts.py`) |
   | Fehlt ein Betrag im Text | Warnung „nicht prüfbar“ mit Nennung des Felds, z. B. `positionen[2] (999.00 EUR)`; keine Summenprüfung, also auch kein Fehler und keine Rückfrage beim Lieferanten | ein erfundener oder verlesener Betrag darf keine Rückfrage auslösen |
   | Netto oder Steuer nicht extrahiert | Warnung „Summen nicht prüfbar“ | wie bisher, wenn die Muster nichts fanden |
   | Summen | Positionen = Netto (exakt), Netto + Steuer = Betrag (± 1 Cent), Steuer = Netto × Steuersatz (± 1 Cent); zulässige Sätze im Profil in Prozent (`vat_rates: ["19", "7"]`) | Beträge bleiben deterministischer Code |
   | Steuersatz nicht extrahiert | passt die Steuer zu einem zulässigen Satz: in Ordnung; sonst Warnung „bitte prüfen“ statt Fehler | **Annahme:** Rechnungen mit mehreren Steuersätzen sollen keine Rückfrage beim Lieferanten auslösen |
   | Steuersatz extrahiert, aber nicht zulässig (z. B. 0 %) | Fehler | **Annahme**, konservativ; Kleinunternehmer- oder Reverse-Charge-Rechnungen landen damit in der manuellen Prüfung |
   | Prompt | unverändert (`extract_v2`); Format der Liste steht in der Feldbeschreibung | vermeidet eine Kollision mit `extract_v3` aus dem offenen M18-PR |
   | Evaluation | Labels um die neuen Felder ergänzt; Klassifizierung, Status und Treffer der bisherigen Felder unverändert (Fake-Anbieter); die Quote sinkt nur, weil der Fake-Anbieter die neuen Felder nicht liest | Akzeptanz M21; Evaluation mit dem echten Modell steht aus |

12. **Storys ohne Beitragstext (30.12.2026, vom Product Owner entschieden).** Instagram zeigt
   unter einer Story keinen Text. Der frühere Story-Text (höchstens 250 Zeichen inklusive
   Hashtags) war unnötig und oft zu lang.

   | Punkt | Umsetzung | Begründung |
   |---|---|---|
   | Story-Entwurf | kein Text, keine Hashtags, kein KI-Aufruf (`IMAGE_ONLY_CHANNELS` in `app/social/models.py`); das 250-Zeichen-Limit entfällt | Entscheidung |
   | Text in der Story | nur im Bild über „Text aufs Bild“, optional mit kürzerem Story-Text; Prüfungen des Bildtexts wie bisher | bereits vorhanden (SPEC_social §14.1) |
   | Freigabe | eine Story braucht ein Bild; Text auf dem Bild ist freiwillig | **Annahme:** ohne Bild gäbe es nichts zu posten |
   | Veröffentlichen | nur Bild-Download, kein „Text kopieren“ und kein Text-Export | es gibt keinen Text |
   | Frühere Story-Entwürfe | gespeicherter Text und Text-Prüfergebnisse werden ausgeblendet, nicht gelöscht; keine Migration | nichts ohne Rückfrage löschen |
   | Evaluation | Storys zählen nicht mehr mit | kein Text zu messen |

13. **Kein Wunschtermin bei einzelnen Beiträgen, Kampagnendatum vorausgefüllt (30.12.2026, vom
   Product Owner entschieden).** Vorher: Das Feld „Wunschtermin“ im Briefing war nur eine Notiz,
   das Datum wurde beim Planen noch einmal eingegeben.

   | Punkt | Umsetzung | Begründung |
   |---|---|---|
   | Einzelne Beiträge | Feld entfernt; das Datum gibt der Mensch nur noch beim Planen ein | Entscheidung; keine doppelte Eingabe |
   | Kampagnen | das per Code berechnete Datum des Schritts bleibt, heißt „vorgesehen für“ und steht beim Planen schon im Datumsfeld (Briefing-Seite und Kalender) | Entscheidung; nur die Uhrzeit fehlt noch |
   | Planen | getrennte Felder für Datum und Uhrzeit, beide Pflicht | ein gemeinsames Feld lässt sich nicht nur mit einem Datum vorbelegen |
   | Datum schon vorbei | kein Vorschlag, das Feld bleibt leer | **Annahme:** Termine in der Vergangenheit lehnt die App ohnehin ab |
   | Mensch in der Schleife | das vorausgefüllte Datum plant nichts; erst „Planen“ mit Uhrzeit trägt den Beitrag ein | `CLAUDE.md` |
   | Ältere Briefings mit Wunschtermin | Wert bleibt gespeichert, wird angezeigt und ebenso vorausgefüllt; keine Migration | **Annahme:** keine Eingaben verlieren |

14. **Direkt posten und planen über einen externen Dienst (30.12.2026, vom Product Owner
   entschieden).** Vorher: Die App postete nichts, Text und Bild wurden von Hand übernommen.
   Jetzt gibt es nach der Freigabe drei Wege: **Jetzt posten**, **Zu einem Zeitpunkt posten**
   oder wie bisher **Selbst posten** (Text kopieren, Bild herunterladen).

   | Punkt | Umsetzung | Begründung |
   |---|---|---|
   | Dienst | Postproxy (64Bit Labs UG, Deutschland; Unterauftragnehmer laut Anbieter nur in der EU, Stand 21.10.2026), austauschbar über ein Interface (`app/social/publishing/`) | **Annahme:** Mit „dem externen Anbieter“ ist die Empfehlung aus dem Vergleich vom 18.12.2026 gemeint |
   | Standard | ausgeschaltet; ohne `PUBLISHING_PROVIDER` bleibt alles wie bisher | Update des Pilot-Servers ändert nichts, bis der Betreiber es einrichtet |
   | Mensch in der Schleife | nur freigegebene Beiträge, jeder einzeln per Klick, mit Audit-Eintrag (wer, wann, Kanal, nur Hashes von Text und Bildern) | `CLAUDE.md`; der Klick ist die Freigabe für genau dieses Posten |
   | Kanäle | Instagram-Beitrag (auch Karussell), Instagram-Story, Facebook-Seite; LinkedIn bleibt manuell | **Annahme:** Der Pilotkunde nutzt kein LinkedIn |
   | Termin | der Dienst postet zum Termin, auch wenn der eigene Server gerade nicht läuft | robuster als ein eigener Zeitplaner |
   | Verschieben und Stoppen | erst wird der alte Auftrag beim Dienst nachweislich gestoppt, dann ein neuer erteilt; läuft das Posten schon, meldet die App „zu spät“ | nie doppelt posten |
   | Keine Antwort vom Dienst | einmal mit demselben Schlüssel wiederholen (Idempotenz), danach „unklar“: ein Mensch klärt es | nicht raten, nicht doppelt posten |
   | Ergebnis | ein Hintergrundabgleich alle 30 Sekunden setzt „veröffentlicht“ mit Link oder meldet den Fehler | das System hält nur fest, was der Mensch beauftragt hat; kein öffentlicher Webhook nötig |
   | KI-Bilder | die KI-Kennzeichnung der Plattform wird automatisch gesetzt (`made_with_ai`) | Kennzeichnungspflicht, kann nicht vergessen werden |
   | Widerruf einer Einwilligung | geplante Posts werden gestoppt, die Kopie beim Dienst gelöscht; ist er nicht erreichbar, versucht es die App weiter und warnt | Datenschutz |
   | Löschkonzept | mit Beitrag oder Briefing wird auch die Kopie beim Dienst gelöscht; geplante Posts müssen vorher gestoppt werden. Der Dienst selbst hält Datenbank-Sicherungen bis zu 30 Tage | keine vergessenen Kopien |
   | Datenmodell | neue Tabelle `publication` ohne Inhalte (Migration `0007`) | `CLAUDE.md` |

## 9. Offene Fragen

- Direktes Posten (8.14): Test mit einem echten Postproxy-Konto steht aus (bisher nur
  Fake-Anbieter und nachgestellte Antworten). Zu prüfen sind vor allem Story, Karussell,
  Verschieben und Stoppen. AV-Vertrag und Datenschutzinformation des Kunden ergänzen.
- Bei welchem Anbieter liegen die Postfächer des Pilotkunden? (M16 ist vorsorglich umgesetzt;
  bei Microsoft 365 richtet der Administrator des Kunden die App nach `docs/DEPLOYMENT.md` ein)
- Bedrock (8.3): Ist Claude Opus 5.5 in `eu-central-1` als EU-Inferenzprofil freigeschaltet?
  Vor dem ersten Echtbetrieb mit einem synthetischen Test-Aufruf prüfen. Das AWS-Konto legt
  der Betreiber an.
- Mehrere Postfächer (8.5): Bei der Einrichtung bestätigen, dass jeder Login ein
  Rollen-Postfach ist (keine persönliche Adresse).
- Pseudonymisierung (8.8): Reicht die regelbasierte Namenserkennung, oder soll ein
  statistisches lokales Modell (z. B. spaCy, deutsch) auf dem Server ergänzt werden? Sollen
  auch Anschriften (Straße, Hausnummer) ersetzt werden?
- Kategorien und Zuständigkeiten für den Posteingang mit der Büro-Mitarbeiterin abstimmen
  (Vorschlag in den Profilen, 8.9 und 8.10).
- Tagesübersicht (8.10): Soll sie zusätzlich auf der Startseite erscheinen oder morgens als
  Nachricht kommen? Soll eine Mahnung immer beim Inhaber landen?
- Überblick (8.9): Sind die Schwellen (Heute ≤ 1 Tag, Diese Woche ≤ 7 Tage) und die
  Notfall-Stichwörter richtig? Evaluation der Einstufung mit dem echten Modell (Bedrock) steht
  aus.
- Gesundheits-Vorfilter (8.7): Eingänge mit Treffer nach „Als verschoben markieren“ sofort
  löschen statt nach der Aufbewahrungsfrist? Liste der Begriffe mit der Büro-Mitarbeiterin
  gegen echte Fehlalarme prüfen (z. B. Signatur mit „Physio“ im Namen des Studios).
- Nutzt der Kunde die separate Physio-Adresse konsequent für Patientenkommunikation?
- Landen im Rechnungspostfach Schreiben von Krankenkassen oder Abrechnungsstellen?
- Rechnungsprüfung (8.11): Soll ein Steuersatz von 0 % (Kleinunternehmer, Reverse Charge)
  zulässig sein? Sollen Rechnungen mit mehreren Steuersätzen je Satz geprüft werden?
- Bildmodell und Kostenrahmen für Bilder je Monat: Vorschlag in Abschnitt 8.1
  (`gpt-image-2`, höchstens etwa 30 € im Monat); mit dem Kunden bestätigen und nach der ersten
  Monatsrechnung `IMAGE_COST_PER_IMAGE_EUR` anpassen (`docs/ROADMAP_social.md`).
- Hashtags bei Instagram-Beiträgen: Instagram erlaubt laut Presseberichten seit Dezember 2025
  nur noch fünf je Beitrag; die App prüft bisher gegen 30. Welche fünf je Bereich bleiben,
  bestätigt der Kunde, danach Grenze und Markenprofil anpassen.
