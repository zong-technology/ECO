import asyncio
import json
import logging
from contextlib import aclosing
from dataclasses import dataclass

from .context import build_context, estimate
from .memory import DIRECT, SENSITIVITY, MemoryConflict, MemoryEngine, candidate
from .models import GatewayError, InvalidToolCall, OpenAICompatible
from .settings import Personality, Privacy
from .store import TASK_TOOL_CHANGED, TASK_TOOL_DISABLED, TaskToolPermissionDenied
from .tools import CREATE_TASK_SPEC, validate_task_call

logger = logging.getLogger("eco")


@dataclass
class Turn:
    conversation_id: str
    provider_id: str
    config: dict
    key: str
    messages: list
    memory_ids: list
    text: str
    retry_id: int | None
    privacy: Privacy
    task_tool_revision: int | None
    voice_turn: bool


class Core:
    def __init__(self, store, transport=None):
        self.store = store
        self.memory = MemoryEngine(store)
        self.transport = transport
        self.adapters = {"openai-compatible": OpenAICompatible()}
        self.active = set()

    def personality(self):
        return Personality.model_validate(self.store.setting("personality", {}))

    def privacy(self):
        return Privacy.model_validate(self.store.setting("privacy", {}))

    def provider(self, provider_id):
        provider = self.store.provider(provider_id) if provider_id else None
        if not provider:
            raise LookupError("请先在模型中心选择供应商")
        config, key = provider
        if not config["authorized"]:
            raise PermissionError("请先在模型中心授权向所配置的 API 发送请求")
        return config, key

    def messages_for(self, config, key, messages, *, probe=False, tool=None):
        return self.adapters["openai-compatible"].generate(
            config, key, messages, transport=self.transport, probe=probe, tool=tool,
        )

    async def probe(self, provider_id):
        config, key = self.provider(provider_id)
        async with aclosing(self.messages_for(
            config, key, [{"role": "user", "content": "Reply OK."}], probe=True,
        )) as stream:
            async for event in stream:
                if event.text.strip():
                    self.store.audit("model.probe.ok")
                    return
        raise GatewayError("模型连接已建立，但没有返回文本")

    def prepare(self, conversation_id, request):
        if conversation_id in self.active:
            raise ValueError("此会话正在生成，请等待或停止后再发送")
        if not self.store.rows("SELECT id FROM conversations WHERE id=?", (conversation_id,)):
            raise LookupError("会话不存在")
        revision = None
        if request.propose_task:
            revision = self.store.task_tool_revision()
            if revision is None:
                raise TaskToolPermissionDenied(TASK_TOOL_DISABLED)
        provider_id = request.provider_id or self.store.setting("default_provider")
        config, key = self.provider(provider_id)
        privacy = self.privacy()
        text = request.text
        if request.retry_id:
            latest = self.store.rows(
                """SELECT id, role, content FROM messages WHERE conversation_id=? AND status='complete'
                   ORDER BY id DESC LIMIT 1""", (conversation_id,),
            )
            if not latest or latest[0]["id"] != request.retry_id or latest[0]["role"] != "user":
                raise ValueError("只能重试最后一条未完成的消息")
            text = latest[0]["content"]

        if request.voice_turn and SENSITIVITY.search(text):
            raise ValueError("语音识别结果可能包含私密内容，未发送到模型。请检查后改用文字。")
        if (DIRECT.match(text) and SENSITIVITY.search(text)) or (len(key) >= 8 and key in text):
            raise ValueError("检测到可能的私密内容，消息未发送。可在记忆中心手动保存私密记忆。")
        history = self.store.messages(conversation_id, before=request.retry_id, limit=60, context=True) if privacy.share_history else []
        history = [
            item for item in history
            if not SENSITIVITY.search(item["content"]) and (len(key) < 8 or key not in item["content"])
        ]
        memories = self.memory.related(text) if privacy.memory_enabled and privacy.share_memory else []
        budget = config["context_budget"] - config["max_output"]
        if request.propose_task:
            budget -= estimate(json.dumps(CREATE_TASK_SPEC, ensure_ascii=False))
        messages, used_ids = build_context(
            self.personality(), text, history, memories, budget,
        )
        self.active.add(conversation_id)
        return Turn(conversation_id, provider_id, config, key, messages, used_ids, text,
                    request.retry_id, privacy, revision, request.voice_turn)

    def memory_event(self, turn):
        if turn.retry_id or turn.voice_turn or not turn.privacy.memory_enabled:
            return None
        found = candidate(turn.text)
        if not found:
            return None
        value, direct = found
        if direct:
            try:
                memory, created = self.memory.save(value, source="explicit_chat")
                if created:
                    self.store.audit("memory.saved")
                return {"type": "memory_saved", "created": created, "memory": memory}
            except MemoryConflict:
                return {"type": "memory_candidate", "memory": value.model_dump()}
        if turn.privacy.identify_memory:
            return {"type": "memory_candidate", "memory": value.model_dump()}
        return None

    async def generate(self, turn):
        chunks = []
        characters = 0
        usage = (None, None)
        status = "stopped"
        error = None
        user_id = turn.retry_id
        proposal = None
        proposal_id = None
        proposes_task = turn.task_tool_revision is not None
        try:
            if user_id is None:
                user_id = self.store.append_message(turn.conversation_id, "user", turn.text)
            yield {"type": "start", "user_id": user_id, "memory_count": len(turn.memory_ids)}
            memory_event = self.memory_event(turn)
            if memory_event:
                yield memory_event
            if proposes_task and self.store.task_tool_revision() != turn.task_tool_revision:
                raise TaskToolPermissionDenied(TASK_TOOL_CHANGED)
            async with aclosing(self.messages_for(
                turn.config, turn.key, turn.messages, tool=CREATE_TASK_SPEC if proposes_task else None,
            )) as stream:
                async for event in stream:
                    if event.usage is not None:
                        usage = event.usage
                    if event.call is not None:
                        proposal = validate_task_call(event.call, turn.key)
                    if event.text:
                        characters += len(event.text)
                        if characters > 150_000:
                            raise GatewayError("模型输出超出本地保存上限")
                        chunks.append(event.text)
                        if not proposes_task:
                            yield {"type": "delta", "text": event.text}
            if proposal is None:
                text = "".join(chunks)
                if not text.strip():
                    raise GatewayError("模型没有返回可显示的文本")
                if proposes_task:
                    # A reply with a tool proposal may claim it already ran. Display only ECO's review card.
                    yield {"type": "delta", "text": text}
            else:
                proposal_id = self.store.propose_task(turn.conversation_id, proposal, turn.task_tool_revision)
            status = "complete"
        except asyncio.CancelledError:
            raise
        except (InvalidToolCall, TaskToolPermissionDenied) as failure:
            status, error = "failed", str(failure)
            self.store.audit("tool.proposal_blocked")
        except GatewayError as failure:
            status, error = "failed", str(failure)
        except Exception as failure:
            status, error = "failed", "本地处理失败，请查看 ECO 状态后重试"
            logger.error("chat processing failed (%s)", type(failure).__name__)
        finally:
            try:
                if proposal_id is None:
                    text = "".join(chunks) if not proposes_task or status == "complete" else ""
                    if text or status == "failed":
                        self.store.append_message(turn.conversation_id, "assistant", text, status)
                self.store.record_usage(turn.provider_id, turn.config["model"], usage, status)
            finally:
                self.active.discard(turn.conversation_id)
        if error:
            yield {"type": "error", "message": error, "user_id": user_id}
        if proposal_id is not None:
            yield {"type": "task_proposed", "proposal_id": proposal_id, "status": "awaiting_approval"}
        yield {
            "type": "done", "status": status, "input_tokens": usage[0], "output_tokens": usage[1],
        }
