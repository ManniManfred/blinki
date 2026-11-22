"""Dauerbetrieb: Fotos im Intervall, Live-Mitschnitt bei Bewegung/Intervall."""

from __future__ import annotations

import asyncio
import logging
import signal
import time

from .client import BlinkClient
from .config import Config
from .recorder import cleanup, record_liveview, select_cameras, take_snapshot

_LOGGER = logging.getLogger(__name__)

TICK_SECONDS = 5
CLEANUP_EVERY = 3600


async def run_daemon(cfg: Config) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)

    cfg.storage_dir.mkdir(parents=True, exist_ok=True)

    async with BlinkClient(cfg.credentials_file) as client:
        blink = await client.connect()
        cameras = select_cameras(blink, cfg.cameras)
        if not cameras:
            raise SystemExit("Keine Kameras gefunden.")
        _LOGGER.info("Verbunden. Kameras: %s", ", ".join(c.name for c in cameras))

        now = time.monotonic()
        # Kameras zeitlich versetzt starten, damit nicht alles gleichzeitig passiert.
        next_snap = {c.name: now + i * 30 for i, c in enumerate(cameras)}
        next_live = {
            c.name: now + 60 + i * 60 for i, c in enumerate(cameras)
        }
        cooldown_until = {c.name: 0.0 for c in cameras}
        next_motion_poll = now
        next_cleanup = now

        snap = cfg.snapshot
        live = cfg.liveview

        while not stop.is_set():
            now = time.monotonic()
            try:
                if now >= next_cleanup:
                    await asyncio.to_thread(cleanup, cfg.storage_dir, cfg.retention_days)
                    next_cleanup = now + CLEANUP_EVERY

                # 1) Bewegung abfragen
                if live.enabled and live.on_motion and now >= next_motion_poll:
                    await blink.refresh(force=True)
                    next_motion_poll = time.monotonic() + live.motion_poll_seconds
                    for cam in cameras:
                        if cam.motion_detected and time.monotonic() >= cooldown_until[cam.name]:
                            _LOGGER.info("%s: Bewegung gemeldet", cam.name)
                            await record_liveview(cam, cfg.storage_dir, live.duration_seconds)
                            # Gleiche Bewegung nicht mehrfach aufnehmen.
                            cooldown_until[cam.name] = time.monotonic() + max(120, live.motion_poll_seconds * 2)

                # 2) Regelmäßige Live-Mitschnitte
                if live.enabled and live.interval_minutes > 0:
                    for cam in cameras:
                        if time.monotonic() >= next_live[cam.name]:
                            await record_liveview(cam, cfg.storage_dir, live.duration_seconds)
                            next_live[cam.name] = time.monotonic() + live.interval_minutes * 60

                # 3) Regelmäßige Fotos
                if snap.enabled:
                    for cam in cameras:
                        if time.monotonic() < next_snap[cam.name]:
                            continue
                        next_snap[cam.name] = time.monotonic() + snap.interval_minutes * 60
                        if snap.only_when_armed and not cam.sync.arm:
                            continue
                        await take_snapshot(blink, cam, cfg.storage_dir)

                client.save()  # erneuerte Tokens sichern
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - weiterlaufen, Blink-API ist launisch
                _LOGGER.exception("Fehler im Durchlauf, versuche es weiter")
                await _sleep(stop, 60)

            await _sleep(stop, TICK_SECONDS)

        _LOGGER.info("Beendet.")


async def _sleep(stop: asyncio.Event, seconds: float) -> None:
    try:
        await asyncio.wait_for(stop.wait(), timeout=seconds)
    except TimeoutError:
        pass
