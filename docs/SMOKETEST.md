# Smoke-Test beim ersten Start auf dem Server

Diese Checkliste prüft eine frisch eingerichtete Installation einmal von vorn bis hinten, bevor
die Mitarbeitenden des Kunden ihre Zugänge bekommen. Voraussetzung: Abschnitte 1–11 von
[`DEPLOYMENT.md`](DEPLOYMENT.md) sind erledigt, Backup ist eingerichtet und die Überwachung ist
angelegt.

**Nur Testdaten verwenden:** Für den Test ein erkennbar fiktives Briefing anlegen (z. B. Anlass
„Testkurs Smoke-Test“, Ort „Testraum“). Keine Namen von Mitgliedern oder Kunden, keine echten
Fotos von Personen. Am Ende wird das Test-Briefing gelöscht. Seine Audit-Einträge bleiben
(unveränderlich, nur Kennungen und Prüfsummen).

Durchführung: Betreiber (Rolle `admin`) und, wenn möglich, eine Person des Kunden (Rolle
`editor`). Dauer etwa 30 Minuten. Jedes Kästchen abhaken; bei einem Fehler abbrechen, beheben
und den Abschnitt wiederholen.

## 1. Login und Rollen

- [ ] `https://<domain>` öffnen: Weiterleitung auf die Anmeldeseite, Schloss-Symbol im Browser
      (gültiges Zertifikat), kein Demo-Hinweis.
- [ ] Anmeldung mit falschem Passwort: Meldung „Benutzername oder Passwort ist falsch.“, also
      keine Auskunft, ob es den Benutzer gibt.
- [ ] Anmeldung als Admin: Seitenleiste zeigt Übersicht, Social Media, Kalender, Kennzahlen,
      Einstellungen. „Einstellungen“ zeigt „Produktivbetrieb“, das Markenprofil des Kunden und
      keine API-Schlüssel.
- [ ] Anmeldung als Redaktion (`editor`) in einem zweiten Browser: Social Media und Kalender
      sichtbar, Einstellungen und Kennzahlen nicht (direkter Aufruf `/settings` → „Administration
      vorbehalten“).
- [ ] Abmelden: Danach führt jede Seite wieder zur Anmeldung.

## 2. Briefing

- [ ] Social Media → „Neues Briefing“: Bereich und Anlass des Kunden stehen zur Auswahl, die
      Kanäle sind aus dem Bereich vorbelegt.
- [ ] Test-Briefing mit fiktiven Stichpunkten und Fakten (Datum, Uhrzeit, Ort) anlegen:
      „Entwürfe erstellen“.
- [ ] Die Briefing-Seite öffnet sich mit einem Reiter je Kanal. Kopf zeigt Anlass, Datum,
      Uhrzeit und Ort.

## 3. Entwurf (Text-KI)

- [ ] Je Kanal steht ein Text mit dem Kennzeichen „KI-Vorschlag“. Steht stattdessen „Manuelle
      Bearbeitung“: Einstellungen prüfen (KI-Anbieter, Schlüssel) und `docker compose logs app`
      ansehen.
- [ ] Datum, Uhrzeit und Ort stehen unverändert im Text. Die Prüfliste zeigt keine Fehler zu
      den Fakten.
- [ ] Text von Hand ändern und speichern: Kennzeichen wechselt auf „von Mensch bearbeitet“, die
      Prüfungen laufen erneut.
- [ ] „Anders formulieren …“ mit einer kurzen Anweisung: Ein neuer Vorschlag erscheint.
- [ ] Prüfung greift: ein Heilversprechen einfügen (z. B. „heilt Rückenschmerzen garantiert“)
      und speichern. Es erscheint eine Warnung oder ein Fehler mit markierter Textstelle, und
      „Freigeben“ ist gesperrt. Danach den Satz wieder entfernen.

## 4. Bild

- [ ] „Welches Bild?“ → „Eigenes Foto“: ein Testbild **ohne Personen** hochladen und „Personen
      zu sehen?“ mit Nein beantworten. Die Vorschau zeigt das Bild im Format des Kanals.
- [ ] Alternativ oder zusätzlich „Farbfläche“ mit „Text aufs Bild?“ → Ja: Die Live-Vorschau
      zeigt den Text in der Markenfarbe.
- [ ] Nur wenn KI-Bilder eingeschaltet sind: „KI-Bild“ → „Was soll zu sehen sein?“ ausfüllen →
      „Bilder erzeugen“. Varianten erscheinen mit dem Kennzeichen „KI-generiert“. Unter
      „Kennzahlen“ ist die Bild-Erzeugung gezählt.

## 5. Freigabe

- [ ] Checkliste „Noch offen“ ist leer bzw. zeigt „Bereit zur Freigabe“.
- [ ] „Freigeben“: Der Reiter zeigt ✓, der Schritt „Veröffentlichen“ erscheint mit „Text
      kopieren“ und „Bild herunterladen“.
- [ ] „Text kopieren“ in einen Editor einfügen: Text und Hashtags, **kein** Hinweis „KI-Vorschlag“
      im Text.
- [ ] Heruntergeladenes Bild öffnen: richtiges Format (z. B. 4:5 für Instagram-Beitrag).
- [ ] Audit-Verlauf (Menü „⋯“ auf der Briefing-Seite) zeigt Entwurf, Prüfungen, Bearbeitung und
      Freigabe mit Benutzername und Zeit.

## 6. Kalender

- [ ] Termin planen (Datum und Uhrzeit in der Zukunft): Der Beitrag steht im Kalender in Woche
      und Monat zur richtigen Ortszeit.
- [ ] „Als „eingeplant (extern)“ markieren“: Vermerk erscheint im Kalender. „zurücknehmen“
      entfernt ihn wieder. **Nicht** wirklich auf der Plattform einplanen.
- [ ] „Kalender als .ics“ herunterladen und in einem Kalenderprogramm öffnen: Termin stimmt.
- [ ] „Aus Kalender nehmen“, danach „Freigabe zurückziehen (verwerfen)“.

### Direkt posten (nur wenn eingerichtet)

Mit einem **Testkonto**, nicht mit den Konten des Kunden.

- [ ] „Posten planen“ für morgen: Der Beitrag steht bei Postproxy und im Kalender („postet
      automatisch“). „Verschieben“: Bei Postproxy gibt es nur noch den neuen Termin.
- [ ] „Automatisches Posten stoppen“: Der Beitrag ist bei Postproxy verschwunden.
- [ ] „Jetzt posten“ für Beitrag, Karussell und Story: Bild und Text stimmen, der Status springt
      auf „veröffentlicht“, „Beitrag ansehen“ führt zum Beitrag.
- [ ] KI-Bild: Die Plattform zeigt die KI-Kennzeichnung.
- [ ] Testbeiträge auf der Plattform von Hand löschen.

## 7. Backup

- [ ] Backup von Hand auslösen: `/srv/posteingang/app/deploy/backup.sh` (als `deploy`, ohne `sudo`: der Timer läuft als `deploy` mit dessen SSH-Schlüssel für den Backup-Speicher) endet mit „Backup
      abgeschlossen.“ und `restic check` meldet keine Fehler.
- [ ] `restic snapshots` (mit den Einstellungen aus `backup.env`) zeigt den neuen Stand.
- [ ] Der Heartbeat-Dienst (`BACKUP_PING_URL`) hat den Ping erhalten.
- [ ] Der Timer ist aktiv: `systemctl list-timers posteingang-backup.timer` zeigt den nächsten
      Lauf um 02:15.
- [ ] Wiederherstellungstest nach [`DEPLOYMENT.md`](DEPLOYMENT.md#wiederherstellungstest)
      einmal durchgeführt und dort im Protokoll eingetragen.

## 8. Überwachung und Abschluss

- [ ] Der externe Uptime-Dienst zeigt `/health` als erreichbar. Optional: `docker compose stop
      app`, Benachrichtigung abwarten, `docker compose up -d --wait`.
- [ ] Kennzahlen (`/social/metrics`) zeigen den Test-Monat mit 1 Briefing.
- [ ] Test-Briefing löschen (Menü „⋯“ → „Briefing löschen“). Es verschwindet aus Übersicht und
      Kalender.
- [ ] Ergebnis unten eintragen. Erst danach bekommen die Mitarbeitenden ihre Zugänge und die
      [Kurzanleitung](KURZANLEITUNG_SOCIAL.md).

## Protokoll

| Datum | Installation (Domain) | Programmstand | Ergebnis | Durchgeführt von |
|---|---|---|---|---|
| | | | | |
