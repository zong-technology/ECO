import json
import os
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from .reminders import quiet_hours_active
from .security import Vault


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def data_directory() -> Path:
    default = (
        Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "ECO"
        if os.name == "nt" else Path.home() / ".local" / "share" / "eco"
    )
    return Path(os.getenv("ECO_DATA_DIR") or default).expanduser().resolve()


class ProposalDecided(Exception):
    def __init__(self, proposal):
        self.proposal = proposal


class Store:
    def __init__(self, directory: Path):
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.database = directory / "eco.sqlite3"
        self.database.touch(mode=0o600, exist_ok=True)
        self.vault = Vault(directory)
        with self.connect() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS providers (
                    id TEXT PRIMARY KEY, config TEXT NOT NULL, secret BLOB
                );
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY, title TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY, conversation_id TEXT NOT NULL,
                    role TEXT NOT NULL, content TEXT NOT NULL, status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(conversation_id) REFERENCES conversations(id)
                );
                CREATE INDEX IF NOT EXISTS messages_conversation
                    ON messages(conversation_id, id);
                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY, kind TEXT NOT NULL, content TEXT NOT NULL,
                    source TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                    importance INTEGER NOT NULL, confidence REAL NOT NULL,
                    sensitivity TEXT NOT NULL, active INTEGER NOT NULL,
                    normalized TEXT NOT NULL, subject TEXT,
                    UNIQUE(kind, normalized)
                );
                CREATE TABLE IF NOT EXISTS usage (
                    id INTEGER PRIMARY KEY, provider_id TEXT NOT NULL, model TEXT NOT NULL,
                    input_tokens INTEGER, output_tokens INTEGER, status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS audit (
                    id INTEGER PRIMARY KEY, event TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY, title TEXT NOT NULL, notes TEXT NOT NULL,
                    due_on TEXT, completed_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                    remind_at TEXT, reminded_at TEXT, notification_sent_at TEXT
                );
                CREATE TABLE IF NOT EXISTS task_proposals (
                    id TEXT PRIMARY KEY,
                    message_id INTEGER NOT NULL UNIQUE REFERENCES messages(id),
                    details TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('awaiting_approval', 'succeeded', 'cancelled')),
                    task_id TEXT, decided_at TEXT
                );
            """)
            task_columns = {row["name"] for row in connection.execute("PRAGMA table_info(tasks)")}
            for column in ("remind_at", "reminded_at", "notification_sent_at"):
                if column not in task_columns:
                    connection.execute(f"ALTER TABLE tasks ADD COLUMN {column} TEXT")
            connection.execute(
                "CREATE INDEX IF NOT EXISTS tasks_pending_reminders ON tasks(remind_at) "
                "WHERE completed_at IS NULL AND reminded_at IS NULL"
            )

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.database, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def rows(self, command, parameters=()):
        with self.connect() as connection:
            return [dict(row) for row in connection.execute(command, parameters)]

    def setting(self, name, default=None):
        rows = self.rows("SELECT value FROM settings WHERE name=?", (name,))
        return json.loads(rows[0]["value"]) if rows else default

    def set_setting(self, name, value):
        with self.connect() as connection:
            connection.execute(
                "INSERT INTO settings VALUES (?, ?) ON CONFLICT(name) DO UPDATE SET value=excluded.value",
                (name, json.dumps(value, ensure_ascii=False)),
            )

    def providers(self):
        return [
            {"id": row["id"], **json.loads(row["config"]), "has_key": bool(row["has_key"])}
            for row in self.rows("SELECT id, config, secret IS NOT NULL AS has_key FROM providers ORDER BY rowid")
        ]

    def provider(self, provider_id):
        rows = self.rows("SELECT config, secret FROM providers WHERE id=?", (provider_id,))
        if not rows:
            return None
        row = rows[0]
        return json.loads(row["config"]), self.vault.decrypt(row["secret"])

    def save_provider(self, provider_id, config, secret, clear_key):
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute("SELECT config, secret FROM providers WHERE id=?", (provider_id,)).fetchone()
            if existing and secret is None and not clear_key:
                if json.loads(existing["config"])["base_url"] != config["base_url"]:
                    raise ValueError("更换 API 地址时，请重新输入密钥或选择清除密钥")
                encrypted = existing["secret"]
            else:
                encrypted = self.vault.encrypt(secret) if secret else None
            connection.execute(
                "INSERT INTO providers VALUES (?, ?, ?) ON CONFLICT(id) DO UPDATE SET config=excluded.config, secret=excluded.secret",
                (provider_id, json.dumps(config, ensure_ascii=False), encrypted),
            )

    def create_conversation(self):
        record = {"id": uuid4().hex, "title": "新会话", "updated_at": now()}
        with self.connect() as connection:
            connection.execute("INSERT INTO conversations VALUES (:id, :title, :updated_at)", record)
        return record

    def conversations(self):
        return self.rows("SELECT * FROM conversations ORDER BY updated_at DESC, rowid DESC")

    def messages(self, conversation_id, before=None, limit=100, context=False):
        condition = " AND status='complete' AND content<>''" if context else ""
        items = list(reversed(self.rows(
            f"""SELECT id, role, content, status, created_at FROM messages
                WHERE conversation_id=? AND (? IS NULL OR id < ?){condition}
                ORDER BY id DESC LIMIT ?""",
            (conversation_id, before, before, limit),
        )))
        if not context and items:
            by_id = {item["id"]: item for item in items}
            placeholders = ",".join("?" for _ in by_id)
            for row in self.rows(
                f"SELECT * FROM task_proposals WHERE message_id IN ({placeholders})", tuple(by_id),
            ):
                by_id[row["message_id"]]["task_proposal"] = self._task_proposal_view(row)
        return items

    def append_message(self, conversation_id, role, content, status="complete"):
        with self.connect() as connection:
            return self._append_message(connection, conversation_id, role, content, status, now())

    def _append_message(self, connection, conversation_id, role, content, status, timestamp):
        cursor = connection.execute(
            "INSERT INTO messages(conversation_id, role, content, status, created_at) VALUES (?, ?, ?, ?, ?)",
            (conversation_id, role, content, status, timestamp),
        )
        title = " ".join(content.split())[:44] if role == "user" else None
        connection.execute(
            """UPDATE conversations SET updated_at=?,
               title=CASE WHEN title='新会话' THEN COALESCE(?,title) ELSE title END WHERE id=?""",
            (timestamp, title, conversation_id),
        )
        return cursor.lastrowid

    def record_usage(self, provider_id, model, usage, status):
        with self.connect() as connection:
            connection.execute(
                """INSERT INTO usage(provider_id, model, input_tokens, output_tokens, status, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (provider_id, model, usage[0], usage[1], status, now()),
            )

    def audit(self, event):
        with self.connect() as connection:
            connection.execute("INSERT INTO audit(event, created_at) VALUES (?, ?)", (event, now()))

    def tasks(self):
        return self.rows("""
            SELECT * FROM tasks ORDER BY completed_at IS NOT NULL,
                CASE WHEN completed_at IS NULL THEN due_on IS NULL END,
                CASE WHEN completed_at IS NULL THEN due_on END, updated_at DESC, rowid DESC
        """)

    def create_task(self, details):
        with self.connect() as connection:
            timestamp = now()
            item = self._insert_task(connection, details, timestamp)
            connection.execute("INSERT INTO audit(event, created_at) VALUES (?, ?)", ("task.created", timestamp))
            return item

    def _insert_task(self, connection, details, timestamp):
        with closing(connection.execute(
            """INSERT INTO tasks(id, title, notes, due_on, created_at, updated_at, remind_at)
               VALUES (:id, :title, :notes, :due_on, :timestamp, :timestamp, :remind_at) RETURNING *""",
            {**details, "id": uuid4().hex, "timestamp": timestamp},
        )) as cursor:
            return dict(cursor.fetchone())

    @staticmethod
    def _task_proposal_view(row):
        return {
            "id": row["id"], "status": row["status"], "details": json.loads(row["details"]),
            "task_id": row["task_id"], "decided_at": row["decided_at"],
        }

    def propose_task(self, conversation_id, details):
        proposal_id, timestamp = uuid4().hex, now()
        with self.connect() as connection:
            message_id = self._append_message(connection, conversation_id, "assistant", "", "complete", timestamp)
            connection.execute(
                """INSERT INTO task_proposals(id, message_id, details, status)
                   VALUES (?, ?, ?, 'awaiting_approval')""",
                (proposal_id, message_id, json.dumps(details, ensure_ascii=False)),
            )
            connection.execute("INSERT INTO audit(event, created_at) VALUES (?, ?)", ("tool.task_proposed", timestamp))
        return proposal_id

    def decide_task_proposal(self, conversation_id, proposal_id, action):
        target = {"approve": "succeeded", "reject": "cancelled"}[action]
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """SELECT p.* FROM task_proposals p JOIN messages m ON m.id=p.message_id
                   WHERE p.id=? AND m.conversation_id=?""",
                (proposal_id, conversation_id),
            ).fetchone()
            if row is None:
                raise LookupError("待办提议不存在")
            proposal = self._task_proposal_view(row)
            if proposal["status"] == target:
                return proposal
            if proposal["status"] != "awaiting_approval":
                raise ProposalDecided(proposal)

            timestamp = now()
            task_id = None
            if target == "succeeded":
                task_id = self._insert_task(connection, proposal["details"], timestamp)["id"]
            connection.execute(
                "UPDATE task_proposals SET status=?, task_id=?, decided_at=? WHERE id=?",
                (target, task_id, timestamp, proposal_id),
            )
            event = "tool.task_created" if task_id else "tool.task_rejected"
            connection.execute("INSERT INTO audit(event, created_at) VALUES (?, ?)", (event, timestamp))
            return {**proposal, "status": target, "task_id": task_id, "decided_at": timestamp}

    def update_task(self, task_id, details):
        return self._write_task(
            """UPDATE tasks SET title=:title, notes=:notes, due_on=:due_on,
                   reminded_at=CASE WHEN remind_at IS :remind_at THEN reminded_at ELSE NULL END,
                   notification_sent_at=CASE WHEN remind_at IS :remind_at THEN notification_sent_at ELSE NULL END,
                   remind_at=:remind_at, updated_at=:timestamp
               WHERE id=:id RETURNING *""",
            {**details, "id": task_id}, "task.updated",
        )

    def set_task_completed(self, task_id, completed):
        return self._write_task(
            """UPDATE tasks SET
                   updated_at=CASE WHEN (completed_at IS NOT NULL) = :completed THEN updated_at ELSE :timestamp END,
                   completed_at=CASE WHEN :completed THEN COALESCE(completed_at, :timestamp) ELSE NULL END,
                   reminded_at=CASE WHEN :completed THEN reminded_at ELSE NULL END,
                   notification_sent_at=CASE WHEN :completed THEN notification_sent_at ELSE NULL END
               WHERE id=:id RETURNING *""",
            {"id": task_id, "completed": completed}, "task.completed" if completed else "task.reopened",
        )

    def delete_task(self, task_id):
        self._write_task("DELETE FROM tasks WHERE id=:id RETURNING id", {"id": task_id}, "task.deleted")

    def reminder_settings(self):
        settings = self.setting("task_reminder_settings")
        if settings is None:
            settings = {
                "enabled": self.setting("task_reminders_enabled", True),
                "quiet_enabled": False,
                "quiet_start": "22:00:00",
                "quiet_end": "07:00:00",
            }
        return settings

    def save_reminder_settings(self, settings):
        self.set_setting("task_reminder_settings", settings)

    def reminders_enabled(self):
        return self.reminder_settings()["enabled"]

    def claim_due_notifications(self):
        timestamp = now()
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            settings = connection.execute(
                "SELECT value FROM settings WHERE name='task_reminder_settings'"
            ).fetchone()
            if settings:
                reminder_settings = json.loads(settings["value"])
            else:
                enabled = connection.execute(
                    "SELECT value FROM settings WHERE name='task_reminders_enabled'"
                ).fetchone()
                reminder_settings = {
                    "enabled": json.loads(enabled["value"]) if enabled else True,
                    "quiet_enabled": False, "quiet_start": "22:00:00", "quiet_end": "07:00:00",
                }
            if not reminder_settings["enabled"] or quiet_hours_active(reminder_settings):
                return []
            rows = connection.execute(
                """SELECT * FROM tasks WHERE completed_at IS NULL AND reminded_at IS NULL
                   AND notification_sent_at IS NULL AND remind_at IS NOT NULL AND remind_at<=?
                   ORDER BY remind_at, created_at""",
                (timestamp,),
            ).fetchall()
            claimed = []
            for row in rows:
                cursor = connection.execute(
                    """UPDATE tasks SET notification_sent_at=? WHERE id=?
                       AND notification_sent_at IS NULL AND reminded_at IS NULL
                       AND completed_at IS NULL""",
                    (timestamp, row["id"]),
                )
                if cursor.rowcount:
                    claimed.append(dict(row))
            if claimed:
                connection.execute("INSERT INTO audit(event, created_at) VALUES (?, ?)",
                                   ("task.reminder_notifications_queued", timestamp))
            return claimed

    def due_reminders(self):
        if not self.reminders_enabled():
            return []
        return self.rows(
            """SELECT * FROM tasks WHERE completed_at IS NULL AND reminded_at IS NULL
               AND remind_at IS NOT NULL AND remind_at<=? ORDER BY remind_at, created_at""",
            (now(),),
        )

    def acknowledge_reminder(self, task_id):
        timestamp = now()
        with self.connect() as connection:
            cursor = connection.execute(
                """UPDATE tasks SET reminded_at=?, updated_at=? WHERE id=?
                   AND completed_at IS NULL AND reminded_at IS NULL
                   AND remind_at IS NOT NULL AND remind_at<=?""",
                (timestamp, timestamp, task_id, timestamp),
            )
            if cursor.rowcount:
                connection.execute("INSERT INTO audit(event, created_at) VALUES (?, ?)",
                                   ("task.reminder_acknowledged", timestamp))
                return True
            exists = connection.execute("SELECT 1 FROM tasks WHERE id=?", (task_id,)).fetchone()
            if exists is None:
                raise LookupError("待办不存在")
            return False

    def _write_task(self, command, parameters, event):
        timestamp = now()
        with self.connect() as connection:
            with closing(connection.execute(command, {**parameters, "timestamp": timestamp})) as cursor:
                task = cursor.fetchone()
            if task is None:
                raise LookupError("待办不存在")
            connection.execute("INSERT INTO audit(event, created_at) VALUES (?, ?)", (event, timestamp))
            return dict(task)
