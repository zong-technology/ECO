"""Exercise the real CLI and restore a separate copy of a synthetic workspace."""

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from queue import Queue
from unittest.mock import patch

import httpx
import uvicorn

from eco.__main__ import DesktopServer
from eco.api import create_app


TEST_CREDENTIAL = "synthetic-restore-test"
TEST_REPLY = "备份恢复测试回复"


class SyntheticProvider(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        if self.path != "/v1/chat/completions":
            self.send_error(404)
            return
        if self.headers.get("Authorization") != f"Bearer {TEST_CREDENTIAL}":
            self.send_error(401)
            return
        body = json.dumps({"choices": [{"message": {"content": TEST_REPLY}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


@contextmanager
def launch_eco(directory, *, background=False):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]

    environment = {**os.environ, "ECO_DATA_DIR": str(directory), "ECO_PORT": str(port)}
    with tempfile.TemporaryFile() as logs, httpx.Client(
        base_url=f"http://127.0.0.1:{port}/api",
        headers={"X-ECO-Request": "1"},
        trust_env=False,
        timeout=5,
    ) as client:
        command = [sys.executable, "-m", "eco"]
        if background:
            command.append("--background")
        process = subprocess.Popen(command, env=environment, stdout=logs, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 15
            while process.poll() is None and time.monotonic() < deadline:
                try:
                    status = client.get("/status", timeout=0.5).raise_for_status().json()
                    if Path(status["data_directory"]) == directory.resolve():
                        break
                except httpx.HTTPError:
                    pass
                time.sleep(0.05)
            else:
                raise RuntimeError(f"ECO CLI did not start for {directory.name}")
            yield client
        except Exception as error:
            # Read diagnostic output only after the child has stopped writing.
            stop(process)
            logs.seek(0)
            error.add_note(logs.read().decode(errors="replace"))
            raise
        finally:
            stop(process)


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


class CLIRecoveryTests(unittest.TestCase):
    def test_desktop_server_opens_its_own_loopback_site(self):
        with tempfile.TemporaryDirectory() as data, httpx.Client(trust_env=False, timeout=4) as client:
            server = DesktopServer(uvicorn.Config(
                create_app(Path(data)), host="127.0.0.1", port=0, log_config=None,
                loop="asyncio", http="h11", ws="none", lifespan="on", access_log=False,
            ))
            opened = Queue()
            with patch("eco.__main__.webbrowser.open", side_effect=opened.put):
                worker = threading.Thread(target=server.run, daemon=True)
                worker.start()
                try:
                    address = opened.get(timeout=10)
                    self.assertTrue(address.startswith("http://127.0.0.1:"))
                    self.assertIn("data-hologram", client.get(address).raise_for_status().text)
                finally:
                    server.should_exit = True
                    worker.join(timeout=10)
                    self.assertFalse(worker.is_alive())

    def test_desktop_uses_another_port_only_when_default_is_occupied(self):
        with tempfile.TemporaryDirectory() as temporary, socket.socket() as occupied, httpx.Client(
            trust_env=False, timeout=4,
        ) as client:
            if os.name == "nt":
                occupied.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            occupied.bind(("127.0.0.1", 0))
            occupied.listen()
            occupied_port = occupied.getsockname()[1]

            directory = Path(temporary)
            environment = {
                **os.environ, "ECO_DATA_DIR": str(directory / "data"),
                "PYTHONPATH": str(Path(__file__).resolve().parents[1]),
            }
            environment.pop("ECO_PORT", None)
            command = [
                sys.executable, "-c",
                "import sys; from eco import __main__ as cli; cli.DEFAULT_PORT = int(sys.argv.pop(1)); "
                "raise SystemExit(cli.main(open_browser=True))",
                str(occupied_port), "--no-browser",
            ]
            fixed = subprocess.run(
                command, cwd=directory, env={**environment, "ECO_PORT": str(occupied_port)},
                capture_output=True, text=True, timeout=15,
            )
            self.assertNotEqual(fixed.returncode, 0, fixed.stdout)
            self.assertNotIn("ECO: http", fixed.stdout)

            log_path = directory / "desktop.log"
            with log_path.open("wb") as logs:
                process = subprocess.Popen(
                    command, cwd=directory, env=environment, stdout=logs, stderr=subprocess.STDOUT,
                )
                try:
                    deadline = time.monotonic() + 15
                    while process.poll() is None and time.monotonic() < deadline:
                        output = log_path.read_text(encoding="utf-8", errors="replace")
                        ready = next((line for line in output.splitlines() if line.startswith("ECO: http")), "")
                        if ready:
                            break
                        time.sleep(0.05)
                    else:
                        self.fail(log_path.read_text(encoding="utf-8", errors="replace"))
                    address = ready.split()[1]
                    self.assertNotEqual(address, f"http://127.0.0.1:{occupied_port}/")
                    self.assertTrue(address.startswith("http://127.0.0.1:"))
                    status = client.get(address + "api/status", headers={"X-ECO-Request": "1"}).raise_for_status().json()
                    self.assertEqual(Path(status["data_directory"]), (directory / "data").resolve())

                    occupied.settimeout(3)
                    with socket.create_connection(("127.0.0.1", occupied_port), timeout=3):
                        connection, _ = occupied.accept()
                        connection.close()
                finally:
                    stop(process)

    def test_background_cli_logs_and_guards_the_data_directory(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            with launch_eco(directory, background=True) as client:
                duplicate = subprocess.run(
                    [sys.executable, "-m", "eco"],
                    env={**os.environ, "ECO_DATA_DIR": str(directory), "ECO_PORT": "0"},
                    capture_output=True, text=True, timeout=15,
                )
                self.assertEqual(duplicate.returncode, 3, duplicate.stderr)
                self.assertIn("already running", duplicate.stderr)
                self.assertEqual(client.get("/status").raise_for_status().json()["status"], "ready")

            log = (directory / "eco-background.log").read_text(encoding="utf-8")
            self.assertIn("Uvicorn running on http://127.0.0.1:", log)
            self.assertNotIn("GET /api/status", log)
            with launch_eco(directory) as client:
                self.assertEqual(client.get("/status").raise_for_status().json()["status"], "ready")

    def test_restart_and_restore_local_data_and_credentials(self):
        with tempfile.TemporaryDirectory() as temporary, ThreadingHTTPServer(
            ("127.0.0.1", 0), SyntheticProvider,
        ) as upstream:
            thread = threading.Thread(target=upstream.serve_forever, daemon=True)
            thread.start()
            try:
                original = Path(temporary) / "original"
                with launch_eco(original) as client:
                    provider_id = client.post("/providers", json={
                        "name": "Synthetic restore provider", "model": "test-model",
                        "base_url": f"http://127.0.0.1:{upstream.server_port}/v1",
                        "api_key": TEST_CREDENTIAL, "stream": False, "authorized": True,
                    }).raise_for_status().json()["id"]
                    conversation_id = client.post("/conversations").raise_for_status().json()["id"]
                    memory_id = client.post("/memories", json={
                        "kind": "fact", "content": "我的测试颜色是青色",
                    }).raise_for_status().json()["memory"]["id"]
                    task_id = client.post("/tasks", json={
                        "title": "检查备份", "due_on": "2032-05-01",
                    }).raise_for_status().json()["id"]
                    reminder_id = client.post("/tasks", json={
                        "title": "跨重启提醒", "remind_at": "2001-01-01T09:00:00Z",
                    }).raise_for_status().json()["id"]
                    recurring = client.post("/tasks", json={
                        "title": "跨重启周期提醒", "remind_at": "2001-01-01T01:00:00Z",
                        "reminder_repeat": "weekly", "reminder_timezone": "Asia/Shanghai",
                    }).raise_for_status().json()
                    recurring_path = f"/tasks/{recurring['id']}/reminder"
                    paused = client.patch(recurring_path, json={"action": "pause"}).raise_for_status().json()
                    client.put("/tasks/reminders", json={
                        "enabled": True, "quiet_enabled": True,
                        "quiet_start": "22:00", "quiet_end": "07:00",
                    }).raise_for_status()
                    task = client.patch(f"/tasks/{task_id}/status", json={
                        "completed": True,
                    }).raise_for_status().json()
                    client.put("/personality", json={"name": "备份测试"}).raise_for_status()
                    messages = f"/conversations/{conversation_id}/messages"
                    response = client.post(f"/conversations/{conversation_id}/chat", json={"text": "测试数据"})
                    events = [json.loads(line) for line in response.raise_for_status().text.splitlines()]
                    self.assertEqual(events[-1]["status"], "complete")

                with launch_eco(original) as client:
                    self.assertEqual(client.get(messages).raise_for_status().json()["items"][-1]["content"], TEST_REPLY)
                    self.assertEqual(client.get("/memories").raise_for_status().json()["items"][0]["id"], memory_id)
                    tasks = client.get("/tasks").raise_for_status().json()["items"]
                    self.assertEqual(next(item for item in tasks if item["id"] == task_id), task)
                    self.assertEqual(next(item for item in tasks if item["id"] == recurring["id"]), paused)
                    reminders = client.get("/tasks/reminders").raise_for_status().json()["items"]
                    self.assertEqual([item["id"] for item in reminders], [reminder_id])
                    quiet_hours = client.get("/tasks/reminders").raise_for_status().json()
                    self.assertEqual((quiet_hours["quiet_enabled"], quiet_hours["quiet_start"],
                                      quiet_hours["quiet_end"]), (True, "22:00:00", "07:00:00"))
                    client.post(f"/tasks/{reminder_id}/reminder/ack").raise_for_status()

                backup = Path(temporary) / "backup"
                shutil.copytree(original, backup)

                with launch_eco(original) as client:
                    self.assertEqual(client.get("/tasks/reminders").raise_for_status().json()["items"], [])
                    cancelled = client.patch(recurring_path, json={"action": "cancel"}).raise_for_status().json()
                    self.assertIsNone(cancelled["reminder_repeat"])
                    client.delete(f"/memories/{memory_id}").raise_for_status()
                    client.delete(f"/tasks/{task_id}").raise_for_status()

                restored = Path(temporary) / "restored"
                shutil.copytree(backup, restored)
                with launch_eco(restored) as client:
                    self.assertEqual(client.get(messages).raise_for_status().json()["items"][-1]["content"], TEST_REPLY)
                    self.assertEqual(client.get("/memories").raise_for_status().json()["items"][0]["id"], memory_id)
                    restored_tasks = client.get("/tasks").raise_for_status().json()["items"]
                    self.assertEqual(next(item for item in restored_tasks if item["id"] == task_id), task)
                    self.assertEqual(next(item for item in restored_tasks if item["id"] == recurring["id"]), paused)
                    restored_reminder = next(item for item in restored_tasks if item["id"] == reminder_id)
                    self.assertIsNotNone(restored_reminder["reminded_at"])
                    restored_settings = client.get("/tasks/reminders").raise_for_status().json()
                    self.assertEqual(restored_settings["items"], [])
                    self.assertTrue(restored_settings["quiet_enabled"])
                    self.assertEqual(client.get("/personality").raise_for_status().json()["name"], "备份测试")
                    providers = client.get("/providers").raise_for_status()
                    self.assertEqual(providers.json()["default_id"], provider_id)
                    self.assertNotIn(TEST_CREDENTIAL, providers.text)
                    self.assertTrue(client.post(f"/providers/{provider_id}/test").raise_for_status().json()["ok"])
            finally:
                upstream.shutdown()
                thread.join(timeout=5)
