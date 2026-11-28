import asyncio
import json
from dataclasses import dataclass

import httpx


class GatewayError(Exception):
    pass


@dataclass(frozen=True)
class ModelEvent:
    text: str = ""
    usage: tuple[int | None, int | None] | None = None


def parse_usage(payload):
    usage = payload.get("usage")
    if isinstance(usage, dict):
        return tuple(
            value if type(value := usage.get(key)) is int and 0 <= value < 2**31 else None
            for key in ("prompt_tokens", "completion_tokens")
        )
    return None


def decode_event(data, streaming):
    payload = json.loads(data)
    if payload.get("error"):
        raise GatewayError("供应商返回错误，请检查模型和账户配置")
    choices = payload.get("choices") or []
    container = "delta" if streaming else "message"
    text = choices[0].get(container, {}).get("content") if choices else None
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
    async def generate(self, config, key, messages, *, transport=None, probe=False):
        stream = config["stream"] and not probe
        payload = {
            "model": config["model"], "messages": messages,
            "max_tokens": min(config["max_output"], 16) if probe else config["max_output"],
            "stream": stream,
        }
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        if stream:
            payload["stream_options"] = {"include_usage": True}
        try:
            async with asyncio.timeout(config["timeout"]):
                async with httpx.AsyncClient(
                    transport=transport, follow_redirects=False, trust_env=False, timeout=config["timeout"],
                ) as client:
                    endpoint = f'{config["base_url"]}/chat/completions'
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
                                yield decode_event(data, False)
                                return
                            async for data in sse_payloads(response):
                                if data.strip() == "[DONE]":
                                    return
                                yield decode_event(data, True)
                            raise GatewayError("供应商未完整结束流式响应")
        except httpx.HTTPStatusError as error:
            code = error.response.status_code
            messages = {401: "请检查 API 密钥", 403: "请检查账户及模型权限", 404: "请检查 API 地址和模型名称", 429: "供应商限流或额度不足"}
            raise GatewayError(f"模型接口 HTTP {code}：{messages.get(code, '请检查供应商服务及模型参数')}") from None
        except (TimeoutError, httpx.TimeoutException):
            raise GatewayError("模型请求超时，可调整请求超时后重试") from None
        except httpx.RequestError:
            raise GatewayError("无法连接模型供应商，请检查地址、网络和 TLS 配置") from None
        except (ValueError, TypeError, AttributeError, IndexError):
            raise GatewayError("供应商响应格式不兼容，请检查模型或关闭流式请求") from None
