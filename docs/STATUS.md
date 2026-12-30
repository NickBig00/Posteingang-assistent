# STATUS

Stand: 30.12.2026 (B12 direkt posten und planen über Postproxy, `docs/ENTSCHEIDUNGEN.md` 8.15; davor Wunschtermin bei einzelnen Beiträgen entfernt, Kampagnendatum beim Planen vorausgefüllt, `docs/ENTSCHEIDUNGEN.md` 8.13, PR #64; davor Storys ohne Beitragstext, 8.12, PR #63; davor M18 Pseudonymisierung gemergt, PR #58; davor M16 Microsoft-365-OAuth, PR #56, M17 Gesundheits-Vorfilter, PR #57, und M19–M21, PR #60–#62). Wird nach jedem Meilenstein aktualisiert. Entscheidungen:
`docs/ENTSCHEIDUNGEN.md`.

## Kurzfassung

- Das Social-Media-Modul ist pilotreif: alle Meilensteine aus `docs/ROADMAP_pilot.md` (P1–P8)
  sind gemergt. Ob der Pilot-Server schon läuft, steht nicht im Repository.
- Der Posteingang ist als Demo fertig (M0–M12) und im Pilot ausgeschaltet. Die Ausbaustufe für
  den Echtbetrieb (M13–M21) hat am 18.12.2026 begonnen: M13 (Claude über AWS Bedrock in der EU,
  PR #53), M14 (Mailabruf ändert nichts im Postfach, PR #54), M15 (mehrere Postfächer,
  Stichtag für den ersten Abruf, PR #55), M17 (Gesundheits-Vorfilter vor jedem KI-Aufruf,
  PR #57), M18 (Pseudonymisierung vor jedem KI-Aufruf, PR #58), M19 (Überblick mit Kategorie
  und Relevanz, PR #60), M20 (Tagesübersicht, Zuständigkeit, Korrekturen, PR #61) und M21
  (Rechnungsprüfung auf extrahierten Feldern mit Gegenprobe im Text, PR #62) sind gemergt,
  ebenso M16 (Microsoft-365-Anmeldung per OAuth, vorsorglich, PR #56). Damit sind alle
  Posteingang-Meilensteine M13–M21 umgesetzt.
- Drei Widersprüche zwischen Planung und Repository hat der Product Owner am 16.12.2026
  entschieden (unten); der Social-Pilot nutzt OpenAI für Text und Bilder.

## Fertig

| Bereich | Meilensteine | Fundstelle |
|---|---|---|
| Posteingang (Demo) | M0–M12; dazu Neu verarbeiten, Wiedereröffnen, OCR per Vision-Modell, OpenAI-Anbieter | `docs/ROADMAP.md`, PR #1–#19 |
| Umbau | S0 modularer Monolith | PR #20 |
| Social Media | S1–S9; Löschkonzept, Fakten-Retry | `docs/ROADMAP_social.md`, PR #21–#24 |
| Oberfläche und Bilder | U1–U7, U9, B1–B10 | PR #25–#39 |
| Posteingang Echtbetrieb | M13 Claude über AWS Bedrock in der EU (`LLM_PROVIDER=bedrock`, Start-Prüfung: Posteingang im Produktivbetrieb nur damit); M14 Mailabruf nur lesend mit UID-Merker (Migration `0003`); M15 mehrere Postfächer (`info`, `fitness`, `rechnung`, Physio/persönlich/privat ausgeschlossen), Postfach-Filter, Stichtag für den ersten Abruf (Migration `0004`); M16 Anmeldung an Microsoft 365 per OAuth als App (`IMAP_AUTH=m365`, Token nur im Arbeitsspeicher, keine Migration); M17 Gesundheits-Vorfilter vor jedem KI-Aufruf (Treffer → manuelle Prüfung mit Vorschlag „Ins Physio-Postfach verschieben“, Audit ohne Inhalt, Testsatz `samples/health_filter/`); M18 Pseudonymisierung von E-Mail, Telefon, IBAN und Namen vor jedem KI-Aufruf, Rückübersetzung nur in der Anwendung, Evaluation `docs/evaluation/pseudonymisierung.md`; M19 Kategorie und Ton per KI, Relevanz (Heute/Diese Woche/Nur Info/Unwichtig) per Code aus Mahnungen, Fristen und Notfall-Stichwörtern, Filter, eigene Werbe-Ansicht (Migration `0005`); M20 Tagesübersicht je Relevanz, Postfach und Zuständigkeit (jede Zahl = Link auf die Liste), Zuständigkeit Inhaber/Büro als Vorschlag per Code aus dem Profil, Korrekturen von Kategorie, Ton und Zuständigkeit mit Audit und Auswertung (Migration `0006`); M21 Rechnungsprüfung nur auf extrahierten Feldern (Netto, Steuer, Steuersatz, Positionen) mit deterministischer Gegenprobe jedes Betrags im Text, sonst „nicht prüfbar“ | `docs/ROADMAP.md`, PR #53, PR #54, PR #55, PR #56, PR #57, PR #58, PR #60, PR #61, PR #62 |
| Pilotreife | P1 Login und Rollen, P2 Migrationen, P3 Produktivkonfiguration, P4 Container und Deployment, P5 Backups, P6 Überwachung und Updates, P7 Kosten und Kennzahlen, P8 Abnahme und Übergabe | `docs/ROADMAP_pilot.md`, PR #41–#48 |

Social Media zusätzlich: B12 Direkt posten und planen (Interface `app/social/publishing/`,
Postproxy, Migration `0007`), standardmäßig ausgeschaltet.

Tests nach B12 (30.12.2026): 1985, grün.

## Offen

**Meilensteine**

- U8 – Usability-Test mit mindestens einer Person, die die App nicht kennt (Feinschliff erledigt,
  Test fehlt)
- B11 – Medienbibliothek (neu aus der Planung)
- B12 – Test mit einem echten Postproxy-Konto (Umsetzung fertig, bisher nur nachgestellt)
- Pseudonymisierung (M18): statistisches lokales Namensmodell und Anschriften bleiben offen
  (`docs/ENTSCHEIDUNGEN.md` 8.8)

**Offene Punkte aus den Roadmaps** (Auswahl, vollständig in den Dateien)

- PostgreSQL-Gegenstück zum Audit-Schutz (erst bei mehreren Kunden)
- Hinweis „Fake-Anbieter aktiv“ in der Oberfläche (neu aus der Planung)
- Weiche Gesundheitsaussagen in KI-Entwürfen; Handlungsaufforderung sprachlich einbauen
- Screenreader-Test durch einen Menschen
- Parameter des Bildmodells gegen das aktuelle Modell prüfen; Kostenschätzung je Bild
- Facebook-Raster an einem Testbeitrag prüfen
- Kalender per Drag-and-drop; Live-Vorschau mit Meldung je Feld; alte Screenshot-Abschnitte
- Statusablauf und Freigabe-Tabelle in `core` zusammenführen

## Geänderte Entscheidungen

Planungsstand und Repository wichen ab, das Repository gilt (Einzelheiten:
`docs/ENTSCHEIDUNGEN.md` Abschnitt 6):

- Keine Meta Business Suite; eingeplant wird direkt in Instagram, Facebook, LinkedIn oder seit
  30.12.2026 wahlweise aus der App (`docs/ENTSCHEIDUNGEN.md` 8.15).
- Das Bildmodell darf Text im KI-Bild zeichnen (Hinweis in der Oberfläche); Fakten bevorzugt über
  die Info-Grafik.
- Bild-Hinweise werden nur aufgelistet, ohne Bestätigung.
- Neuere Evaluation mit OpenAI: Fakten 100 %, Gesundheitsversprechen 15/15, Personen 8/8.
- Fake-Anbieter: im Produktivbetrieb gesperrt statt nur angezeigt; die Anzeige bleibt offen.

Am 16.12.2026 entschieden (`docs/ENTSCHEIDUNGEN.md` Abschnitt 7):

- Social-Pilot: OpenAI für Text und Bilder, ein Anbieter; die OpenAI-Evaluation bleibt die
  Referenz. `.env.production.example` und `docs/DEPLOYMENT.md` sind angepasst.
- Der Mailabruf ändert den Gelesen-Status im Original-Postfach nicht (umgesetzt in M14, 8.4).
- Mehrere Postfächer mit Stichtag für den ersten Abruf, Standard 30 Tage (umgesetzt in M15,
  8.5; am 18.12.2026 vom Product Owner bestätigt, PR #55).
- Die Rechnungsprüfung nutzt extrahierte Felder plus Gegenprobe im Text (umgesetzt in M21, 8.11).

Am 18.12.2026 umgesetzt und vom Product Owner bestätigt (`docs/ENTSCHEIDUNGEN.md` Abschnitt
8.3): M13 mit den Vorgaben (nur EU-Mitgliedstaaten, nur EU-Inferenzprofile, Endpunkt nur aus der geprüften Region,
Posteingang im Produktivbetrieb nur mit Bedrock).

Am 17.12.2026 entschieden (`docs/ENTSCHEIDUNGEN.md` Abschnitt 8):

- KI-Bilder sind im Social-Pilot von Anfang an eingeschaltet. Vorschlag für Modell und
  Kostenbremse: `gpt-image-2`, 2 Varianten, höchstens 10 Aufrufe am Tag (etwa 30 € im Monat),
  im Smoke-Test zu bestätigen.
- Ein Bereich darf mehrere Handlungsaufforderungen haben; beim Erstellen eines Briefings wird eine
  ausgewählt (Migration `0002`, Abschnitt 8.2).

## Offene Fragen

**Fragen an den Kunden**

- Bei welchem Anbieter liegen die Postfächer?
- Kategorien und Zuständigkeiten mit der Büro-Mitarbeiterin abstimmen
- Separate Physio-Adresse konsequent für Patientenkommunikation?
- Post von Krankenkassen oder Abrechnungsstellen im Rechnungspostfach?
- Welche fünf Hashtags je Bereich bei Instagram-Beiträgen? (`docs/ENTSCHEIDUNGEN.md` Abschnitt 9)
- Standard-Bildmodell und Kostenrahmen für Bilder je Monat (Vorschlag: `docs/ENTSCHEIDUNGEN.md` 8.1)

**Offen zu M13 (Bedrock)**

- Der Betreiber legt das AWS-Konto an (Region `eu-central-1`, Claude Opus 5.5 freischalten,
  IAM-Nutzer nur für Bedrock). Danach ein synthetischer Test-Aufruf vor dem Echtbetrieb.

**Offen zu M15 (mehrere Postfächer)**

- Ist jeder Login ein Rollen-Postfach? Bei der Einrichtung vom Betreiber zu bestätigen.

**Offen zu M16 (Microsoft 365)**

- Liegen die Postfächer des Kunden bei Microsoft 365? Nur dann richtet der Administrator des
  Kunden die App ein (`docs/DEPLOYMENT.md`, Abschnitt „Postfächer bei Microsoft 365 (OAuth)“).

**Offen zu M17 (Gesundheits-Vorfilter)**

- Eingänge mit Treffer nach „Als verschoben markieren“ sofort löschen?
- Begriffsliste mit der Büro-Mitarbeiterin an echten Fehlalarmen prüfen.

**Offen zu M19 (Überblick)**

- Kategorien mit der Büro-Mitarbeiterin festlegen (Vorschlag im Profil).
- Schwellen (Heute ≤ 1 Tag, Diese Woche ≤ 7 Tage) und Notfall-Stichwörter bestätigen.
- Evaluation der Einstufung mit dem echten Modell, sobald Bedrock eingerichtet ist (bisher nur
  Fake-Anbieter: Kategorie 96,3 % Fitness, Relevanz 100 % am Eingangstag).

**Offen zu M20 (Tagesübersicht)**

- Zuständigkeiten je Kategorie mit der Büro-Mitarbeiterin festlegen (Vorschlag im Profil).
- Tagesübersicht zusätzlich auf der Startseite oder morgens als Nachricht? Bisher nur eine
  Seite in der App.
- Korrekturen nach einigen Wochen Pilotbetrieb auswerten (`python -m app.cli corrections`) und
  das Profil anpassen.

**Offene Entscheidungen aus den Roadmaps**

- Kursleitung von der Personen-Warnung ausnehmen? (B10)
- Bild nach der ersten Freigabe sperren oder Beiträge zurück in die Prüfung schicken? (U6)
- Gilt ein bearbeiteter KI-Vorschlag auf dem Bild als selbst geschrieben?
- Begriffsliste Gesundheitsbezug für Handwerk behalten?

**Vorgeschlagene SPEC-Änderungen** (`CLAUDE.md`: SPEC nicht eigenmächtig ändern)

- `docs/SPEC.md` §11: OCR als entschieden markieren (Vision-Modell über das LLM-Interface, PR #16);
  Hosting als entschieden (deutscher Hoster, `docs/DEPLOYMENT.md`); Anbieter für den Posteingang
  im Echtbetrieb: Claude über AWS Bedrock in der EU (Planung).
- `docs/SPEC.md` §2 und §1 nennen „kein Produktivbetrieb“ und „nur synthetische Daten“. Für das
  Social-Media-Modul gilt das seit dem Pilot nicht mehr; der Satz sollte auf die Demo und das
  Repository eingeschränkt werden.
- `docs/SPEC.md`: Abschnitt für die Ausbaustufe Echtbetrieb Posteingang (Postfächer, Vorfilter,
  Pseudonymisierung, Überblick) vor Beginn von M13.
- `docs/SPEC.md` §6: Entität `ClassificationCorrection` (Korrektur der Einstufung, nur
  Profil-Schlüssel) ergänzen; §9: Tagesübersicht als Ansicht ergänzen (M20).
- `docs/SPEC_social.md`: Abschnitt Medienbibliothek vor Beginn von B11.
- `docs/SPEC_social.md` §5, §6 und §12: Storys ohne Beitragstext, Freigabe nur mit Bild
  (`docs/ENTSCHEIDUNGEN.md` 8.12).
- `docs/SPEC_social.md` §5, §7, §8.1 und §13: Wunschtermin bei einzelnen Beiträgen streichen; bei
  Kampagnen das berechnete Datum beim Planen vorausfüllen (`docs/ENTSCHEIDUNGEN.md` 8.13).
- `docs/SPEC_social.md` §1, §2, §5, §8.1, §10, §11 und §12: direktes Posten und Einplanen über
  einen externen Dienst nach Klick eines Menschen statt „nicht geplant“; §7: Entität
  `Publication` (`docs/ENTSCHEIDUNGEN.md` 8.15).
- `docs/SPEC.md` §3 und §7: Gesundheits-Vorfilter als ersten Schritt der Pipeline vor jedem
  KI-Aufruf aufnehmen (M17, `docs/ENTSCHEIDUNGEN.md` 8.7).
