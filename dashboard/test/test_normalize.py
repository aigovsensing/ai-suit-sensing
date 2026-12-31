import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT))
from collector.normalize import annotate, country, defendants, first_url, statistics, status_group  # noqa: E402


class NormalizeTest(unittest.TestCase):
    def test_country_spellings_become_one(self):
        self.assertEqual({country(v) for v in ("미국", "US", "USA", " usa ", "United States")}, {"미국"})
        self.assertEqual(country("India"), "인도")
        self.assertEqual(country("케냐"), "케냐")  # 모르는 나라는 그대로 둔다

    def test_company_suffix_is_not_a_company(self):
        self.assertEqual(defendants("Meta Platforms, Inc."), ["Meta"])
        self.assertEqual(defendants("OpenAI, Inc., OpenAI OpCo, LLC, Microsoft Corporation"), ["OpenAI", "Microsoft"])
        self.assertEqual(defendants("NOVO NORDISK A/S, NOVO NORDISK INC."), ["Novo Nordisk"])
        self.assertEqual(defendants("Alphabet(Google), Google LLC"), ["Google"])
        self.assertEqual(defendants("ELI LILLY AND COMPANY"), ["Eli Lilly"])

    def test_placeholders_are_not_companies(self):
        for value in ("", "기타", "Unknown", "SCHEDULE A", "Does 1-10", "The Individuals"):
            self.assertEqual(defendants(value), [], value)

    def test_first_url_ignores_notes(self):
        self.assertEqual(first_url("https://a.com/x.pdf\nhttps://b.com\n* 참고"), "https://a.com/x.pdf")
        self.assertEqual(first_url("(참고: https://a.com/x)"), "https://a.com/x")
        self.assertEqual(first_url("https://a.com/x_(y)"), "https://a.com/x_(y)")
        for value in ("CourtListener", "GitHub Issue #228", "javascript:alert(1)", "-\n", None):
            self.assertEqual(first_url(value), "", value)

    def test_status_with_date_is_grouped(self):
        self.assertEqual(status_group("종결 (2026-05-19)"), "사건 종결")
        self.assertEqual(status_group("종결"), "사건 종결")
        self.assertEqual(status_group("진행중"), "진행중")

    def test_statistics_match_the_labels_used_by_the_popup(self):
        cases = annotate([
            {"defendant": "OpenAI, Inc.", "country": "US", "status": "진행중", "reason": "저작권 침해", "target_data": "책"},
            {"defendant": "OPENAI", "country": "미국", "status": "종결 (합의)", "reason": "", "target_data": "unknown"},
        ])
        stats = statistics(cases)
        self.assertEqual(stats["defendant"], {"data": {"OpenAI": 2}, "total": 2})
        self.assertEqual(stats["country"]["data"], {"미국": 2})
        self.assertEqual(stats["claim"]["total"], 1)
        fields = {"claim": "claim_group", "defendant": "defendants", "country": "country",
                  "decision": "status_group", "target_data": "data_group"}
        for key, field in fields.items():
            for label, count in stats[key]["data"].items():
                shown = [c for c in cases if label == c[field] or label in (c[field] if isinstance(c[field], list) else [])]
                self.assertEqual(len(shown), count, (key, label))


class MapPageTest(unittest.TestCase):
    """지도 페이지가 특정 상태의 소송을 통째로 숨기지 않게 한다."""

    @classmethod
    def setUpClass(cls):
        cls.js = (ROOT / "frontend" / "js" / "app.js").read_text(encoding="utf-8")

    def test_every_status_key_is_listed(self):
        import re
        keys = set(re.search(r"const STATUS_KEYS = \[(.*?)\]", self.js).group(1).replace("'", "").split(", "))
        body = self.js[self.js.index("function getStatusKey"):]
        returned = set(re.findall(r"return '(\w+)'", body[:body.index("\n}\n")]))
        self.assertEqual(returned, keys)
        for key in keys:
            self.assertEqual(self.js.count(f"st_{key}:"), 2, key)  # 한국어·영어 이름

    def test_case_values_are_sanitised_when_loaded(self):
        self.assertIn("(result.data || []).map(sanitizeCase)", self.js)


if __name__ == "__main__":
    unittest.main()


def test_ai_related_flag():
    ai, other = annotate([
        {"case_name": "Doe v. Medical Center", "defendant": "Medical Center", "summary": "used patient records to train its AI models"},
        {"case_name": "Smith v. Novo Nordisk A/S", "defendant": "Novo Nordisk", "url": "https://example.com/ai/1"},
    ])
    assert ai["ai_related"] is True
    assert other["ai_related"] is False
