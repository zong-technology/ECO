from datetime import date, datetime, time as datetime_time, timezone
from ipaddress import ip_address
from typing import Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator, model_validator


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class TaskDetails(Input):
    title: str = Field(min_length=1, max_length=160)
    notes: str = Field(default="", max_length=2000)
    due_on: date | None = None
    remind_at: datetime | None = None

    @field_validator("remind_at")
    @classmethod
    def normalize_reminder(cls, value):
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("提醒时间必须包含时区")
        try:
            return value.astimezone(timezone.utc)
        except OverflowError:
            raise ValueError("提醒时间超出范围") from None


class TaskReminderDetails(TaskDetails):
    reminder_repeat: Literal["daily", "weekly"] | None = None
    reminder_timezone: str | None = Field(default=None, max_length=80)

    @model_validator(mode="after")
    def validate_repeat(self):
        if self.reminder_repeat is None:
            if self.reminder_timezone is not None:
                raise ValueError("请先选择重复频率")
            return self
        if self.remind_at is None or not self.reminder_timezone:
            raise ValueError("重复提醒需要开始时间和时区")
        if self.reminder_timezone in {"localtime", "posixrules"} or self.reminder_timezone.startswith(("posix/", "right/")):
            raise ValueError("请选择有效的 IANA 时区")
        try:
            self.remind_at.astimezone(ZoneInfo(self.reminder_timezone))
        except (ZoneInfoNotFoundError, ValueError, OverflowError):
            raise ValueError("请选择有效的提醒时间和 IANA 时区") from None
        return self


class ReminderAction(Input):
    action: Literal["pause", "resume", "cancel"]


class ReminderAcknowledgement(Input):
    occurrence_id: str = Field(min_length=1, max_length=128)


class TaskStatus(Input):
    completed: StrictBool


class ToolDecision(Input):
    action: Literal["approve", "reject"]


class TaskToolPermission(Input):
    enabled: StrictBool


class ReminderSettings(Input):
    enabled: StrictBool = True
    quiet_enabled: StrictBool = False
    quiet_start: datetime_time = datetime_time(22, 0)
    quiet_end: datetime_time = datetime_time(7, 0)


class Provider(Input):
    name: str = Field(min_length=1, max_length=80)
    base_url: str = Field(min_length=1, max_length=400)
    model: str = Field(min_length=1, max_length=160)
    api_key: str | None = Field(default=None, max_length=4096)
    clear_key: bool = False
    timeout: float = Field(default=60, ge=2, le=180)
    max_output: int = Field(default=800, ge=32, le=8192)
    context_budget: int = Field(default=12000, ge=2048, le=128000)
    stream: bool = True
    authorized: bool = False

    @field_validator("base_url")
    @classmethod
    def safe_url(cls, value):
        link = urlsplit(value)
        host = link.hostname
        port = link.port
        if (
            link.scheme not in {"https", "http"} or not host or link.username is not None
            or link.password is not None or link.query or link.fragment or port == 0
            or any(char.isspace() for char in value) or "\\" in value
        ):
            raise ValueError("请使用不包含凭证和查询参数的 API 基础地址")
        loopback = host in {"localhost", "127.0.0.1", "::1"}
        if link.scheme == "http" and not loopback:
            raise ValueError("非本机 API 地址必须使用 HTTPS")
        try:
            address = ip_address(host)
        except ValueError:
            address = None
        if address is not None and not loopback and not address.is_global:
            raise ValueError("API 地址不可指向内部网络")
        return value.rstrip("/")

    @model_validator(mode="after")
    def valid_budget(self):
        if self.context_budget - self.max_output < 1024:
            raise ValueError("上下文预算必须比最大输出至少多 1024")
        if self.clear_key and self.api_key:
            raise ValueError("请在保存新密钥和清除密钥之间选择一项")
        return self


class Personality(Input):
    name: str = Field(default="ECO", min_length=1, max_length=40)
    language: str = Field(default="简体中文", min_length=1, max_length=50)
    style: str = Field(default="自然、友好、直接", min_length=1, max_length=100)
    detail: Literal["简洁", "适中", "详细"] = "适中"
    mode: Literal["日常聊天", "工作"] = "日常聊天"
    work: str = Field(default="关注目标、进度和可验证结果", max_length=250)
    daily: str = Field(default="自然交流，尊重用户选择", max_length=250)
    proactivity: Literal["低", "适中", "高"] = "低"
    preferences: str = Field(default="", max_length=400)
    boundaries: str = Field(default="", max_length=400)
    voice: str = Field(default="", max_length=120)


class Privacy(Input):
    memory_enabled: bool = True
    identify_memory: bool = True
    share_memory: bool = False
    share_history: bool = True


class ChatInput(Input):
    text: str | None = Field(default=None, min_length=1, max_length=16000)
    retry_id: int | None = Field(default=None, ge=1)
    provider_id: str | None = Field(default=None, max_length=32)
    propose_task: StrictBool = False
    voice_turn: StrictBool = False

    @model_validator(mode="after")
    def one_action(self):
        if (self.text is None) == (self.retry_id is None):
            raise ValueError("请输入消息或指定重试消息")
        if self.retry_id is not None and self.propose_task:
            raise ValueError("请发送一条新消息以提议待办")
        if self.voice_turn and (self.propose_task or self.retry_id is not None):
            raise ValueError("自动发送的语音轮次仅支持新对话消息")
        return self
