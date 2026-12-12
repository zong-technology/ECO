import asyncio
import json
from contextlib import aclosing, asynccontextmanager, suppress
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask
from starlette.datastructures import Headers, MutableHeaders

from . import VERSION
from .core import Core
from .integrations import extensions
from .memory import Kind, Memory, MemoryConflict
from .models import GatewayError
from .reminders import ReminderChanged, ReminderHub, run_reminder_scheduler
from .security import browser_allowed, is_loopback
from .settings import (
    ChatInput, Personality, Privacy, Provider, ReminderAcknowledgement, ReminderAction,
    ReminderSettings, TaskReminderDetails, TaskStatus, TaskToolPermission, ToolDecision,
)
from .store import ProposalDecided, Store, data_directory

WEB = Path(__file__).with_name("web")


class LocalBoundary:
    """Guard the loopback API without buffering or wrapping streams."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)
        host = headers.get("host", "")
        if not is_loopback(scope.get("client")) or host.partition(":")[0] not in {"localhost", "127.0.0.1"} or (
            scope["path"].startswith("/api/")
            and not browser_allowed(host, headers.get("origin"), headers.get("x-eco-request"))
        ):
            await JSONResponse({"detail": "仅允许受信任的 ECO 本机请求"}, status_code=403)(scope, receive, send)
            return

        async def secure_send(message):
            if message["type"] == "http.response.start":
                outgoing = MutableHeaders(scope=message)
                outgoing["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
                outgoing["X-Content-Type-Options"] = "nosniff"
                outgoing["Referrer-Policy"] = "no-referrer"
                outgoing["Cache-Control"] = "no-store"
            await send(message)
        await self.app(scope, receive, secure_send)


def create_app(directory=None, transport=None, reminder_interval=30):
    store = Store(Path(directory) if directory is not None else data_directory())
    core = Core(store, transport)
    reminder_hub = ReminderHub()

    @asynccontextmanager
    async def lifespan(_app):
        scheduler = asyncio.create_task(
            run_reminder_scheduler(store, reminder_hub, reminder_interval)
        )
        try:
            yield
        finally:
            scheduler.cancel()
            with suppress(asyncio.CancelledError):
                await scheduler

    app = FastAPI(title="ECO", version=VERSION, docs_url=None, redoc_url=None,
                  openapi_url=None, lifespan=lifespan)
    app.state.core = core
    app.state.reminder_events = reminder_hub
    app.add_middleware(LocalBoundary)
    app.mount("/assets", StaticFiles(directory=WEB), name="assets")

    @app.exception_handler(RequestValidationError)
    async def invalid_input(_request: Request, error: RequestValidationError):
        fields = sorted({str(item["loc"][1]) for item in error.errors()
                         if len(item["loc"]) > 1 and item["type"] != "extra_forbidden"})
        detail = "请检查输入" + ("：" + "、".join(fields) if fields else "")
        return JSONResponse({"detail": detail}, status_code=422)

    @app.exception_handler(ValueError)
    async def bad_value(_request: Request, error: ValueError):
        return JSONResponse({"detail": str(error)}, status_code=400)

    @app.exception_handler(LookupError)
    async def not_found(_request: Request, error: LookupError):
        return JSONResponse({"detail": str(error)}, status_code=404)

    @app.exception_handler(PermissionError)
    async def denied(_request: Request, error: PermissionError):
        return JSONResponse({"detail": str(error)}, status_code=403)

    @app.exception_handler(GatewayError)
    async def gateway_failed(_request: Request, error: GatewayError):
        return JSONResponse({"detail": str(error)}, status_code=502)

    @app.exception_handler(MemoryConflict)
    async def conflicting_memory(_request: Request, error: MemoryConflict):
        return JSONResponse(
            {"detail": "已有同类记忆，请选择保留或替换", "existing": error.existing}, status_code=409,
        )

    @app.get("/")
    async def index():
        return FileResponse(WEB / "index.html")

    @app.get("/api/status")
    async def status():
        return {
            "version": VERSION, "status": "ready", "data_directory": str(store.directory),
            "active_conversations": len(core.active), "extensions": extensions(),
            "audit": store.rows("SELECT event, created_at FROM audit ORDER BY id DESC LIMIT 20"),
        }

    @app.get("/api/device/v1/display")
    async def device_display():
        # The local simulator needs neither the audit trail nor conversation identifiers.
        return {"version": 1, "state": "thinking" if core.active else "idle"}

    @app.get("/api/providers")
    async def providers():
        return {"items": store.providers(), "default_id": store.setting("default_provider")}

    def save_provider(provider_id, payload):
        config = payload.model_dump(exclude={"api_key", "clear_key"})
        store.save_provider(provider_id, config, payload.api_key, payload.clear_key)
        if store.setting("default_provider") is None:
            store.set_setting("default_provider", provider_id)
        store.audit("model.saved")
        return {"id": provider_id}

    @app.post("/api/providers", status_code=201)
    async def add_provider(payload: Provider):
        return save_provider(uuid4().hex, payload)

    @app.put("/api/providers/{provider_id}")
    async def update_provider(provider_id: str, payload: Provider):
        if not any(item["id"] == provider_id for item in store.providers()):
            raise LookupError("模型配置不存在")
        return save_provider(provider_id, payload)

    @app.put("/api/providers/{provider_id}/default")
    async def default_provider(provider_id: str):
        if not any(item["id"] == provider_id for item in store.providers()):
            raise LookupError("模型配置不存在")
        store.set_setting("default_provider", provider_id)
        store.audit("model.default_changed")
        return {"id": provider_id}

    @app.post("/api/providers/{provider_id}/test")
    async def test_provider(provider_id: str):
        await core.probe(provider_id)
        return {"ok": True}

    @app.get("/api/usage")
    async def usage():
        rows = store.rows("""
            SELECT provider_id, model, COUNT(*) AS attempts,
                SUM(input_tokens) AS input_tokens, SUM(output_tokens) AS output_tokens,
                SUM(CASE WHEN input_tokens IS NULL OR output_tokens IS NULL THEN 1 ELSE 0 END) AS unknown
            FROM usage GROUP BY provider_id, model ORDER BY MAX(id) DESC
        """)
        return {"items": rows}

    @app.get("/api/conversations")
    async def conversations():
        return store.conversations()

    @app.post("/api/conversations", status_code=201)
    async def new_conversation():
        return store.create_conversation()

    @app.get("/api/conversations/{conversation_id}/messages")
    async def messages(conversation_id: str, before: int | None = Query(default=None, ge=1)):
        if not store.rows("SELECT id FROM conversations WHERE id=?", (conversation_id,)):
            raise LookupError("会话不存在")
        items = store.messages(conversation_id, before, limit=101)
        return {"items": items[-100:], "has_more": len(items) > 100}

    @app.post("/api/conversations/{conversation_id}/chat")
    async def chat(conversation_id: str, payload: ChatInput):
        turn = core.prepare(conversation_id, payload)

        async def response_events():
            async with aclosing(core.generate(turn)) as stream:
                async for event in stream:
                    yield json.dumps(event, ensure_ascii=False) + "\n"

        return StreamingResponse(
            response_events(), media_type="application/x-ndjson",
            headers={"X-Accel-Buffering": "no"},
            background=BackgroundTask(core.active.discard, conversation_id),
        )

    @app.put("/api/conversations/{conversation_id}/task-proposals/{proposal_id}")
    async def decide_task_proposal(conversation_id: str, proposal_id: str, payload: ToolDecision):
        try:
            return store.decide_task_proposal(conversation_id, proposal_id, payload.action)
        except ProposalDecided as conflict:
            return JSONResponse({"detail": "此待办提议已有决定", "proposal": conflict.proposal}, status_code=409)

    @app.get("/api/tools/task-proposals/permission")
    async def task_tool_permission():
        return store.task_tool_permission()

    @app.put("/api/tools/task-proposals/permission")
    async def save_task_tool_permission(payload: TaskToolPermission):
        return store.set_task_tool_permission(payload.enabled)

    @app.get("/api/personality")
    async def personality():
        return core.personality()

    @app.put("/api/personality")
    async def save_personality(payload: Personality):
        store.set_setting("personality", payload.model_dump())
        store.audit("personality.saved")
        return payload

    @app.get("/api/privacy")
    async def privacy():
        return core.privacy()

    @app.put("/api/privacy")
    async def save_privacy(payload: Privacy):
        store.set_setting("privacy", payload.model_dump())
        store.audit("privacy.saved")
        return payload

    @app.get("/api/memories")
    async def memories(
        q: str = Query(default="", max_length=200), kind: Kind | None = None,
        offset: int = Query(default=0, ge=0),
    ):
        items = core.memory.list(q, kind, limit=101, offset=offset)
        return {"items": items[:100], "has_more": len(items) > 100}

    @app.get("/api/memories/export")
    async def export_memories():
        items = store.rows(f"SELECT {core.memory.fields} FROM memories ORDER BY created_at")
        return JSONResponse(items, headers={"Content-Disposition": 'attachment; filename="eco-memories.json"'})

    @app.post("/api/memories", status_code=201)
    async def save_memory(payload: Memory):
        if not core.privacy().memory_enabled:
            raise HTTPException(409, "请先开启记忆功能")
        item, created = core.memory.save(payload)
        store.audit("memory.saved")
        return {"memory": item, "created": created}

    @app.put("/api/memories/{memory_id}")
    async def update_memory(memory_id: str, payload: Memory):
        item, _ = core.memory.save(payload, memory_id)
        store.audit("memory.updated")
        return item

    @app.delete("/api/memories/{memory_id}", status_code=204)
    async def delete_memory(memory_id: str):
        if not core.memory.delete(memory_id):
            raise LookupError("记忆不存在")
        store.audit("memory.deleted")

    @app.get("/api/tasks")
    async def tasks():
        return {"items": store.tasks()}

    @app.get("/api/tasks/reminders")
    async def reminders():
        return {**store.reminder_settings(), "items": store.due_reminders()}

    @app.put("/api/tasks/reminders")
    async def set_reminders(payload: ReminderSettings):
        previous = store.reminder_settings()
        updated = {**previous, **payload.model_dump(mode="json", exclude_unset=True)}
        store.save_reminder_settings(updated)
        if previous["enabled"] != updated["enabled"]:
            store.audit("task.reminders_enabled" if updated["enabled"] else "task.reminders_paused")
        if any(previous[key] != updated[key] for key in ("quiet_enabled", "quiet_start", "quiet_end")):
            store.audit("task.quiet_hours_updated")
        return updated

    @app.get("/api/tasks/reminders/events")
    async def reminder_events(request: Request):
        async def response_events():
            queue = reminder_hub.subscribe()
            try:
                yield "retry: 5000\n\n"
                while not await request.is_disconnected():
                    try:
                        reminder = await asyncio.wait_for(queue.get(), timeout=15)
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
                        continue
                    yield "event: reminder\ndata: " + json.dumps(reminder, ensure_ascii=False) + "\n\n"
            finally:
                reminder_hub.unsubscribe(queue)

        return StreamingResponse(response_events(), media_type="text/event-stream",
                                 headers={"X-Accel-Buffering": "no"})

    @app.post("/api/tasks/{task_id}/reminder/ack", status_code=204)
    async def acknowledge_reminder(task_id: str, payload: ReminderAcknowledgement | None = None):
        try:
            store.acknowledge_reminder(task_id, payload.occurrence_id if payload else None)
        except ReminderChanged:
            raise HTTPException(409, "提醒已更新，请查看最新的一次") from None

    @app.patch("/api/tasks/{task_id}/reminder")
    async def change_reminder(task_id: str, payload: ReminderAction):
        return store.set_reminder_action(task_id, payload.action)

    @app.post("/api/tasks", status_code=201)
    async def add_task(payload: TaskReminderDetails):
        return store.create_task(payload.model_dump(mode="json"))

    @app.put("/api/tasks/{task_id}")
    async def edit_task(task_id: str, payload: TaskReminderDetails):
        omit = None if "reminder_repeat" in payload.model_fields_set else {"reminder_repeat", "reminder_timezone"}
        return store.update_task(task_id, payload.model_dump(mode="json", exclude=omit))

    @app.patch("/api/tasks/{task_id}/status")
    async def set_task_status(task_id: str, payload: TaskStatus):
        return store.set_task_completed(task_id, payload.completed)

    @app.delete("/api/tasks/{task_id}", status_code=204)
    async def delete_task(task_id: str):
        store.delete_task(task_id)

    return app
