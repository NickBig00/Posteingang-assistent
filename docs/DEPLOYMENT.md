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
`LLM_MODEL` und den API-Schlüssel (`ANTHROPIC_API_KEY` bzw. `OPENAI_API_KEY`).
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
Demo-Hinweis, die Seitenleiste zeigt nur Social Media und Kalender, „Einstellungen“ zeigt
„Produktivbetrieb“.

Auf dem Server:

```bash
sudo ss -tlnp | grep -E ':(22|80|443|8000)\b'   # 8000 darf nicht auf 0.0.0.0 lauschen
docker compose exec app id                      # uid=10001(app), kein root
```

## Betrieb

- **Logs:** `docker compose logs -f app` bzw. `caddy`. Die App protokolliert keine
  personenbezogenen Daten.
- **Neustart:** `docker compose restart app`.
- **Backups:** siehe Abschnitt Backups (folgt mit P5).
- **Updates:** siehe Abschnitt Updates (folgt mit P6). Kurz: Backup → `git pull` →
  `docker compose build` → `db-upgrade` → `docker compose up -d --wait` → Prüfung.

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
