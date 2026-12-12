"""Display bench only. No physical devices or live providers."""
import shutil
import tempfile
import unittest
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from eco.api import create_app
from eco.settings import ChatInput
from firmware.simulator import LABELS, preview, runtime_state, simulator
from tests.test_eco import provider


class DisplayTests(unittest.TestCase):
    def test_display_is_local_read_only_and_contains_no_identifiers(self):
        path = "/api/device/v1/display"
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(directory)
            with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 9876)) as client:
                self.assertEqual(client.get(path).status_code, 403)
                client.headers["X-ECO-Request"] = "1"
                self.assertEqual(client.get(path, headers={"origin": "https://other.example"}).status_code, 403)
                self.assertEqual(client.post(path).status_code, 405)
                self.assertEqual(client.get(path).json(), {"version": 1, "state": "idle"})
                client.post("/api/providers", json=provider()).raise_for_status()
                conversation = client.post("/api/conversations").json()["id"]
                core = app.state.core
                core.prepare(conversation, ChatInput(text="synthetic only"))
                self.assertEqual(client.get(path).json(), {"version": 1, "state": "thinking"})
                core.active.discard(conversation)
                self.assertEqual(runtime_state(client), "idle")

    def test_untrusted_or_unavailable_runtime_falls_back_to_offline(self):
        for reply in (httpx.Response(302), httpx.Response(500), httpx.Response(200, text="bad"),
                      httpx.Response(200, json={"version": True, "state": "idle"}),
                      httpx.Response(200, json={"version": 2, "state": "idle"}),
                      httpx.Response(200, json={"version": 1, "state": "idle\nE1 2 vision"}),
                      httpx.Response(200, json=[])):
            with httpx.Client(base_url="http://127.0.0.1", transport=httpx.MockTransport(lambda req: reply)) as client:
                self.assertEqual(runtime_state(client), "offline")


@unittest.skipUnless(shutil.which("g++"), "native display tests require g++ (mandatory on Linux CI)")
class FirmwareTests(unittest.TestCase):
    def test_states_and_bounded_animation(self):
        self.assertEqual(len(LABELS), 14)
        with simulator() as tick:
            for seq, state in enumerate(LABELS, start=1):
                frames = set()
                for step in range(24):
                    line = f"E1 {seq} {state}" if step == 0 else None
                    ok, actual, frame = tick(seq*2400 + step*100, line)
                    self.assertEqual((ok, actual), (step == 0, state))
                    x, y, left, right = frame
                    self.assertLessEqual(abs(x), 8)
                    self.assertLessEqual(abs(y), 7)
                    self.assertTrue(0 < left <= 36 and 0 < right <= 36)
                    frames.add(tuple(frame))
                if state in ("idle", "thinking", "listening", "speaking"):
                    self.assertGreater(len(frames), 1)

    def test_bad_records_neither_change_state_nor_extend_lease(self):
        with simulator() as tick:
            self.assertEqual(tick(0)[1], "boot")
            self.assertEqual(tick(10, "E1 2 idle")[:2], (True, "idle"))
            for record in ("E1 2 speaking", "E1 1 thinking", "E1 0 boot", "E1 03 sleep",
                           "E1 4294967296 offline", "E1 4294967299 idle", "E1 3 motor",
                           "E1 3 vision\x00", "E1 3 sleep\r", "E1 3 idle ", "E2 3 fault",
                           "E1 3 fault"+"x"*300+"E1 3 listening", "E1 3", ""):
                self.assertEqual(tick(3009, record)[:2], (False, "idle"))
            self.assertEqual(tick(3010)[1], "offline")
            self.assertEqual(tick(3011, "E1 2 speaking")[:2], (False, "offline"))
            self.assertEqual(tick(3012, "E1 3 listening")[:2], (True, "listening"))

    def test_millis_rollover_and_max_sequence(self):
        with simulator() as tick:
            self.assertTrue(tick(2**32-1000, "E1 4294967295 idle")[0])
            self.assertEqual(tick(1999)[1], "idle")
            self.assertEqual(tick(2000, "E1 1 speaking")[:2], (False, "offline"))

    def test_preview_is_self_contained(self):
        with tempfile.TemporaryDirectory() as directory, simulator() as tick:
            output = Path(directory) / "eyes.html"
            preview(tick, output)
            html = output.read_text(encoding="utf-8")
            self.assertNotIn("/*FRAMES*/", html)
            self.assertNotIn("https:", html)
            for state in LABELS:
                self.assertIn(f'"{state}"', html)
