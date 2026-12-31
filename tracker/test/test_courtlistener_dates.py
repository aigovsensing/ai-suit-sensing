import unittest
from datetime import date, datetime, timezone
from unittest.mock import patch

from src import courtlistener


class CutoffDateTest(unittest.TestCase):
    def test_uses_kst_date_in_the_morning_run(self):
        # KST 2026-12-31 07:00 = UTC 2026-12-30 22:00
        now = datetime(2026, 12, 30, 22, 0, tzinfo=timezone.utc)
        self.assertEqual(courtlistener._cutoff_date(6, now), date(2026, 12, 25))

    def test_search_keeps_boundary_day_and_drops_older(self):
        results = [
            {"docket_id": i, "dateFiled": day}
            for i, day in enumerate(("2026-12-26", "2026-12-25", "2026-12-24"))
        ]
        with patch.object(courtlistener, "_get", return_value={"results": results}), \
                patch.object(courtlistener, "_cutoff_date", return_value=date(2026, 12, 25)):
            hits = courtlistener.search_recent_documents("q", days=6)
        self.assertEqual([h["docket_id"] for h in hits], [0, 1])

    def test_docket_lookup_honours_requested_days(self):
        with patch.object(courtlistener, "build_complaint_documents_from_hits", return_value=[]) as build:
            courtlistener.build_documents_from_docket_ids([1], days=6)
        build.assert_called_once_with([{"docket_id": 1}], days=6)


if __name__ == "__main__":
    unittest.main()
