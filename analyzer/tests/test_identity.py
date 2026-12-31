"""서로 다른 소송이 섞이지 않는지 확인한다. 사례는 실제 정본 CSV 에서 덮어쓰기가 일어났던 것들이다."""
import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import apply as applymod
from src import changeset as csmod
from src import csv_store as cs
from src import matcher
from src.diff import compute_changes
from src.pr_review import validate_proposal

STAMP = "20270101_1007"


def case(title, docket="", court="", **extra):
    row = cs.empty_record()
    row.update({cs.COL_TITLE: title, cs.COL_DOCKET: docket, cs.COL_COURT: court, cs.COL_COUNTRY: "미국"})
    row.update({getattr(cs, f"COL_{k.upper()}"): v for k, v in extra.items()})
    return row


def base_of(*rows):
    base = cs.CanonicalCsv([cs.DEFAULT_TITLE], ["추출기간: test"])
    for i, row in enumerate(rows):
        base.append_record({**row, cs.COL_SYSTEM_ID: str(5000000001 + i)})
    return base


def run(base, *extracted):
    """분류 → 적용. (분류 종류 목록, 적용된 CSV)"""
    results = matcher.classify(list(extracted), base)
    changes = csmod.build_changeset(results, source_issue="#1", base_csv="b", generated_at="t")
    for p in changes["proposals"]:
        p["decision"] = "accepted"
    return [r.type for r in results], applymod.apply_changeset(copy.deepcopy(base), changes, stamp=STAMP)[0]


@pytest.mark.parametrize("raw,expected", [
    ("3:26-cv-02642-LJC", "3:26-cv-02642"),
    ("3:26‑cv‑02935", "3:26-cv-02935"),
    ("1:2026cv05536", "1:26-cv-05536"),
    ("5:2025-cv-06911", "5:25-cv-06911"),
    ("26-cv-485291 (3:26-cv-01773-LJC)", "3:26-cv-01773"),
    ("3:26-cv-04758 (소송 재제기 건)", "3:26-cv-04758"),
    ("CGC-25-524892", "cgc-25-524892"),
    ("-", ""),
    ("SOMI v. Meta", ""),
])
def test_docket_normalization(raw, expected):
    assert cs.normalize_docket(raw) == expected


def test_same_defendant_different_docket_is_a_new_case():
    base = base_of(case("Reno v. SpaceX Super Intelligence Corp.", "3:26-cv-16749"))
    types, out = run(base, case("Levine v. SpaceX Super Intelligence Corp.", "3:26-cv-16794"))
    assert types == ["NEW"]
    assert [r[cs.COL_DOCKET] for r in out.records] == ["3:26-cv-16749", "3:26-cv-16794"]


def test_identical_title_with_different_docket_is_a_new_case():
    types, _ = run(base_of(case("Rosen v. Pichai", "5:26-cv-13585")), case("Rosen v. Pichai", "1:26-cv-13499"))
    assert types == ["NEW"]


def test_different_plaintiffs_do_not_match_without_a_docket():
    base = base_of(case("Reno v. SpaceX Super Intelligence Corp.", "3:26-cv-16749"), case("Doe 2 v. X.AI Corp.", "3:26-cv-1111"))
    types, _ = run(base, case("Levine v. SpaceX Super Intelligence Corp."), case("Doe 5 v. X.AI Corp."))
    assert types == ["NEW", "NEW"]


def test_ambiguous_title_without_docket_changes_nothing():
    base = base_of(case("Rosen v. Pichai", "5:26-cv-13585"), case("Rosen v. Pichai", "1:26-cv-13499"))
    types, out = run(base, case("Rosen v. Pichai", status="종결"))
    assert types == [] and out.records == base.records


def test_same_docket_in_another_court_is_a_new_case():
    base = base_of(case("University of Tennessee Research Foundation v. Anthropic", "1:26-cv-00887", "D. Delaware"))
    types, out = run(base, case("City of Providence v. AIP CF IV, LLC", "1:26-cv-00887", "D. Rhode Island"))
    assert types == ["NEW"] and "Tennessee" in out.records[0][cs.COL_TITLE]


def test_court_notation_and_reassignment_still_match():
    base = base_of(
        case("Bartz et al. v. Anthropic", "3:24-cv-05417", "캘리포니아 북부 지방 법원"),
        case("Older v. SpaceX Super Intelligence Corp.", "3:26-cv-12115"),
    )
    types, _ = run(
        base, case("Bartz v. Anthropic PBC", "3:24-cv-05417", "N.D. California", status="종결"),
        case("Older v. SpaceX Super Intelligence Corp.", "4:26-cv-12115", status="진행중"),
    )
    assert types == ["UPDATE", "UPDATE"]


def test_same_new_case_from_several_issues_is_added_once():
    full = case("Foo v. Bar AI", "9:26-cv-77777", "N.D. California")
    types, out = run(base_of(), case("Foo v. Bar AI", status="진행중"), full, dict(full))
    assert types == ["NEW"]
    assert len(out.records) == 1 and out.records[0][cs.COL_STATUS] == "진행중"


def test_several_updates_to_one_row_make_one_history_line():
    base = base_of(case("Foo v. Bar AI", "9:26-cv-77777", status="소 제기됨"))
    types, out = run(base, case("Foo v. Bar AI", "9:26-cv-77777", status="진행중"),
                     case("Foo v. Bar AI", "9:26-cv-77777", status="소 제기됨", result="기각"))
    assert types == ["UPDATE"]
    row = out.records[0]
    assert (row[cs.COL_STATUS], row[cs.COL_RESULT]) == ("진행중", "기각")
    assert row[cs.COL_HISTORY].count(f"[{STAMP}]") == 1


def test_update_goes_to_the_matched_row_when_dockets_are_blank():
    base = base_of(case("Mumsnet v. OpenAI", "-"), case("Federation of Indian Publishers v. OpenAI", "-"))
    _, out = run(base, case("Mumsnet v. OpenAI", status="종결"))
    assert [r[cs.COL_STATUS] for r in out.records] == ["종결", ""]


@pytest.mark.parametrize("column,before,after,changed", [
    (cs.COL_FILED, "2025-12-22", "2026-07-10", False),  # 최근 활동일이 제기일을 덮어쓰던 사례
    (cs.COL_FILED, "2026-10-24", "2025-07-02", True),   # 소송번호 연도와 맞는 더 이른 날짜는 정정
    (cs.COL_FILED, "", "2025-12-22", True),
    (cs.COL_COUNTRY, "미국", "USA", False),
    (cs.COL_COURT, "N.D. California", "캘리포니아 북부 지방법원", False),
    (cs.COL_PLAINTIFF, "John Carreyrou 외 5명", "Carreyrou", False),
    (cs.COL_TITLE, "미확인 원고 v. Oz", "Smith v. Oz", True),
    (cs.COL_AMOUNT, "250,000,000", "250000000", False),
    (cs.COL_AMOUNT, "0", "Unknown", False),
    (cs.COL_AMOUNT, "75000000", "1500000000", True),
    (cs.COL_STATUS, "종결 (2026-05-19)", "종결", False),
    (cs.COL_STATUS, "진행중", "소 제기됨", False),
    (cs.COL_STATUS, "진행중", "종결", True),
    (cs.COL_RESULT, "", "약식판결 기각", True),
])
def test_which_changes_are_applied(column, before, after, changed):
    old = {**case("A v. B", "5:25-cv-10897"), column: before}
    assert bool([c for c in compute_changes(old, {column: after}) if c.column == column]) is changed


def verdict(tmp_path, base, candidate, new, update):
    paths = tmp_path / "base.csv", tmp_path / "candidate.csv"
    cs.save(base, str(paths[0])); cs.save(candidate, str(paths[1]))
    return validate_proposal(
        *map(str, paths), title=f"🤖 소송 데이터 갱신 제안 (NEW {new}/UPDATE {update}) — {STAMP}",
        body="출처 이슈: 1\n기준 CSV: b\n생성 시각: t", author="github-actions[bot]", head_ref=f"analyzer/{STAMP}",
        changed_files=[{"filename": f"dashboard/data/aisuit_{STAMP}.csv", "status": "added"}],
    )


def test_review_accepts_pipeline_output(tmp_path):
    base = base_of(case("Reno v. SpaceX", "3:26-cv-16749", status="소 제기됨"))
    _, out = run(base, case("Reno v. SpaceX", "3:26-cv-16749", status="진행중"), case("Levine v. SpaceX", "3:26-cv-16794"))
    result = verdict(tmp_path, base, out, 1, 1)
    assert result.accepted, result.reasons


def test_review_rejects_overwritten_docket_and_duplicate_rows(tmp_path):
    base = base_of(case("Reno v. SpaceX", "3:26-cv-16749"))
    changed = copy.deepcopy(base)
    changed.records[0].update({cs.COL_DOCKET: "3:26-cv-16794", cs.COL_LAST_UPDATE: STAMP, cs.COL_HISTORY: f"[{STAMP}] x"})
    assert any("다른 소송으로" in r for r in verdict(tmp_path, base, changed, 0, 1).reasons)

    duplicated = copy.deepcopy(base)
    row = {**case("Reno v. SpaceX", "3:26-cv-16749-ABC"), cs.COL_SYSTEM_ID: "5000000009", cs.COL_HISTORY: f"[{STAMP}] x"}
    duplicated.append_record(row)
    assert any("이미 있습니다" in r for r in verdict(tmp_path, base, duplicated, 1, 0).reasons)
