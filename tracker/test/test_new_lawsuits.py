from datetime import datetime, timedelta, timezone
import os
import unittest
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

from src import courtlistener
from src.new_lawsuits import build_new_lawsuits_section
from src.queries import COURTLISTENER_QUERIES


class NewLawsuitsDatasetTest(unittest.TestCase):
    def _hit(self, **overrides):
        hit = {
            "docket_id": 1,
            "caseName": "Author v. AI Corp.",
            "docketNumber": "1:26-cv-00001",
            "dateFiled": datetime.now(timezone.utc).date().isoformat(),
            "court_citation_string": "N.D. Cal.",
            "suitNature": "820 Copyright",
            "cause": "17:101 Copyright Infringement",
        }
        hit.update(overrides)
        return hit

    def test_cutoff_follows_report_date_and_uses_latest_filing_per_docket(self):
        body = build_new_lawsuits_section(
            report_date="2026-12-01",
            lookback_days=1,
            hits=[
                self._hit(docket_id=1, caseName="On Boundary AI", dateFiled="2026-11-30"),
                self._hit(docket_id=1, caseName="On Boundary AI", dateFiled="2026-12-01"),
                self._hit(docket_id=2, caseName="Too Old", dateFiled="2026-11-29"),
                self._hit(docket_id=3, caseName="No Date", dateFiled=None),
            ],
        )
        self.assertIn("총 1건", body)
        self.assertIn("Date Filed: 2026-12-01", body)
        self.assertNotIn("Too Old", body)
        self.assertNotIn("No Date", body)

    def test_past_report_date_widens_search_to_cover_boundary_day(self):
        yesterday = datetime.now(ZoneInfo("Asia/Seoul")).date() - timedelta(days=1)
        boundary = (yesterday - timedelta(days=6)).isoformat()
        response = MagicMock(status_code=200)
        response.json.return_value = {"results": [self._hit(caseName="Boundary Day", dateFiled=boundary)]}
        with patch.object(courtlistener.requests, "get", return_value=response):
            body = build_new_lawsuits_section(report_date=yesterday.isoformat(), lookback_days=6)
        self.assertIn("Boundary Day", body)

    def test_only_copyright_nature_is_red(self):
        red = "color:#d32f2f;font-weight:700;\">🔴 820 Copyright"
        self.assertIn(red, build_new_lawsuits_section(hits=[self._hit()]))
        other = build_new_lawsuits_section(hits=[self._hit(suitNature="850 Securities")])
        self.assertIn("<b>850 Securities</b>", other)
        self.assertNotIn("🔴 850", other)

    def test_named_dataset_and_complaint_allegation_are_rendered(self):
        body = build_new_lawsuits_section(
            lookback_days=3,
            hits=[self._hit(snippet="Plaintiff alleges Books3 was copied without permission as training data.")],
        )

        self.assertIn("🔴 Books3", body)
        self.assertIn('style="color:#d32f2f;font-weight:700;"', body)
        self.assertIn("소장문서 관련 주장:", body)
        self.assertIn("without permission", body)

    def test_default_date_filed_lookback_is_six_days(self):
        with patch.dict(os.environ, {}, clear=True):
            body = build_new_lawsuits_section(hits=[self._hit()])

        self.assertIn("Date Filed(소장 접수일) 기준 최근 6일 이내", body)

    def test_no_named_dataset_is_explicitly_rendered(self):
        body = build_new_lawsuits_section(lookback_days=3, hits=[self._hit()])

        self.assertIn("관련 데이터셋: 확인되지 않음", body)
        dataset_line = next(line for line in body.splitlines() if "관련 데이터셋:" in line)
        self.assertNotIn("🔴", dataset_line)

    def test_structured_dataset_keeps_its_link(self):
        body = build_new_lawsuits_section(
            lookback_days=3,
            hits=[self._hit(related_datasets=[{
                "name": "Objaverse-XL",
                "url": "https://github.com/allenai/objaverse-xl",
            }])],
        )

        self.assertIn(
            '<a href="https://github.com/allenai/objaverse-xl" '
            'style="color:#d32f2f !important;">Objaverse-XL</a>', body
        )

    def test_known_dataset_gets_official_link_without_structured_metadata(self):
        body = build_new_lawsuits_section(
            lookback_days=3,
            hits=[self._hit(snippet="The complaint says Objaverse-XL was used for model training.")],
        )

        self.assertIn(
            '<a href="https://github.com/allenai/objaverse-xl" '
            'style="color:#d32f2f !important;">Objaverse-XL</a>', body
        )

    def test_structured_dataset_does_not_duplicate_detected_name(self):
        body = build_new_lawsuits_section(
            lookback_days=3,
            hits=[self._hit(
                snippet="Objaverse-XL was allegedly used for training.",
                related_datasets=[{
                    "name": "Objaverse-XL",
                    "url": "https://example.test/objaverse",
                }],
            )],
        )

        line = next(line for line in body.splitlines() if "관련 데이터셋:" in line)
        dataset_list = line.split("—", 1)[0]
        self.assertEqual(dataset_list.count("Objaverse-XL"), 1)
        self.assertIn("https://example.test/objaverse", line)

    def test_html_snippet_is_normalized_before_rendering(self):
        body = build_new_lawsuits_section(
            lookback_days=3,
            hits=[self._hit(
                snippet="Plaintiff alleges <mark>Books3</mark> was copied &amp; used for training."
            )],
        )

        line = next(line for line in body.splitlines() if "관련 데이터셋:" in line)
        self.assertIn("Books3", line)
        self.assertIn("copied & used", line)
        self.assertNotIn("<mark>", line)

    def test_generic_dataset_preserves_dataset_suffix(self):
        body = build_new_lawsuits_section(
            lookback_days=3,
            hits=[self._hit(snippet="The Acme Archive Dataset was used to train the model.")],
        )

        self.assertIn("🔴 Acme Archive Dataset", body)


class LookupFailureTest(unittest.TestCase):
    """HTTP 응답 수준에서, 조회 실패와 '0건'이 다르게 표시되는지 확인한다."""

    HIT = {
        "docket_id": 1, "caseName": "Found v. OpenAI", "docketNumber": "1", "dateFiled": "2026-12-31",
    }

    def render(self, responses):
        # 쿼리마다 응답 하나씩 대응시키기 위해 재시도는 끈다(재시도는 test_retry.py 에서 확인).
        with patch.object(courtlistener.requests, "get", side_effect=responses), \
                patch.object(courtlistener, "send_with_retry", lambda send, **_: send()):
            return build_new_lawsuits_section(report_date="2026-12-31", lookback_days=3000)

    @staticmethod
    def response(status=200, results=()):
        r = MagicMock(status_code=status, text="")
        r.json.return_value = {"results": [dict(h) for h in results]}
        return r

    def test_zero_results_is_not_reported_as_failure(self):
        body = self.render([self.response() for _ in COURTLISTENER_QUERIES])
        self.assertIn("신규 접수된 AI 관련 소송이 없습니다", body)
        self.assertNotIn("⚠️", body)

    def test_total_failure_is_not_reported_as_zero(self):
        errors = [self.response(401), self.response(429), self.response(503), TimeoutError(), self.response(500)]
        self.assertEqual(len(errors), len(COURTLISTENER_QUERIES))
        body = self.render(errors)
        self.assertIn("⚠️ **조회 실패:**", body)
        self.assertNotIn("소송이 없습니다", body)

    def test_partial_failure_keeps_results_and_warns(self):
        ok = len(COURTLISTENER_QUERIES) - 1
        body = self.render([self.response(500)] + [self.response(results=[self.HIT])] * ok)
        self.assertIn(f"{ok + 1}건 중 1건이 실패", body)
        self.assertIn("Found v. OpenAI", body)
        body = self.render([self.response(500)] + [self.response()] * ok)
        self.assertIn("조회된 범위에서는", body)

    def test_failures_from_reused_hits_are_shown(self):
        body = build_new_lawsuits_section(hits=[], failed_queries=len(COURTLISTENER_QUERIES))
        self.assertIn("⚠️ **조회 실패:**", body)

    def test_rendering_error_keeps_section_visible(self):
        with patch("src.new_lawsuits._related_datasets", side_effect=ValueError("x")):
            body = build_new_lawsuits_section(report_date="2026-12-31", lookback_days=1, hits=[self.HIT])
        self.assertTrue(body.startswith("## 3. 신규 소송 제기 현황"))
        self.assertIn("⚠️ **생성 실패:**", body)


if __name__ == "__main__":
    unittest.main()
