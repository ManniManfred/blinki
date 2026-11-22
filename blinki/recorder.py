"""Standbilder und Live-View-Mitschnitte speichern."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import shutil
import time
from datetime import datetime
from pathlib import Path

from blinkpy.blinkpy import Blink
from blinkpy.camera import BlinkCamera

_LOGGER = logging.getLogger(__name__)


def _safe_name(name: str) -> str:
    return re.sub(r"[^\w\-]+", "_", name).strip("_") or "kamera"


def target_path(storage_dir: Path, camera: BlinkCamera, kind: str, ext: str) -> Path:
    """<storage>/<Kamera>/<Datum>/<Uhrzeit>_<Art>.<ext>"""
    now = datetime.now()
    folder = storage_dir / _safe_name(camera.name) / now.strftime("%Y-%m-%d")
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{now.strftime('%H%M%S')}_{kind}.{ext}"


def select_cameras(blink: Blink, names: list[str]) -> list[BlinkCamera]:
    if not names:
        return list(blink.cameras.values())
    selected = []
    for name in names:
        cam = blink.cameras.get(name)
        if cam is None:
            _LOGGER.warning("Kamera '%s' nicht gefunden. Vorhanden: %s", name, ", ".join(blink.cameras))
        else:
            selected.append(cam)
    return selected


async def take_snapshot(blink: Blink, camera: BlinkCamera, storage_dir: Path) -> Path | None:
    """Neues Foto anfordern, warten bis Blink es bereitstellt, speichern."""
    old_thumbnail = camera.thumbnail
    await camera.snap_picture()

    # Die Kamera braucht einige Sekunden, bis das neue Bild auf dem Server liegt.
    for _ in range(6):
        await asyncio.sleep(5)
        await blink.refresh(force=True)
        if camera.thumbnail and camera.thumbnail != old_thumbnail:
            break
    else:
        _LOGGER.warning("%s: kein neues Bild erhalten (Kamera offline oder schläft?)", camera.name)
        return None

    image = camera.image_from_cache
    if not image:
        _LOGGER.warning("%s: Bild konnte nicht geladen werden", camera.name)
        return None
    path = target_path(storage_dir, camera, "snapshot", "jpg")
    path.write_bytes(image)
    _LOGGER.info("%s: Foto gespeichert: %s", camera.name, path)
    return path


async def record_liveview(camera: BlinkCamera, storage_dir: Path, duration: int) -> Path | None:
    """EXPERIMENTELL: Live-Ansicht öffnen und mit ffmpeg als MP4 mitschneiden."""
    if shutil.which("ffmpeg") is None:
        _LOGGER.error("ffmpeg ist nicht installiert (sudo apt install ffmpeg)")
        return None

    try:
        stream = await camera.init_livestream()
    except Exception as err:  # noqa: BLE001 - inoffizielle API, alles möglich
        _LOGGER.error("%s: Live-Ansicht konnte nicht gestartet werden: %s", camera.name, err)
        return None

    await stream.start(host="127.0.0.1", port=0)

    path = target_path(storage_dir, camera, "live", "mp4")
    tmp = path.with_name(path.stem + ".part.mp4")
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-analyzeduration", "10M", "-probesize", "10M",
        "-f", "mpegts", "-i", stream.url,
        "-t", str(duration),
        "-map", "0:v", "-map", "0:a?",
        "-c:v", "copy", "-c:a", "aac",
        "-movflags", "+faststart",
        str(tmp),
    ]
    _LOGGER.info("%s: nehme %ss Live-Ansicht auf ...", camera.name, duration)
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE
    )
    # Erst wenn ffmpeg verbunden ist, den Stream von Blink holen - sonst fehlt
    # der Anfang (inkl. Codec-Infos) und ffmpeg kann das Video nicht lesen.
    for _ in range(100):
        if stream.clients or proc.returncode is not None:
            break
        await asyncio.sleep(0.1)
    feed = asyncio.create_task(stream.feed())
    try:
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=duration + 60)
        if proc.returncode != 0:
            tail = stderr.decode(errors="replace").strip().splitlines()[-3:]
            _LOGGER.warning("%s: ffmpeg-Fehler: %s", camera.name, " | ".join(tail))
    except TimeoutError:
        _LOGGER.warning("%s: Aufnahme hängt, breche ab", camera.name)
        proc.kill()
        await proc.wait()
    finally:
        stream.stop()
        # feed() meldet die Live-Ansicht bei Blink ab (spart Akku) - kurz Zeit geben.
        try:
            await asyncio.wait_for(feed, timeout=15)
        except TimeoutError:
            feed.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await feed
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("%s: Stream-Ende: %s", camera.name, err)

    if tmp.exists() and tmp.stat().st_size > 10_000:
        tmp.rename(path)
        _LOGGER.info("%s: Video gespeichert: %s", camera.name, path)
        return path
    tmp.unlink(missing_ok=True)
    _LOGGER.warning("%s: keine verwertbaren Videodaten empfangen", camera.name)
    return None


def cleanup(storage_dir: Path, retention_days: int) -> int:
    """Dateien älter als retention_days löschen, leere Ordner entfernen."""
    if retention_days <= 0 or not storage_dir.exists():
        return 0
    limit = time.time() - retention_days * 86400
    removed = 0
    for file in storage_dir.rglob("*"):
        if file.is_file() and file.stat().st_mtime < limit:
            file.unlink()
            removed += 1
    for folder in sorted((p for p in storage_dir.rglob("*") if p.is_dir()), reverse=True):
        with contextlib.suppress(OSError):
            folder.rmdir()  # klappt nur, wenn leer
    if removed:
        _LOGGER.info("%d alte Dateien gelöscht", removed)
    return removed
