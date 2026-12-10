"""Konfiguration laden."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class SnapshotConfig:
    enabled: bool = True
    interval_minutes: float = 10
    only_when_armed: bool = False


@dataclass
class LiveviewConfig:
    enabled: bool = True
    duration_seconds: int = 30
    on_motion: bool = True
    motion_poll_seconds: int = 60
    interval_minutes: float = 0


@dataclass
class BueroConfig:
    """Verbindung zu Büro für den Helfer-Modus (blinki helfer)."""
    url: str = ""
    key: str = ""


@dataclass
class FritzboxConfig:
    """Zugang zur Fritzbox (TR-064), um WLAN-Anmeldungen der Kameras zu sehen."""
    address: str = "fritz.box"
    user: str = ""
    password: str = ""
    # MAC-Adresse -> Kameraname, z. B. "AA:BB:CC:DD:EE:FF" = "Garten"
    kameras: dict[str, str] = field(default_factory=dict)


@dataclass
class Config:
    storage_dir: Path = Path("/srv/blinki")
    credentials_file: Path = Path("/etc/blinki/credentials.json")
    retention_days: int = 14
    cameras: list[str] = field(default_factory=list)
    snapshot: SnapshotConfig = field(default_factory=SnapshotConfig)
    liveview: LiveviewConfig = field(default_factory=LiveviewConfig)
    buero: BueroConfig = field(default_factory=BueroConfig)
    fritzbox: FritzboxConfig = field(default_factory=FritzboxConfig)


def load_config(path: Path) -> Config:
    with open(path, "rb") as fh:
        raw = tomllib.load(fh)

    cfg = Config(
        storage_dir=Path(raw.get("storage_dir", Config.storage_dir)),
        credentials_file=Path(raw.get("credentials_file", Config.credentials_file)),
        retention_days=int(raw.get("retention_days", 14)),
        cameras=list(raw.get("cameras", [])),
        snapshot=SnapshotConfig(**raw.get("snapshot", {})),
        liveview=LiveviewConfig(**raw.get("liveview", {})),
        buero=BueroConfig(**raw.get("buero", {})),
        fritzbox=FritzboxConfig(**raw.get("fritzbox", {})),
    )

    if cfg.snapshot.enabled and cfg.snapshot.interval_minutes < 1:
        raise ValueError("snapshot.interval_minutes muss mindestens 1 sein")
    if cfg.liveview.motion_poll_seconds < 30:
        raise ValueError("liveview.motion_poll_seconds muss mindestens 30 sein")
    if not 5 <= cfg.liveview.duration_seconds <= 300:
        raise ValueError("liveview.duration_seconds muss zwischen 5 und 300 liegen")
    return cfg
