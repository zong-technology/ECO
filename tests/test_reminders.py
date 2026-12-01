import unittest
import tempfile
from datetime import time
from pathlib import Path

from eco.reminders import ReminderHub, quiet_hours_active
from eco.store import Store


class QuietHoursTests(unittest.TestCase):
    def test_overnight_boundaries(self):
        settings = {"quiet_enabled": True, "quiet_start": "22:00:00", "quiet_end": "07:00:00"}
        self.assertTrue(quiet_hours_active(settings, time(22, 0)))
        self.assertTrue(quiet_hours_active(settings, time(23, 30)))
        self.assertTrue(quiet_hours_active(settings, time(6, 59)))
        self.assertFalse(quiet_hours_active(settings, time(7, 0)))
        self.assertFalse(quiet_hours_active(settings, time(12, 0)))

    def test_daytime_and_all_day_boundaries(self):
        daytime = {"quiet_enabled": True, "quiet_start": "09:00:00", "quiet_end": "17:00:00"}
        self.assertTrue(quiet_hours_active(daytime, time(9, 0)))
        self.assertFalse(quiet_hours_active(daytime, time(17, 0)))
        all_day = {"quiet_enabled": True, "quiet_start": "07:00:00", "quiet_end": "07:00:00"}
        self.assertTrue(quiet_hours_active(all_day, time(12, 0)))
        self.assertFalse(quiet_hours_active({**all_day, "quiet_enabled": False}, time(12, 0)))

    def test_scheduler_preserves_due_reminder_during_quiet_hours(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory))
            task = store.create_task({
                "title": "免打扰后提醒", "notes": "", "due_on": None,
                "remind_at": "2000-01-01T00:00:00+00:00",
            })
            store.save_reminder_settings({
                "enabled": True, "quiet_enabled": True,
                "quiet_start": "08:00:00", "quiet_end": "08:00:00",
            })

            self.assertEqual(store.claim_due_notifications(), [])
            sent_at = store.rows("SELECT notification_sent_at FROM tasks WHERE id=?", (task["id"],))[0]["notification_sent_at"]
            self.assertIsNone(sent_at)

            store.save_reminder_settings({
                "enabled": True, "quiet_enabled": False,
                "quiet_start": "08:00:00", "quiet_end": "08:00:00",
            })
            self.assertEqual([item["id"] for item in store.claim_due_notifications()], [task["id"]])

    def test_scheduler_does_not_claim_when_reminders_are_paused(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory))
            task = store.create_task({
                "title": "暂停后保留", "notes": "", "due_on": None,
                "remind_at": "2000-01-01T00:00:00+00:00",
            })
            store.save_reminder_settings({
                "enabled": False, "quiet_enabled": False,
                "quiet_start": "22:00:00", "quiet_end": "07:00:00",
            })
            self.assertEqual(store.claim_due_notifications(), [])
            sent_at = store.rows("SELECT notification_sent_at FROM tasks WHERE id=?", (task["id"],))[0]["notification_sent_at"]
            self.assertIsNone(sent_at)

    def test_notification_event_contains_only_display_fields(self):
        hub = ReminderHub()
        queue = hub.subscribe()
        self.assertTrue(hub.has_subscribers)
        hub.publish({"id": "task-1", "title": "提醒标题", "remind_at": "2030-01-01T10:00:00Z",
                     "notes": "不应进入系统通知"})
        self.assertEqual(queue.get_nowait(), {
            "id": "task-1", "title": "提醒标题", "remind_at": "2030-01-01T10:00:00Z",
        })
        hub.unsubscribe(queue)
        self.assertFalse(hub.has_subscribers)


if __name__ == "__main__":
    unittest.main()
