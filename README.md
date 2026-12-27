# blinki

Speichert Bilder und Videos von Blink-Kameras (z. B. **Blink Outdoor 2K+**) auf einem
eigenen Rechner im Heimnetz, hier einem **Raspberry Pi 3**, ganz **ohne Blink-Abo und ohne Sync Module 2**.

> ⚠️ **Wichtig vorab**
> - blinki nutzt die inoffizielle Bibliothek [blinkpy](https://github.com/fronzbot/blinkpy).
>   Wenn Blink etwas an der Schnittstelle ändert, kann es zeitweise nicht funktionieren.
>   Dann hilft meist ein Update (siehe unten).
> - Das ist eine **Notlösung**. Eine zuverlässige Bewegungsaufzeichnung bekommst du nur mit
>   Sync Module 2 + USB-Stick oder mit einem Abo.
> - Jedes Foto und jeder Live-Mitschnitt weckt die Kamera auf und **kostet Akku**.

Zusätzlich kann blinki als **Kamera-Helfer für [Büro](https://github.com/ManniManfred/Buero)**
laufen: Büro nimmt Aufträge an (z. B. vom Handy), blinki nimmt im Heimnetz auf und lädt
das Video zu Büro hoch, siehe [Kamera-Helfer für Büro](#kamera-helfer-für-büro).

## Was blinki macht

| Funktion | Beschreibung | Zuverlässigkeit |
|---|---|---|
| **Fotos** | Fordert alle *X* Minuten ein neues Standbild pro Kamera an und speichert es als JPG. | gut |
| **Live-Mitschnitt** (experimentell) | Öffnet die Live-Ansicht und nimmt sie mit ffmpeg als MP4 auf. Ausgelöst durch Bewegung und/oder in festen Abständen. | mäßig |

Zum Live-Mitschnitt bei Bewegung: Ohne Abo legt Blink bei Bewegung keinen Clip an, und
blinkpy erkennt Bewegung genau an diesen Clips. **Wahrscheinlich löst deshalb ohne Abo gar
keine Bewegungsaufnahme aus.** Das lässt sich nur mit deinen Kameras ausprobieren (siehe
„Testen“). Funktioniert es nicht, bleibt der Mitschnitt in festen Abständen (`liveview.interval_minutes`)
oder von Hand mit `blinki record`. Selbst wenn es funktioniert, beginnt die Aufnahme erst
einige Sekunden nach der Bewegung.

Ablage der Dateien:

```
/srv/blinki/
  Garten/
    2026-11-22/
      101500_snapshot.jpg
      101734_live.mp4
  Einfahrt/
    ...
```

Dateien, die älter als `retention_days` sind, werden automatisch gelöscht.

## Installation auf dem Raspberry Pi

Voraussetzung: Raspberry Pi OS **Bookworm** (oder neuer), Lite reicht.

```bash
sudo apt install -y git
git clone https://github.com/ManniManfred/blinki.git
cd blinki
sudo ./deploy/install.sh
```

Das Skript installiert Python, ffmpeg und blinki. Es legt einen Systembenutzer `blinki` an
und richtet einen systemd-Dienst ein.

### Speicherort

Die SD-Karte des Pi ist für viele Schreibvorgänge schlecht geeignet. Besser ist eine
**USB-Festplatte/-Stick** oder ein **NAS-Ordner**, z. B.:

```bash
# USB-Platte (Beispiel: /dev/sda1) dauerhaft unter /srv/blinki einhängen
sudo blkid /dev/sda1          # UUID ablesen
echo 'UUID=<deine-uuid> /srv/blinki ext4 defaults,nofail 0 2' | sudo tee -a /etc/fstab
sudo mount -a && sudo chown blinki:blinki /srv/blinki
```

Ein anderer Pfad kann in der Konfiguration unter `storage_dir` eingetragen werden.

## Einrichten

1. **Konfiguration anpassen**

   ```bash
   sudo nano /etc/blinki/config.toml
   ```

   Alle Optionen sind in der Datei erklärt (Vorlage: [`config.example.toml`](config.example.toml)).

2. **Bei Blink anmelden** (einmalig)

   ```bash
   sudo -u blinki blinki login
   ```

   Du gibst E-Mail und Passwort deines Blink-Kontos ein und danach den Code, den Blink per
   SMS oder E-Mail schickt. Die Zugangsdaten landen in `/etc/blinki/credentials.json` (nur
   für den Benutzer `blinki` lesbar). Danach erneuert blinki das Login selbstständig.

3. **Testen**

   ```bash
   sudo -u blinki blinki list                 # Kameras, Akku, WLAN anzeigen
   sudo -u blinki blinki snapshot             # sofort ein Foto von allen Kameras
   sudo -u blinki blinki record Garten -s 20  # 20 s Live-Ansicht der Kamera "Garten"
   ls -R /srv/blinki
   ```

   Bewegungserkennung testen: Dienst starten (Schritt 4), vor der Kamera bewegen
   (Kamera bzw. System muss in der App **scharf** geschaltet sein) und im Log nach
   `Bewegung gemeldet` schauen.

4. **Dienst dauerhaft starten**

   ```bash
   sudo systemctl enable --now blinki
   journalctl -u blinki -f      # Log live ansehen
   ```

## Kamera-Helfer für Büro

Blink lässt keine Anmeldung von Servern im Rechenzentrum zu. Läuft Büro im Internet
(z. B. auf CapRover), spricht deshalb blinki im Heimnetz mit Blink:

```
Handy ──Auslöser──▶ Büro ◀──holt Aufträge, lädt Video hoch── blinki (Pi) ──▶ Blink
```

blinki fragt Büro laufend nach Aufträgen. Daheim muss also kein Port geöffnet werden.
Auf dem Pi wird **kein ffmpeg** gebraucht, denn blinki lädt den rohen Videostrom hoch und
Büro wandelt ihn in MP4 um.

### Installation auf einem vorhandenen Pi

Das System wird dabei nicht verändert. Python 3.12 (über [uv](https://docs.astral.sh/uv/))
und blinki landen nur im Home-Verzeichnis. Das funktioniert auch auf älteren Systemen wie
Raspbian 10 „buster“ (32 Bit). Nur für den systemd-Dienst wird einmal `sudo` gebraucht.

```bash
git clone https://github.com/ManniManfred/blinki.git ~/blinki
cd ~/blinki
./deploy/install-helfer.sh          # als normaler Benutzer, nicht mit sudo
```

Danach:

1. In Büro unter **Einstellungen → Kameras** auf **„Helfer einrichten“** klicken. Die
   angezeigten Zeilen (`[buero]`, `url`, `key`) kommen in die Konfiguration:

   ```bash
   nano ~/.config/blinki/config.toml
   ```

2. Bei Blink anmelden (Code aus SMS/E-Mail eingeben):

   ```bash
   ~/blinki/.venv/bin/blinki -c ~/.config/blinki/config.toml login
   ```

3. Dienst starten und Log ansehen:

   ```bash
   sudo systemctl enable --now blinki-helfer
   journalctl -u blinki-helfer -f
   ```

   In Büro steht dann „Helfer: verbunden“ und die Kameras erscheinen. Mit „Aufnehmen“
   neben einer Kamera lässt es sich sofort ausprobieren.

Steht im Log „Blink liefert keine Kameras“, antwortet Blink gerade nicht richtig oder das
Sync-Modul ist offline. Der Helfer versucht es von selbst weiter (nach 1 Minute, dann in
größeren Abständen bis 10 Minuten), Büro behält so lange die bisherige Liste.

Aktualisieren:

```bash
cd ~/blinki && git pull && ./deploy/install-helfer.sh && sudo systemctl restart blinki-helfer
```

Entfernen: `sudo systemctl disable --now blinki-helfer`,
`sudo rm /etc/systemd/system/blinki-helfer.service`, dann `~/blinki` und `~/.config/blinki`
löschen (uv: `~/.local/bin/uv` und `~/.local/share/uv`).

### Test: Wann melden sich die Kameras im WLAN?

Blink-Kameras schalten im Schlaf ihr WLAN ab. Erkennen sie Bewegung, melden sie sich
im WLAN an, vermutlich einige Sekunden bevor die Benachrichtigung aufs Handy kommt.
`blinki wlan-test` fragt dazu jede Sekunde bei der Fritzbox nach, welche Geräte im WLAN
angemeldet sind (auch im Gastnetz), und schreibt jede An- und Abmeldung mit Uhrzeit mit.
Es wird dabei **nichts aufgenommen**.

1. In der Fritzbox einen Benutzer für blinki anlegen: **System → FRITZ!Box-Benutzer →
   Benutzer hinzufügen**, Recht **„FRITZ!Box Einstellungen“**. Unter **Heimnetz →
   Netzwerk → Netzwerkeinstellungen** muss **„Zugriff für Anwendungen zulassen“** an sein
   (ist es meist schon).
2. In `~/.config/blinki/config.toml` eintragen:

   ```toml
   [fritzbox]
   address = "fritz.box"      # oder die IP, z. B. "192.168.178.1"
   user = "blinki"
   password = "…"

   [fritzbox.kameras]         # optional, sobald die MAC-Adressen bekannt sind
   "AA:BB:CC:DD:EE:01" = "Garten"
   "AA:BB:CC:DD:EE:02" = "Haustür"
   ```

   Die MAC-Adressen stehen unter **Heimnetz → Netzwerk** (Gerät anklicken). Ohne Eintrag
   zeigt der Test den Namen aus der Fritzbox.
3. Nach einem Update einmal `./deploy/install-helfer.sh` ausführen (installiert die
   Fritzbox-Bibliothek), dann den Test starten (Strg+C beendet ihn):

   ```bash
   ~/blinki/.venv/bin/blinki -c ~/.config/blinki/config.toml wlan-test
   ```

4. Vor der Kamera bewegen und die Uhrzeit von `>>> ANGEMELDET: …` mit der Ankunft der
   Blink-Benachrichtigung vergleichen. Läuft der Helfer mit dem Handy-Auslöser, steht die
   Uhrzeit des Auftrags im Log: `journalctl -u blinki-helfer --since "10 min ago"`.
   Hinweis: Auch für jede Aufnahme meldet sich die Kamera im WLAN an.

## Befehle

```
blinki login                 Anmeldung (mit 2FA-Code)
blinki list                  Kameras und Status
blinki snapshot [Kamera…]    sofort Foto(s)
blinki record [Kamera…] [-s Sekunden]   sofort Live-Mitschnitt
blinki run                   Dauerbetrieb (macht der systemd-Dienst)
blinki helfer                Kamera-Helfer für Büro (macht der Dienst blinki-helfer)
blinki wlan-test [-i 1]      WLAN-Anmeldungen an der Fritzbox mitschreiben (nur Test)
blinki cleanup               alte Dateien jetzt löschen
```

Option `-v` für ausführliches Log, `-c <Datei>` für eine andere Konfigurationsdatei.

## Empfohlene Einstellungen für den Akku

| Einstellung | Akku-schonend | Mehr Daten |
|---|---|---|
| `snapshot.interval_minutes` | 30–60 | 5–10 |
| `snapshot.only_when_armed` | `true` | `false` |
| `liveview.interval_minutes` | `0` (aus) | 60 |
| `liveview.duration_seconds` | 15–20 | 60 |

Beobachte die ersten Tage mit `blinki list`, wie schnell der Akku sinkt.
Fragt man Blink zu oft ab, kann das Konto vorübergehend gesperrt werden.
Deshalb gibt es Mindestwerte, z. B. muss `motion_poll_seconds` mindestens 30 sein.

## Probleme

| Meldung | Lösung |
|---|---|
| `Bitte 'blinki login' erneut ausführen` | Login abgelaufen: `sudo -u blinki blinki login`, dann `sudo systemctl restart blinki` |
| `kein neues Bild erhalten` | Kamera offline, WLAN schwach oder Akku leer, siehe `blinki list` |
| `Live-Ansicht konnte nicht gestartet werden` / `keine verwertbaren Videodaten` | Live-Ansicht funktioniert gerade nicht (Blink-Änderung?). Update versuchen. |
| Nach einem Blink-Update geht gar nichts mehr | blinkpy aktualisieren (siehe unten) |

### Aktualisieren

```bash
cd ~/blinki && git pull
sudo /opt/blinki/venv/bin/pip install --upgrade . blinkpy
sudo systemctl restart blinki
```

## Später: Umstieg auf Sync Module 2

Mit einem Sync Module 2 und USB-Stick speichert Blink jeden Bewegungsclip vollständig und
ohne Abo. blinki kann dann so erweitert werden, dass es diese Clips automatisch auf den Pi
herunterlädt. blinkpy unterstützt das bereits.

## Lizenz

[MIT](LICENSE). blinki ist ein privates Projekt und steht in keiner Verbindung zu Blink oder Amazon.
