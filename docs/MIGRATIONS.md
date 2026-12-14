# Datenbank-Migrationen

Das Datenbankschema entsteht ausschließlich aus den Migrationen in `migrations/` (Alembic).
Die Anwendung ändert beim Start nichts am Schema: Sie startet nur, wenn die Datenbank auf dem
neuesten Stand ist, und nennt sonst den nötigen Befehl.

## Befehle

```bash
uv run python -m app.cli db-status    # Stand anzeigen (leer, alt, veraltet, aktuell)
uv run python -m app.cli db-upgrade   # neue Datenbank anlegen bzw. alle Migrationen ausführen
uv run python -m app.cli db-adopt     # einmalig: Demo-Datenbank aus der Zeit vor Alembic
```

- **Neue Datenbank** (z. B. Pilot-Server): `db-upgrade` legt alle Tabellen an, einschließlich
  des Schutzes des Audit-Logs (SQLite-Trigger gegen UPDATE und DELETE). Es werden keine
  Demo-Daten angelegt.
- **Bestehende Datenbank nach einem Update:** vorher ein Backup anlegen, dann `db-upgrade`.
- **Lokale Demo-Datenbank aus der Zeit vor P2:** `db-status` meldet „aus der Zeit vor den
  Migrationen“. Vorher eine Kopie der Datei anlegen, dann einmalig `db-adopt`. Der Befehl
  ergänzt fehlende Tabellen und Spalten, macht neuerdings optionale Spalten optional
  (Tabellen-Umbau mit allen Zeilen), legt die Audit-Trigger an und führt den einmaligen
  Bild-Umzug aus U6 aus. Danach vergleicht er das Schema mit dem Datenmodell; nur wenn es genau
  passt, wird die Datenbank als neueste Revision markiert. Sonst bleibt sie unverändert markiert,
  und die Abweichungen werden gemeldet (z. B. eine fremde Tabelle).

Andere CLI-Befehle (`user-…`, `process`, `social-purge` …) verweigern die Arbeit auf einer
Datenbank, die nicht aktuell ist, mit derselben klaren Meldung.

## Eine neue Migration anlegen

Jede Änderung am Datenmodell (neue Tabelle, Spalte, Index, geänderte Pflichtfelder) braucht
eine Migration im selben Pull Request.

1. Modell in `app/…/models.py` ändern.
2. Eine Datenbank auf dem bisherigen Stand bereitstellen und die Migration erzeugen lassen:

   ```bash
   export DATABASE_URL=sqlite:///./data/migration-neu.db
   uv run python -m app.cli db-upgrade
   uv run alembic revision --autogenerate --rev-id 0002 -m "kurze beschreibung"
   ```

   Revisionsnummern fortlaufend vierstellig (`0002`, `0003` …).
3. Die erzeugte Datei in `migrations/versions/` **lesen und anpassen**: Autogenerate erkennt
   keine Umbenennungen (es löscht und legt neu an – Datenverlust!) und keine Datenänderungen.
   Für neue Pflichtspalten in bestehenden Tabellen einen `server_default` setzen oder die
   Spalte erst optional anlegen und befüllen.
4. Für SQLite rendert Alembic Änderungen als `batch_alter_table` (Tabelle wird mit allen
   Zeilen neu aufgebaut). Die Tabelle `auditentry` möglichst nicht per Batch umbauen: Mit der
   alten Tabelle verschwinden auch die Schutz-Trigger. Neue Spalten dort mit `op.add_column`
   anlegen; ist ein Umbau unvermeidlich, die Trigger in derselben Migration neu anlegen.
5. `uv run python -m app.cli db-upgrade` gegen die Test-Datenbank, dann `uv run pytest`.
   `tests/test_migrations.py::test_migrations_match_the_models` schlägt fehl, solange Modell
   und Migrationen auseinanderliegen.
6. Migrationen sind nach dem Merge unveränderlich. Fehler werden mit einer neuen Migration
   korrigiert.

Datenänderungen (z. B. Umzug von Werten) gehören ebenfalls in eine Migration (`op.execute`
bzw. Lesen und Schreiben über `op.get_bind()`), nicht in den Start der Anwendung.

## Hinweise

- Die Migrationen importieren keinen Anwendungscode außer den Modellen in `migrations/env.py`
  (für Autogenerate). Eine Migration selbst enthält ihre Tabellen und SQL ausdrücklich, damit
  sie auch nach späteren Modelländerungen gleich bleibt.
- `db-adopt` markiert eine alte Datenbank als **neueste** Revision, weil es sie auf das
  aktuelle Datenmodell bringt. Datenänderungen späterer Migrationen laufen für so übernommene
  Datenbanken daher nicht. Der Befehl ist für die Demo-Datenbanken aus der Zeit vor P2 gedacht
  und kann entfallen, sobald es keine mehr gibt.
- Die Tests erzeugen eine Vorlage-Datenbank einmal per Migration und kopieren sie je Test.
