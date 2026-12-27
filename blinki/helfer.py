"""Helfer für Büro: Aufträge abholen, Live-Ansicht aufnehmen, Video hochladen.

Blink lässt keine Anmeldung von Servern im Rechenzentrum zu. Deshalb läuft
dieser Helfer im Heimnetz (z. B. auf dem Raspberry Pi) und spricht mit Blink.
Büro verteilt die Aufträge (z. B. vom Handy ausgelöst) und legt die Videos ab.

Ablauf:
  1. lange Abfrage ``POST /api/blink/helper/poll`` (meldet Version und Kameras)
  2. je Auftrag die Live-Ansicht öffnen und den rohen MPEG-TS-Strom mitschneiden
  3. ``POST /api/blink/helper/upload?job=<id>`` – Büro wandelt in MP4 um
  4. bei Fehlern ``POST /api/blink/helper/error``

ffmpeg wird auf dem Pi nicht gebraucht, das Umwandeln übernimmt Büro.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import signal
import tempfile
import time
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from urllib.parse import urlparse

import aiohttp
from blinkpy.blinkpy import Blink

from .client import BlinkClient
from .config import Config

_LOGGER = logging.getLogger(__name__)

# Länger als die Wartezeit, die Büro höchstens einhält (25 s)
POLL_WAIT = 25
# Kameraliste so oft neu bei Blink abfragen und an Büro melden
CAMERA_REFRESH = 600
# Ohne Kameras früher wieder versuchen, die Pause verdoppelt sich bis CAMERA_REFRESH
CAMERA_RETRY = 60
# Zusätzliche Sekunden aufnehmen (Büro schneidet auf die gewünschte Länge)
EXTRA_SECONDS = 3


def _version() -> str:
    def v(pkg: str) -> str:
        try:
            return version(pkg)
        except PackageNotFoundError:
            return "?"

    return f"blinki {v('blinki')} (blinkpy {v('blinkpy')})"


def camera_list(blink: Blink, only: list[str] | None = None) -> list[dict]:
    """Kameras so, wie Büro sie erwartet (``only``: nur diese Namen)."""
    out = []
    for cam in blink.cameras.values():
        if only and cam.name not in only:
            continue
        kind = {"mini": "mini", "doorbell": "doorbell", "lotus": "doorbell", "owl": "mini"}.get(
            str(getattr(cam, "camera_type", "") or getattr(cam, "product_type", "")).lower(), "camera"
        )
        out.append({
            "id": int(cam.camera_id) if str(cam.camera_id).isdigit() else 0,
            "network_id": int(cam.network_id) if str(cam.network_id).isdigit() else 0,
            "name": cam.name,
            "kind": kind,
            "serial": str(cam.serial or ""),
        })
    return out


async def capture_ts(stream, out: Path, seconds: float, first_data_timeout: float = 30) -> int:
    """Rohen MPEG-TS-Strom der Live-Ansicht ``seconds`` Sekunden lang in ``out`` schreiben.

    ``stream`` ist ein blinkpy ``BlinkLiveStream``: Er stellt die Daten über einen
    lokalen TCP-Port bereit. Erst wenn wir verbunden sind, wird ``feed()`` gestartet,
    sonst fehlt der Anfang (mit den Codec-Infos). Gibt die Anzahl Bytes zurück.
    """
    await stream.start(host="127.0.0.1", port=0)
    url = urlparse(stream.url)
    reader, writer = await asyncio.open_connection(url.hostname, url.port)
    for _ in range(100):
        if stream.clients:
            break
        await asyncio.sleep(0.05)
    feed = asyncio.create_task(stream.feed())
    size = 0
    try:
        with out.open("wb") as fh:
            # Auf die ersten Daten warten (Kamera wacht auf)
            try:
                chunk = await asyncio.wait_for(reader.read(65536), timeout=first_data_timeout)
            except TimeoutError:
                raise RuntimeError("Kamera hat nicht geantwortet (schläft, offline oder schwaches WLAN?)") from None
            if not chunk:
                raise RuntimeError("Live-Ansicht wurde sofort beendet")
            fh.write(chunk)
            size += len(chunk)
            end = time.monotonic() + seconds
            while (left := end - time.monotonic()) > 0:
                try:
                    chunk = await asyncio.wait_for(reader.read(65536), timeout=min(left, 15))
                except TimeoutError:
                    if end - time.monotonic() > 0:
                        _LOGGER.warning("Live-Ansicht liefert keine Daten mehr")
                    break
                if not chunk:
                    break
                fh.write(chunk)
                size += len(chunk)
    finally:
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()
        stream.stop()
        # feed() meldet die Live-Ansicht bei Blink ab (spart Akku) – kurz Zeit geben
        try:
            await asyncio.wait_for(feed, timeout=15)
        except TimeoutError:
            feed.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await feed
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Stream-Ende: %s", err)
    return size


class Helfer:
    def __init__(self, cfg: Config, client: BlinkClient, http: aiohttp.ClientSession):
        self.cfg = cfg
        self.client = client
        self.http = http
        self.base = cfg.buero.url.rstrip("/")
        self.headers = {"Authorization": f"Bearer {cfg.buero.key}"}
        self.jobs: asyncio.Queue[dict] = asyncio.Queue()
        # Zeitpunkt (time.monotonic) der nächsten Meldung der Kameras, 0 = sofort
        self.cameras_due = 0.0
        self.cameras_retry = CAMERA_RETRY
        self.cameras_reported = False

    @property
    def blink(self) -> Blink:
        return self.client.blink

    async def load_cameras(self) -> list[dict] | None:
        """Aktuelle Kameras für Büro, ``None`` = nichts melden.

        blinkpy liest die Kameras nur beim Start ein. Antwortet Blink dabei nicht richtig
        oder ist das Sync-Modul offline, bleibt die Liste leer und ``refresh`` ändert daran
        nichts. Dann alles neu einlesen und Büro solange die bisherige Liste lassen.
        """
        if not self.blink.cameras:
            await self.blink.setup_post_verify()
            if not self.blink.cameras:
                return None
            _LOGGER.info("Kameras gefunden: %s", ", ".join(self.blink.cameras))
        elif self.cameras_reported:
            await self.blink.refresh(force=True)
        self.client.save()
        cameras = camera_list(self.blink, self.cfg.cameras)
        if not cameras:
            _LOGGER.warning(
                "Keine Kamera passt zu „cameras“ in der Konfiguration (%s). Vorhanden: %s",
                ", ".join(self.cfg.cameras), ", ".join(self.blink.cameras),
            )
        return cameras

    async def poll_loop(self) -> None:
        backoff = 5
        while True:
            body: dict = {"version": _version(), "wait": POLL_WAIT}
            if time.monotonic() >= self.cameras_due:
                cameras = None
                try:
                    cameras = await self.load_cameras()
                except Exception as err:  # noqa: BLE001
                    _LOGGER.warning("Kameraliste konnte nicht aktualisiert werden: %s", err or type(err).__name__)
                if cameras is not None:
                    body["cameras"] = cameras
                else:
                    if not self.blink.cameras:
                        _LOGGER.warning("Blink liefert keine Kameras, neuer Versuch in %d s", self.cameras_retry)
                    self.cameras_due = time.monotonic() + self.cameras_retry
                    self.cameras_retry = min(self.cameras_retry * 2, CAMERA_REFRESH)
            try:
                async with self.http.post(
                    f"{self.base}/api/blink/helper/poll", json=body, headers=self.headers,
                    timeout=aiohttp.ClientTimeout(total=POLL_WAIT + 20),
                ) as resp:
                    if resp.status == 401:
                        _LOGGER.error("Büro lehnt den Schlüssel ab – [buero] key in der Konfiguration prüfen")
                        await asyncio.sleep(60)
                        continue
                    resp.raise_for_status()
                    data = await resp.json()
            except (aiohttp.ClientError, TimeoutError) as err:
                _LOGGER.warning("Büro nicht erreichbar (%s), neuer Versuch in %d s", err or type(err).__name__, backoff)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60)
                continue
            if backoff != 5:
                _LOGGER.info("Wieder mit Büro verbunden")
            backoff = 5
            if "cameras" in body:
                self.cameras_reported = True
                self.cameras_due = time.monotonic() + CAMERA_REFRESH
                self.cameras_retry = CAMERA_RETRY
            for job in data.get("jobs", []):
                _LOGGER.info("Auftrag %s: %s, %s s", job.get("id"), job.get("camera"), job.get("seconds"))
                await self.jobs.put(job)

    async def work_loop(self) -> None:
        # Nacheinander: Blink erlaubt je Sync-Modul meist nur eine Live-Ansicht
        while True:
            job = await self.jobs.get()
            try:
                await self.run_job(job)
            except RuntimeError as err:
                _LOGGER.error("Auftrag %s (%s): %s", job.get("id"), job.get("camera"), err)
                await self.report_error(job.get("id"), str(err))
            except Exception as err:  # noqa: BLE001
                _LOGGER.exception("Auftrag %s fehlgeschlagen", job.get("id"))
                await self.report_error(job.get("id"), str(err) or type(err).__name__)

    async def run_job(self, job: dict) -> None:
        name = job["camera"]
        seconds = int(job["seconds"])
        cam = self.blink.cameras.get(name)
        if cam is None:
            await self.load_cameras()
            cam = self.blink.cameras.get(name)
            self.cameras_due = 0.0  # Liste bei der nächsten Abfrage neu melden
        if cam is None:
            raise RuntimeError(f"Kamera „{name}“ gibt es im Blink-Konto nicht")
        try:
            stream = await cam.init_livestream()
        except Exception as err:  # noqa: BLE001 - inoffizielle API, alles möglich
            raise RuntimeError(f"Live-Ansicht konnte nicht gestartet werden: {err}") from err
        self.client.save()
        with tempfile.TemporaryDirectory(prefix="blinki-") as tmp:
            out = Path(tmp) / "live.ts"
            size = await capture_ts(stream, out, seconds + EXTRA_SECONDS)
            if size < 10_000:
                raise RuntimeError("Keine verwertbaren Videodaten von der Kamera erhalten")
            _LOGGER.info("%s: %d kB aufgenommen, lade hoch …", name, size // 1024)
            await self.upload(job["id"], out)

    async def upload(self, job_id: int, path: Path) -> None:
        last: Exception | None = None
        for attempt in range(3):
            try:
                with path.open("rb") as fh:
                    async with self.http.post(
                        f"{self.base}/api/blink/helper/upload", params={"job": str(job_id)}, data=fh,
                        headers={**self.headers, "Content-Type": "video/mp2t"},
                        timeout=aiohttp.ClientTimeout(total=300),
                    ) as resp:
                        if resp.status == 201:
                            doc = (await resp.json()).get("document_id")
                            _LOGGER.info("Hochgeladen, in Büro abgelegt als Dokument %s", doc)
                            return
                        text = await resp.text()
                        # Büro hat den Auftrag schon als Fehler vermerkt – nicht wiederholen
                        raise RuntimeError(f"Büro meldet HTTP {resp.status}: {text[:300]}")
            except (aiohttp.ClientError, TimeoutError) as err:
                last = err
                _LOGGER.warning("Hochladen fehlgeschlagen (%s), Versuch %d/3", err, attempt + 1)
                await asyncio.sleep(5 * (attempt + 1))
        raise RuntimeError(f"Hochladen fehlgeschlagen: {last}")

    async def report_error(self, job_id, message: str) -> None:
        with contextlib.suppress(Exception):
            async with self.http.post(
                f"{self.base}/api/blink/helper/error", json={"job": job_id, "message": message},
                headers=self.headers, timeout=aiohttp.ClientTimeout(total=20),
            ):
                pass


async def run_helfer(cfg: Config) -> None:
    if not cfg.buero.url or not cfg.buero.key:
        raise SystemExit("In der Konfiguration fehlt [buero] url/key (siehe Büro → Einstellungen → Kameras).")
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop.set)

    async with BlinkClient(cfg.credentials_file) as client, aiohttp.ClientSession() as http:
        await client.connect()
        _LOGGER.info("%s – mit Blink verbunden, Kameras: %s", _version(), ", ".join(client.blink.cameras) or "keine")
        helfer = Helfer(cfg, client, http)
        tasks = [asyncio.create_task(helfer.poll_loop()), asyncio.create_task(helfer.work_loop())]
        stopper = asyncio.create_task(stop.wait())
        done, _ = await asyncio.wait([*tasks, stopper], return_when=asyncio.FIRST_COMPLETED)
        for t in [*tasks, stopper]:
            t.cancel()
        for t in done:
            if t is not stopper and t.exception():
                raise t.exception()
        client.save()
    _LOGGER.info("Helfer beendet")
