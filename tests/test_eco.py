import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from threading import Event
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient
from pydantic import ValidationError

from eco.api import create_app
from eco.context import build_context, estimate
from eco.integrations import Call, DeskBoxAdapter, TaskEvent, TaskRequest, TaskSnapshot
from eco.settings import Personality

TASK_PERMISSION = "/api/tools/task-proposals/permission"


def provider(**changes):
    return {
        "name": "模拟模型", "base_url": "https://model.example/v1", "model": "test-model",
        "api_key": "synthetic-test-credential", "authorized": True, **changes,
    }


class AppTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.requests = []
        self.mode = "ok"
        self.tool_calls = None
        self.transport = httpx.MockTransport(self.upstream)
        self.client = self.new_client()

    def new_client(self):
        return TestClient(
            create_app(self.directory.name, self.transport),
            base_url="http://127.0.0.1", headers={"X-ECO-Request": "1"}, client=("127.0.0.1", 40000),
        )

    def upstream(self, request):
        self.requests.append((request, json.loads(request.content)))
        payload = self.requests[-1][1]
        if self.mode == "fail":
            return httpx.Response(401, json={"error": "synthetic-test-credential should never be echoed"})
        if self.mode == "redirect":
            return httpx.Response(302, headers={"location": "https://other.example"})
        if self.mode == "timeout":
            raise httpx.ReadTimeout("secret response", request=request)
        if self.mode == "reject-tools" and payload.get("tools"):
            return httpx.Response(400)
        if self.tool_calls is not None:
            if not payload["stream"]:
                return httpx.Response(200, json={"choices": [{
                    "message": {"content": None, "tool_calls": self.tool_calls}, "finish_reason": "tool_calls",
                }]})
            frames = [{"choices": [{"delta": {"content": "供应商文本声称已创建。"}}]}]
            for index, call in enumerate(self.tool_calls):
                function = call["function"]
                arguments = function["arguments"]
                first = {"index": index, "type": "function", "function": {
                    "name": function["name"], "arguments": arguments[:12],
                }}
                rest = {"index": index, "function": {"arguments": arguments[12:]}}
                frames.extend({"choices": [{"delta": {"tool_calls": [part]}}]} for part in (first, rest))
            frames.append({"choices": [{"delta": {}, "finish_reason": "length" if self.mode == "length" else "tool_calls"}]})
            stream = "".join("data: " + json.dumps(frame) + "\r\n\r\n" for frame in frames)
            return httpx.Response(200, text=stream + ("" if self.mode == "incomplete" else "data: [DONE]\r\n\r\n"))
        if payload["stream"]:
            if self.mode == "reject-usage" and "stream_options" in payload:
                return httpx.Response(400)
            frames = [
                {"choices": [{"delta": {"content": "你好"}}]},
                {"choices": [{"delta": {"content": "，ECO"}}]},
            ]
            if self.mode not in {"reject-usage", "incomplete"}:
                frames.append({"choices": [], "usage": {"prompt_tokens": 41, "completion_tokens": 6}})
            stream = "".join("data: " + json.dumps(frame) + "\r\n\r\n" for frame in frames)
            return httpx.Response(200, text=stream + ("" if self.mode == "incomplete" else "data: [DONE]\r\n\r\n"))
        return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})

    def configure(self, **changes):
        response = self.client.post("/api/providers", json=provider(**changes))
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["id"]

    def conversation(self):
        return self.client.post("/api/conversations").json()["id"]

    def turn(self, conversation, **payload):
        response = self.client.post(f"/api/conversations/{conversation}/chat", json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        return [json.loads(line) for line in response.text.splitlines()]

    def task_call(self, details, *, name="create_local_task"):
        return {"id": "synthetic-call", "type": "function", "function": {
            "name": name, "arguments": json.dumps(details, ensure_ascii=False),
        }}

    def tool_proposal(self, conversation):
        history = self.client.get(f"/api/conversations/{conversation}/messages").raise_for_status().json()["items"]
        return history[-1]["task_proposal"]

    def set_task_permission(self, enabled, client=None):
        return (client or self.client).put(TASK_PERMISSION, json={"enabled": enabled}).raise_for_status().json()

    def test_task_tool_permission_defaults_off_without_sending_a_model_request(self):
        self.configure()
        chat = f"/api/conversations/{self.conversation()}/chat"
        self.assertEqual(self.client.get(TASK_PERMISSION).json(), {"enabled": False, "pending_count": 0})
        self.assertEqual(self.client.post(chat, json={"text": "请提议一条待办", "propose_task": True}).status_code, 403)
        self.assertEqual(self.requests, [])
        for body in ({"enabled": "true"}, {"enabled": 1}, {"enabled": True, "extra": 1}, {}):
            self.assertEqual(self.client.put(TASK_PERMISSION, json=body).status_code, 422)
        self.assertEqual(self.client.put(TASK_PERMISSION, json={"enabled": True}, headers={
            "Origin": "https://other.example",
        }).status_code, 403)
        self.assertEqual(self.client.put(TASK_PERMISSION, json={"enabled": True}, headers={
            "X-ECO-Request": "",
        }).status_code, 403)
        self.assertEqual(self.client.get(TASK_PERMISSION).json(), {"enabled": False, "pending_count": 0})
        response = self.client.post(chat, json={"text": "继续普通对话"}).raise_for_status()
        self.assertEqual(json.loads(response.text.splitlines()[-1])["status"], "complete")
        self.assertNotIn("tools", self.requests[-1][1])
        self.assertEqual(self.set_task_permission(True), {"enabled": True, "pending_count": 0, "revoked_count": 0})
        with self.new_client() as reopened:
            self.assertEqual(reopened.get(TASK_PERMISSION).json(), {"enabled": True, "pending_count": 0})

    def test_voice_turn_uses_chat_without_tool_or_memory_side_effects(self):
        self.configure()
        self.set_task_permission(True)
        conversation = self.conversation()
        spoken = "请记住：我偏好喝乌龙茶"
        events = self.turn(conversation, text=spoken, voice_turn=True)
        self.assertEqual(events[-1]["status"], "complete")
        self.assertEqual(self.requests[-1][1]["messages"][-1]["content"], spoken)
        self.assertNotIn("tools", self.requests[-1][1])
        self.assertFalse(any(event["type"].startswith("memory_") for event in events))
        self.assertEqual(self.client.get("/api/memories").json()["items"], [])
        history = self.client.get(f"/api/conversations/{conversation}/messages").json()["items"]
        self.assertEqual(history[0]["content"], spoken)
        self.assertEqual(self.client.get(TASK_PERMISSION).json()["pending_count"], 0)

        chat = f"/api/conversations/{conversation}/chat"
        cases = (
            ({"text": "提议待办", "voice_turn": True, "propose_task": True}, 422),
            ({"retry_id": history[0]["id"], "voice_turn": True}, 422),
            ({"text": spoken, "voice_turn": "true"}, 422),
            ({"text": "我的手机号是 13800000000", "voice_turn": True}, 400),
        )
        for payload, expected in cases:
            with self.subTest(expected=expected):
                response = self.client.post(chat, json=payload)
                self.assertEqual(response.status_code, expected)
                self.assertNotIn("13800000000", response.text)
        self.assertEqual(len(self.requests), 1)

        events = self.turn(conversation, text=spoken)
        self.assertTrue(any(event["type"] == "memory_saved" for event in events))
        self.assertEqual(len(self.client.get("/api/memories").json()["items"]), 1)

    def test_disabling_task_tool_revokes_pending_proposals_and_preserves_decisions(self):
        self.configure()
        self.set_task_permission(True)

        def propose(title):
            conversation = self.conversation()
            self.tool_calls = [self.task_call({"title": title, "notes": "仅供本地审核的备注"})]
            self.turn(conversation, text="请提议一条待办", propose_task=True)
            proposal = self.tool_proposal(conversation)
            self.assertIs(proposal["revoked"], False)
            return conversation, f"/api/conversations/{conversation}/task-proposals/{proposal['id']}"

        _, approve_path = propose("已确认保留")
        approved = self.client.put(approve_path, json={"action": "approve"}).raise_for_status().json()
        _, reject_path = propose("用户主动拒绝")
        rejected = self.client.put(reject_path, json={"action": "reject"}).raise_for_status().json()
        pending = [propose("待撤销的提议"), propose("另一个会话的待撤销提议")]
        self.assertEqual(self.client.get(TASK_PERMISSION).json(), {"enabled": True, "pending_count": 2})
        self.assertEqual(self.set_task_permission(False), {"enabled": False, "pending_count": 0, "revoked_count": 2})
        self.assertEqual(self.set_task_permission(False), {"enabled": False, "pending_count": 0, "revoked_count": 0})
        for conversation, _ in pending:
            proposal = self.tool_proposal(conversation)
            self.assertEqual(proposal["status"], "cancelled")
            self.assertIs(proposal["revoked"], True)
            self.assertIsNone(proposal["task_id"])
            self.assertIsNotNone(proposal["decided_at"])

        with self.new_client() as reopened:
            self.assertEqual(reopened.get(TASK_PERMISSION).json(), {"enabled": False, "pending_count": 0})
            self.set_task_permission(True, reopened)
            for conversation, path in pending:
                response = reopened.put(path, json={"action": "approve"})
                self.assertEqual(response.status_code, 409)
                self.assertEqual(response.json()["proposal"], self.tool_proposal(conversation))
            self.assertEqual(reopened.put(approve_path, json={"action": "approve"}).json(), approved)
            self.assertEqual(reopened.put(reject_path, json={"action": "reject"}).json(), rejected)
            tasks = reopened.get("/api/tasks").json()["items"]
            self.assertEqual([task["id"] for task in tasks], [approved["task_id"]])
            audit = reopened.get("/api/status").json()["audit"]
            events = [item["event"] for item in audit]
            self.assertEqual(events.count("tool.task_permission_enabled"), 2)
            self.assertEqual(events.count("tool.task_permission_disabled"), 1)
            self.assertEqual(events.count("tool.task_proposals_revoked"), 1)
            self.assertNotIn("仅供本地审核的备注", str(audit))
            self.assertNotIn("待撤销的提议", str(audit))

    def test_response_in_flight_cannot_create_proposal_after_permission_is_reenabled(self):
        self.configure()
        self.set_task_permission(True)
        conversation = self.conversation()
        self.tool_calls = [self.task_call({"title": "跨越两次授权的旧回复"})]
        request_started, response_released = Event(), Event()

        def delayed_upstream(request):
            request_started.set()
            if not response_released.wait(timeout=10):
                raise RuntimeError("测试没有及时释放模拟供应商")
            return self.upstream(request)

        with patch.object(self.transport, "handler", delayed_upstream), ThreadPoolExecutor(max_workers=1) as pool:
            turn = pool.submit(self.turn, conversation, text="请提议一条待办", propose_task=True)
            try:
                self.assertTrue(request_started.wait(timeout=10), "请求没有到达模拟供应商")
                with self.new_client() as settings_client:
                    self.set_task_permission(False, settings_client)
                    self.set_task_permission(True, settings_client)
            finally:
                response_released.set()
            events = turn.result(timeout=10)

        self.assertEqual(events[-1]["status"], "failed")
        self.assertFalse(any(event["type"] == "task_proposed" for event in events))
        history = self.client.get(f"/api/conversations/{conversation}/messages").json()["items"]
        self.assertFalse(any("task_proposal" in message for message in history))
        self.assertEqual(self.client.get(TASK_PERMISSION).json(), {"enabled": True, "pending_count": 0})
        self.turn(conversation, text="重新提议一条待办", propose_task=True)
        self.assertEqual(self.tool_proposal(conversation)["status"], "awaiting_approval")

    def test_legacy_pending_proposal_can_be_revoked_with_permission_already_off(self):
        conversation = self.conversation()
        store = self.client.app.state.core.store
        message_id = store.append_message(conversation, "assistant", "", "complete")
        proposal_id = uuid4().hex
        with store.connect() as connection:
            connection.execute("DROP TABLE task_proposals")
            connection.execute("""CREATE TABLE task_proposals (
                id TEXT PRIMARY KEY, message_id INTEGER NOT NULL UNIQUE REFERENCES messages(id),
                details TEXT NOT NULL, status TEXT NOT NULL, task_id TEXT, decided_at TEXT
            )""")
            connection.execute(
                "INSERT INTO task_proposals (id, message_id, details, status) VALUES (?, ?, ?, 'awaiting_approval')",
                (proposal_id, message_id, json.dumps({"title": "旧版本待审批", "notes": "", "due_on": None, "remind_at": None})),
            )
        path = f"/api/conversations/{conversation}/task-proposals/{proposal_id}"
        with self.new_client() as reopened:
            self.assertEqual(reopened.get(TASK_PERMISSION).json(), {"enabled": False, "pending_count": 1})
            self.assertEqual(reopened.put(path, json={"action": "approve"}).status_code, 403)
            self.assertEqual(self.set_task_permission(False, reopened), {"enabled": False, "pending_count": 0, "revoked_count": 1})
            self.set_task_permission(True, reopened)
            response = reopened.put(path, json={"action": "approve"})
            self.assertEqual(response.status_code, 409)
            self.assertIs(response.json()["proposal"]["revoked"], True)
            self.assertEqual(reopened.get("/api/tasks").json()["items"], [])

    def test_streaming_task_proposal_respects_opt_in_and_approval(self):
        self.configure()
        self.set_task_permission(True)
        conversation = self.conversation()
        chat = f"/api/conversations/{conversation}/chat"
        self.tool_calls = [self.task_call({
            "title": "整理阅读笔记", "notes": "仅保存在提议中的备注",
            "due_on": "2035-03-04", "remind_at": "2035-03-03T09:15:00+08:00",
        })]
        regular = self.turn(conversation, text="普通聊天")
        self.assertNotIn("tools", self.requests[-1][1])
        self.assertFalse(any(event["type"] == "task_proposed" for event in regular))

        enabled = self.turn(conversation, text="请提议一条待办", propose_task=True)
        provider_request = self.requests[-1][1]
        self.assertEqual(provider_request["tool_choice"], "auto")
        self.assertEqual([tool["function"]["name"] for tool in provider_request["tools"]], ["create_local_task"])
        self.assertEqual(enabled[-1]["status"], "complete")
        self.assertNotIn("供应商文本", str(enabled))
        proposal = self.tool_proposal(conversation)
        self.assertEqual(enabled[-2]["proposal_id"], proposal["id"])
        self.assertEqual(proposal["status"], "awaiting_approval")
        self.assertEqual(proposal["details"]["remind_at"], "2035-03-03T01:15:00Z")
        self.assertEqual(self.client.get("/api/tasks").json()["items"], [])
        self.assertEqual(self.client.post(chat, json={
            "retry_id": enabled[0]["user_id"], "propose_task": True,
        }).status_code, 422)

        with self.new_client() as reopened:
            base = f"/api/conversations/{conversation}"
            self.assertEqual(reopened.get(base + "/messages").json()["items"][-1]["task_proposal"], proposal)
            decision = base + "/task-proposals/" + proposal["id"]
            other = f"/api/conversations/{self.conversation()}/task-proposals/{proposal['id']}"
            self.assertEqual(reopened.put(other, json={"action": "approve"}).status_code, 404)
            self.assertEqual(reopened.put(decision, json={"action": "approve"}, headers={
                "Origin": "https://other.example",
            }).status_code, 403)
            self.assertEqual(reopened.put(decision, json={"action": "approve", "title": "替换标题"}).status_code, 422)

            # Two concurrent decisions use separate SQLite transactions.
            store = reopened.app.state.core.store
            with ThreadPoolExecutor(max_workers=2) as pool:
                attempts = [pool.submit(store.decide_task_proposal, conversation, proposal["id"], "approve") for _ in range(2)]
                approved, repeated = [attempt.result(timeout=10) for attempt in attempts]
            self.assertEqual(approved, repeated)
            self.assertEqual(approved["status"], "succeeded")
            self.assertEqual(reopened.put(decision, json={"action": "approve"}).json(), approved)
            conflict = reopened.put(decision, json={"action": "reject"})
            self.assertEqual(conflict.status_code, 409)
            self.assertEqual(conflict.json()["proposal"], approved)

        tasks = self.client.get("/api/tasks").json()["items"]
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0]["id"], approved["task_id"])
        self.assertEqual({key: tasks[0][key] for key in proposal["details"]}, proposal["details"])
        audit = self.client.get("/api/status").json()["audit"]
        self.assertEqual(sum(item["event"] == "tool.task_created" for item in audit), 1)
        self.assertNotIn("仅保存在提议中的备注", str(audit))
        self.tool_calls = None
        self.turn(conversation, text="继续聊天")
        self.assertNotIn("仅保存在提议中的备注", str(self.requests[-1][1]))

    def test_nonstreaming_task_proposal_can_be_rejected(self):
        self.configure(stream=False)
        self.set_task_permission(True)
        self.tool_calls = [self.task_call({"title": "不会进入待办的提议"})]
        conversation = self.conversation()
        self.assertEqual(self.turn(conversation, text="提议待办", propose_task=True)[-1]["status"], "complete")
        proposal = self.tool_proposal(conversation)
        path = f"/api/conversations/{conversation}/task-proposals/{proposal['id']}"
        rejected = self.client.put(path, json={"action": "reject"}).raise_for_status().json()
        self.assertEqual(rejected["status"], "cancelled")
        self.assertIsNone(rejected["task_id"])
        self.assertEqual(self.client.put(path, json={"action": "reject"}).json(), rejected)
        self.assertEqual(self.client.put(path, json={"action": "approve"}).status_code, 409)
        self.assertEqual(self.tool_proposal(conversation), rejected)
        self.assertEqual(self.client.get("/api/tasks").json()["items"], [])

    def test_unsupported_tool_request_can_retry_as_text(self):
        self.configure()
        self.set_task_permission(True)
        self.mode = "reject-tools"
        conversation = self.conversation()
        result = self.turn(conversation, text="请提议一条待办", propose_task=True)
        self.assertEqual(result[-1]["status"], "failed")
        self.assertIn("是否支持工具调用", result[-2]["message"])
        self.assertTrue(all("tools" in payload for _, payload in self.requests))
        retry = self.turn(conversation, retry_id=result[0]["user_id"])
        self.assertEqual(retry[-1]["status"], "complete")
        self.assertNotIn("tools", self.requests[-1][1])
        self.assertEqual(self.client.get("/api/tasks").json()["items"], [])

    def test_invalid_or_incomplete_tool_proposals_do_not_persist(self):
        self.configure()
        self.set_task_permission(True)
        valid = self.task_call({"title": "整理笔记"})
        malformed = {"type": "function", "function": {"name": "create_local_task", "arguments": '{"title":'}}
        cases = {
            "unknown": [self.task_call({"title": "整理笔记"}, name="unknown_tool")],
            "extra": [self.task_call({"title": "整理笔记", "enabled": True})],
            "invalid_date": [self.task_call({"title": "整理笔记", "due_on": "2035-02-30"})],
            "no_timezone": [self.task_call({"title": "整理笔记", "remind_at": "2035-03-03T09:15:00"})],
            "recurring": [self.task_call({"title": "整理笔记", "reminder_repeat": "daily"})],
            "credential": [self.task_call({"title": "整理笔记", "notes": "synthetic-test-credential"})],
            "malformed_json": [malformed],
            "multiple": [valid, valid],
            "length": [valid],
            "incomplete": [valid],
        }
        for mode, calls in cases.items():
            with self.subTest(mode=mode):
                self.mode, self.tool_calls = mode, calls
                conversation = self.conversation()
                events = self.turn(conversation, text="请提议一条待办", propose_task=True)
                self.assertEqual(events[-1]["status"], "failed")
                self.assertNotIn("synthetic-test-credential", str(events))
                self.assertNotIn("供应商文本", str(events))
                history = self.client.get(f"/api/conversations/{conversation}/messages").json()["items"]
                self.assertFalse(any("task_proposal" in item for item in history))
        self.assertEqual(self.client.get("/api/tasks").json()["items"], [])
        self.assertIn("tool.proposal_blocked", self.client.get("/api/status").text)

    def test_local_task_lifecycle_order_and_privacy(self):
        self.assertEqual(self.client.post("/api/tasks", json={"title": "   "}).status_code, 422)
        self.assertEqual(self.client.post("/api/tasks", json={"title": "日期", "due_on": "2032-02-30"}).status_code, 422)
        self.assertEqual(self.client.post("/api/tasks", json={
            "title": "无时区提醒", "remind_at": "2030-01-01T09:00:00",
        }).status_code, 422)
        self.assertEqual(self.client.post("/api/tasks", json={"title": "跨站"},
                                          headers={"Origin": "https://other.example"}).status_code, 403)
        titles = ("整理台灯", "记一份清单", "检查备份")
        dates = (None, "2032-05-05", "2032-05-01")
        ids = []
        for title, due_on in zip(titles, dates, strict=True):
            response = self.client.post("/api/tasks", json={"title": title, "due_on": due_on})
            self.assertEqual(response.status_code, 201)
            ids.append(response.json()["id"])
        self.assertEqual([task["id"] for task in self.client.get("/api/tasks").json()["items"]], ids[::-1])

        reminder = self.client.post("/api/tasks", json={
            "title": "检查提醒", "remind_at": "2000-01-01T09:00:00+08:00",
        }).raise_for_status().json()
        defaults = self.client.get("/api/tasks/reminders").json()
        self.assertTrue(defaults["enabled"])
        self.assertFalse(defaults["quiet_enabled"])
        self.assertEqual(self.client.get("/api/tasks/reminders").json()["items"][0]["id"], reminder["id"])
        sent = self.client.app.state.core.store.claim_due_notifications()
        self.assertEqual([item["id"] for item in sent], [reminder["id"]])
        self.assertEqual(self.client.app.state.core.store.claim_due_notifications(), [])
        sent_task = next(item for item in self.client.get("/api/tasks").json()["items"]
                         if item["id"] == reminder["id"])
        self.assertIsNotNone(sent_task["notification_sent_at"])
        self.assertEqual(self.client.put("/api/tasks/reminders", json={
            "quiet_enabled": True, "quiet_start": "22:00", "quiet_end": "07:00",
        }).raise_for_status().json(), {
            "enabled": True, "quiet_enabled": True,
            "quiet_start": "22:00:00", "quiet_end": "07:00:00",
        })
        self.assertEqual(self.client.put("/api/tasks/reminders", json={
            "quiet_start": "25:00",
        }).status_code, 422)
        self.client.put("/api/tasks/reminders", json={"enabled": False}).raise_for_status()
        self.assertTrue(self.client.get("/api/tasks/reminders").json()["quiet_enabled"])
        self.assertEqual(self.client.get("/api/tasks/reminders").json()["items"], [])
        self.client.put("/api/tasks/reminders", json={"enabled": True}).raise_for_status()
        reminder_path = "/api/tasks/" + reminder["id"]
        self.client.post(reminder_path + "/reminder/ack").raise_for_status()
        self.assertEqual(self.client.get("/api/tasks/reminders").json()["items"], [])
        edited_reminder = self.client.put(reminder_path, json={
            "title": "检查提醒", "remind_at": "2001-01-01T09:00:00Z",
        }).raise_for_status().json()
        self.assertIsNone(edited_reminder["reminded_at"])
        self.assertIsNone(edited_reminder["notification_sent_at"])
        self.assertEqual(self.client.get("/api/tasks/reminders").json()["items"][0]["id"], reminder["id"])
        self.client.patch(reminder_path + "/status", json={"completed": True}).raise_for_status()
        self.assertEqual(self.client.get("/api/tasks/reminders").json()["items"], [])
        self.client.patch(reminder_path + "/status", json={"completed": False}).raise_for_status()
        self.assertEqual(self.client.get("/api/tasks/reminders").json()["items"][0]["id"], reminder["id"])
        self.client.post(reminder_path + "/reminder/ack").raise_for_status()

        path = "/api/tasks/" + ids[2]
        status_path = path + "/status"
        self.assertEqual(self.client.patch(status_path, json={"completed": "true"}).status_code, 422)
        completed = self.client.patch(status_path, json={"completed": True}).raise_for_status().json()
        self.assertIsNotNone(completed["completed_at"])
        retry = self.client.patch(status_path, json={"completed": True}).raise_for_status().json()
        self.assertEqual(retry, completed)
        self.assertEqual(self.client.get("/api/tasks").json()["items"][-1]["id"], ids[2])

        edited = self.client.put(path, json={
            "title": "复核备份", "notes": "仅限本站的待办备注", "due_on": None,
        }).raise_for_status().json()
        self.assertEqual(edited["completed_at"], completed["completed_at"])
        self.assertEqual(edited["created_at"], completed["created_at"])
        self.assertIsNone(edited["due_on"])
        reopened = self.client.patch(status_path, json={"completed": False}).raise_for_status().json()
        self.assertIsNone(reopened["completed_at"])

        self.configure()
        self.client.put("/api/privacy", json={"share_memory": True}).raise_for_status()
        self.turn(self.conversation(), text="帮我复核备份的待办事项")
        model_request = self.requests[-1][1]["messages"]
        self.assertNotIn("仅限本站的待办备注", str(model_request))
        self.assertEqual(self.client.delete(path).status_code, 204)
        self.assertEqual(self.client.patch(status_path, json={"completed": True}).status_code, 404)
        audit = self.client.get("/api/status").json()["audit"]
        self.assertEqual(audit[0]["event"], "task.deleted")
        self.assertNotIn("仅限本站的待办备注", str(audit))

    def test_existing_task_database_receives_reminder_columns(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "eco.sqlite3"
            with closing(sqlite3.connect(database)) as connection:
                with connection:
                    connection.execute("""CREATE TABLE tasks (
                        id TEXT PRIMARY KEY, title TEXT NOT NULL, notes TEXT NOT NULL,
                        due_on TEXT, completed_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                    )""")
                    connection.execute("CREATE TABLE settings (name TEXT PRIMARY KEY, value TEXT NOT NULL)")
                    connection.execute("INSERT INTO settings VALUES ('task_reminders_enabled', 'false')")
                    connection.execute("INSERT INTO tasks VALUES ('legacy', '旧待办', '', NULL, NULL, '2001', '2001')")
            with TestClient(create_app(directory), base_url="http://127.0.0.1",
                            headers={"X-ECO-Request": "1"}, client=("127.0.0.1", 40000)) as client:
                row, = client.get("/api/tasks").raise_for_status().json()["items"]
                self.assertEqual((row["id"], row["title"]), ("legacy", "旧待办"))
                for name in ("remind_at", "reminded_at", "notification_sent_at", "reminder_repeat", "reminder_timezone"):
                    self.assertIsNone(row[name])
                self.assertIs(row["reminder_paused"], False)
                self.assertFalse(client.get("/api/tasks/reminders").json()["enabled"])

    def test_recurring_reminder_actions_and_stale_acknowledgements(self):
        with patch("eco.store.now") as clock:
            clock.return_value = "2026-12-01T10:00:00+00:00"
            details = {
                "title": "每周整理学习笔记", "notes": "仅本地测试备注", "remind_at": "2026-12-01T09:00:00Z",
                "reminder_repeat": "weekly", "reminder_timezone": "UTC",
            }
            task = self.client.post("/api/tasks", json=details).raise_for_status().json()
            self.assertEqual(task["next_reminder_at"], "2026-12-08T09:00:00+00:00")
            path = f"/api/tasks/{task['id']}"
            reminders = "/api/tasks/reminders"
            due, = self.client.get(reminders).json()["items"]
            ack = {"occurrence_id": due["occurrence_id"]}
            self.assertEqual(self.client.post(path + "/reminder/ack").status_code, 409)
            self.assertEqual(self.client.patch(path + "/reminder", json={"action": "pause"}, headers={
                "Origin": "https://other.example",
            }).status_code, 403)

            paused = self.client.patch(path + "/reminder", json={"action": "pause"}).raise_for_status().json()
            self.assertIs(paused["reminder_paused"], True)
            self.assertIsNone(paused["next_reminder_at"])
            self.assertEqual(self.client.patch(path + "/reminder", json={"action": "pause"}).json(), paused)
            self.assertEqual(self.client.get(reminders).json()["items"], [])
            self.assertEqual(self.client.app.state.core.store.claim_due_notifications(), [])
            self.assertEqual(self.client.post(path + "/reminder/ack", json=ack).status_code, 409)

            clock.return_value = "2026-12-16T10:00:00+00:00"
            with self.new_client() as reopened:
                legacy_edit = {key: details[key] for key in ("title", "notes", "remind_at")}
                edited = reopened.put(path, json=legacy_edit).raise_for_status().json()
                self.assertEqual(edited["reminder_repeat"], "weekly")
                self.assertIs(edited["reminder_paused"], True)
                self.assertEqual(reopened.get(reminders).json()["items"], [])
                resumed = reopened.patch(path + "/reminder", json={"action": "resume"}).raise_for_status().json()
                self.assertIs(resumed["reminder_paused"], False)
                latest, = reopened.get(reminders).json()["items"]
                self.assertEqual(latest["occurrence_at"], "2026-12-15T09:00:00+00:00")
                self.assertEqual(reopened.post(path + "/reminder/ack", json=ack).status_code, 409)
                self.assertEqual(reopened.post(path + "/reminder/ack", json={"occurrence_id": latest["occurrence_id"]}).status_code, 204)
                self.assertEqual(reopened.get(reminders).json()["items"], [])

                clock.return_value = "2026-12-22T10:00:00+00:00"
                self.assertEqual(reopened.get(reminders).json()["items"][0]["occurrence_at"], "2026-12-22T09:00:00+00:00")
                reopened.patch(path + "/status", json={"completed": True}).raise_for_status()
                self.assertEqual(reopened.get(reminders).json()["items"], [])
                reopened.patch(path + "/status", json={"completed": False}).raise_for_status()
                self.assertEqual(len(reopened.get(reminders).json()["items"]), 1)
                cancelled = reopened.patch(path + "/reminder", json={"action": "cancel"}).raise_for_status().json()
                for field in ("reminder_repeat", "reminder_timezone", "remind_at", "next_reminder_at"):
                    self.assertIsNone(cancelled[field])
                self.assertEqual(cancelled["id"], task["id"])
                self.assertEqual(reopened.patch(path + "/reminder", json={"action": "cancel"}).json(), cancelled)
                self.assertEqual(reopened.get(reminders).json()["items"], [])
                self.assertEqual(reopened.get("/api/tasks").json()["items"][0]["title"], task["title"])
                audit = reopened.get("/api/status").json()["audit"]
                for event in ("task.reminder_paused", "task.reminder_resumed", "task.reminder_cancelled"):
                    self.assertEqual(sum(item["event"] == event for item in audit), 1)
                self.assertNotIn(details["notes"], str(audit))

    def test_invalid_recurrence_does_not_replace_existing_task(self):
        task = self.client.post("/api/tasks", json={"title": "保留待办"}).raise_for_status().json()
        cases = (
            {"reminder_repeat": "monthly", "reminder_timezone": "UTC"},
            {"reminder_repeat": "daily", "remind_at": None, "reminder_timezone": "UTC"},
            {"reminder_repeat": "daily", "reminder_timezone": "Invalid/Zone"},
            {"reminder_repeat": "daily", "reminder_timezone": "localtime"},
            {"reminder_repeat": "daily"},
            {"reminder_timezone": "UTC"},
        )
        for overrides in cases:
            with self.subTest(overrides=overrides):
                response = self.client.put(f"/api/tasks/{task['id']}", json={
                    "title": "不应写入", "remind_at": "2030-01-03T16:00:00Z", **overrides,
                })
                self.assertEqual(response.status_code, 422)
        self.assertEqual(self.client.get("/api/tasks").json()["items"], [task])

    def test_provider_accepts_base_and_full_chat_completions_urls(self):
        base = "https://model.example/gateway/v1"
        endpoint = f"{base}/chat/completions"
        for address in (base, endpoint, endpoint + "/"):
            with self.subTest(address=address):
                provider_id = self.configure(base_url=address)
                path = f"/api/providers/{provider_id}"
                probe = self.client.post(f"{path}/test").raise_for_status()
                self.assertEqual(probe.json(), {"ok": True})
                self.client.put(f"{path}/default").raise_for_status()
                result = self.turn(self.conversation(), text="你好")
                self.assertEqual(result[-1]["status"], "complete")
                probe_request, chat_request = self.requests[-2:]
                for request, payload in (probe_request, chat_request):
                    self.assertEqual(str(request.url), endpoint)
                    self.assertEqual(request.headers["Authorization"], "Bearer synthetic-test-credential")
                    self.assertNotIn("synthetic-test-credential", str(payload))

        self.mode = "redirect"
        calls = len(self.requests)
        response = self.client.post(f"{path}/test")
        self.assertEqual(response.status_code, 502)
        self.assertNotIn("synthetic-test-credential", response.text)
        self.assertEqual(len(self.requests), calls + 1)
        self.assertEqual(str(self.requests[-1][0].url), endpoint)

    def test_full_turn_persists_after_restart_and_model_switch(self):
        first = self.configure()
        second = self.configure(name="第二供应商", model="other", stream=False)
        self.assertTrue(self.client.post(f"/api/providers/{first}/test").json()["ok"])
        conversation = self.conversation()
        self.client.put("/api/personality", json={"name": "青松", "language": "中文", "mode": "工作", "work": "先列行动项"})
        self.client.put("/api/privacy", json={"share_memory": True, "share_history": False})
        result = self.turn(conversation, text="请记住：我偏好喝茉莉花茶")
        self.assertEqual(result[1]["type"], "memory_saved")
        self.assertEqual([item["text"] for item in result if item["type"] == "delta"], ["你好", "，ECO"])
        self.assertEqual(result[-1], {"type": "done", "status": "complete", "input_tokens": 41, "output_tokens": 6})
        self.client = self.new_client()
        messages = self.client.get(f"/api/conversations/{conversation}/messages").json()["items"]
        self.assertEqual(messages[-1]["content"], "你好，ECO")
        self.assertEqual(self.client.get("/api/personality").json()["name"], "青松")
        self.client.put(f"/api/providers/{second}/default")
        result = self.turn(conversation, text="茉莉花茶怎么冲泡")
        self.assertEqual(result[0]["memory_count"], 1)
        _, sent = self.requests[-1]
        self.assertEqual(sent["model"], "other")
        self.assertEqual(len(sent["messages"]), 2)
        self.assertIn("先列行动项", sent["messages"][0]["content"])
        self.assertIn("茉莉花茶", sent["messages"][0]["content"])
        self.assertEqual(result[-1]["input_tokens"], None)
        usage = {row["model"]: row for row in self.client.get("/api/usage").json()["items"]}
        self.assertEqual(usage["test-model"]["input_tokens"], 41)
        self.assertEqual(usage["other"]["unknown"], 1)

    def test_memory_candidate_dedupe_conflict_edit_delete_and_privacy(self):
        self.configure()
        conversation = self.conversation()
        result = self.turn(conversation, text="我的办公城市是成都")
        self.assertEqual(result[1]["type"], "memory_candidate")
        self.assertEqual(self.client.get("/api/memories").json()["items"], [])
        original = {"kind": "fact", "content": "我的办公城市是成都"}
        record = self.client.post("/api/memories", json=original).json()["memory"]
        self.assertFalse(self.client.post("/api/memories", json=original).json()["created"])
        change = {"kind": "fact", "content": "我的办公城市是上海"}
        self.assertEqual(self.client.post("/api/memories", json=change).status_code, 409)
        replace = self.client.post("/api/memories", json={**change, "replace_conflict": True}).json()
        self.assertEqual(replace["memory"]["id"], record["id"])
        path = f"/api/memories/{record['id']}"
        self.assertEqual(self.client.put(path, json={**change, "importance": 5}).json()["importance"], 5)
        self.assertEqual(len(self.client.get("/api/memories", params={"kind": "fact", "q": "上海"}).json()["items"]), 1)
        private = self.client.post("/api/memories", json={"kind": "fact", "content": "我的手机号是 13800000000"}).json()["memory"]
        self.assertEqual(private["sensitivity"], "private")
        self.assertEqual(len(self.client.get("/api/memories/export").json()), 2)
        self.client.put("/api/privacy", json={"share_memory": True, "share_history": False})
        result = self.turn(conversation, text="办公城市还有手机号分别是什么")
        self.assertEqual(result[0]["memory_count"], 1)
        self.assertNotIn("13800000000", str(self.requests[-1][1]))
        self.assertEqual(self.client.delete(path).status_code, 204)
        result = self.turn(conversation, text="办公城市在哪里")
        self.assertEqual(result[0]["memory_count"], 0)
        self.client.put("/api/privacy", json={"memory_enabled": False, "share_memory": True})
        self.assertEqual(self.client.post("/api/memories", json=original).status_code, 409)

    def test_memory_context_prefers_specific_chinese_and_english_matches(self):
        self.configure()
        conversation = self.conversation()
        self.client.put("/api/privacy", json={"share_memory": True, "share_history": False})
        coffee = "咖啡烘焙温度是实验中的记录项。样品使用实验批次，每天分组复核处理结果。"
        short_coffee = "咖啡，温度"
        english = "My favorite color is teal"
        irrelevant = (
            "我喜欢听爵士乐",
            "请帮我检查一次同步",
            "My favorite plan is a weekend walk",
        )
        for content in (short_coffee, coffee, english, *irrelevant):
            response = self.client.post("/api/memories", json={"kind": "episode", "content": content})
            self.assertEqual(response.status_code, 201)

        self.turn(conversation, text="咖啡烘焙温度怎么查")
        prompt = self.requests[-1][1]["messages"][0]["content"]
        self.assertLess(prompt.index(coffee), prompt.index(short_coffee))

        result = self.turn(conversation, text="What is my favorite color?")
        self.assertEqual(result[0]["memory_count"], 1)
        prompt = self.requests[-1][1]["messages"][0]["content"]
        self.assertIn(english, prompt)
        self.assertNotIn(irrelevant[-1], prompt)

        for text in ("我喜欢喝什么茶？", "你能帮我做什么？"):
            with self.subTest(text=text):
                result = self.turn(conversation, text=text)
                self.assertEqual(result[0]["memory_count"], 0)

    def test_memory_context_only_shares_eligible_records(self):
        self.configure()
        conversation = self.conversation()
        included = "茉莉花茶用白瓷杯冲泡"
        excluded = ("茉莉花茶的实验批次 Z1", "茉莉花茶的停用批次 Z2", "茉莉花茶的已删除批次 Z3")
        for content, changes in zip(
            (included, *excluded), ({}, {"sensitivity": "private"}, {"active": False}, {}), strict=True,
        ):
            response = self.client.post("/api/memories", json={"kind": "episode", "content": content, **changes})
            self.assertEqual(response.status_code, 201)
        deleted_id = response.json()["memory"]["id"]
        self.assertEqual(self.client.delete(f"/api/memories/{deleted_id}").status_code, 204)

        result = self.turn(conversation, text="茉莉花茶怎么泡")
        self.assertEqual(result[0]["memory_count"], 0)

        self.client.put("/api/privacy", json={"share_memory": True, "share_history": False})
        result = self.turn(conversation, text="茉莉花茶怎么泡")
        self.assertEqual(result[0]["memory_count"], 1)
        prompt = self.requests[-1][1]["messages"][0]["content"]
        self.assertIn(included, prompt)
        for content in excluded:
            self.assertNotIn(content, prompt)

        self.client.put("/api/privacy", json={
            "memory_enabled": False, "share_memory": True, "share_history": False,
        })
        result = self.turn(conversation, text="茉莉花茶怎么泡")
        self.assertEqual(result[0]["memory_count"], 0)

    def test_model_errors_retry_and_unknown_usage(self):
        self.configure()
        conversation = self.conversation()
        self.mode = "fail"
        result = self.turn(conversation, text="测试错误")
        self.assertIn("401", result[-2]["message"])
        self.assertNotIn("synthetic-test-credential", str(result))
        user_id = result[0]["user_id"]
        self.mode = "timeout"
        self.assertIn("超时", self.turn(conversation, retry_id=user_id)[-2]["message"])
        self.mode = "reject-usage"
        result = self.turn(conversation, retry_id=user_id)
        self.assertEqual(result[-1]["status"], "complete")
        self.assertIsNone(result[-1]["output_tokens"])
        self.assertNotIn("stream_options", self.requests[-1][1])
        self.assertEqual(sum(msg["role"] == "user" for msg in self.client.get(
            f"/api/conversations/{conversation}/messages").json()["items"]), 1)
        self.mode = "incomplete"
        self.assertEqual(self.turn(conversation, text="测试断流")[-1]["status"], "failed")
        self.mode = "redirect"
        calls = len(self.requests)
        self.assertEqual(self.turn(conversation, text="测试跳转")[-1]["status"], "failed")
        self.assertEqual(len(self.requests), calls + 1)

    def test_security_boundaries_and_encrypted_storage(self):
        self.assertEqual(self.client.get("/api/status", headers={"X-ECO-Request": ""}).status_code, 403)
        self.assertEqual(self.client.get("/api/status", headers={"Origin": "https://other.example"}).status_code, 403)
        self.assertEqual(self.client.get("/", headers={"Host": "unsafe.example"}).status_code, 403)
        for address in (
            "http://example.com",
            "http://example.com/v1/chat/completions",
            "https://user:password@model.example/v1/chat/completions",
            "https://model.example/v1/chat/completions?key=credential",
        ):
            with self.subTest(address=address):
                response = self.client.post("/api/providers", json=provider(base_url=address))
                self.assertEqual(response.status_code, 422)
        provider_id = self.configure(authorized=False)
        self.assertNotIn("synthetic-test-credential", self.client.get("/api/providers").text)
        self.assertEqual(self.client.post(f"/api/providers/{provider_id}/test").status_code, 403)
        self.assertEqual(self.requests, [])
        with closing(sqlite3.connect(Path(self.directory.name) / "eco.sqlite3")) as connection:
            config, secret = connection.execute("SELECT config, secret FROM providers").fetchone()
        self.assertNotIn("synthetic-test-credential", config)
        self.assertNotIn(b"synthetic-test-credential", secret)
        response = self.client.put(f"/api/providers/{provider_id}", json=provider(
            base_url="https://other.example/v1", api_key=None,
        ))
        self.assertEqual(response.status_code, 400)
        response = self.client.put(f"/api/providers/{provider_id}", json=provider(
            base_url="https://other.example/v1", api_key=None, clear_key=True,
        ))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(self.client.get("/api/providers").json()["items"][0]["has_key"])

        peer = TestClient(create_app(self.directory.name, self.transport), base_url="http://127.0.0.1",
                          client=("192.0.2.1", 12345), headers={"X-ECO-Request": "1"})
        self.assertEqual(peer.get("/api/status").status_code, 403)
        conversation = self.conversation()
        self.client.put(f"/api/providers/{provider_id}", json=provider())
        for secret in ("请记住：我的手机号是 13800000000", "请看看 synthetic-test-credential"):
            response = self.client.post(f"/api/conversations/{conversation}/chat", json={"text": secret})
            self.assertEqual(response.status_code, 400)
            self.assertNotIn(secret, response.text)
        self.assertEqual(self.requests, [])

    def test_context_budget(self):
        history = [{"role": "user", "content": "不应发送" * 3000}] + [
            {"role": "user", "content": "刚才的消息"}, {"role": "assistant", "content": "刚才的回答"},
        ]
        messages, _ = build_context(Personality(), "当前", history, [], 1600)
        self.assertNotIn("不应发送", str(messages))
        self.assertIn("刚才的消息", str(messages))
        self.assertLessEqual(sum(estimate(item["content"]) for item in messages), 1600)
        with self.assertRaises(ValueError):
            build_context(Personality(), "过长" * 1000, [], [], 1000)


class FakeDeskBox:
    """Test double for the ECO-side lifecycle and access expectations."""

    def __init__(self):
        self.audit_log = []
        self.tasks = {}

    async def authorize(self, call, operation, resource):
        return call.caller_id == "test-eco"

    async def submit(self, request):
        allowed = await self.authorize(request, "submit", request.capability_id)
        self.audit_log.append((request.request_id, allowed))
        if not allowed:
            raise PermissionError
        key = (request.caller_id, request.idempotency_key)
        if key not in self.tasks:
            self.tasks[key] = TaskSnapshot(task_id=uuid4().hex, state="pending")
        return self.tasks[key]


class DraftContractTests(unittest.IsolatedAsyncioTestCase):
    async def test_eco_side_simulated_contract(self):
        adapter = FakeDeskBox()
        fields = {
            "version": "draft-test", "request_id": "request-1", "caller_id": "test-eco",
            "timestamp": datetime.now(UTC), "capability_id": "read-only-report",
            "parameters": {"scope": "synthetic"}, "idempotency_key": "once",
        }
        request = TaskRequest(**fields)
        pending = await adapter.submit(request)
        self.assertEqual(await adapter.submit(request.model_copy(update={"request_id": "request-2"})), pending)
        with self.assertRaises(PermissionError):
            await adapter.submit(request.model_copy(update={"caller_id": "unauthorized"}))
        self.assertEqual(adapter.audit_log[-1], ("request-1", False))
        running = TaskSnapshot(task_id=pending.task_id, state="running")
        success = TaskSnapshot(task_id=pending.task_id, state="succeeded", result={"checked": True})
        self.assertTrue(running.follows(pending))
        self.assertTrue(success.follows(running))
        self.assertFalse(success.follows(pending))
        self.assertFalse(pending.follows(success))
        with self.assertRaises(ValidationError):
            TaskSnapshot(task_id=pending.task_id, state="succeeded")
        with self.assertRaises(ValidationError):
            TaskRequest(**{**fields, "timestamp": datetime.now()})
        event = TaskEvent(**Call.model_validate({key: fields[key] for key in Call.model_fields}).model_dump(),
                          event_id="event-1", snapshot=success)
        self.assertEqual(TaskEvent.model_validate_json(event.model_dump_json()), event)
        schema = TaskRequest.model_json_schema()
        self.assertIn("idempotency_key", schema["required"])
        self.assertIsNotNone(DeskBoxAdapter.events)
