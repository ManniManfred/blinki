"""Kameraliste des Helfers: ``python -m unittest discover tests``"""

import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from blinkpy import api
from blinkpy.blinkpy import Blink

from blinki import helfer
from blinki.config import BueroConfig, Config


class Stop(Exception):
    """Beendet die Endlosschleife"""


class CameraList(unittest.IsolatedAsyncioTestCase):
    """blinkpy läuft echt, nur die Antworten von Blink und Büro sind nachgestellt."""

    def setUp(self):
        self.sync_ok = True
        self.sent = []
        self.now = 5.0  # Pi gerade erst gestartet
        self.delay = 25.0

        async def syncmodule(blink, network):
            return {"syncmodule": {"id": 1, "serial": "S", "status": "online", "network_id": 7}} if self.sync_ok else {"message": "offline"}

        answers = {
            "request_networks": AsyncMock(return_value={"summary": {"7": {"name": "Haus", "onboarded": True}}}),
            "request_camera_usage": AsyncMock(return_value={"networks": [{"network_id": 7, "cameras": [{"name": "Garten", "id": 3}]}]}),
            "request_syncmodule": syncmodule,
            "request_network_update": AsyncMock(return_value={"network": {"sync_module_error": False}}),
            "request_camera_info": AsyncMock(return_value={"camera": [{"name": "Garten", "id": 3, "camera_id": 3, "network_id": 7, "serial": "K"}]}),
        }
        for name, f in answers.items():
            p = patch.object(api, name, f)
            p.start()
            self.addCleanup(p.stop)
        for target, f in (("blinkpy.camera.BlinkCamera.update", self.camera_update), ("blinki.helfer.time.monotonic", lambda: self.now)):
            p = patch(target, f)
            p.start()
            self.addCleanup(p.stop)

    @staticmethod
    async def camera_update(cam, config, **_):
        cam.name, cam.camera_id, cam.network_id, cam.serial = config["name"], config["id"], config["network_id"], config["serial"]

    async def helper(self, only=()):
        client = MagicMock()
        client.blink = Blink(session=MagicMock(), no_owls=True)
        await client.blink.setup_post_verify()
        client.blink.refresh = AsyncMock()
        return helfer.Helfer(Config(cameras=list(only), buero=BueroConfig(url="https://b", key="k")), client, MagicMock())

    async def polls(self, h, count, before=lambda i: None):
        """``count`` Abfragen bei Büro, jede dauert ``delay`` Sekunden"""
        self.sent = []

        def post(url, json, **_):
            if len(self.sent) == count:
                raise Stop
            self.sent.append(json.get("cameras"))
            self.now += self.delay
            before(len(self.sent))
            resp = MagicMock(status=200)
            resp.json = AsyncMock(return_value={"jobs": []})
            ctx = MagicMock()
            ctx.__aenter__ = AsyncMock(return_value=resp)
            ctx.__aexit__ = AsyncMock(return_value=False)
            return ctx

        h.http.post = post
        with self.assertRaises(Stop):
            await h.poll_loop()
        return [None if c is None else [x["name"] for x in c] for c in self.sent]

    async def test_reports_at_once_and_every_ten_minutes(self):
        h = await self.helper()
        got = await self.polls(h, 26)
        self.assertEqual(got[0], ["Garten"])
        self.assertEqual([i for i, c in enumerate(got) if c], [0, 25])
        h.blink.refresh.assert_awaited_once()

    async def test_recovers_when_blink_fails_at_start(self):
        self.sync_ok = False
        h = await self.helper()
        self.assertEqual(len(h.blink.cameras), 0)

        def before(i):
            self.sync_ok = i >= 4

        got = await self.polls(h, 12, before)
        # Solange nichts melden, damit Büro die alte Liste behält
        self.assertNotIn([], got)
        self.assertIn(["Garten"], got)
        self.assertEqual(got.count(["Garten"]), 1)

    async def test_job_loads_missing_cameras(self):
        self.sync_ok = False
        h = await self.helper()
        with self.assertRaisesRegex(RuntimeError, "gibt es im Blink-Konto nicht"):
            await h.run_job({"id": 1, "camera": "Garten", "seconds": 5})
        self.sync_ok = True
        with patch("blinkpy.camera.BlinkCamera.init_livestream", AsyncMock(side_effect=OSError("Test"))):
            with self.assertRaisesRegex(RuntimeError, "Live-Ansicht"):
                await h.run_job({"id": 1, "camera": "Garten", "seconds": 5})

    async def test_filter_without_match_warns(self):
        h = await self.helper(only=["garten"])
        with self.assertLogs("blinki.helfer", "WARNING") as log:
            self.assertEqual(await h.load_cameras(), [])
        self.assertIn("Vorhanden: Garten", log.output[0])


if __name__ == "__main__":
    unittest.main()
