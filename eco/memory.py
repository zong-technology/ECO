import re
import unicodedata
from typing import Literal
from uuid import uuid4

from pydantic import Field

from .settings import Input
from .store import now

Kind = Literal["episode", "fact", "preference", "task", "system"]
SENSITIVITY = re.compile(
    r"密码|口令|密钥|身份证|银行卡|病历|住址|手机号|验证码|"
    r"password|passcode|api[_ -]?key|secret|sk-[a-z0-9]|token\s*[:=]|"
    r"\b\d{7,}\b|[\w.+-]+@[\w.-]+\.[a-z]{2,}", re.I,
)
DIRECT = re.compile(r"^(?:请?记住|帮我记住|remember(?: that)?\b)\s*[:：，,]?\s*(.+)$", re.I)
PREFERENCE = re.compile(r"^(?:我(?:更|最)?(?:喜欢|偏好|不喜欢)|i (?:prefer|like|dislike)\b)", re.I)
FACT = re.compile(r"^(?:我的.{1,18}?[是为：:]|my .{1,30}? is\b)", re.I)
SUBJECT = re.compile(
    r"^(?:我的(?P<zh>.{1,18}?)[是为：:]|my (?P<en>.{1,30}?) is\b)", re.I,
)
ENGLISH_STOP_WORDS = {
    "am", "and", "are", "can", "could", "do", "does", "favorite", "for", "from", "have",
    "help", "how", "is", "it", "like", "me", "my", "of", "please", "remember", "that",
    "the", "this", "to", "what", "when", "where", "which", "with", "would", "you", "your",
}
HAN_STOP_BIGRAMS = {
    "一下", "什么", "你们", "你的", "你能", "关于", "可以", "喜欢", "如何", "帮我", "怎么",
    "我喜", "我想", "我的", "我该", "有没", "请问",
}


class Memory(Input):
    kind: Kind
    content: str = Field(min_length=1, max_length=1200)
    importance: int = Field(default=3, ge=1, le=5)
    confidence: float = Field(default=1, ge=0, le=1)
    sensitivity: Literal["normal", "private"] = "normal"
    active: bool = True
    replace_conflict: bool = False


class MemoryConflict(Exception):
    def __init__(self, existing):
        self.existing = existing


def normalized(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split()).strip("。.!！？?；;")


def terms(text):
    text = normalized(text)
    words = set(re.findall(r"[a-z0-9]{2,}", text)) - ENGLISH_STOP_WORDS
    for segment in re.findall(r"[\u3400-\u9fff]+", text):
        for index in range(len(segment) - 1):
            bigram = segment[index:index + 2]
            if bigram in HAN_STOP_BIGRAMS:
                continue
            words.add(bigram)
            if index + 2 < len(segment) and segment[index + 1:index + 3] not in HAN_STOP_BIGRAMS:
                words.add(segment[index:index + 3])
    return words


def candidate(text):
    match = DIRECT.match(text)
    content = (match.group(1) if match else text).strip()
    if not normalized(content) or len(content) > 300 or any(mark in content for mark in ("\n", "?", "？")) or SENSITIVITY.search(content):
        return None
    if PREFERENCE.match(content):
        kind = "preference"
    elif FACT.match(content):
        kind = "fact"
    elif match:
        kind = "episode"
    else:
        return None
    return Memory(kind=kind, content=content), bool(match)


class MemoryEngine:
    fields = "id, kind, content, source, created_at, updated_at, importance, confidence, sensitivity, active"

    def __init__(self, store):
        self.store = store

    def list(self, query="", kind=None, limit=100, offset=0):
        return self.store.rows(
            f"""SELECT {self.fields} FROM memories
                WHERE (? = '' OR instr(lower(content), lower(?)) > 0)
                  AND (? IS NULL OR kind = ?) ORDER BY updated_at DESC, rowid DESC LIMIT ? OFFSET ?""",
            (query, query, kind, kind, limit, offset),
        )

    def related(self, query, limit=5):
        query_terms = terms(query)
        if not query_terms:
            return []
        weights = {term: 1 if len(term) == 2 and not term.isascii() else 2 for term in query_terms}
        # ponytail: rank the latest 1000 eligible memories; add FTS/vector indexing when the corpus grows.
        candidates = self.store.rows(
            f"""SELECT {self.fields} FROM memories WHERE active=1 AND sensitivity='normal'
                ORDER BY updated_at DESC, rowid DESC LIMIT 1000"""
        )
        ranked = []
        for item in candidates:
            if SENSITIVITY.search(item["content"]):
                continue
            words = terms(item["content"])
            score = sum(weights[term] for term in words & query_terms)
            if score:
                ranked.append((score, -len(words), item["importance"], item["confidence"], item))
        ranked.sort(key=lambda rank: rank[:-1], reverse=True)
        return [rank[-1] for rank in ranked[:limit]]

    def save(self, value, memory_id=None, source="manual"):
        content = value.content
        normalized_content = normalized(content)
        if not normalized_content:
            raise ValueError("记忆内容不能为空")
        match = SUBJECT.match(normalized_content)
        subject = normalized(match.group("zh") or match.group("en")) if match else None
        sensitivity = "private" if SENSITIVITY.search(content) else value.sensitivity
        with self.store.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                f"SELECT {self.fields} FROM memories WHERE id=?", (memory_id,)
            ).fetchone() if memory_id else None
            if memory_id and existing is None:
                raise LookupError("记忆不存在")
            duplicate = connection.execute(
                f"SELECT {self.fields} FROM memories WHERE kind=? AND normalized=? AND id<>?",
                (value.kind, normalized_content, memory_id or ""),
            ).fetchone()
            if duplicate:
                if memory_id:
                    raise MemoryConflict(dict(duplicate))
                return dict(duplicate), False
            conflict = connection.execute(
                f"""SELECT {self.fields} FROM memories
                    WHERE kind=? AND subject=? AND active=1 AND id<>? ORDER BY updated_at DESC LIMIT 1""",
                (value.kind, subject, memory_id or ""),
            ).fetchone() if subject and value.active else None
            if conflict and (not value.replace_conflict or existing):
                raise MemoryConflict(dict(conflict))
            target = existing or conflict
            timestamp = now()
            row = {
                "id": target["id"] if target else uuid4().hex,
                "kind": value.kind, "content": content, "source": source,
                "created_at": target["created_at"] if target else timestamp, "updated_at": timestamp,
                "importance": value.importance, "confidence": value.confidence,
                "sensitivity": sensitivity, "active": int(value.active),
                "normalized": normalized_content, "subject": subject,
            }
            connection.execute("""
                INSERT INTO memories VALUES (:id,:kind,:content,:source,:created_at,:updated_at,
                    :importance,:confidence,:sensitivity,:active,:normalized,:subject)
                ON CONFLICT(id) DO UPDATE SET kind=excluded.kind,content=excluded.content,source=excluded.source,
                    updated_at=excluded.updated_at,importance=excluded.importance,confidence=excluded.confidence,
                    sensitivity=excluded.sensitivity,active=excluded.active,normalized=excluded.normalized,
                    subject=excluded.subject
            """, row)
        return {key: row[key] for key in self.fields.split(", ")}, target is None

    def delete(self, memory_id):
        with self.store.connect() as connection:
            return connection.execute("DELETE FROM memories WHERE id=?", (memory_id,)).rowcount > 0
