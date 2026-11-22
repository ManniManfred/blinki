"""Anmeldung bei Blink und Verwaltung des Login-Tokens."""

from __future__ import annotations

import json
import logging
import os
from getpass import getpass
from pathlib import Path

from aiohttp import ClientSession
from blinkpy.auth import Auth, BlinkTwoFARequiredError
from blinkpy.blinkpy import Blink

_LOGGER = logging.getLogger(__name__)


class BlinkClient:
    """Hält die Blink-Sitzung und speichert erneuerte Tokens."""

    def __init__(self, credentials_file: Path):
        self.credentials_file = credentials_file
        self.session: ClientSession | None = None
        self.blink: Blink | None = None
        self._last_saved_token: str | None = None

    async def __aenter__(self) -> "BlinkClient":
        self.session = ClientSession()
        return self

    async def __aexit__(self, *exc) -> None:
        if self.session:
            await self.session.close()

    def _load(self) -> dict:
        try:
            return json.loads(self.credentials_file.read_text())
        except FileNotFoundError:
            return {}

    def save(self) -> None:
        """Login-Daten (inkl. Token) mit Rechten 600 speichern."""
        data = self.blink.auth.login_attributes
        if data.get("token") == self._last_saved_token:
            return
        self.credentials_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.credentials_file.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            json.dump(data, fh, indent=2)
        os.replace(tmp, self.credentials_file)
        self._last_saved_token = data.get("token")
        _LOGGER.debug("Login-Daten gespeichert")

    async def login_interactive(self) -> None:
        """Erstanmeldung mit Benutzername, Passwort und 2FA-Code."""
        data = self._load()
        data["username"] = input(f"Blink E-Mail [{data.get('username', '')}]: ") or data.get("username")
        data["password"] = getpass("Blink Passwort: ")
        # Alte Tokens verwerfen, damit wirklich neu angemeldet wird.
        for key in ("token", "refresh_token", "expiration_date"):
            data.pop(key, None)

        self.blink = Blink(session=self.session, no_owls=True)
        self.blink.auth = Auth(data, no_prompt=True, session=self.session)
        try:
            ok = await self.blink.start()
        except BlinkTwoFARequiredError:
            code = input("Bestätigungscode aus SMS/E-Mail: ").strip()
            ok = await self.blink.send_2fa_code(code)
        if not ok:
            raise SystemExit("Anmeldung fehlgeschlagen.")
        self.save()
        print(f"Angemeldet. Zugangsdaten gespeichert in {self.credentials_file}")

    async def connect(self) -> Blink:
        """Mit gespeichertem Token verbinden (ohne Rückfragen)."""
        data = self._load()
        if not data.get("refresh_token"):
            raise SystemExit(
                f"Keine Zugangsdaten in {self.credentials_file}. Bitte zuerst 'blinki login' ausführen."
            )
        self.blink = Blink(session=self.session, no_owls=True)
        self.blink.auth = Auth(data, no_prompt=True, session=self.session)
        try:
            ok = await self.blink.start()
        except BlinkTwoFARequiredError:
            raise SystemExit("Blink verlangt eine neue Bestätigung. Bitte 'blinki login' erneut ausführen.")
        if not ok:
            raise SystemExit("Verbindung zu Blink fehlgeschlagen (siehe Log).")
        self.save()
        return self.blink
