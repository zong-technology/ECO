"""ECO-side Draft interfaces. Transport, auth encoding and wire fields require joint review."""

from datetime import datetime
from enum import StrEnum
from typing import Protocol

from pydantic import AwareDatetime, Field, JsonValue, model_validator

from .settings import Input


class TaskState(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


TRANSITIONS = {
    TaskState.PENDING: {TaskState.RUNNING, TaskState.AWAITING_APPROVAL, TaskState.FAILED, TaskState.CANCELLED},
    TaskState.RUNNING: {TaskState.AWAITING_APPROVAL, TaskState.SUCCEEDED, TaskState.FAILED, TaskState.CANCELLED},
    TaskState.AWAITING_APPROVAL: {TaskState.PENDING, TaskState.RUNNING, TaskState.FAILED, TaskState.CANCELLED},
}


class Call(Input):
    version: str = Field(min_length=1)
    request_id: str = Field(min_length=1)
    caller_id: str = Field(min_length=1)
    timestamp: AwareDatetime


class Service(Input):
    identifier: str
    versions: list[str]
    healthy: bool


class Capability(Input):
    identifier: str
    description: str
    input_schema: dict[str, JsonValue]


class TaskRequest(Call):
    capability_id: str = Field(min_length=1)
    idempotency_key: str = Field(min_length=1)
    parameters: dict[str, JsonValue]


class TaskError(Input):
    code: str = Field(min_length=1)
    message: str = Field(min_length=1)


class TaskSnapshot(Input):
    task_id: str = Field(min_length=1)
    state: TaskState
    progress: int | None = Field(default=None, ge=0, le=100)
    result: JsonValue = None
    error: TaskError | None = None

    @model_validator(mode="after")
    def validate_outcome(self):
        if self.state == TaskState.SUCCEEDED and self.result is None:
            raise ValueError("成功状态需要实际结果")
        if (self.state == TaskState.FAILED) != (self.error is not None):
            raise ValueError("仅失败状态需要错误信息")
        return self

    def follows(self, prior: "TaskSnapshot") -> bool:
        return self.task_id == prior.task_id and self.state in TRANSITIONS.get(prior.state, ())


class TaskEvent(Call):
    event_id: str
    snapshot: TaskSnapshot


class TaskEngine(Protocol):
    async def submit(self, request: TaskRequest) -> TaskSnapshot: ...
    async def status(self, call: Call, task_id: str) -> TaskSnapshot: ...
    async def cancel(self, call: Call, task_id: str) -> TaskSnapshot: ...


class DeskBoxAdapter(TaskEngine, Protocol):
    async def discover(self) -> Service: ...
    async def authenticate(self, call: Call) -> bool: ...
    async def capabilities(self, call: Call) -> list[Capability]: ...
    async def authorize(self, call: Call, operation: str, resource: str) -> bool: ...
    async def query(self, call: Call, capability_id: str, parameters: dict[str, JsonValue]) -> JsonValue: ...
    async def result(self, call: Call, task_id: str) -> TaskSnapshot: ...
    async def events(self, call: Call, after: datetime | None) -> list[TaskEvent]: ...
    async def audit(self, call: Call, operation: str, outcome: str) -> None: ...


def extensions():
    return [
        {"title": title, "status": "尚未接入", "description": description}
        for title, description in (
            ("DeskBox", "任务适配接口已有草案，等待双方确认与联调"),
            ("实时双向语音", "同时听说、自动打断与语音供应商接入"),
            ("移动终端", "独立的移动端体验"),
            ("硬件扩展", "未来设备和机器人抽象接口"),
        )
    ]
