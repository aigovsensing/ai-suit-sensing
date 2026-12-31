import os
import re
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from src import report_scheduler as rs

WORKFLOWS = Path(__file__).parents[2] / ".github" / "workflows"


def kst(text):
    return datetime.fromisoformat(text).replace(tzinfo=rs.KST)


class FakeWorld:
    """시계·sleep·GitHub API 대역."""

    def __init__(self, now, runs=None, dispatch_errors=0, runs_error=False):
        self.time, self._runs = kst(now), runs or {}
        self.dispatch_errors, self.runs_error, self.dispatched = dispatch_errors, runs_error, []

    def now(self):
        return self.time

    def sleep(self, seconds):
        self.time += timedelta(seconds=seconds)

    def runs(self, workflow, since):
        if self.runs_error:
            raise OSError("api down")
        return self._runs.get(workflow, [])

    def dispatch(self, workflow, ref):
        if self.dispatch_errors:
            self.dispatch_errors -= 1
            raise OSError("502")
        self.dispatched.append((workflow, ref, self.time.strftime("%d %H:%M")))

    def run(self, slot, run_id=100):
        return rs.run_slot(slot, self, run_id, "main", self.now, self.sleep)


class SchedulerTest(unittest.TestCase):
    def setUp(self):
        p = patch.dict(os.environ, {"MORNING_REPORT_HOUR": "", "EVENING_REPORT_HOUR": ""})
        p.start()
        self.addCleanup(p.stop)

    def test_waits_until_target_then_dispatches(self):
        for slot, start, workflow, at in (
            ("morning", "2026-12-31T01:25", "lawsuit-monitor.yml", "31 07:00"),
            ("evening", "2026-12-31T15:25", "lawsuit-monitor.yml", "31 21:00"),
            ("consolidated", "2026-12-31T19:08", "consolidated-email.yml", "31 23:00"),
        ):
            world = FakeWorld(start)
            self.assertEqual(world.run(slot), "dispatched")
            self.assertEqual(world.dispatched, [(workflow, "main", at)])

    def test_late_start_dispatches_immediately_unless_already_ran(self):
        world = FakeWorld("2027-01-01T00:30")
        self.assertEqual(world.run("evening"), "dispatched")
        self.assertEqual(world.dispatched[0][2], "01 00:30")

        for run, expected in (
            ({"id": 5, "status": "completed", "conclusion": "success"}, "already-ran"),
            ({"id": 5, "status": "in_progress", "conclusion": None}, "already-ran"),
            ({"id": 5, "status": "completed", "conclusion": "failure"}, "dispatched"),
        ):
            world = FakeWorld("2027-01-01T00:30", {"lawsuit-monitor.yml": [run]})
            self.assertEqual(world.run("evening"), expected)

    def test_only_oldest_waiter_of_a_slot_stays(self):
        def waiter(run_id, title, status="in_progress"):
            return {rs.WORKFLOW_FILE: [{"id": run_id, "display_title": title, "status": status}]}

        for runs, expected in (
            (waiter(99, "25 6 * * *"), "duplicate"),
            (waiter(99, "evening"), "duplicate"),
            (waiter(101, "25 6 * * *"), "dispatched"),            # 나중에 시작한 실행
            (waiter(99, "28 8 * * *"), "dispatched"),             # 다른 슬롯
            (waiter(99, "25 6 * * *", "completed"), "dispatched"),
        ):
            self.assertEqual(FakeWorld("2026-12-31T17:05", runs).run("evening"), expected)

    def test_out_of_window_does_nothing(self):
        world = FakeWorld("2026-12-31T10:00")
        self.assertEqual(world.run("evening"), "out-of-window")
        self.assertEqual(world.dispatched, [])

    def test_api_errors_do_not_lose_the_report(self):
        self.assertEqual(FakeWorld("2026-12-31T19:55", runs_error=True).run("evening"), "dispatched")
        self.assertEqual(FakeWorld("2026-12-31T19:55", dispatch_errors=3).run("evening"), "dispatched")
        with self.assertRaises(OSError):
            FakeWorld("2026-12-31T19:55", dispatch_errors=4).run("evening")

    def test_hour_variable_changes_target(self):
        with patch.dict(os.environ, {"EVENING_REPORT_HOUR": "20"}):
            world = FakeWorld("2026-12-31T18:35")
            world.run("evening")
        self.assertEqual(world.dispatched[0][2], "31 20:00")

    def test_workflow_crons_match_slots_and_start_within_wait_limit(self):
        text = (WORKFLOWS / rs.WORKFLOW_FILE).read_text(encoding="utf-8")
        crons = re.findall(r'- cron: "([^"]+)"', text)
        self.assertEqual(sorted(crons), sorted(rs.CRON_SLOTS))
        for cron, slot in rs.CRON_SLOTS.items():
            minute, hour = map(int, cron.split()[:2])
            start = datetime(2026, 12, 31, hour, minute, tzinfo=rs.timezone.utc)
            target = rs.pick_target(start, rs.target_hour(slot))
            self.assertGreater(target, start, cron)
        for workflow, _, _ in rs.SLOTS.values():
            self.assertIn("workflow_dispatch", (WORKFLOWS / workflow).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
