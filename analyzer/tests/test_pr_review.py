import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import csv_store as cs
from src.pr_review import _delete_merged_branch, validate_proposal


STAMP = "20260903_0539"
TITLE = f"🤖 소송 데이터 갱신 제안 (NEW 1/UPDATE 1) — {STAMP}"
BODY = f"출처 이슈: #139\n기준 CSV: old.csv\n생성 시각: {STAMP}"
CANDIDATE = f"dashboard/data/aisuit_{STAMP}.csv"


def record(no: int, sid: int, title: str) -> dict[str, str]:
    row = cs.empty_record()
    row.update({
        cs.COL_NO: str(no), cs.COL_SYSTEM_ID: str(sid), cs.COL_TITLE: title,
        cs.COL_PLAINTIFF: "Plaintiff", cs.COL_COUNTRY: "USA",
        cs.COL_HISTORY: "initial", cs.COL_LAST_UPDATE: "old",
    })
    return row


def proposal_files(tmp_path):
    base = cs.CanonicalCsv([cs.DEFAULT_TITLE], ["추출기간: test"], [record(1, 5000000001, "A v. B")])
    updated = dict(base.records[0])
    updated[cs.COL_STATUS] = "진행중"
    updated[cs.COL_LAST_UPDATE] = STAMP
    updated[cs.COL_HISTORY] += f"\n[{STAMP}] 진행현황 변경"
    new = record(2, 5000000002, "C v. D")
    new[cs.COL_HISTORY] = f"[{STAMP}] 등록: 신규 소송 추가"
    new[cs.COL_LAST_UPDATE] = STAMP
    candidate = cs.CanonicalCsv(base.title_row, base.period_row, [updated, new])
    base_path, candidate_path = tmp_path / "base.csv", tmp_path / "candidate.csv"
    cs.save(base, str(base_path)); cs.save(candidate, str(candidate_path))
    return base_path, candidate_path


def review(tmp_path, **overrides):
    base, candidate = proposal_files(tmp_path)
    args = dict(
        title=TITLE, body=BODY,
        changed_files=[{"filename": CANDIDATE, "status": "added"}],
        author="github-actions[bot]", head_ref=f"analyzer/{STAMP}",
    )
    args.update(overrides)
    return validate_proposal(str(base), str(candidate), **args)


def test_accepts_well_formed_proposal(tmp_path):
    result = review(tmp_path)
    assert result.accepted
    assert (result.new_count, result.update_count) == (1, 1)


def test_rejects_extra_file(tmp_path):
    result = review(tmp_path, changed_files=[
        {"filename": CANDIDATE, "status": "added"},
        {"filename": "analyzer/src/run.py", "status": "modified"},
    ])
    assert not result.accepted
    assert any("하나만" in reason for reason in result.reasons)


def test_rejects_untrusted_author(tmp_path):
    assert not review(tmp_path, author="some-fork").accepted


def test_rejects_count_mismatch(tmp_path):
    assert not review(tmp_path, title=TITLE.replace("UPDATE 1", "UPDATE 2")).accepted


def test_accepts_new_record_with_unknown_plaintiff(tmp_path):
    # 회귀(#362): CourtListener 사건명 "v. Oz"(4:26-cv-16227)처럼 원문에 원고가
    # 없어 원고가 빈 신규 레코드 하나 때문에 제안 전체가 거절되면 안 된다.
    base = cs.CanonicalCsv([cs.DEFAULT_TITLE], ["추출기간: test"], [record(1, 5000000001, "A v. B")])
    updated = dict(base.records[0])
    updated[cs.COL_STATUS] = "진행중"
    updated[cs.COL_LAST_UPDATE] = STAMP
    updated[cs.COL_HISTORY] += f"\n[{STAMP}] 진행현황 변경"
    new = record(2, 5000000002, "미확인 원고 v. Oz")
    new[cs.COL_PLAINTIFF] = ""
    new[cs.COL_DOCKET] = "4:26-cv-16227"
    new[cs.COL_DEFENDANT] = "Oz"
    new[cs.COL_HISTORY] = f"[{STAMP}] 등록: 신규 소송 추가"
    new[cs.COL_LAST_UPDATE] = STAMP
    candidate = cs.CanonicalCsv(base.title_row, base.period_row, [updated, new])
    base_path, candidate_path = tmp_path / "base.csv", tmp_path / "candidate.csv"
    cs.save(base, str(base_path)); cs.save(candidate, str(candidate_path))

    result = validate_proposal(
        str(base_path), str(candidate_path),
        title=f"🤖 소송 데이터 갱신 제안 (NEW 1/UPDATE 1) — {STAMP}", body=BODY,
        changed_files=[{"filename": CANDIDATE, "status": "added"}],
        author="github-actions[bot]", head_ref=f"analyzer/{STAMP}",
    )
    assert result.accepted, result.reasons
    assert (result.new_count, result.update_count) == (1, 1)


def test_rejects_new_record_without_country(tmp_path):
    # 국가* 는 정본 스키마의 *표 필수 컬럼 — 비어 있으면 계속 거절한다.
    base = cs.CanonicalCsv([cs.DEFAULT_TITLE], ["추출기간: test"], [record(1, 5000000001, "A v. B")])
    updated = dict(base.records[0])
    updated[cs.COL_STATUS] = "진행중"
    updated[cs.COL_LAST_UPDATE] = STAMP
    updated[cs.COL_HISTORY] += f"\n[{STAMP}] 진행현황 변경"
    new = record(2, 5000000002, "C v. D")
    new[cs.COL_COUNTRY] = ""
    new[cs.COL_HISTORY] = f"[{STAMP}] 등록: 신규 소송 추가"
    new[cs.COL_LAST_UPDATE] = STAMP
    candidate = cs.CanonicalCsv(base.title_row, base.period_row, [updated, new])
    base_path, candidate_path = tmp_path / "base.csv", tmp_path / "candidate.csv"
    cs.save(base, str(base_path)); cs.save(candidate, str(candidate_path))

    result = validate_proposal(
        str(base_path), str(candidate_path),
        title=f"🤖 소송 데이터 갱신 제안 (NEW 1/UPDATE 1) — {STAMP}", body=BODY,
        changed_files=[{"filename": CANDIDATE, "status": "added"}],
        author="github-actions[bot]", head_ref=f"analyzer/{STAMP}",
    )
    assert not result.accepted
    assert any("필수값" in reason for reason in result.reasons)


class FakeGitHub:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def request(self, method, path, payload=None):
        self.calls.append((method, path))
        if self.fail:
            raise RuntimeError("422")


def _pr(ref, repo="o/r"):
    return {"head": {"ref": ref, "repo": {"full_name": repo}}}


def test_only_own_analyzer_branches_are_deleted_after_merge():
    gh = FakeGitHub()
    _delete_merged_branch(gh, _pr(f"analyzer/{STAMP}"), "o/r")
    assert gh.calls == [("DELETE", f"/git/refs/heads/analyzer/{STAMP}")]

    gh = FakeGitHub()
    for pr in (_pr("main"), _pr("work"), _pr("analyzer/x", repo="fork/r"), {"head": {"ref": "analyzer/x", "repo": None}}):
        _delete_merged_branch(gh, pr, "o/r")
    assert gh.calls == []


def test_branch_deletion_failure_is_ignored():
    _delete_merged_branch(FakeGitHub(fail=True), _pr(f"analyzer/{STAMP}"), "o/r")
