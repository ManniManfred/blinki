"""Kommandozeile: blinki login | list | snapshot | record | run | helfer | wlan-test | cleanup"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
from pathlib import Path

from .client import BlinkClient
from .config import load_config
from .daemon import run_daemon
from .helfer import run_helfer
from .wlan import run_wlan_test
from .recorder import cleanup, record_liveview, select_cameras, take_snapshot

DEFAULT_CONFIG = os.environ.get("BLINKI_CONFIG", "/etc/blinki/config.toml")


async def _login(cfg) -> None:
    async with BlinkClient(cfg.credentials_file) as client:
        await client.login_interactive()
        for cam in client.blink.cameras.values():
            print(f"  Kamera gefunden: {cam.name}")


async def _list(cfg) -> None:
    async with BlinkClient(cfg.credentials_file) as client:
        blink = await client.connect()
        for name, sync in blink.sync.items():
            print(f"Sync-Modul: {name}  (scharf: {sync.arm})")
        for cam in blink.cameras.values():
            print(f"  {cam.name:20} Typ: {cam.product_type}  Akku: {cam.battery}  "
                  f"Temperatur: {cam.temperature_c} °C  WLAN: {cam.wifi_strength}")


async def _snapshot(cfg, names) -> None:
    async with BlinkClient(cfg.credentials_file) as client:
        blink = await client.connect()
        for cam in select_cameras(blink, names or cfg.cameras):
            await take_snapshot(blink, cam, cfg.storage_dir)
        client.save()


async def _record(cfg, names, seconds) -> None:
    async with BlinkClient(cfg.credentials_file) as client:
        blink = await client.connect()
        for cam in select_cameras(blink, names or cfg.cameras):
            await record_liveview(cam, cfg.storage_dir, seconds or cfg.liveview.duration_seconds)
        client.save()


def main() -> None:
    parser = argparse.ArgumentParser(prog="blinki", description=__doc__)
    parser.add_argument("-c", "--config", default=DEFAULT_CONFIG, help=f"Konfigurationsdatei (Standard: {DEFAULT_CONFIG})")
    parser.add_argument("-v", "--verbose", action="store_true", help="ausführliches Log")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("login", help="bei Blink anmelden (einmalig, mit 2FA-Code)")
    sub.add_parser("list", help="Kameras und Status anzeigen")
    p = sub.add_parser("snapshot", help="sofort ein Foto machen")
    p.add_argument("camera", nargs="*", help="Kameraname(n), Standard: alle")
    p = sub.add_parser("record", help="sofort Live-Ansicht aufnehmen (experimentell)")
    p.add_argument("camera", nargs="*", help="Kameraname(n), Standard: alle")
    p.add_argument("-s", "--seconds", type=int, help="Länge in Sekunden")
    sub.add_parser("run", help="Dauerbetrieb (für systemd)")
    sub.add_parser("helfer", help="Kamera-Helfer für Büro (Aufträge abholen, aufnehmen, hochladen)")
    p = sub.add_parser("wlan-test", help="WLAN-Anmeldungen an der Fritzbox mitschreiben (Test, nimmt nichts auf)")
    p.add_argument("-i", "--interval", type=float, default=1.0, help="Abfrage alle … Sekunden (Standard 1)")
    sub.add_parser("cleanup", help="alte Dateien löschen")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    if not args.verbose:
        logging.getLogger("blinkpy").setLevel(logging.WARNING)

    cfg = load_config(Path(args.config))

    if args.cmd == "login":
        asyncio.run(_login(cfg))
    elif args.cmd == "list":
        asyncio.run(_list(cfg))
    elif args.cmd == "snapshot":
        asyncio.run(_snapshot(cfg, args.camera))
    elif args.cmd == "record":
        asyncio.run(_record(cfg, args.camera, args.seconds))
    elif args.cmd == "run":
        asyncio.run(run_daemon(cfg))
    elif args.cmd == "helfer":
        asyncio.run(run_helfer(cfg))
    elif args.cmd == "wlan-test":
        asyncio.run(run_wlan_test(cfg, max(0.3, args.interval)))
    elif args.cmd == "cleanup":
        cleanup(cfg.storage_dir, cfg.retention_days)


if __name__ == "__main__":
    main()
