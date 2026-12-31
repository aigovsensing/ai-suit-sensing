import os
import unittest
from datetime import datetime
from unittest.mock import patch

from src import delivery_report as dr
from src.report_email import CONSOLIDATED_MARKER

BOT = {"login": "github-actions[bot]"}
TITLE = "AI학습데이터 저작권 소송 모니터링"


def sent(kind, at, state="sent"):
    return {"body": f"본문\n\n<!-- report-email:{kind}:{state} -->", "updated_at": at, "user": BOT}


class DeliveryReportTest(unittest.TestCase):
    DATA = {
        1: [sent("morning", "2026-12-29T22:03:00Z"),            # 12/30 07:03
            sent("evening", "2026-12-30T16:10:00Z"),            # 12/31 01:10
            {"body": CONSOLIDATED_MARKER, "created_at": "2026-12-30T14:02:00Z", "user": BOT}],
        2: [sent("morning", "2026-12-31T00:00:00Z", "pending"),
            {**sent("evening", "2026-12-31T12:01:00Z"), "user": {"login": "stranger"}}],
    }

    def report(self, **env):
        issues = [{"title": f"{TITLE} (2027-01-01 Fri)", "number": 3},
                  {"title": f"{TITLE} (2026-12-31 Thu)", "number": 2},
                  {"title": f"{TITLE} (2026-12-30 Wed)", "number": 1}]
        with patch.dict(os.environ, {"ENABLE_EMAIL_SENDER": "1", "MORNING_REPORT_HOUR": "", "EVENING_REPORT_HOUR": "", **env}), \
                patch.object(dr, "list_issues_by_label", return_value=issues), \
                patch.object(dr, "list_comments", side_effect=lambda o, r, t, n: self.DATA[n]):
            return dr.build_report("o", "r", "t", datetime(2027, 1, 1, 9, 35, tzinfo=dr.KST), 2)

    def test_table_shows_time_and_status(self):
        rows = [line for line in self.report()[0].splitlines() if line.startswith("| 12-")]
        self.assertEqual(rows, [
            "| 12-30 | ✅ 07:03 | ⏰ 다음 날 01:10 | ✅ 23:02 | [#1](https://github.com/o/r/issues/1) |",
            "| 12-31 | ❌ 미발송 | ➖ 기록 없음 | ➖ 기록 없음 | [#2](https://github.com/o/r/issues/2) |",
        ])

    def test_slack_summary_counts(self):
        summary = self.report()[1]
        self.assertIn("🗓️ 조간: 정시 1/2 (미발송 1)", summary)
        self.assertIn("🧠 석간: 정시 0/2 (지연 1, 기록 없음 1)", summary)

    def test_disabled_report_is_omitted(self):
        self.assertNotIn("석간", "".join(self.report(ENABLE_EMAIL_EVENING="0")))


if __name__ == "__main__":
    unittest.main()
