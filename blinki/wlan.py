"""WLAN-Anmeldungen an der Fritzbox beobachten (TR-064).

Blink-Kameras schalten im Schlaf ihr WLAN ab. Erkennen sie Bewegung, melden sie
sich im WLAN an, noch bevor die Benachrichtigung aufs Handy kommt. Hier wird
die Liste der angemeldeten WLAN-Geräte der Fritzbox regelmäßig abgefragt und
jede An- und Abmeldung mit Uhrzeit gemeldet.

``blinki wlan-test`` schreibt nur mit (zum Ausmessen), es wird nichts aufgenommen.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import signal
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass

from .config import Config

_LOGGER = logging.getLogger(__name__)


def norm_mac(mac: str) -> str:
    return mac.strip().upper().replace("-", ":")


@dataclass
class Device:
    mac: str
    ip: str
    ssid: str


class FritzWlan:
    """Angemeldete WLAN-Geräte aller eingeschalteten Funknetze (inkl. Gastnetz)."""

    def __init__(self, address: str, user: str, password: str):
        from fritzconnection import (
            FritzConnection,  # erst hier laden (nur für diesen Modus nötig)
        )

        self.fc = FritzConnection(address=address, user=user or None, password=password, timeout=5)
        self.networks: list[tuple[str, str, bool]] = []  # (Dienst, SSID, Geräteliste per Datei)
        for n in range(1, 10):
            service = f"WLANConfiguration{n}"
            if service not in self.fc.services:
                break
            info = self.fc.call_action(service, "GetInfo")
            if not info.get("NewEnable"):
                continue
            listpath = "X_AVM-DE_GetWLANDeviceListPath" in self.fc.services[service].actions
            self.networks.append((service, str(info.get("NewSSID", "")), listpath))
        self.names: dict[str, str] = {}

    def devices(self) -> dict[str, Device]:
        found: dict[str, Device] = {}
        for service, ssid, listpath in self.networks:
            for mac, ip in self._associated(service, listpath):
                found[norm_mac(mac)] = Device(norm_mac(mac), ip, ssid)
        return found

    def _associated(self, service: str, listpath: bool) -> list[tuple[str, str]]:
        if listpath:
            # Eine Abfrage für die ganze Liste (schneller als Gerät für Gerät)
            path = self.fc.call_action(service, "X_AVM-DE_GetWLANDeviceListPath")["NewX_AVM-DE_WLANDeviceListPath"]
            resp = self.fc.session.get(f"{self.fc.address}:{self.fc.port}{path}", timeout=5)
            resp.raise_for_status()
            out = []
            for item in ET.fromstring(resp.content).iter("Item"):
                fields = {child.tag: (child.text or "").strip() for child in item}
                mac = next((v for k, v in fields.items() if k.endswith("MACAddress")), "")
                ip = next((v for k, v in fields.items() if k.endswith("IPAddress")), "")
                if mac:
                    out.append((mac, ip))
            return out
        total = self.fc.call_action(service, "GetTotalAssociations")["NewTotalAssociations"]
        out = []
        for index in range(int(total)):
            with contextlib.suppress(Exception):
                d = self.fc.call_action(service, "GetGenericAssociatedDeviceInfo", NewAssociatedDeviceIndex=index)
                out.append((d["NewAssociatedDeviceMACAddress"], d.get("NewAssociatedDeviceIPAddress", "")))
        return out

    def hostname(self, mac: str) -> str:
        """Name des Geräts im Heimnetz der Fritzbox (zwischengespeichert)."""
        if mac not in self.names:
            try:
                self.names[mac] = self.fc.call_action("Hosts1", "GetSpecificHostEntry", NewMACAddress=mac).get("NewHostName", "")
            except Exception:  # noqa: BLE001
                self.names[mac] = ""
        return self.names[mac]


def _label(wlan: FritzWlan, cameras: dict[str, str], dev: Device) -> str:
    cam = cameras.get(dev.mac)
    name = f"KAMERA {cam}" if cam else (wlan.hostname(dev.mac) or "?")
    return f"{name} [{dev.mac}, {dev.ip or 'ohne IP'}, WLAN „{dev.ssid}“]"


async def run_wlan_test(cfg: Config, interval: float) -> None:
    fb = cfg.fritzbox
    if not fb.password:
        raise SystemExit("In der Konfiguration fehlt [fritzbox] user/password (siehe README).")
    cameras = {norm_mac(k): v for k, v in fb.kameras.items()}
    try:
        wlan = await asyncio.to_thread(FritzWlan, fb.address, fb.user, fb.password)
    except Exception as err:  # noqa: BLE001
        raise SystemExit(f"Fritzbox {fb.address} nicht erreichbar oder Anmeldung falsch: {err}") from err
    if not wlan.networks:
        raise SystemExit("Die Fritzbox meldet kein eingeschaltetes WLAN (Benutzer ohne Rechte?)")
    _LOGGER.info("Beobachte: %s – alle %.1f s", ", ".join(f"„{s}“ ({svc})" for svc, s, _ in wlan.networks), interval)

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop.set)

    known: dict[str, Device] | None = None
    since: dict[str, float] = {}
    slow_warned = False
    while not stop.is_set():
        started = time.monotonic()
        try:
            now = await asyncio.to_thread(wlan.devices)
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Abfrage fehlgeschlagen: %s", err)
            await asyncio.sleep(5)
            continue
        took = time.monotonic() - started
        if took > 2 * interval and not slow_warned:
            _LOGGER.warning("Eine Abfrage dauert %.1f s – Zeiten sind entsprechend ungenau", took)
            slow_warned = True
        if known is None:
            for dev in now.values():
                _LOGGER.info("schon angemeldet: %s", await asyncio.to_thread(_label, wlan, cameras, dev))
            if cameras:
                missing = [n for m, n in cameras.items() if m not in now]
                if missing:
                    _LOGGER.info("Kameras gerade nicht im WLAN (schlafen): %s", ", ".join(missing))
            since = {m: time.monotonic() for m in now}
        else:
            for mac in now.keys() - known.keys():
                since[mac] = time.monotonic()
                _LOGGER.info(">>> ANGEMELDET:  %s", await asyncio.to_thread(_label, wlan, cameras, now[mac]))
            for mac in known.keys() - now.keys():
                dur = time.monotonic() - since.pop(mac, time.monotonic())
                _LOGGER.info("<<< abgemeldet:  %s nach %.0f s", await asyncio.to_thread(_label, wlan, cameras, known[mac]), dur)
        _LOGGER.debug("Abfrage: %d Geräte in %.2f s", len(now), took)
        known = now
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=max(0.1, interval - took))
