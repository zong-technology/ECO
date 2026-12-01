import asyncio
import logging
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

log = logging.getLogger(__name__)
REPEAT_DAYS = {"daily": 1, "weekly": 7}


class ReminderChanged(Exception):
    pass


def reminder_window(anchor, repeat, timezone, reference):
    """Return the latest due occurrence and the next future occurrence."""
    if anchor > reference:
        return None, anchor
    if repeat is None:
        return anchor, None

    zone = ZoneInfo(timezone)
    local_anchor = anchor.astimezone(zone)
    local_today = reference.astimezone(zone).date()
    days = REPEAT_DAYS[repeat]
    index = max(0, (local_today - local_anchor.date()).days // days)

    def occurrence(number):
        if number == 0:
            return anchor
        try:
            local = local_anchor + timedelta(days=number * days)
            # Use the earlier instant for overlapping clocks. A gap shifts forward by its length.
            return local.replace(fold=0).astimezone(UTC)
        except OverflowError:
            return None

    latest = occurrence(index)
    upcoming = occurrence(index + 1)
    while index and (latest is None or latest > reference):
        upcoming = latest or upcoming
        index -= 1
        latest = occurrence(index)
    return latest, upcoming


def quiet_hours_active(settings, current_time: time | None = None) -> bool:
    if not settings["quiet_enabled"]:
        return False
    start = time.fromisoformat(settings["quiet_start"]).replace(tzinfo=None)
    end = time.fromisoformat(settings["quiet_end"]).replace(tzinfo=None)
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
        event = {key: reminder[key] for key in ("id", "title", "remind_at", "occurrence_at", "occurrence_id")}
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
