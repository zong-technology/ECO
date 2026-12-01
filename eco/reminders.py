import asyncio
import logging
from datetime import datetime, time

log = logging.getLogger(__name__)


def quiet_hours_active(settings, current_time: time | None = None) -> bool:
    if not settings["quiet_enabled"]:
        return False
    start = time.fromisoformat(settings["quiet_start"])
    end = time.fromisoformat(settings["quiet_end"])
    current = current_time or datetime.now().astimezone().time()
    if start == end:
        return True
    if start < end:
        return start <= current < end
    return current >= start or current < end


class ReminderHub:
    def __init__(self):
        self._subscribers: set[asyncio.Queue] = set()

    def subscribe(self):
        queue = asyncio.Queue(maxsize=32)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue):
        self._subscribers.discard(queue)

    @property
    def has_subscribers(self):
        return bool(self._subscribers)

    def publish(self, reminder):
        event = {key: reminder[key] for key in ("id", "title", "remind_at")}
        for queue in tuple(self._subscribers):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            queue.put_nowait(event)


async def run_reminder_scheduler(store, hub, interval: float = 30):
    while True:
        try:
            if hub.has_subscribers:
                for reminder in store.claim_due_notifications():
                    hub.publish(reminder)
        except Exception:
            log.exception("本机提醒调度遇到错误")
        await asyncio.sleep(interval)
