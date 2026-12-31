from pathlib import Path

from src import csv_store as cs
from src.run import _no_ai_evidence

ROOT = Path(__file__).parents[2]
ISSUE = """| 1 | [Etheridge v. Airline Tariff Publishing Company](u) | 1:26-cv-11111 | 410 Anti-Trust |
| 2 | [Scott v. Medical Center](u) | 1:26-cv-22222 | used to train its AI models |"""


def rec(title, docket="", **kw):
    return {**cs.empty_record(), cs.COL_TITLE: title, cs.COL_DOCKET: docket, **kw}


def test_same_rules_as_tracker():
    texts = {(ROOT / folder / "relevance.py").read_text(encoding="utf-8")
             for folder in ("tracker/src", "analyzer/src", "dashboard/collector")}
    assert len(texts) == 1


def test_unrelated_case_is_recognised():
    assert _no_ai_evidence(rec("Etheridge v. Airline Tariff Publishing Company", "1:26-cv-11111"), [ISSUE])


def test_evidence_in_report_row_or_record_keeps_the_case():
    assert not _no_ai_evidence(rec("Scott v. Medical Center", "1:26-cv-22222"), [ISSUE])
    assert not _no_ai_evidence(rec("Doe v. Suno, Inc.", "1:26-cv-33333"), [ISSUE])
    assert not _no_ai_evidence(rec("A v. B", "1:26-cv-11111", **{cs.COL_REASON: "생성형 AI 학습"}), [ISSUE])


def test_case_not_found_in_report_is_kept():
    assert not _no_ai_evidence(rec("Kim v. Lee", "1:26-cv-99999"), [ISSUE])
