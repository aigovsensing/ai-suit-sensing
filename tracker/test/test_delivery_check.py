import os
import unittest
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

from src import delivery_check as dc
from src.report_email import CONSOLIDATED_MARKER

BOT = {"login": "github-actions[bot]"}
TARGET = datetime(2026, 12, 31, 21, 0, tzinfo=dc.KST)


class DeliveryCheckTest(unittest.TestCase):
    def check(self, bodies, slot="evening", start=TARGET, enabled="1", user=BOT, title_day="2026-12-31 Thu"):
        self.time = start

        def sleep(seconds):
            self.time += timedelta(seconds=seconds)

        self.slack = MagicMock()
        issues = [
            {"title": "AI학습데이터 저작권 소송 모니터링 (2027-01-01 Fri)", "number": 9},
            {"title": f"AI학습데이터 저작권 소송 모니터링 ({title_day})", "number": 8},
        ]
        env = {"ENABLE_EMAIL_SENDER": enabled, "ENABLE_EMAIL_EVENING": "1", "ENABLE_EMAIL_CONSOLIDATED": "1"}
        with patch.dict(os.environ, env), patch.multiple(
            dc, list_issues_by_label=MagicMock(return_value=issues),
            list_comments=MagicMock(return_value=[{"body": b, "user": user} for b in bodies]),
            post_to_slack=self.slack,
        ):
            return dc.check_delivery(slot, TARGET, "o", "r", "t", "hook", lambda: self.time, sleep)

    def test_sent_report_is_silent(self):
        self.assertEqual(self.check(["본문\n\n<!-- report-email:evening:sent -->"]), "sent")
        self.assertEqual(self.check([CONSOLIDATED_MARKER], slot="consolidated"), "sent")
        self.slack.assert_not_called()

    def test_waits_for_grace_period_then_alerts(self):
        self.assertEqual(self.check(["본문\n\n<!-- report-email:evening:pending -->"]), "pending")
        self.assertEqual(self.time, TARGET + dc.GRACE)
        text = self.slack.call_args.args[1]
        self.assertIn("석간 메일 지연", text)
        self.assertIn("21:30 현재", text)
        self.assertIn("자동으로 재발송", text)
        self.assertIn("/issues/8", text)

    def test_missing_report_or_issue_alerts(self):
        self.assertEqual(self.check(["<!-- report-email:morning:sent -->"]), "missing")
        self.slack.assert_called_once()
        self.assertEqual(self.check([], title_day="2026-12-30 Wed"), "missing")
        self.slack.assert_called_once()

    def test_late_start_past_midnight_checks_target_day(self):
        start = TARGET + timedelta(hours=4)
        self.assertEqual(self.check(["<!-- report-email:evening:sent -->"], start=start), "sent")
        self.assertEqual(self.time, start)

    def test_disabled_email_is_not_checked(self):
        self.assertEqual(self.check([], enabled="0"), "disabled")
        self.slack.assert_not_called()

    def test_outsider_cannot_fake_sent_marker(self):
        self.assertEqual(self.check([CONSOLIDATED_MARKER], slot="consolidated", user={"login": "x"}), "missing")


if __name__ == "__main__":
    unittest.main()
