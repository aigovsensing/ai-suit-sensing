import unittest
from unittest.mock import patch

from src import new_lawsuits, trend
from src.relevance import ai_related


def hit(i, name, **extra):
    return {"docket_id": i, "caseName": name, "docketNumber": f"1:26-cv-{i:05d}", "dateFiled": "2026-12-30",
            "docket_absolute_url": f"/docket/{i}/x/", **extra}


class RelevanceTest(unittest.TestCase):
    def test_ai_cases(self):
        for text in ("Music Sales Corporation v. Anthropic PBC", "Doe v. Suno, Inc.", "Acme AI, Inc. v. Doe",
                     "Google trains its Gemini models on immense datasets of books", "AI 학습용 데이터 무단 수집",
                     "defendant's large language model", "생성형 모델", "conversations used to train its models"):
            self.assertTrue(ai_related(text), text)

    def test_unrelated_cases(self):
        for text in ("LEMMON v. NOVO NORDISK A/S", "Etheridge v. Airline Tariff Publishing Company", "Perez v. Google LLC",
                     "The alleged dataset could be attractive to cybercriminals", "RAHMAT v. SCHEDULE A", "",
                     "see https://hify.ai/AI/llm", "Craig v. Training Center Inc.", "Aiken v. Main"):
            self.assertFalse(ai_related(text), text)


class NewLawsuitSectionTest(unittest.TestCase):
    def section(self, hits):
        return new_lawsuits.build_new_lawsuits_section(report_date="2026-12-31", lookback_days=6, hits=hits)

    def test_unrelated_results_are_listed_separately(self):
        body = self.section([hit(1, "Doe v. Anthropic PBC"), hit(2, "Etheridge v. Airline Tariff Publishing Company")])
        main, _, folded = body.partition("<details>")
        self.assertIn("**총 1건**", main)
        self.assertIn("Anthropic", main)
        self.assertNotIn("Airline", main)
        self.assertIn("Airline", folded)  # 버리지 않고 접어서 보여 준다
        self.assertTrue(body.rstrip().endswith("</details>"))

    def test_evidence_in_complaint_text_counts(self):
        docs = [{"snippet": "used to train its AI models"}]
        self.assertIn("**총 1건**", self.section([hit(1, "Scott v. Medical Center", recap_documents=docs)]))

    def test_only_unrelated_results(self):
        body = self.section([hit(2, "Etheridge v. Airline Tariff Publishing Company")])
        self.assertIn("AI 관련 소송이 없습니다", body)
        self.assertIn("Airline", body)


class SummaryInputTest(unittest.TestCase):
    def test_unrelated_case_is_not_sent_to_the_summary(self):
        def row(name):
            return ["1", "진행중", name, "1:26-cv-1", "890", "-", "🟢 0", "미확인"]
        with patch.object(trend, "get_gemini_summary", return_value="") as gemini, \
             patch.dict("os.environ", {"GEMINI_DAILY_REPORT_IMAGEGEN": "0"}):
            text = trend.generate_daily_report_from_data(
                {}, {"a": row("Doe v. OpenAI"), "b": row("Doe v. Delta Air Lines")}, report_date="2026-12-31")
        self.assertIn("OpenAI", gemini.call_args.args[0])
        self.assertNotIn("Delta", gemini.call_args.args[0])
        self.assertNotIn("Delta", text)


if __name__ == "__main__":
    unittest.main()
