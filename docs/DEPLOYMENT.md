# Deployment – Pilot auf einem eigenen Server

Schritt-für-Schritt-Anleitung für **einen** frischen Ubuntu-Server (LTS) bei einem Hoster in
Deutschland, **ein** Pilotkunde, nur das Social-Media-Modul (`docs/ROADMAP_pilot.md`).
Ergebnis: Die App läuft in Docker hinter Caddy mit automatischem HTTPS unter einer Subdomain.

Platzhalter in dieser Anleitung (durch echte Werte ersetzen, nie ins Repository schreiben):

| Platzhalter | Bedeutung |
|---|---|
| `SERVER_IP` | öffentliche IP-Adresse des Servers |
| `social.example.invalid` | Subdomain der Installation |
| `deploy` | Benutzername für die Administration auf dem Server |
| `kunde` | Dateiname des Markenprofils (`kunde.yaml`) |

Verzeichnisse auf dem Server:

```text
/srv/posteingang/
├── app/                 # Programmstand (git clone), keine Kundendaten
├── profiles/kunde.yaml  # Markenprofil des Kunden (nur hier)
└── .env.production      # Konfiguration mit API-Schlüssel (chmod 600)
```

Datenbank und Bilder liegen im Docker-Volume `social-pilot_app-data`, Zertifikate in
`social-pilot_caddy-data`.

## 1. Server bestellen und erste Anmeldung

1. Virtuellen Server mit **Ubuntu 24.04 LTS** bestellen (2 vCPU, 4 GB RAM, 40 GB SSD
   reichen), Rechenzentrum in Deutschland. Beim Hoster den **öffentlichen SSH-Schlüssel**
   hinterlegen (lokal erzeugen mit `ssh-keygen -t ed25519`, falls noch keiner existiert).
2. Erste Anmeldung als `root`:

   ```bash
   ssh root@SERVER_IP
   ```

3. System aktualisieren:

   ```bash
   apt update && apt full-upgrade -y
   ```

4. Zeitzone setzen (Zeitstempel in Logs):

   ```bash
   timedatectl set-timezone Europe/Berlin
   ```

## 2. Benutzer mit SSH-Schlüssel anlegen

```bash
adduser deploy
usermod -aG sudo deploy
install -d -m 700 -o deploy -g deploy /home/deploy/.ssh
cp /root/.ssh/authorized_keys /home/deploy/.ssh/authorized_keys
chown deploy:deploy /home/deploy/.ssh/authorized_keys
chmod 600 /home/deploy/.ssh/authorized_keys
```

**In einem zweiten Terminal** prüfen, dass die Anmeldung als `deploy` mit Schlüssel und
`sudo` funktioniert, bevor es weitergeht:

```bash
ssh deploy@SERVER_IP
sudo -v
```

## 3. SSH absichern: kein Passwort-Login, kein Root-Login

```bash
sudo tee /etc/ssh/sshd_config.d/99-haertung.conf > /dev/null <<'EOF'
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
PubkeyAuthentication yes
EOF
sudo sshd -t && sudo systemctl reload ssh
```

Prüfen (die Ausgabe muss `no`, `no`, `no` zeigen):

```bash
sudo sshd -T | grep -E '^(passwordauthentication|kbdinteractiveauthentication|permitrootlogin) '
```

Die bestehende Sitzung offen lassen und in einem neuen Terminal erneut `ssh deploy@SERVER_IP`
testen. Ein Versuch mit `ssh root@SERVER_IP` muss jetzt abgewiesen werden.

## 4. Firewall: nur 22, 80 und 443

```bash
sudo apt install -y ufw
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow 22/tcp
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw allow 443/udp
sudo ufw enable
sudo ufw status verbose
```

Hinweis: Docker trägt veröffentlichte Ports an `ufw` vorbei ein. Deshalb veröffentlicht
`docker-compose.yml` nur 80 und 443 (Caddy); der App-Port 8000 ist nur im internen
Docker-Netz erreichbar. Keine weiteren `ports:` ergänzen.

Bietet der Hoster eine eigene Firewall im Kundenportal an, dort zusätzlich nur 22, 80 und 443
freigeben.

## 5. Automatische Sicherheitsupdates

```bash
sudo apt install -y unattended-upgrades
sudo dpkg-reconfigure -plow unattended-upgrades   # „Ja“ wählen
```

Neustarts nach Kernel-Updates nachts zulassen:

```bash
sudo tee /etc/apt/apt.conf.d/52-neustart > /dev/null <<'EOF'
Unattended-Upgrade::Automatic-Reboot "true";
Unattended-Upgrade::Automatic-Reboot-Time "03:30";
EOF
```

Prüfen: `sudo unattended-upgrade --dry-run --debug | tail`. Die Container starten nach einem
Neustart von selbst (`restart: unless-stopped`).

## 6. Docker installieren

Offizielle Paketquelle von Docker (nicht das Ubuntu-Paket `docker.io`):

```bash
sudo apt install -y ca-certificates curl git
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] \
https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
  | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt update
sudo apt install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo usermod -aG docker deploy
```

Ab- und wieder anmelden, dann prüfen: `docker compose version`. Mitglieder der Gruppe
`docker` haben faktisch Root-Rechte; die Gruppe nur `deploy` geben.

## 7. Subdomain einrichten

Beim DNS-Anbieter der Domain einen **A-Eintrag** (und bei IPv6 einen **AAAA-Eintrag**)
anlegen: `social.example.invalid` → `SERVER_IP`. Prüfen, bevor die App startet (Caddy
braucht den Eintrag für das Zertifikat):

```bash
dig +short social.example.invalid
```

Die Ausgabe muss `SERVER_IP` sein. Ports 80 und 443 müssen von außen erreichbar sein
(Schritt 4), sonst kann Let's Encrypt das Zertifikat nicht ausstellen.

## 8. Programm, Markenprofil und Konfiguration

```bash
sudo install -d -o deploy -g deploy /srv/posteingang /srv/posteingang/profiles
git clone https://github.com/NickBig00/Posteingang-assistent.git /srv/posteingang/app
```

**Markenprofil** des Kunden vom eigenen Rechner hochladen (nie ins Repository):

```bash
scp kunde.yaml deploy@SERVER_IP:/srv/posteingang/profiles/kunde.yaml
```

Auf dem Server: `chmod 644 /srv/posteingang/profiles/kunde.yaml` (der Container liest als
Benutzer mit UID 10001).

**Konfiguration der App** aus der Vorlage anlegen und ausfüllen:

```bash
cp /srv/posteingang/app/.env.production.example /srv/posteingang/.env.production
chmod 600 /srv/posteingang/.env.production
nano /srv/posteingang/.env.production
```

Mindestens anpassen: `ALLOWED_HOSTS` (Subdomain), `BRAND_PROFILE=kunde`, `APP_TITLE`,
`LLM_MODEL` und `OPENAI_API_KEY`. Im Pilot ist OpenAI der einzige KI-Anbieter, für Text
(`LLM_PROVIDER=openai`) und Bilder (`IMAGE_PROVIDER=openai`) mit demselben Schlüssel
(`docs/ENTSCHEIDUNGEN.md`). Referenz für die Qualität ist die Evaluation
`docs/evaluation/social_fitness_openai.md`; ein anderes Textmodell vor dem Wechsel damit erneut
evaluieren.
`DATABASE_URL`, `STORAGE_DIR` und `BRAND_PROFILES_DIR` setzt `docker-compose.yml` auf die
Pfade im Container; die Werte in der Datei werden dafür überschrieben.

**Einstellungen für Docker Compose** (Subdomain und Pfade auf dem Server) in der Datei `.env`
neben `docker-compose.yml`; sie enthält keine Geheimnisse und steht in `.gitignore`:

```bash
cat > /srv/posteingang/app/.env <<'EOF'
DOMAIN=social.example.invalid
ENV_FILE=/srv/posteingang/.env.production
BRAND_PROFILES_HOST_DIR=/srv/posteingang/profiles
EOF
```

## 9. Erster Start

```bash
cd /srv/posteingang/app
docker compose build
```

Konfiguration prüfen (muss „Produktivkonfiguration vollständig (Module: social)“ melden):

```bash
docker compose run --rm --no-deps app python -m app.cli config-check
```

Leere Datenbank aus den Migrationen anlegen (keine Demo-Daten):

```bash
docker compose run --rm --no-deps app python -m app.cli db-upgrade
```

Starten und warten, bis beide Container laufen (die App mit Status `healthy`):

```bash
docker compose up -d --wait
docker compose ps
```

Bricht die App beim Start ab, nennt `docker compose logs app` die fehlende Einstellung bzw.
den nötigen Befehl.

## 10. Ersten Admin anlegen

Das Passwort wird zweimal abgefragt (mindestens 12 Zeichen):

```bash
docker compose exec app python -m app.cli user-create vorname.nachname --role admin
```

Konten der Mitarbeitenden des Kunden mit Rolle `editor`:

```bash
docker compose exec app python -m app.cli user-create mitarbeiterin.eins --role editor
```

Passwort vergessen: `docker compose exec app python -m app.cli user-reset-password <name>`.
Anlegen und Zurücksetzen erscheinen im Audit-Log (nur Benutzer-ID und Rolle).

## 11. Abschließende Prüfung

Vom eigenen Rechner aus:

```bash
curl -sI http://social.example.invalid | head -1          # 308: Weiterleitung auf HTTPS
curl -s https://social.example.invalid/health             # {"status":"ok"}
curl -sI https://social.example.invalid/ | grep -i -E '^(HTTP|location|strict-transport)'
```

Erwartet: `/` leitet zur Anmeldung um, `Strict-Transport-Security` ist gesetzt. Im Browser
`https://social.example.invalid` öffnen, als Admin anmelden: In der Kopfzeile steht kein
Demo-Hinweis, die Seitenleiste zeigt Social Media, Kalender und (nur für Admins) Kennzahlen,
„Einstellungen“ zeigt „Produktivbetrieb“.

Auf dem Server:

```bash
sudo ss -tlnp | grep -E ':(22|80|443|8000)\b'   # 8000 darf nicht auf 0.0.0.0 lauschen
docker compose exec app id                      # uid=10001(app), kein root
```

Danach den vollständigen **Smoke-Test** durchgehen: [`SMOKETEST.md`](SMOKETEST.md) (Login,
Briefing, Entwurf, Bild, Freigabe, Kalender, Backup). Erst danach bekommen die Mitarbeitenden
ihre Zugänge und die [Kurzanleitung](KURZANLEITUNG_SOCIAL.md).

## Betrieb

- **Logs:** `docker compose logs -f app` bzw. `caddy`. Die App protokolliert keine
  personenbezogenen Daten.
- **Neustart:** `docker compose restart app`.
- **Backups:** siehe Abschnitt [Backups und Wiederherstellung](#backups-und-wiederherstellung).
- **Überwachung und Logs:** siehe [Überwachung](#überwachung).
- **Updates:** siehe [Updates und Rückweg](#updates-und-rückweg).
- **Kosten und Pilot-Kennzahlen:** siehe [Kosten](#kosten-und-pilot-kennzahlen).

## Backups und Wiederherstellung

Täglich um 02:15 Uhr sichert `deploy/backup.sh`:

1. **Datenbank** über die Backup-Funktion von SQLite (konsistent, auch während die App
   schreibt), mit Integritätsprüfung, dazu alle **Dateien und Bilder** (`STORAGE_DIR`) und eine
   Liste mit SHA-256-Prüfsummen (`manifest.json`),
2. das **Markenprofil** aus `/srv/posteingang/profiles`,
3. **verschlüsselt** mit [restic](https://restic.net) in einen Speicher **außerhalb des
   Servers** (z. B. die Storage-Box des Hosters in Deutschland, per SFTP),
4. und löscht Backups, die älter als `BACKUP_KEEP_DAYS` Tage sind (Standard 14), dann prüft es
   das Repository (`restic check`).

**Aufbewahrung und Löschkonzept:** Daten, die in der App gelöscht werden (von Hand oder nach
Ablauf von `RETENTION_DAYS`), bleiben höchstens `BACKUP_KEEP_DAYS` Tage in den Backups
erhalten und verschwinden danach. Das gehört in die Datenschutzinformation des Kunden.
Bei einer Wiederherstellung kommen gelöschte Daten aus dem Backup-Stand zurück; danach
`social-purge` ausführen.

### Einrichtung (einmalig)

1. **Speicher außerhalb des Servers** beim Hoster buchen (Standort Deutschland), SFTP-Zugang
   mit SSH-Schlüssel des Benutzers `deploy` einrichten (Anleitung des Hosters) und testen:
   `sftp backup@storage.example.invalid`.
2. restic installieren: `sudo apt install -y restic`.
3. **Passwort des Repositorys** erzeugen. Es verschlüsselt alle Backups: ohne Passwort keine
   Wiederherstellung. **Zweite Kopie offline** ablegen (Passwort-Manager des Betreibers).

   ```bash
   openssl rand -base64 32 > /srv/posteingang/backup-passwort
   chmod 600 /srv/posteingang/backup-passwort
   ```

4. Konfiguration aus der Vorlage anlegen und `RESTIC_REPOSITORY` eintragen:

   ```bash
   cp /srv/posteingang/app/deploy/backup.env.example /srv/posteingang/backup.env
   chmod 600 /srv/posteingang/backup.env
   nano /srv/posteingang/backup.env
   ```

5. Repository anlegen:

   ```bash
   set -a; . /srv/posteingang/backup.env; set +a
   restic init
   ```

6. Erstes Backup von Hand und Ergebnis ansehen:

   ```bash
   /srv/posteingang/app/deploy/backup.sh
   restic snapshots
   ```

7. Täglichen Timer einrichten:

   ```bash
   sudo cp /srv/posteingang/app/deploy/systemd/posteingang-backup.* /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now posteingang-backup.timer
   systemctl list-timers posteingang-backup.timer
   ```

   Ergebnis des letzten Laufs: `journalctl -u posteingang-backup.service -n 50`. Ein
   fehlgeschlagener Lauf endet mit Fehlerstatus (`systemctl status posteingang-backup`); die
   Benachrichtigung bei Ausfällen folgt mit P6.

### Wiederherstellen

Die App ist währenddessen gestoppt. Vorhandene Daten werden nicht gelöscht, sondern mit der
Endung `.vor-wiederherstellung-<Zeit>` beiseitegelegt (Datenbank und Dateien im Volume,
Markenprofil in `/srv/posteingang/`).

```bash
set -a; . /srv/posteingang/backup.env; set +a
restic snapshots                                      # Stand auswählen
/srv/posteingang/app/deploy/restore.sh                # neuester Stand
/srv/posteingang/app/deploy/restore.sh 4f2a9c1e       # bestimmter Stand
```

Das Skript holt den Stand aus restic, prüft die Prüfsummen und die Datenbank, stoppt die App,
stellt Datenbank, Dateien und Markenprofil wieder her, gleicht das Schema an (`db-upgrade`) und
startet die App. Danach anmelden und Stichproben prüfen. Die beiseitegelegten Daten nach der
Kontrolle löschen:

```bash
docker compose exec app sh -c 'rm -rf /data/*.vor-wiederherstellung-*'
rm -rf /srv/posteingang/profiles.vor-wiederherstellung-*
```

**Server komplett verloren:** neuen Server nach den Schritten 1 bis 9 einrichten (ohne
`db-upgrade` und ohne ersten Admin), Backup-Einrichtung Schritt 2 und 4 mit dem
**offline aufbewahrten Passwort**, dann `restore.sh` ausführen.

### Wiederherstellungstest

Ein Backup gilt erst als funktionierend, wenn die Wiederherstellung geprüft ist. Test vor dem
Pilotstart und danach **vierteljährlich**, am besten auf einem eigenen Testrechner mit dem
lokalen Aufbau unten (nie auf dem Pilot-Server über die echten Daten):

1. Lokalen Stack starten und einen Admin anlegen ([Lokaler Test](#lokaler-test-mit-https-proxy)).
2. `backup.env` mit einem **lokalen** restic-Repository (`RESTIC_REPOSITORY=/pfad/zum/repo`)
   und `PROJECT_DIR` auf den lokalen Programmordner anlegen, `restic init`.
3. Testdaten anlegen (Anmeldung, ein Briefing mit hochgeladenem Bild), `deploy/backup.sh`.
4. Totalverlust simulieren: `docker compose down -v` und das Markenprofil löschen.
5. `deploy/restore.sh` ausführen.
6. Prüfen und im Protokoll eintragen: Anmeldung klappt, Briefing und Bild sind da,
   Markenprofil ist zurück, `db-status` meldet „aktuell“, das Audit-Log lässt sich nicht
   ändern.

Für den Test des echten Backups zusätzlich auf dem Testrechner mit dem Pilot-Repository nur
**lesend** prüfen: `restic snapshots` und `restic check --read-data-subset=10%`.

**Protokoll**

| Datum | Ort | Stand (restic) | Ergebnis | Durchgeführt von |
|---|---|---|---|---|
| 14.12.2026 | lokaler Test (Docker, restic 0.17.3, lokales Repository) | Backup unmittelbar vor dem Test | bestanden: nach `down -v` und gelöschtem Markenprofil waren Benutzer, Bild, Markenprofil und Audit-Log zurück, Audit-Schutz aktiv, Anmeldung möglich, `db-status` „aktuell“ | Entwicklung (P5) |

## Überwachung

### Verfügbarkeit von außen

Ein Überwachungsdienst **außerhalb des Servers** ruft regelmäßig `/health` auf und
benachrichtigt bei einem Ausfall. Geeignet ist jeder HTTP-Monitor, bevorzugt mit Sitz in der
EU (z. B. die Überwachung im Kundenportal des Hosters). Einstellungen:

| Einstellung | Wert |
|---|---|
| Adresse | `https://social.example.invalid/health` |
| Intervall | 5 Minuten |
| Erwartet | Status 200 und im Inhalt `"status":"ok"` |
| Alarm | nach 2 fehlgeschlagenen Prüfungen, per E-Mail (und SMS/App) an den Betreiber |
| Zertifikat | Warnung 14 Tage vor Ablauf (falls der Dienst das anbietet) |

`/health` braucht keine Anmeldung, prüft, ob die Datenbank lesbar ist (sonst Status 503), und
gibt nichts weiter preis. Es werden keine personenbezogenen Daten an den Dienst übertragen.

### Backup-Überwachung

Ein fehlgeschlagenes oder ausgefallenes Backup fällt sonst nicht auf. Beim Überwachungsdienst
eine **Heartbeat-Prüfung** („Cron-Job-Überwachung“) anlegen: erwartet einmal täglich einen
Aufruf, Karenzzeit 2 Stunden. Die angezeigte Ping-Adresse in `/srv/posteingang/backup.env`
als `BACKUP_PING_URL` eintragen. `deploy/backup.sh` ruft sie nur nach einem vollständig
erfolgreichen Backup auf; bleibt der Aufruf aus, alarmiert der Dienst.

### Logs

- **Container-Logs** (`docker compose logs app` bzw. `caddy`) werden rotiert: je Container
  höchstens 5 Dateien à 10 MB (`docker-compose.yml`, `x-logging`).
- **Keine personenbezogenen Daten:** Die App schreibt kein Zugriffsprotokoll (keine
  IP-Adressen; `uvicorn --no-access-log`), Caddy ebenfalls nicht (kein `log` im `Caddyfile`).
  Die App protokolliert nur IDs, Anzahlen und Fehlerarten; ein Filter maskiert zusätzlich
  E-Mail-Adressen, Telefonnummern, IBAN, Mitgliedsnummern und IP-Adressen.
- **Backup-Läufe** stehen im Journal: `journalctl -u posteingang-backup.service`. Das Journal
  rotiert Ubuntu selbst (Standard: höchstens 10 % des Dateisystems).

## Updates und Rückweg

Updates spielt die Administration von Hand ein, nach Möglichkeit außerhalb der Arbeitszeit
des Kunden. Voraussetzung: Backup ist eingerichtet ([Backups](#backups-und-wiederherstellung)).

```bash
/srv/posteingang/app/deploy/update.sh               # neuester Stand von main
/srv/posteingang/app/deploy/update.sh v1.2.0        # bestimmter Stand (Tag oder Commit)
```

Ablauf des Skripts (bricht beim ersten Fehler ab und nennt den Rückweg):

1. **Backup** des aktuellen Stands (`deploy/backup.sh`); Programmstand und Backup-ID werden
   für den Rückweg gemerkt (`/srv/posteingang/update-vorher/`).
2. **Neuen Stand holen** (`git fetch`, `git checkout`); lokale Änderungen im
   Programmverzeichnis verhindern das Update.
3. **Bauen** (`docker compose build`) und **Konfiguration prüfen** (`config-check`), solange
   die alte Version noch läuft.
4. **Migrationen:** App stoppen, `db-upgrade`.
5. **Neustart** (`docker compose up -d --wait`, wartet auf „healthy“).
6. **Prüfung:** `db-status` und `/health`; danach von Hand anmelden und eine Stichprobe prüfen
   (Briefing öffnen, Kalender).

### Rückweg

```bash
/srv/posteingang/app/deploy/rollback.sh
```

Stellt den gemerkten vorherigen Programmstand her. Hat das Update das Datenbankschema
verändert (die alte Version erkennt die Datenbank dann nicht mehr), wird zusätzlich das
**Backup von unmittelbar vor dem Update** wiederhergestellt; Änderungen seit dem Update gehen
dabei verloren (die bisherigen Daten werden beiseitegelegt, nicht gelöscht). Ohne
Schemaänderung bleiben alle Daten erhalten. Migrationen werden nie rückwärts ausgeführt.

Der Rückweg funktioniert auf Programmstände ab P5 (dort gibt es `deploy/restore.sh`).

**Erstes Update von einem Stand ohne `update.sh`** (älter als P6): das Skript einmalig aus dem
neuen Stand lesen und ausführen; es nutzt danach die Skripte des jeweils ausgecheckten Stands.

```bash
cd /srv/posteingang/app && git fetch origin
git show origin/main:deploy/update.sh | bash -s -- origin/main
```

### Protokoll der Updates

| Datum | Von → nach | Migrationen | Ergebnis | Durchgeführt von |
|---|---|---|---|---|
| 14.12.2026 | lokaler Durchlauf (Docker, restic): Stand P5 → Stand P6 | keine (0001) | bestanden; Daten, Konten und `/health` danach geprüft | Entwicklung (P6) |
| 14.12.2026 | lokaler Rückweg: Stand P6 → Stand P5 | – | bestanden; Schema unverändert, daher ohne Wiederherstellung, nach dem Update angelegtes Konto blieb erhalten | Entwicklung (P6) |

## Direkt posten (Postproxy)

Optional. Ohne diese Einrichtung wird von Hand gepostet, die App bleibt wie bisher
(`docs/ENTSCHEIDUNGEN.md` 8.15).

1. **Konto** bei [Postproxy](https://postproxy.dev) anlegen. Gratis sind laut
   [Preisseite](https://postproxy.dev/pricing/) 10 Beiträge im Monat, danach kostet es 17 $ im
   Monat (Stand 30.12.2026). Den [AV-Vertrag](https://postproxy.dev/dpa/) abschließen und den
   Dienst in der Datenschutzinformation des Kunden nennen: Er erhält Text, Bilder und Termin der
   Beiträge sowie den Zugang zu den verbundenen Konten.
2. **Konten verbinden** (in Postproxy): Instagram als professionelles Konto und die
   Facebook-Seite. Das macht der Kunde selbst oder ist dabei; Passwörter nie weitergeben.
3. **API-Schlüssel** erzeugen, möglichst nur für die Profilgruppe dieses Kunden.
4. In `.env.production` eintragen, zuerst nur Anbieter und Schlüssel:

   ```bash
   PUBLISHING_PROVIDER=postproxy
   POSTPROXY_API_KEY=
   ```

   Die Kennungen der Konten zeigt dieser Befehl:

   ```bash
   docker compose run --rm app python -m app.cli social-accounts
   ```

   Damit `POSTPROXY_INSTAGRAM_PROFILE_ID` und für Facebook `POSTPROXY_FACEBOOK_PROFILE_ID` und
   `POSTPROXY_FACEBOOK_PAGE_ID` ergänzen. Ein Kanal ohne Kennung bleibt manuell.
5. `docker compose run --rm app python -m app.cli config-check`, dann `docker compose up -d`.
6. Abschnitt „Direkt posten“ in [SMOKETEST.md](SMOKETEST.md) mit einem **Testkonto** durchgehen.

Vor dem Ausschalten geplante Beiträge in der App stoppen. Der Dienst postet sie sonst weiter.
Das gilt auch, wenn der Server steht. Nach dem Einspielen eines Backups geplante Beiträge mit
Postproxy vergleichen: Aufträge, die erst nach dem Backup entstanden sind, kennt die App nicht mehr.

## Kosten und Pilot-Kennzahlen

Die KI-Kosten entstehen beim Anbieter und werden dort abgerechnet. Die App selbst kann sie
nur **schätzen**. Deshalb gibt es zwei Ebenen: ein hartes Limit beim Anbieter und die
Kostenbremse in der App.

### Ausgabenlimit beim KI-Anbieter (Pflicht vor dem Pilotstart)

Im Pilot ist das nur OpenAI (Text und Bilder). Für **jeden** genutzten Anbieter (Text:
`LLM_PROVIDER`, Bilder: `IMAGE_PROVIDER`) in dessen Konsole einrichten:

1. **Eigenes Projekt bzw. eigenen Workspace** für diesen Kunden anlegen und den API-Schlüssel
   dort erzeugen. Dann gelten Limit und Abrechnung nur für diese Installation.
2. **Monatliches Ausgabenlimit** setzen (Bereich „Limits“ bzw. „Billing“ der Konsole), z. B.
   das Doppelte der erwarteten Monatskosten. Ist das Limit erreicht, lehnt der Anbieter weitere
   Aufrufe ab. Die App zeigt dann den echten Grund (z. B. „Abrechnungslimit“) an, und
   Mitarbeitende können ohne KI weiterarbeiten (Text von Hand schreiben, eigenes Foto).
3. **Benachrichtigung** bei z. B. 50 % und 80 % des Limits an die Betreiber-Adresse.
4. Kein Prepaid-Guthaben mit automatischem Aufladen ohne Obergrenze.

Das Limit im Betriebshandbuch des Kunden notieren (Betrag, Datum, wer es gesetzt hat).

### Kostenbremse für KI-Bilder (in der App)

In `.env.production` (Neustart nötig, Werte sichtbar unter **Einstellungen**):

| Variable | Bedeutung | Pilot-Empfehlung |
|---|---|---|
| `IMAGE_GENERATION_ENABLED` | KI-Bilder überhaupt erlauben | im Social-Pilot von Anfang an `true` (`docs/ENTSCHEIDUNGEN.md` 8.1); sonst erst nach Freigabe durch den Kunden |
| `IMAGE_MAX_PER_POST` | Aufrufe (Erzeugen und Bearbeiten) je Briefing | `3` |
| `IMAGE_MAX_PER_DAY` | Aufrufe aller Briefings in 24 Stunden | `10` bis `20` (Pilot: `10`) |
| `IMAGE_VARIANTS` | Varianten je Aufruf (2–3) | `2` spart ein Drittel |
| `IMAGE_COST_PER_IMAGE_EUR` | Schätzung je Bild für Audit und Kennzahlen | aktuelle Preisliste des Anbieters |
| `LLM_COST_PER_CALL_EUR` | Schätzung je Text-KI-Aufruf für die Kennzahlen | aus der ersten Monatsrechnung ableiten |

Grobe Obergrenze für Bilder pro Monat: `IMAGE_MAX_PER_DAY × 30 × IMAGE_VARIANTS ×
IMAGE_COST_PER_IMAGE_EUR` (mit den Standardwerten 20 × 30 × 3 × 0,05 € = 90 €). Das Limit beim
Anbieter sollte darüber liegen, wenn die Bremse greifen soll, bevor der Anbieter ablehnt.

### Pilot-Kennzahlen

Unter **Social Media → Kennzahlen** (`/social/metrics`, nur für die Rolle `admin`) zeigt die
App je Monat:

- Anzahl Briefings und Beiträge
- Freigaben und den Anteil **unverändert** freigegebener Entwürfe (ohne Bearbeitung von Hand
  und ohne Überarbeitung des Beitragstexts durch die KI vor der ersten Freigabe)
- durchschnittliche Zeit vom Entwurf bis zur ersten Freigabe
- Bild-Erzeugungen und Text-KI-Aufrufe mit geschätzten Kosten

Die Zahlen stammen aus dem unveränderlichen Audit-Log. Deshalb bleiben sie auch nach dem
Löschen von Briefings (Aufbewahrungsfrist) erhalten. Personenbezogene Daten oder Inhalte
werden dafür nicht gelesen. Einmal im Monat die geschätzten Kosten mit der Rechnung des
Anbieters vergleichen und `LLM_COST_PER_CALL_EUR` bzw. `IMAGE_COST_PER_IMAGE_EUR` anpassen.

## Postfächer bei Microsoft 365 (OAuth)

Nur nötig, wenn der Posteingang eingeschaltet wird und die Postfächer des Kunden bei Microsoft
365 (Exchange Online) liegen: dort ist IMAP mit Passwort abgeschaltet (`docs/ROADMAP.md` M16,
`docs/ENTSCHEIDUNGEN.md` 8.6). Der Assistent meldet sich dann als **App** an
(OAuth-Client-Credentials-Flow) und liest per IMAP mit einem kurzlebigen Zugriffstoken.

- Das Token holt die App beim Abruf selbst bei Microsoft und hält es nur im Arbeitsspeicher;
  es steht nie in der Datenbank, in einer Datei, im Log oder im Repository. Ein
  Refresh-Token gibt es in diesem Verfahren nicht.
- Das Token wird nur an `outlook.office365.com` mit SSL gesendet; jeder andere Host wird
  abgelehnt.
- Die App sieht **nur die Postfächer, die in Schritt 3 freigegeben werden**. Freigeben nur
  `info`, `fitness` und `rechnung`, **nie** das Physio-Postfach oder persönliche Postfächer.
- Der Abruf bleibt nur lesend wie bei M14 (`EXAMINE`, `BODY.PEEK[]`).

Platzhalter: `TENANT_ID` (Verzeichnis-ID), `CLIENT_ID` (Anwendungs-ID), `SP_OBJECT_ID`
(Objekt-ID der Unternehmensanwendung), `info@kunde.example.invalid` usw. für die Adressen der
Rollen-Postfächer. Die Schritte 1–3 macht ein globaler Administrator oder Exchange-Administrator
des Kunden; Microsoft beschreibt sie unter „Authenticate an IMAP, POP or SMTP connection using
OAuth“ (learn.microsoft.com, Abschnitt Client-Credentials-Flow).

### 1. App registrieren (Microsoft Entra Admin Center)

1. **Identität → Anwendungen → App-Registrierungen → Neue Registrierung**. Name z. B.
   „Posteingang-Assistent“, nur Konten in diesem Organisationsverzeichnis, keine
   Umleitungs-URI.
2. Auf der Übersichtsseite **Anwendungs-ID** (`CLIENT_ID`) und **Verzeichnis-ID**
   (`TENANT_ID`) notieren.
3. **API-Berechtigungen → Berechtigung hinzufügen → Von meiner Organisation verwendete APIs →
   „Office 365 Exchange Online“ → Anwendungsberechtigungen → `IMAP.AccessAsApp`**. Keine
   weiteren Berechtigungen (insbesondere kein Microsoft Graph `Mail.*`).
4. **Administratorzustimmung erteilen**.
5. **Zertifikate & Geheimnisse → Neuer geheimer Clientschlüssel**, Ablauf höchstens
   12 Monate. Den **Wert** sofort kopieren (wird nur einmal angezeigt) und direkt auf dem Server
   eintragen (Schritt 4), nicht per Mail oder Chat weitergeben. Ablaufdatum im Kalender
   vormerken: rechtzeitig einen neuen Schlüssel anlegen, eintragen, den alten löschen.

### 2. Dienstprinzipal in Exchange Online registrieren

**Unternehmensanwendungen → Posteingang-Assistent**: dort die **Objekt-ID** (`SP_OBJECT_ID`)
ablesen. Achtung: nicht die Objekt-ID der App-Registrierung, sondern die der
Unternehmensanwendung.

```powershell
Install-Module -Name ExchangeOnlineManagement   # einmalig
Connect-ExchangeOnline -Organization TENANT_ID
New-ServicePrincipal -AppId CLIENT_ID -ObjectId SP_OBJECT_ID
```

### 3. Nur die Rollen-Postfächer freigeben

```powershell
Add-MailboxPermission -Identity "info@kunde.example.invalid" -User SP_OBJECT_ID -AccessRights FullAccess
Add-MailboxPermission -Identity "fitness@kunde.example.invalid" -User SP_OBJECT_ID -AccessRights FullAccess
Add-MailboxPermission -Identity "rechnung@kunde.example.invalid" -User SP_OBJECT_ID -AccessRights FullAccess
# IMAP muss je Postfach eingeschaltet sein:
Get-CASMailbox "info@kunde.example.invalid" | Format-List ImapEnabled
```

Exchange kennt für IMAP keine reine Leseberechtigung; `FullAccess` ist die von Microsoft
vorgesehene Freigabe. Dass nichts im Postfach geändert wird, stellt der Assistent selbst sicher
(M14). Prüfen, dass kein weiteres Postfach freigegeben ist:

```powershell
Get-Mailbox -ResultSize Unlimited | Get-MailboxPermission -User SP_OBJECT_ID
```

Die Liste darf nur die drei Rollen-Postfächer zeigen. Freigabe entziehen:
`Remove-MailboxPermission -Identity "…" -User SP_OBJECT_ID -AccessRights FullAccess`.

### 4. Assistent konfigurieren

In `/srv/posteingang/.env.production` (chmod 600, nie ins Repository):

```dotenv
M365_TENANT_ID=TENANT_ID
M365_CLIENT_ID=CLIENT_ID
M365_CLIENT_SECRET=wert-des-geheimen-clientschluessels
IMAP_MAILBOXES=info,fitness,rechnung
IMAP_AUTH=m365
IMAP_INFO_USER=info@kunde.example.invalid
IMAP_FITNESS_USER=fitness@kunde.example.invalid
IMAP_RECHNUNG_USER=rechnung@kunde.example.invalid
IMAP_SINCE_DAYS=30
```

`IMAP_HOST` kann entfallen (Standard `outlook.office365.com`), Passwörter entfallen.
`IMAP_AUTH` lässt sich auch je Postfach setzen (`IMAP_INFO_AUTH=m365`), falls nur ein Teil der
Postfächer bei Microsoft liegt. Tenant- und Anwendungs-ID müssen die GUIDs sein, ein
Domainname wird abgelehnt.

### 5. Prüfen

```bash
docker compose restart app
docker compose exec app python -m app.inbox.cli fetch-mail
```

Erwartet: je Postfach eine Zeile „Info: N neue E-Mails“. Typische Meldungen:

| Meldung | Ursache |
|---|---|
| „Microsoft 365 lehnt die Anmeldung ab (invalid_client)“ | geheimer Clientschlüssel falsch oder abgelaufen |
| „… (unauthorized_client)“ oder „(invalid_request)“ | Tenant- oder Anwendungs-ID falsch |
| „Anmeldung am Postfach fehlgeschlagen (error)“ | Dienstprinzipal nicht registriert (Schritt 2), Postfach nicht freigegeben (Schritt 3), Administratorzustimmung fehlt oder IMAP im Postfach aus; nach einer Änderung bis zu 30 Minuten warten |
| „Microsoft 365 nicht erreichbar“ | keine Verbindung zu `login.microsoftonline.com` |

## Lokaler Test mit HTTPS-Proxy

Auf dem eigenen Rechner mit Docker lässt sich der komplette Stack testen. Caddy stellt für
`localhost` ein eigenes, lokal signiertes Zertifikat aus (Browser-Warnung ist dort normal).
Das Markenprofil ist hier die fiktive Demo-Vorlage.

```bash
cp profiles/brand/demo.yaml deploy/profiles/kunde.yaml
cp .env.production.example .env.production
# In .env.production: LLM_MODEL und einen (Test-)Schlüssel eintragen, BRAND_PROFILE=kunde
export DOMAIN=localhost
docker compose build
docker compose run --rm --no-deps app python -m app.cli config-check
docker compose run --rm --no-deps app python -m app.cli db-upgrade
docker compose run --rm --no-deps app python -m app.cli user-create test.admin --role admin
docker compose up -d --wait
curl -k https://localhost/health
docker compose down -v   # Aufräumen inkl. Volumes
```
