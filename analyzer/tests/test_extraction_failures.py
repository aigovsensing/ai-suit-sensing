"""추출 실패를 '변경 없음'으로 보고하지 않는지, 긴 이슈를 빠짐없이 읽는지 확인한다."""
import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import csv_store as cs
from src import extract, ingest
from src import run as runmod

CASE = {cs.COL_TITLE: "Foo v. Bar AI", cs.COL_DOCKET: "9:26-cv-77777"}


@pytest.fixture
def gemini(monkeypatch):
    """모델 응답을 순서대로 돌려주는 가짜 Gemini. 예외를 넣으면 그대로 발생한다."""
    def install(*replies):
        queue, calls = list(replies), []

        class Model:
            def __init__(self, name):
                calls.append(name)

            def generate_content(self, _prompt):
                reply = queue.pop(0) if len(queue) > 1 else queue[0]
                if isinstance(reply, Exception):
                    raise reply
                return MagicMock(text=reply)

        fake = type("Fake", (), {"configure": staticmethod(lambda **_: None), "GenerativeModel": Model})
        monkeypatch.setitem(sys.modules, "google.generativeai", fake)
        for key in [k for k in __import__("os").environ if k.startswith("GEMINI")]:
            monkeypatch.delenv(key)
        monkeypatch.setenv("GEMINI_API_KEY", "k")
        monkeypatch.setattr(extract, "_MIN_CALL_INTERVAL_SEC", 0)
        monkeypatch.setattr(extract, "_RETRY_DELAYS_SEC", [])
        return calls
    return install


def test_empty_array_means_no_cases(gemini):
    gemini("[]")
    assert extract.extract("t") == []


def test_truncated_json_falls_back_to_the_next_model(gemini):
    calls = gemini('```json\n[{"소송번호*": "9:26', json.dumps([CASE]))
    assert extract.extract("t")[0][cs.COL_DOCKET] == "9:26-cv-77777"
    assert len(calls) == 2


@pytest.mark.parametrize("reply,error", [
    (Exception("503 unavailable"), extract.ExtractionError),
    ("죄송합니다", extract.ExtractionError),
    (Exception("429 quota"), extract.QuotaExhausted),
])
def test_failures_raise(gemini, reply, error):
    gemini(reply)
    with pytest.raises(error):
        extract.extract("t")


def test_missing_key_is_a_failure(gemini, monkeypatch):
    gemini("[]")
    monkeypatch.delenv("GEMINI_API_KEY")
    with pytest.raises(extract.ExtractionError):
        extract.extract("t")


def test_us_docket_fills_missing_country():
    assert extract._validate(dict(CASE))[cs.COL_COUNTRY] == "미국"
    assert extract._validate({**CASE, cs.COL_COUNTRY: "USA"})[cs.COL_COUNTRY] == "미국"
    assert extract._validate({cs.COL_TITLE: "A v. B"})[cs.COL_COUNTRY] == ""


CFG = {"llm": {"enabled": True, "model": "m"}, "matching": {"fuzzy_threshold": 88}}


def test_partial_failure_keeps_other_results(monkeypatch):
    replies = iter([[CASE], extract.ExtractionError("x"), [CASE]])

    def fake(*_a, **_k):
        reply = next(replies)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(runmod.extract, "extract", fake)
    records, failed = runmod._extract_all(["a", "b", "c"], CFG)
    assert (len(records), failed) == (2, 1)


def test_quota_exhaustion_stops_immediately(monkeypatch):
    fake = MagicMock(side_effect=extract.QuotaExhausted("q"))
    monkeypatch.setattr(runmod.extract, "extract", fake)
    assert runmod._extract_all(["a", "b", "c"], CFG) == ([], 3)
    assert fake.call_count == 1


def test_bad_records_do_not_block_good_ones(tmp_path):
    base = cs.CanonicalCsv([cs.DEFAULT_TITLE], ["p"])
    cfg = {**CFG, "data_dir": str(tmp_path), "proposals_dir": str(tmp_path)}
    good = extract._validate(dict(CASE))
    runmod._finish_analyze(cfg, base, "b", [good, {}, {cs.COL_TITLE: "국가 모름 v. X"}], "#1",
                           argparse.Namespace(write_candidate=True), 1, ["x"] * 4)
    last = json.loads((tmp_path / "last_run.json").read_text(encoding="utf-8"))
    assert (last["new"], last["failed_chunks"], last["total_chunks"]) == (1, 1, 4)
    assert [r[cs.COL_TITLE] for r in cs.load(last["candidate_csv"]).records] == ["Foo v. Bar AI"]


def test_long_issue_is_split_without_loss_newest_first():
    comments = [f"댓글{i} " + "가" * 25000 for i in range(6)] + ["새로운 소식들이 없습니다.", "<!-- consolidated-email-sent -->"]
    chunks = ingest.IssueBundle(1, "t", "u", "본문 " + "나" * 50, comments).chunks()
    assert len(chunks) == 3 and all(len(c) < 61000 for c in chunks)
    assert "댓글5" in chunks[0]
    assert all(any(f"댓글{i} " in c for c in chunks) for i in range(6))
    assert not any("새로운 소식들이" in c for c in chunks)


def test_oversized_comment_is_split_and_chunks_are_capped():
    bundle = ingest.IssueBundle(1, "t", "u", "", ["x" * 400000])
    assert len(bundle.chunks()) == 4


def test_all_comment_pages_are_read(monkeypatch):
    pages = {1: [{"body": "a"}] * 100, 2: [{"body": "b"}] * 30}
    monkeypatch.setattr(ingest.requests, "get", lambda _u, params, **_k: MagicMock(json=lambda: pages[params["page"]]))
    assert len(ingest._fetch_comments("u", "t")) == 130


@pytest.mark.parametrize("today,expected", [((2026, 12, 31), 3), ((2027, 1, 1), 3), ((2027, 1, 4), 6), ((2027, 2, 1), 7)])
def test_missed_days_are_caught_up(today, expected):
    assert runmod._issue_limit(3, "/x/aisuit_20261231_0746.csv", dt.date(*today)) == expected
