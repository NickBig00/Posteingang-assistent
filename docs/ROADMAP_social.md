# ROADMAP – Social-Media-Modul (V1)

Gleiche Arbeitsweise wie in `docs/ROADMAP.md`: ein Meilenstein pro Session, eigener Pull Request, Abhaken erst bei erfüllten Akzeptanzkriterien und grünen Tests. Spezifikation: `docs/SPEC_social.md`.

---

## [x] S0 – Umbau zum modularen Monolithen

- Bestehenden Code aufteilen in `app/core/` (Login/Demo-Benutzer, Freigabe, Audit, LLM-Interface, Profil-Loader, gemeinsame UI) und `app/inbox/` (Posteingang)
- Gemeinsame Navigation mit Platzhalter „Social Media“; Module per Konfiguration ein- und ausschaltbar
- Abschnitt aus `docs/SPEC_social.md` Kapitel 11 in `CLAUDE.md` übernehmen; README aktualisieren
- **Keine Funktionsänderung am Posteingang**

**Akzeptanz:** Alle bestehenden Tests grün, Evaluation des Posteingangs liefert dasselbe Ergebnis wie vorher, Demo-Durchlauf funktioniert unverändert.

## [x] S1 – Datenmodell, Branchen- und Markenprofil

- Modelle gemäß SPEC Kapitel 7
- Abschnitt `social:` im Branchenprofil `profiles/fitness.yaml` gemäß SPEC Kapitel 4.1 (Anlass-Typen, Pflichtfakten, Prüfregeln, sensible Bereiche)
- YAML-Schema für Markenprofile mit Bereichen gemäß SPEC Kapitel 4.2, Loader mit Validierung
- Fiktives Demo-Markenprofil `profiles/brand/demo.yaml`: Gesundheitszentrum mit Bereichen Fitness, Kurse, Physio, Reha, Firmenfitness; du/Sie je Bereich; Kanäle je Bereich inkl. LinkedIn
- Pfad für Markenprofile echter Kunden per Umgebungsvariable, außerhalb des Repositorys

**Akzeptanz:** Ungültige Profile werden mit klarer Fehlermeldung abgelehnt. Tests für Modelle, Loader und die Zuordnung Bereich → Anrede/Kanäle.

## [x] S2 – Briefing und Entwürfe

- Formular „Neues Briefing“ gemäß SPEC Kapitel 5 und 8
- Entwurfserzeugung je Kanal über das LLM-Interface in `core`, versionierte Prompts in `prompts/social/`
- Pydantic-Validierung, ein Retry, Audit-Eintrag je Aufruf, Kennzeichnung als KI-Vorschlag

**Akzeptanz:** Aus einem Briefing entstehen Entwürfe für alle gewählten Kanäle. Tests nur mit Fake-Provider.

## [x] S3 – Deterministische Prüfungen

- Länge je Kanal, Anzahl Hashtags, verbotene Begriffe, Fakten aus dem Briefing unverändert enthalten
- Ergebnisse mit Begründung und markierter Textstelle

**Akzeptanz:** Umfangreiche Unit-Tests inkl. Grenzfälle (Datumsformate „3.11.“ vs. „3. November“, Preise „19 €“ vs. „19,00 EUR“).

## [x] S4 – Prüfung auf Gesundheitsversprechen und Personenbezug

- Begriffsliste plus LLM-Einschätzung für Gesundheitsversprechen
- Erkennung namentlich genannter Personen
- Warnung muss vor Freigabe bestätigt werden; Bestätigung im Audit-Log

**Akzeptanz:** Gelabelter Testsatz mit Positiv- und Negativbeispielen; Tests, dass Freigabe ohne Bestätigung nicht möglich ist.

## [x] S5 – Freigabe, Bilder und Einwilligung

- Status-Workflow gemäß SPEC Kapitel 5
- Bild-Upload mit Einwilligungs-Checkbox; Freigabe mit Personenbild nur bei bestätigter Einwilligung
- Entwurf-Detailansicht mit Bearbeiten, Freigeben, Verwerfen, Text kopieren

**Akzeptanz:** Kompletter Durchlauf Briefing → Entwurf → Prüfung → Freigabe in der UI. Test, dass Fehler die Freigabe blockieren.

## [x] S6 – Redaktionskalender und Export

- Wochen- und Monatsansicht, geplante Termine setzen und verschieben
- Status „veröffentlicht“ per Klick
- Export als Textdatei und Kalender als `.ics`

**Akzeptanz:** Geplante Beiträge erscheinen korrekt im Kalender; `.ics` lässt sich in einen Kalender importieren.

## [x] S7 – Kampagnen

- Aus einem Anlass einen Plan über mehrere Wochen erzeugen (z. B. Ankündigung, Erinnerung, letzter Aufruf)
- Jeder Beitrag einzeln prüf- und freigebbar

**Akzeptanz:** Kampagne mit mindestens drei Beiträgen in der Demo; alle Prüfungen greifen je Beitrag.

## [x] S8 – Evaluation

- Synthetische Briefings mit Labels unter `samples/social/`, verteilt über alle Bereiche (inkl. Anrede-Prüfung du/Sie)
- Evaluationsskript gemäß SPEC Kapitel 9, Bericht unter `docs/evaluation/`

**Akzeptanz:** Bericht wird erzeugt; Ergebnis im PR dokumentiert.

## [x] S9 – Zweites Branchenprofil für Social Media

- Abschnitt `social:` im Profil `profiles/handwerk.yaml` und ein fiktives Handwerker-Markenprofil
- Einige Beispiel-Briefings mit Labels

**Akzeptanz:** Umschalten per Konfiguration ohne Änderung am Kern-Code; Evaluation läuft für beide Branchen.

---

## Oberfläche und KI-Bilder

Spezifikation: `docs/SPEC.md` Abschnitt 10 (Oberfläche), `docs/SPEC_social.md` Abschnitte 12–14
(Veröffentlichung, KI-Bilder, Grafiken aus Vorlagen). Reihenfolge: zuerst das Design-System,
damit die Bildfunktionen gleich im neuen Stil entstehen.

## [x] U1 – Design-System und Layout

Design-Tokens, Komponenten, Seitenleiste, Kopfzeile, Markenfarbe aus Konfiguration. Eine Beispielseite umgestellt. Screenshots im PR.

**Akzeptanz:** Alle Tests grün; Komponenten zentral definiert und dokumentiert.

## [x] U2 – Startseite als Übersicht

Tagesübersicht über beide Module gemäß `docs/SPEC.md` Abschnitt 10.2.

**Akzeptanz:** Zahlen stimmen mit den Listen überein (Tests); Screenshots im PR.

## [x] U3 – Posteingang im neuen Design

Liste, Detailansicht, Audit-Ansicht umgestellt, ohne Funktionsänderung.

**Akzeptanz:** Bestehende Tests grün; Screenshots im PR.

## [x] U4 – Social Media im neuen Design und Veröffentlichungshilfen

Übersicht, Briefing, Entwurf-Detail, Kalender umgestellt; Beitragsvorschau; „Text kopieren“, JPEG-Download, Status „eingeplant (extern)“.

**Akzeptanz:** Tests grün; Screenshots im PR.

## [x] B1 – Bild-Interface

Interface, Fake-Anbieter, OpenAI-Anbieter, Schalter `IMAGE_GENERATION_ENABLED`, Kostenbremse, Audit.

**Akzeptanz:** Tests nur mit Fake; Bildfunktion ohne Schalter unsichtbar.

## [x] B2 – Bildvorschläge im Entwurf

Bildstil im Markenprofil, Bild-Prompt aus Briefing (sichtbar, bearbeitbar), Schutzregeln gemäß `docs/SPEC_social.md` Abschnitt 13.5, Varianten, Auswahl, Kennzeichnung, Löschkonzept.

**Akzeptanz:** Tests für Schutzregeln (Personenbezug im Prompt wird abgelehnt), Kennzeichnung und Löschen.

## [x] B3 – Grafiken aus Vorlagen

Vorlagen je Anlass-Typ, Rendering per Code, Faktenprüfung für Text in der Grafik, Formate und JPEG-Export.

**Akzeptanz:** Tests für Faktentreue und Formate; Beispielgrafiken im PR.

## [x] U5 – Feinschliff

Responsivität, Barrierefreiheit, einheitliche Leer- und Ladezustände.

**Akzeptanz:** Kontrast- und Tastatur-Prüfung dokumentiert; Screenshots Laptop und Tablet im PR.

---

## Nächste Ausbaustufe: Bilder bearbeiten, Texte auf Bildern, Überarbeiten per Anweisung

Spezifikation: `docs/SPEC_social.md` Abschnitte 13.5–13.9 und 14.1–14.2 (Entscheidungen nach dem
ersten Praxistest). Reihenfolge: erst die Grundlagen (Fehler, Prüflogik), dann die neuen
Funktionen.

## [x] B4 – Feinschliff Bildanbieter und Vorlagen

Echte Fehlermeldungen des Anbieters, Abfangen ungültiger API-Schlüssel, Modell-Hinweise in
`.env.example`/README, Vorlagen-Verbesserungen und Bedien-Links (SPEC_social 13.9 und 14).

**Akzeptanz:** Tests für Fehlerabbildung (Fake/Stub, keine echte API) und Vorlagen; Screenshots.

## [x] B5 – Prüfungen als Hinweise

Bild-Prompt-Prüfungen gemäß Tabelle in SPEC_social 13.5 von Ablehnung auf bestätigungspflichtige
Hinweise umstellen; Fehler nur für Fakten und Mitgliedernamen (bzw. sensible Bereiche laut SPEC).

**Akzeptanz:** Tests, dass Hinweise die Freigabe bis zur Bestätigung blockieren und die
Bestätigung im Audit steht; Fehler weiterhin blockieren.

## [x] B6 – Überarbeiten per Anweisung

Feld „Was soll anders werden?“ für Beitragstexte, Bild-Prompts und Bilder (SPEC_social 13.8);
versionierter Prompt, ein Retry, Audit je Überarbeitung.

**Akzeptanz:** Tests nur mit Fake-Anbieter; neue Version läuft durch alle Prüfungen.

## [x] B7 – Info-Grafik mit Texten

Vorlage „Info-Grafik“ (SPEC_social 14.1) mit eigenen oder KI-vorgeschlagenen Texten, Prüfungen,
Gestaltungsvarianten, Formaten und JPEG-Export.

**Akzeptanz:** Tests für Faktentreue, Prüfungen, Layout (nichts abgeschnitten); Beispielgrafiken
im PR (u. a. eine Vortragsankündigung mit ✓-Liste).

## [x] B8 – Eigene Fotos mit KI bearbeiten

`edit` im Bild-Interface, Bearbeitung per Anweisung und Schnellauswahl, Kennzeichnung
„KI-bearbeitet“, Original bleibt, Einwilligung bei Personen, Kostenbremse, Audit, Löschkonzept
(SPEC_social 13.6).

**Akzeptanz:** Tests nur mit Fake; Kennzeichnung und Löschen getestet; Screenshots.

## [x] B9 – Karussell-Beiträge für Instagram

Mehrseitige Beiträge gemäß SPEC_social 14.2: Seiten aus Info-Grafiken und Bildern, Reihenfolge,
Vorschau, KI-Vorschlag für die Seitenaufteilung, Prüfungen je Seite, Download als ZIP.

**Akzeptanz:** Tests für Faktentreue über alle Seiten, Reihenfolge und Export; Beispiel-Karussell
im PR.

---

## Nächste Ausbaustufe: Beitrag in einem Ablauf (Briefing-Seite neu gestalten)

Spezifikation: `docs/SPEC_social.md` Abschnitte 8.1 und 14.3, `docs/SPEC.md` Abschnitt 10.2
(Praxistest nach B4–B9: Seite zu kompliziert). Entscheidungen des Product Owners (November 2026):
ein Bild je Briefing für alle Kanäle, „Grafik aus Vorlage“ geht in der Info-Grafik auf, das
fertige Bild ist das Beitragsbild, Reiter je Kanal mit drei Schritten plus Veröffentlichen,
keine Bilder je Kanal im Datenmodell, „Bild von Schritt 1 übernehmen“ in Kampagnen, Karussell
für Instagram und Facebook, „Text aufs Bild“ standardmäßig nur bei Farbfläche. Reihenfolge: erst
die Bild-Zuordnung (Logik), dann die neue Seite, dann der Feinschliff.

## [x] U6 – Ein Bild je Briefing (Logik)

Briefing-Bild, KI-Bild je Briefing, `post_image()` als einzige Quelle für Vorschau, Download und
Karussell-Seite 1, Freigabe-Bindung, Migration der Demo-Daten. „Grafik aus Vorlage“ in die
Info-Grafik überführen. Karussell je Briefing, auch für Facebook. Kampagnen: „Bild von Schritt 1
übernehmen“.

**Akzeptanz:** Tests (Fake-Anbieter) für Bildwahl, gerendertes Beitragsbild je Kanalformat,
Kennzeichnung, Einwilligung, Hinweise vor dem Erzeugen, Kostenbremse je Briefing, Karussell für
Instagram und Facebook, Übernahme von Schritt 1 (Kopie, Fakten aus dem eigenen Briefing),
Migration und Löschkonzept; bestehende Tests angepasst und grün.

## [x] U7 – Briefing-Seite als Ablauf

Kopf, Reiter je Kanal, Schritte ①–④, Checkliste „Noch offen“, sticky Vorschau, neue Komponenten
in `_ui.html` und auf `/design` (`ui.tabs`, `ui.step`, `ui.choice_cards`, `ui.toggle`,
`ui.popover`, `ui.checklist`, `ui.chips`, `ui.dropzone`, `ui.thumb_grid`, `ui.sticky_footer`),
Live-Vorschau per HTMX.

**Akzeptanz:** Tests der Routen und Teil-Templates; Screenshots Laptop und Tablet
(`scripts/screenshots.cjs`, Abschnitt U7) im PR; a11y-Prüfung ohne Verstöße.

## [ ] U8 – Feinschliff und Usability-Test

Bewegung, Ladezustände, Toasts, Fokusführung, Texte. Usability-Test mit mindestens einer Person,
die die App nicht kennt; sie bekommt nur die Aufgaben (kein Hinweis auf Knöpfe):

1. „Mach aus diesem Briefing einen Instagram-Beitrag mit eigenem Foto und der Überschrift
   ‚Starker Rücken‘ auf dem Bild.“
2. „Lass die KI ein anderes Bild erzeugen und nimm das.“
3. „Ändere den Text so, dass er kürzer ist.“
4. „Gib den Beitrag frei.“ (inklusive offener Hinweise)
5. „Lade Bild und Text für Instagram herunter.“

Ziel: alle Aufgaben ohne Hilfe, jede in unter zwei Minuten; die Person kann jederzeit sagen, was
gepostet würde (zeigt auf die Vorschau).

**Akzeptanz:** alle fünf Aufgaben ohne Hilfe gelöst; Messung, Befunde und Anpassungen im PR.

**Stand:** Feinschliff umgesetzt (Toasts, Fokusführung, Platzhalter beim Erzeugen, abgeblendete
Live-Vorschau, Bewegung mit `prefers-reduced-motion`). Protokoll und Beobachtungsbogen:
`docs/usability/U8_usability_test.md`; ein automatischer Probedurchlauf
(`node scripts/usability_walkthrough.cjs`) löst alle fünf Aufgaben allein über sichtbare
Beschriftungen. **Offen: der Test mit mindestens einer Person, die die App nicht kennt** – erst
danach wird U8 abgehakt.

---

## [x] B10 – Anlässe, Pflichtangaben und Kampagnenplan je Markenprofil

Abschnitt `industry_overrides:` im Markenprofil (SPEC_social 4.3): eigene Anlass-Typen mit
Pflicht- und optionalen Angaben, eigener Kampagnenplan; neue Text-Angaben Name, Kursleitung,
Anmeldung, Vorteil, Bedingungen (wörtlich geprüft). Anlass: Fragebogen eines Kunden
(Kampagnenplan 14/7/1 Tage, keine Stellenangebote, Kurs mit Kursleitung und Anmeldung).

**Akzeptanz:** Tests für Überschreiben und Beibehalten der Branchenregeln, ungültige Angaben,
Pflichtangaben im Formular, wörtliche Prüfung der Text-Angaben, Ablauf bis zum geprüften
Entwurf.

## [x] U9 – Bild über den Kanal-Reitern

Das Bild ist für alle Kanäle gleich (U6): Schritt „Bild“ steht deshalb einmal über den Reitern;
die Reiter enthalten nur Text, Prüfungen und Veröffentlichen je Kanal. Neue Nummerierung:
① Bild → ② Text → ③ Prüfen und freigeben → ④ Veröffentlichen (Entscheidung des Product Owners,
November 2026).

**Akzeptanz:** Tests (Bild vor den Reitern, einmal auf der Seite, gesperrt nach Freigabe);
Screenshots `docs/screenshots/U9/`; a11y-Prüfung ohne Verstöße.

---

## [ ] B11 – Medienbibliothek

Nächste Erweiterung nach den laufenden Meilensteinen (Planung Dezember 2026,
`docs/ENTSCHEIDUNGEN.md` Abschnitt 3). `docs/SPEC_social.md` beschreibt sie noch nicht; der PR
schlägt die Ergänzung vor.

- Fotos zentral ablegen und verschlagworten
- Einwilligung je abgebildeter Person (heute: eine Einwilligung je Foto, U6)
- Auswahl aus der Bibliothek im Entwurf und als Hintergrund der Info-Grafik
- Widerruf einer Einwilligung mit Liste der betroffenen Beiträge

**Akzeptanz:** Tests für Einwilligung je Person, Widerruf (betroffene Beiträge, Sperre der
Freigabe) und Löschkonzept; Screenshots im PR.

---

## [x] B12 – Direkt posten und planen

Entscheidung des Product Owners vom 30.12.2026 (`docs/ENTSCHEIDUNGEN.md` 8.15).

- Nach der Freigabe drei Wege: jetzt posten, zu einem Zeitpunkt posten, selbst posten
- Austauschbarer Dienst (`app/social/publishing/`), zuerst Postproxy; ausgeschaltet, bis der
  Betreiber ihn einrichtet
- Verschieben, Stoppen, verständliche Fehler, kein doppeltes Posten
- KI-Kennzeichnung, Widerruf und Löschkonzept gelten auch beim Dienst

**Akzeptanz:** Tests ohne echte Aufrufe (Fake-Anbieter, nachgestellte Antworten) für alle Wege,
Fehler, Widerruf und Löschen; ohne Einrichtung bleibt die App unverändert.

---

## Offene Punkte

- [ ] **Direktes Posten mit echtem Konto testen (B12):** Beitrag, Story, Karussell, Verschieben
  und Stoppen einmal mit Postproxy und einem Testkonto durchspielen (`docs/DEPLOYMENT.md`).

- [ ] **Kursleitung und Personenprüfung (B10):** Ein Name als Kursleitung löst wie jeder Name
  im Beitrag die Personen-Warnung aus (Bestätigung nötig). Zu entscheiden, ob die im Briefing
  angegebene Kursleitung davon ausgenommen wird.

- [x] **Löschkonzept Social Media:** Löschen je Briefing/Kampagne und Aufbewahrungsfrist
  (`social-purge`, `RETENTION_DAYS`), analog zum Posteingang.
- [x] **Mitgliedernamen:** Fehler, der sich nur mit bestätigter Einwilligung der genannten
  Person aufheben lässt; in `docs/SPEC_social.md` (Abschnitte 2, 6, 11) übernommen.
- [ ] **Begriffsliste Gesundheitsbezug für Handwerk:** In S9 vorläufig als kurze Liste in
  `profiles/handwerk.yaml` angelegt (SPEC Kapitel 4.1 sieht für Handwerk keine vor).
  Entscheidung, ob sie bleibt, steht noch aus; bis dahin bleibt die Liste unverändert
  (Product Owner, November 2026: vorerst lassen, Handwerk ist eine spätere Ausbaustufe).
- [x] **Evaluation mit echtem Modell (Fitness, OpenAI):** erneuter Lauf nach PR #22
  (`docs/evaluation/social_fitness_openai.md`): Fakten 100 %, Längen 100 %,
  Gesundheitsversprechen 15 von 15, Personen 8 von 8, keine Fehlalarme, Anrede 100 %.
  Fakten-Retry (b06) und `post_assess_v2` (n06, a04) wirken. Handwerk wird vorerst nicht mit
  einem echten Modell evaluiert.
- [ ] **Weiche Gesundheitsaussagen in KI-Entwürfen:** In der OpenAI-Evaluation enthalten 7 von
  26 Entwürfen Formulierungen wie „stärkt den Rücken“, „Wohlbefinden“ oder „Prävention“, die
  die KI-Einschätzung als Warnung meldet (Bestätigung vor Freigabe nötig). Zu entscheiden:
  Entwurfs-Prompt strenger fassen und/oder die Einschätzung bei „Wohlbefinden“ weniger streng.
- [ ] **Handlungsaufforderung sprachlich einbauen:** Das Modell übernimmt die
  Handlungsaufforderung des Markenprofils wörtlich in eigene Sätze („probiere 14 Tage kostenlos
  probetrainieren aus“). Prompt oder Formulierung im Markenprofil anpassen.
- [ ] **Statusablauf und Freigabe-Tabelle in `core` zusammenführen:** Posteingang und Social
  Media haben je eine eigene Statusmaschine und Review-Tabelle (`app/inbox/status.py`,
  `app/social/status.py`). Ein gemeinsamer Baustein in `core` wäre ein größerer Umbau am
  Posteingang.
- [ ] **Hinweis „Fake-Anbieter aktiv“:** Die Oberfläche soll deutlich zeigen, wenn der
  Fake-Anbieter für Text oder Bilder läuft (`docs/ENTSCHEIDUNGEN.md` Abschnitt 1). Heute
  verhindert nur die Start-Prüfung den Fake im Produktivbetrieb (P3); in der Entwicklung steht es
  nur unter „Einstellungen“.
- [ ] **Kalender per Drag-and-drop:** Termine lassen sich bisher nur über das Datumsfeld setzen
  und verschieben.
- [x] **Veralteter Pfad in `docs/ROADMAP.md`:** Meilenstein M0 nennt weiter `app/llm/` (historische
  Beschreibung); eine Fußnote verweist auf den heutigen Ort `app/core/llm/`.
- [x] **„eingeplant (extern)“:** entschieden: Vermerk auf Status `scheduled`, kein eigener
  Status (SPEC_social §12). Die Meta Business Suite ist vorerst nicht vorgesehen; veröffentlicht
  wird direkt in Instagram, Facebook bzw. LinkedIn.
- [x] **Seite „Einstellungen“:** entschieden: bleibt nur lesbar, bis es eine Benutzerverwaltung
  mit Rollen und Audit für Konfigurationsänderungen gibt (SPEC §10.2).
- [x] **Markenfarbe der Oberfläche aus dem Markenprofil:** umgesetzt; Vorrang `BRAND_COLOR` >
  `design.primary_color` des aktiven Markenprofils > Standardfarbe.
- [x] **Grafik-Download:** erst nach der Freigabe eines Beitrags des Briefings; die Vorschau
  bleibt jederzeit sichtbar (SPEC_social §14).
- [x] **Logo in Grafiken:** optionales Feld `design.logo` (Dateiname neben dem Markenprofil);
  ohne Logo bleibt der Markenname als Schriftzug. Demo-Profile haben bewusst kein Logo.
- [x] **Migrationen:** erledigt mit `docs/ROADMAP_pilot.md` P2 (Alembic, `docs/MIGRATIONS.md`).
- [ ] **Screenreader-Test:** Barrierefreiheit bisher nur automatisch geprüft (axe, Tastatur);
  ein Test mit NVDA oder VoiceOver durch einen Menschen steht aus.
- [ ] **Kostenschätzung KI-Bilder:** Standardwert `IMAGE_COST_PER_IMAGE_EUR=0.05` ist eine
  Annahme; vor echtem Einsatz mit der aktuellen Preisliste des Anbieters abgleichen.
- [x] **Mitgliedername im Bild-Prompt (B5):** entschieden: wie bei Beiträgen aufhebbar durch die
  bestätigte Einwilligung der Person (Audit ohne Namen).
- [x] **Bestätigung der Bild-Hinweise (B5):** ursprünglich „erst bestätigen, dann erzeugen“;
  **neu entschieden (Product Owner, November 2026):** Hinweise zu Bildern werden nur
  aufgelistet, ohne Bestätigung. Ein Mitgliedername im Bild-Prompt braucht weiter die
  Einwilligung der Person (`CLAUDE.md`).
- [x] **Selbst geschriebener Text auf dem Bild (November 2026):** entschieden: keine Prüfung
  (Mensch verfasst und verantwortet ihn); nur Mitgliedernamen bleiben ein Fehler. KI-Vorschläge
  werden weiter geprüft, auch nach einer Bearbeitung. Offen: Soll ein bearbeiteter KI-Vorschlag
  als selbst geschrieben gelten?
- [ ] **Parameter des Bildmodells (B4/B8):** Qualität „medium“, Größen 1024×1024/1024×1536 und
  `images.edit` sind ohne echten API-Aufruf nicht gegen das aktuelle Modell geprüft.
- [x] **Karussell ohne Faktenseite (B9):** entschieden: keine Pflicht; ob eine Seite die Fakten
  zeigt, entscheidet der Mensch.
- [x] **Grafiktext-Prüfung bei Anrede:** entschieden: Warnungen zur Anrede im Grafiktext brauchen
  wie bei Beiträgen keine Bestätigung; Gesundheits- und Personenhinweise schon.
- [ ] **Bild nach der ersten Freigabe fest (U6):** Annahme: Solange ein Beitrag des Briefings
  freigegeben, geplant oder veröffentlicht ist, lassen sich Bild, Text aufs Bild und Karussell
  nicht ändern (sonst änderte sich ein freigegebener Beitrag unbemerkt). Zu entscheiden, ob statt
  der Sperre eine Änderung die freigegebenen Beiträge zurück in die Prüfung schicken soll.
- [ ] **Einwilligung nur für genutzte Bilder (U6):** Annahme: Die Freigabe prüft nur die Bilder,
  die der Beitrag nutzt (Beitragsbild, Karussell-Seiten), nicht jedes hochgeladene Foto. Ein
  Widerruf wirkt auf alle Einträge mit demselben Foto (gleicher Inhalts-Hash), auch in anderen
  Briefings.
- [ ] **Facebook-Raster (U6):** Facebook zeigt mehrere Fotos als Raster; das erste Bild bestimmt
  das Layout, Bilder im Raster werden zugeschnitten. Karussell-Download für Facebook wie für
  Instagram in 4:5 (1080×1350); vor echtem Einsatz an einem Testbeitrag prüfen.
- [ ] **Live-Vorschau mit Meldung je Feld (U7):** Die Live-Vorschau beim Tippen zeigt Probleme
  (zu viel Text, fremde Fakten) als eine Zeile unter dem Formular, nicht direkt am betroffenen
  Feld; die Prüfungen (Gesundheit, Personen) laufen erst beim Übernehmen.
- [ ] **Alte Screenshot-Abschnitte (U7):** `scripts/screenshots.cjs` B2–B9/U4 verweisen teils auf
  Bereiche der alten Briefing-Seite; aktuell ist der Abschnitt U7.
