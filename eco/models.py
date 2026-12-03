import asyncio
import json
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx


class GatewayError(Exception):
    pass


class InvalidToolCall(GatewayError):
    pass


@dataclass(frozen=True)
class FunctionCall:
    name: str
    arguments: str


@dataclass(frozen=True)
class ModelEvent:
    text: str = ""
    usage: tuple[int | None, int | None] | None = None
    call: FunctionCall | None = None


class FunctionCallBuffer:
    """Collect at most one complete function call across a model response."""

    def __init__(self):
        self.received = False
        self.finish_reason = None
        self.name = ""
        self.arguments = ""

    def collect(self, calls, finish_reason, streaming):
        if calls is not None and not isinstance(calls, list):
            raise InvalidToolCall("供应商返回的工具提议格式无效")
        if calls:
            if len(calls) != 1 or self.finish_reason is not None:
                raise InvalidToolCall("每条消息只接受一条完整的工具提议")
            call = calls[0]
            if not isinstance(call, dict) or call.get("type", "function") != "function":
                raise InvalidToolCall("供应商返回的工具类型不受支持")
            index = call.get("index")
            if streaming and (type(index) is not int or index != 0):
                raise InvalidToolCall("每条消息只接受一条工具提议")
            function = call.get("function", {})
            if not isinstance(function, dict):
                raise InvalidToolCall("供应商返回的工具提议格式无效")
            name, arguments = function.get("name", ""), function.get("arguments", "")
            if not isinstance(name, str) or not isinstance(arguments, str):
                raise InvalidToolCall("供应商返回的工具提议格式无效")
            if len(self.name) + len(name) > 64 or len(self.arguments) + len(arguments) > 32_768:
                raise InvalidToolCall("供应商返回的工具提议超出大小限制")
            self.received = True
            self.name += name
            self.arguments += arguments
        if finish_reason is not None:
            if self.finish_reason is not None and self.finish_reason != finish_reason:
                raise InvalidToolCall("供应商返回了不一致的工具结束状态")
            self.finish_reason = finish_reason

    def complete(self):
        if not self.received and self.finish_reason != "tool_calls":
            return None
        if self.finish_reason != "tool_calls" or not self.name or not self.arguments:
            raise InvalidToolCall("供应商未返回完整的工具提议，可重新提议或手动新建待办")
        return FunctionCall(self.name, self.arguments)


def parse_usage(payload):
    usage = payload.get("usage")
    if isinstance(usage, dict):
        return tuple(
            value if type(value := usage.get(key)) is int and 0 <= value < 2**31 else None
            for key in ("prompt_tokens", "completion_tokens")
        )
    return None


def decode_event(data, streaming, calls=None):
    payload = json.loads(data)
    if payload.get("error"):
        raise GatewayError("供应商返回错误，请检查模型和账户配置")
    choices = payload.get("choices") or []
    container = "delta" if streaming else "message"
    if not choices:
        return ModelEvent(usage=parse_usage(payload))
    choice = choices[0]
    message = choice.get(container) or {}
    if calls is not None:
        calls.collect(message.get("tool_calls"), choice.get("finish_reason"), streaming)
    text = message.get("content")
    return ModelEvent(text if isinstance(text, str) else "", parse_usage(payload))


async def sse_payloads(response):
    lines = []
    async for line in response.aiter_lines():
        if not line:
            if lines:
                yield "\n".join(lines)
                lines.clear()
        elif line.startswith("data:"):
            lines.append(line[5:].lstrip(" "))
    if lines:
        yield "\n".join(lines)


class OpenAICompatible:
    async def generate(self, config, key, messages, *, transport=None, probe=False, tool=None):
        stream = config["stream"] and not probe
        payload = {
            "model": config["model"], "messages": messages,
            "max_tokens": min(config["max_output"], 16) if probe else config["max_output"],
            "stream": stream,
        }
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        if stream:
            payload["stream_options"] = {"include_usage": True}
        if tool is not None:
            payload.update(tools=[tool], tool_choice="auto")
        calls = FunctionCallBuffer() if tool is not None else None
        try:
            async with asyncio.timeout(config["timeout"]):
                async with httpx.AsyncClient(
                    transport=transport, follow_redirects=False, trust_env=False, timeout=config["timeout"],
                ) as client:
                    endpoint = config["base_url"].rstrip("/")
                    suffix = "/chat/completions"
                    if not urlsplit(endpoint).path.endswith(suffix):
                        endpoint += suffix
                    # Some compatible providers stream without supporting usage metadata.
                    for attempt in range(2 if stream else 1):
                        async with client.stream("POST", endpoint, json=payload, headers=headers) as response:
                            if response.status_code in {400, 422} and attempt == 0 and stream:
                                payload.pop("stream_options")
                                continue
                            response.raise_for_status()
                            if not stream:
                                data = bytearray()
                                async for block in response.aiter_bytes():
                                    data.extend(block)
                                    if len(data) > 1_000_000:
                                        raise GatewayError("供应商响应超出大小限制")
                                yield decode_event(data, False, calls)
                            else:
                                async for data in sse_payloads(response):
                                    if data.strip() == "[DONE]":
                                        break
                                    yield decode_event(data, True, calls)
                                else:
                                    raise GatewayError("供应商未完整结束流式响应")
                            if calls is not None and (call := calls.complete()) is not None:
                                yield ModelEvent(call=call)
                            return
        except httpx.HTTPStatusError as error:
            code = error.response.status_code
            messages = {401: "请检查 API 密钥", 403: "请检查账户及模型权限", 404: "请检查 API 地址和模型名称", 429: "供应商限流或额度不足"}
            if tool is not None and code in {400, 422}:
                raise GatewayError(f"模型接口 HTTP {code}，请检查模型是否支持工具调用，或重试普通对话") from None
            raise GatewayError(f"模型接口 HTTP {code}：{messages.get(code, '请检查供应商服务及模型参数')}") from None
        except (TimeoutError, httpx.TimeoutException):
            raise GatewayError("模型请求超时，可调整请求超时后重试") from None
        except httpx.RequestError:
            raise GatewayError("无法连接模型供应商，请检查地址、网络和 TLS 配置") from None
        except (ValueError, TypeError, AttributeError, IndexError):
            raise GatewayError("供应商响应格式不兼容，请检查模型或关闭流式请求") from None
