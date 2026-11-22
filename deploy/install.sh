#!/usr/bin/env bash
# Installation auf Raspberry Pi OS (Bookworm oder neuer). Aufruf: sudo ./deploy/install.sh
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
  echo "Bitte mit sudo ausführen." >&2
  exit 1
fi

SRC="$(cd "$(dirname "$0")/.." && pwd)"

apt-get update
apt-get install -y python3 python3-venv python3-pip ffmpeg

id blinki >/dev/null 2>&1 || useradd --system --home /opt/blinki --shell /usr/sbin/nologin blinki

install -d -o blinki -g blinki /opt/blinki /srv/blinki
install -d -o blinki -g blinki -m 700 /etc/blinki

python3 -m venv /opt/blinki/venv
/opt/blinki/venv/bin/pip install --upgrade pip
/opt/blinki/venv/bin/pip install --upgrade "$SRC"

if [[ ! -f /etc/blinki/config.toml ]]; then
  install -o blinki -g blinki -m 600 "$SRC/config.example.toml" /etc/blinki/config.toml
  echo "Konfiguration angelegt: /etc/blinki/config.toml"
fi

install -m 644 "$SRC/deploy/blinki.service" /etc/systemd/system/blinki.service
systemctl daemon-reload

ln -sf /opt/blinki/venv/bin/blinki /usr/local/bin/blinki

cat <<MSG

Fertig installiert. Nächste Schritte:
  1. Konfiguration prüfen:   sudo nano /etc/blinki/config.toml
  2. Bei Blink anmelden:     sudo -u blinki blinki login
  3. Test:                   sudo -u blinki blinki snapshot
  4. Dienst starten:         sudo systemctl enable --now blinki
  5. Log ansehen:            journalctl -u blinki -f
MSG
