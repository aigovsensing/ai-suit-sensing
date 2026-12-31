"""뉴스·소송 수집 품질: 서로 다른 기사/사건이 합쳐지거나 엉뚱한 사건이 붙지 않게 한다."""
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from bs4 import BeautifulSoup

from src import courtlistener as cl
from src import extract, trend
from src.complaint_parse import extract_dataset_names
from src.dataset_status import _source_link_from_line
from src.dedup import docket_key, extract_article_title, extract_article_url

BADGE = "![News](https://img.shields.io/badge/News-blue)"


class DedupKeyTest(unittest.TestCase):
    def test_badge_is_not_read_as_title_or_url(self):
        first = f"📝 {BADGE} [OpenAI sued](https://a.com/1)"
        second = f"📝 {BADGE} [Suno sued](https://a.com/2)"
        self.assertEqual(extract_article_title(first), "OpenAI sued")
        self.assertEqual(extract_article_url(first), "https://a.com/1")
        self.assertNotEqual(extract_article_title(first), extract_article_title(second))

    def test_brackets_inside_title(self):
        self.assertEqual(extract_article_title(f"{BADGE} [[단독] 제목](https://a.com/1)"), "[단독] 제목")

    def test_same_docket_number_in_other_court_is_another_case(self):
        a = "[3:26-cv-00001](https://www.courtlistener.com/docket/111/a-v-b/)"
        b = "[3:26-cv-00001](https://www.courtlistener.com/docket/222/c-v-d/)"
        self.assertNotEqual(docket_key(a), docket_key(b))
        self.assertEqual(docket_key("3:26-cv-00001"), "3:26-cv-00001")

    def test_dataset_source_link_skips_badge(self):
        self.assertEqual(_source_link_from_line(f"| {BADGE} [기사](https://a.com/1) |", "fallback"), "https://a.com/1")


class CourtListenerMatchTest(unittest.TestCase):
    def test_only_complaints_are_complaints(self):
        for text in ("COMPLAINT against OpenAI", "AMENDED COMPLAINT", "Class Action Complaint for damages"):
            self.assertTrue(cl._is_complaint(text), text)
        for text in ("ANSWER to Complaint", "MOTION to Dismiss Complaint", "First MOTION to amend complaint",
                     "ORDER granting petition", "SUMMONS issued as to complaint"):
            self.assertFalse(cl._is_complaint(text), text)

    def lookup(self, results, context):
        with patch.object(cl, "_get", return_value={"results": results}), \
             patch.object(cl, "build_case_summary_from_docket_id", side_effect=lambda i: i):
            return cl.build_case_summaries_from_docket_numbers({"3:26-cv-00001": context})

    def test_unrelated_cases_with_same_number_are_dropped(self):
        found = [{"id": 1, "case_name": "Doe v. Suno, Inc."}, {"id": 2, "case_name": "Smith v. County Jail"}]
        self.assertEqual(self.lookup(found, "Suno sued over songs"), [1])

    def test_single_result_is_kept_even_if_article_is_korean(self):
        self.assertEqual(self.lookup([{"id": 1, "case_name": "Doe v. Suno, Inc."}], "수노 피소"), [1])


class ArticleTest(unittest.TestCase):
    def build(self, title, text, known=()):
        now = datetime.now(timezone.utc)
        item = SimpleNamespace(title=title, url="https://a.com/1", published_at=now)
        with patch.object(extract, "fetch_page_text", return_value=(text, "https://a.com/1", None)):
            return extract.build_lawsuits_from_news([item], list(known))

    def test_unreadable_article_is_judged_by_title(self):
        self.assertEqual(len(self.build("Suno hit with copyright lawsuit", "")), 1)
        self.assertEqual(len(self.build("Weather today", "")), 0)

    def test_publish_tag_wins_over_other_dates(self):
        soup = BeautifulSoup(
            '<meta property="article:published_time" content="2026-12-30T01:00:00Z">'
            '<time datetime="2024-01-01T00:00:00Z"></time>', "html.parser")
        self.assertEqual(extract.extract_publication_date(soup).date().isoformat(), "2026-12-30")

    def test_future_publish_tag_is_ignored(self):
        future = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()
        soup = BeautifulSoup(f'<meta property="article:published_time" content="{future}">'
                             '<time datetime="2026-12-01T00:00:00Z"></time>', "html.parser")
        found = extract.extract_publication_date(soup)
        self.assertTrue(found is None or found < datetime.now(timezone.utc))

    def test_dataset_name_stops_at_sentence_end(self):
        names = extract_dataset_names("It trained the AI. What Training Dataset was used? The Books3 Dataset was named.")
        self.assertFalse([n for n in names if n.startswith("AI")], names)
        self.assertTrue([n for n in names if "Books3" in n], names)


class DigestTitleTest(unittest.TestCase):
    TITLE = "## 🗓️ (조간뉴스: 2026-12-31) 3일간의 AI학습데이터 소송 동향"

    def test_missing_or_rewritten_title_is_restored(self):
        for summary in ("본문", "# (조간뉴스) 오늘의 동향\n본문"):
            fixed = trend.ensure_title(summary, self.TITLE, "조간뉴스")
            self.assertTrue(fixed.startswith(self.TITLE))
            self.assertIn("본문", fixed)
            self.assertEqual(fixed.count("조간뉴스"), 1)

    def test_correct_title_is_untouched(self):
        self.assertEqual(trend.ensure_title(self.TITLE + "\n본문", self.TITLE, "조간뉴스"), self.TITLE + "\n본문")

    def test_fallback_reads_columns_by_name(self):
        row = ["1", "2026-12-30", "[기사](https://a.com/1)", "미확인", "-", "학습", "무단 복제", "🔥", "0"]
        text = trend._daily_fallback({"k": row}, {}, "2026-12-31", trend.NEWS_COLUMNS, trend.CASE_COLUMNS)
        self.assertIn("[기사](https://a.com/1)", text)
        self.assertIn("무단 복제 (감지레벨: 🔥)", text)


if __name__ == "__main__":
    unittest.main()
