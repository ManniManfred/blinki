#!/usr/bin/env bash
# Kamera-Helfer für Büro auf einem vorhandenen Raspberry Pi einrichten, ohne das
# System anzufassen: Python (über uv) und blinki landen nur im Home-Verzeichnis.
# Läuft auch auf älteren Systemen (z. B. Raspbian 10 „buster“, 32 Bit).
# Nur für den systemd-Dienst wird einmal sudo gebraucht (eine Datei).
#
# Aufruf als normaler Benutzer (NICHT mit sudo):  ./deploy/install-helfer.sh
set -euo pipefail

if [[ $EUID -eq 0 ]]; then
  echo "Bitte als normaler Benutzer ausführen (ohne sudo)." >&2
  exit 1
fi

SRC="$(cd "$(dirname "$0")/.." && pwd)"
CONF_DIR="$HOME/.config/blinki"
VENV="$SRC/.venv"
UV="$HOME/.local/bin/uv"

# 1. uv (Paketverwaltung, bringt ein eigenes Python mit) – nur im Home-Verzeichnis
if [[ ! -x "$UV" ]]; then
  echo "== uv installieren (nach ~/.local/bin)"
  curl -LsSf https://astral.sh/uv/install.sh | env UV_NO_MODIFY_PATH=1 sh
fi

# 2. Python 3.12 und blinki in eine eigene Umgebung (blinki/.venv)
echo "== Python und blinki installieren (nach $VENV)"
"$UV" venv --allow-existing --python 3.12 "$VENV"
"$UV" pip install --python "$VENV/bin/python" --upgrade "$SRC"

# 3. Konfiguration
mkdir -p "$CONF_DIR"
chmod 700 "$CONF_DIR"
if [[ ! -f "$CONF_DIR/config.toml" ]]; then
  cat > "$CONF_DIR/config.toml" <<CONF
# blinki als Kamera-Helfer für Büro

credentials_file = "$CONF_DIR/credentials.json"

# Kameras, die Büro sieht (Namen wie in der Blink-App). Leer = alle.
cameras = []

[buero]
# Adresse von Büro und Helfer-Schlüssel (Büro → Einstellungen → Kameras → Helfer einrichten)
url = "https://buero.example.de"
key = ""
CONF
  chmod 600 "$CONF_DIR/config.toml"
  echo "Konfiguration angelegt: $CONF_DIR/config.toml"
fi

# 4. systemd-Dienst (läuft als dieser Benutzer)
UNIT=/etc/systemd/system/blinki-helfer.service
TMP_UNIT="$(mktemp)"
sed -e "s|@USER@|$USER|g" -e "s|@VENV@|$VENV|g" -e "s|@CONF@|$CONF_DIR/config.toml|g" \
  "$SRC/deploy/blinki-helfer.service" > "$TMP_UNIT"
if ! cmp -s "$TMP_UNIT" "$UNIT" 2>/dev/null; then
  echo "== systemd-Dienst einrichten ($UNIT, braucht sudo)"
  sudo install -m 644 "$TMP_UNIT" "$UNIT"
  sudo systemctl daemon-reload
fi
rm -f "$TMP_UNIT"

cat <<MSG

Fertig. Nächste Schritte:
  1. In Büro: Einstellungen → Kameras → „Helfer einrichten“, Adresse und Schlüssel eintragen:
       nano $CONF_DIR/config.toml
  2. Bei Blink anmelden (mit Code aus SMS/E-Mail):
       $VENV/bin/blinki -c $CONF_DIR/config.toml login
  3. Dienst starten:
       sudo systemctl enable --now blinki-helfer
  4. Log ansehen:
       journalctl -u blinki-helfer -f

Entfernen:  sudo systemctl disable --now blinki-helfer && sudo rm $UNIT
            rm -rf $VENV $CONF_DIR   (uv: ~/.local/bin/uv, ~/.local/share/uv)
MSG
