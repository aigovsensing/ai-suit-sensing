from types import SimpleNamespace

import pytest

from src.render import calculate_case_detection_score, calculate_news_detection_score, format_detection_level

NEWS_REASON = "AI 모델 학습 및 서비스 개발 과정에서의 무단 데이터 수집 및 저작권 침해 관련 분쟁."


def case(name, nature="미확인", snippet="", causes="", cause=""):
    return SimpleNamespace(case_name=name, nature_of_suit=nature, extracted_ai_snippet=snippet,
                           extracted_causes=causes, cause=cause)


def level(score):
    return format_detection_level(score).split()[0]


@pytest.mark.parametrize("item, expected", [
    # 소장 원문이 없어도 AI 기업을 상대로 한 저작권 소송은 일반 저작권 소송보다 높아야 한다.
    (case("Winspear v. SpaceX Super Intelligence Corp.", "820 Copyright"), "🟡"),
    (case("Nathan v. The Legacy Untold Travel, LLC", "820 Copyright"), "🟢"),
    (case("Bourgoyne v. Google LLC", "890 Other Statutory Actions",
          "Google trains its Gemini AI models on immense datasets of books."), "🟡"),
    (case("Doe v. OpenAI", "820 Copyright", "OpenAI scraped books to train its models."), "🔥"),
])
def test_case_level(item, expected):
    assert level(calculate_case_detection_score(item)) == expected


@pytest.mark.parametrize("snippet", [
    "an unlawful restraint of trade",            # restraint ≠ train
    "in determining damages",                    # determining ≠ mining
    "unpaid wages at a nonprofit",               # unpaid ≠ paid, nonprofit ≠ profit
    "a weight-loss drug and its business model",  # 체중, 사업 모델
])
def test_words_inside_other_words_do_not_count(snippet):
    assert calculate_case_detection_score(case("Smith v. Jones", snippet=snippet)) == 0


def test_scraping_counts_as_collection():
    assert calculate_case_detection_score(case("A v. B", snippet="scraping public websites")) == 25


def test_news_uses_title_not_common_reason_text():
    office, _ = calculate_news_detection_score("The president picks the head of the Copyright Office", NEWS_REASON)
    books, words = calculate_news_detection_score("Meta’s book scanning plans face scrutiny in AI copyright case", NEWS_REASON)
    llama, _ = calculate_news_detection_score("Meta Faces Copyright Suit Over Llama Training", NEWS_REASON)
    assert (office, books, llama) == (30, 50, 100)
    assert "AI 관련 확인" in words
