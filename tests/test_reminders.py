import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time
from pathlib import Path
from unittest.mock import patch

from eco.reminders import ReminderChanged, ReminderHub, quiet_hours_active, reminder_window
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
                     "occurrence_at": "2030-01-02T10:00:00+00:00", "occurrence_id": "instance-1",
                     "notes": "不应进入系统通知"})
        self.assertEqual(queue.get_nowait(), {
            "id": "task-1", "title": "提醒标题", "remind_at": "2030-01-01T10:00:00Z",
            "occurrence_at": "2030-01-02T10:00:00+00:00", "occurrence_id": "instance-1",
        })
        hub.unsubscribe(queue)
        self.assertFalse(hub.has_subscribers)


class RecurringReminderTests(unittest.TestCase):
    def test_daily_reminder_uses_local_clock_across_daylight_saving(self):
        anchor = datetime.fromisoformat("2026-03-07T14:00:00Z")  # 09:00 in New York
        for reference, latest, upcoming in (
            ("2026-03-08T12:59:59Z", "2026-03-07T14:00:00Z", "2026-03-08T13:00:00Z"),
            ("2026-03-08T13:00:00Z", "2026-03-08T13:00:00Z", "2026-03-09T13:00:00Z"),
            ("2026-11-01T14:00:00Z", "2026-11-01T14:00:00Z", "2026-11-02T14:00:00Z"),
        ):
            with self.subTest(reference=reference):
                self.assertEqual(reminder_window(anchor, "daily", "America/New_York", datetime.fromisoformat(reference)),
                                 (datetime.fromisoformat(latest), datetime.fromisoformat(upcoming)))

    def test_dst_gap_shifts_forward_and_overlapping_clock_runs_once(self):
        gap_anchor = datetime.fromisoformat("2026-03-07T07:30:00Z")  # 02:30 before the jump
        self.assertEqual(reminder_window(gap_anchor, "daily", "America/New_York", datetime.fromisoformat("2026-03-08T08:00:00Z")), (
            datetime.fromisoformat("2026-03-08T07:30:00Z"),  # 03:30 on this day
            datetime.fromisoformat("2026-03-09T06:30:00Z"),
        ))
        overlap_anchor = datetime.fromisoformat("2026-10-31T05:30:00Z")
        first, second = "2026-11-01T05:30:00Z", "2026-11-01T06:30:00Z"
        for reference in (first, second):
            self.assertEqual(reminder_window(overlap_anchor, "daily", "America/New_York", datetime.fromisoformat(reference)), (
                datetime.fromisoformat(first), datetime.fromisoformat("2026-11-02T06:30:00Z"),
            ))

    def test_weekly_schedule_coalesces_missed_weeks(self):
        anchor = datetime.fromisoformat("2026-03-02T01:00:00Z")  # Monday at 09:00 in Shanghai
        reference = datetime.fromisoformat("2026-12-01T04:00:00Z")
        self.assertEqual(reminder_window(anchor, "weekly", "Asia/Shanghai", reference), (
            datetime.fromisoformat("2026-11-30T01:00:00Z"), datetime.fromisoformat("2026-12-07T01:00:00Z"),
        ))

    def test_notification_claim_and_acknowledgement_are_per_occurrence(self):
        with tempfile.TemporaryDirectory() as directory, patch("eco.store.now") as clock:
            clock.return_value = "2026-12-01T08:59:59+00:00"
            store = Store(Path(directory))
            item = store.create_task({
                "title": "复习单词", "notes": "", "due_on": None, "remind_at": "2026-12-01T09:00:00Z",
                "reminder_repeat": "daily", "reminder_timezone": "UTC",
            })
            self.assertEqual(store.due_reminders(), [])
            clock.return_value = "2026-12-01T09:00:00.000+00:00"
            first, = store.due_reminders()
            self.assertEqual(first["occurrence_at"], "2026-12-01T09:00:00+00:00")
            with ThreadPoolExecutor(max_workers=2) as pool:
                batches = list(pool.map(lambda _: store.claim_due_notifications(), range(2)))
            self.assertEqual([reminder["occurrence_id"] for batch in batches for reminder in batch], [first["occurrence_id"]])

            clock.return_value = "2026-12-09T09:00:00+00:00"
            reopened = Store(Path(directory))
            latest, = reopened.due_reminders()
            self.assertEqual(latest["occurrence_at"], clock.return_value)
            self.assertEqual(reopened.tasks()[0]["next_reminder_at"], "2026-12-10T09:00:00+00:00")
            with self.assertRaises(ReminderChanged):
                reopened.acknowledge_reminder(item["id"], first["occurrence_id"])
            self.assertEqual(reopened.claim_due_notifications()[0]["occurrence_id"], latest["occurrence_id"])
            self.assertTrue(reopened.acknowledge_reminder(item["id"], latest["occurrence_id"]))
            self.assertFalse(reopened.acknowledge_reminder(item["id"], latest["occurrence_id"]))
            self.assertEqual(reopened.due_reminders(), [])

    def test_global_pause_and_quiet_hours_preserve_latest_occurrence(self):
        with tempfile.TemporaryDirectory() as directory, patch("eco.store.now") as clock:
            clock.return_value = "2026-11-30T10:00:00+00:00"
            store = Store(Path(directory))
            task = store.create_task({
                "title": "整理本周笔记", "notes": "", "due_on": None, "remind_at": "2026-11-30T09:00:00Z",
                "reminder_repeat": "daily", "reminder_timezone": "UTC",
            })
            settings = {"enabled": False, "quiet_enabled": True, "quiet_start": "09:00:00", "quiet_end": "09:00:00"}
            store.save_reminder_settings(settings)
            self.assertEqual(store.due_reminders(), [])
            self.assertEqual(store.claim_due_notifications(), [])

            clock.return_value = "2026-12-03T10:00:00+00:00"
            store.save_reminder_settings({**settings, "enabled": True})
            self.assertEqual(store.claim_due_notifications(), [])
            store.save_reminder_settings({**settings, "enabled": True, "quiet_enabled": False})
            due, = store.claim_due_notifications()
            self.assertEqual((due["id"], due["occurrence_at"]), (task["id"], "2026-12-03T09:00:00+00:00"))
            self.assertEqual(store.claim_due_notifications(), [])


if __name__ == "__main__":
    unittest.main()
