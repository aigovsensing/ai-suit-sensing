"""Automated, deterministic review of analyzer dataset pull requests.

The GitHub entry point intentionally downloads blobs through the API instead of
checking out untrusted pull-request code.  Validation is kept separate so it can
be exercised locally and in unit tests.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import csv_store as cs
from .identity import dockets_conflict, same_docket_case


TITLE_RE = re.compile(
    r"^(?:🤖\s*)?소송 데이터 갱신 제안 \(NEW (\d+)/UPDATE (\d+)\) — (\d{8}_\d{4})(?:\s*-\s*#?\d+)?$"
)
DATA_RE = re.compile(r"^dashboard/data/aisuit_(\d{8}(?:_\d{4})?)\.csv$")
ALLOWED_AUTHORS = {"github-actions[bot]", "aigovsensing"}
# 신규 레코드 필수값은 정본 스키마에서 *표가 붙은 컬럼(소송제목·국가)만 본다.
# 원고/피고는 *표가 없는 컬럼이며, 수집 원문에 실제로 원고가 없는 사건이 있다
# (CourtListener 사건명 "v. Oz" 4:26-cv-16227, In re ..., 미확인 원고 v. ...).
# 원고를 필수로 요구하면 그런 신규 1건 때문에 제안 전체(NEW/UPDATE)가 거절되어
# 정상 갱신까지 버려졌다(PR #307, #340, #362).
REQUIRED_NEW_FIELDS = (cs.COL_TITLE, cs.COL_COUNTRY)


@dataclass
class ReviewResult:
    accepted: bool
    reasons: list[str] = field(default_factory=list)
    new_count: int = 0
    update_count: int = 0
    stamp: str = ""

    def markdown(self) -> str:
        icon, verdict = ("✅", "ACCEPT / MERGE") if self.accepted else ("❌", "REJECT / CLOSE")
        checks = "\n".join(f"- {reason}" for reason in self.reasons) or "- 검증 항목 없음"
        return (
            f"## {icon} 자동 리뷰: {verdict}\n\n{checks}\n\n"
            f"- 검증 결과: NEW {self.new_count} / UPDATE {self.update_count}\n"
            f"- 기준 시각: `{self.stamp or 'N/A'}`\n\n"
            "> 이 판정은 정본 보존·스키마·건수·출처 추적성을 기계적으로 검증한 결과입니다."
        )


def _fail(result: ReviewResult, message: str) -> None:
    result.accepted = False
    result.reasons.append(f"❌ {message}")


def validate_proposal(
    base_path: str,
    candidate_path: str,
    *,
    title: str,
    body: str,
    changed_files: list[dict[str, Any]],
    author: str,
    head_ref: str,
) -> ReviewResult:
    """Return an accept/reject decision; malformed input is always rejected."""
    result = ReviewResult(accepted=True)
    match = TITLE_RE.fullmatch(title.strip())
    if not match:
        _fail(result, "PR 제목이 약속된 형식과 다릅니다.")
        expected_new = expected_update = -1
    else:
        expected_new, expected_update, result.stamp = int(match[1]), int(match[2]), match[3]

    if author not in ALLOWED_AUTHORS:
        _fail(result, f"허용되지 않은 PR 작성자입니다: `{author}`")
    if not head_ref.startswith("analyzer/"):
        _fail(result, f"분석기 브랜치가 아닙니다: `{head_ref}`")

    added = [f for f in changed_files if f.get("status") == "added"]
    candidate_name = added[0].get("filename", "") if len(added) == 1 else ""
    if len(changed_files) != 1 or len(added) != 1 or not DATA_RE.fullmatch(candidate_name):
        _fail(result, "PR은 새 정본 CSV 파일 하나만 추가해야 합니다.")
    filename_match = DATA_RE.fullmatch(candidate_name)
    if not filename_match or (result.stamp and filename_match[1] != result.stamp):
        _fail(result, "CSV 파일명의 타임스탬프가 PR 제목과 일치하지 않습니다.")
    if result.stamp and any(label not in body for label in ("출처 이슈:", "기준 CSV:", "생성 시각:")):
        _fail(result, "PR 본문에 출처 이슈·기준 CSV·생성 시각 추적 정보가 부족합니다.")

    try:
        base, candidate = cs.load(base_path), cs.load(candidate_path)
    except (OSError, ValueError) as exc:
        _fail(result, f"CSV 파싱/스키마 검증 실패: `{exc}`")
        return result

    base_by_id = {r[cs.COL_SYSTEM_ID]: r for r in base.records}
    cand_by_id = {r[cs.COL_SYSTEM_ID]: r for r in candidate.records}
    if len(cand_by_id) != len(candidate.records):
        _fail(result, "System ID가 중복됩니다.")
    removed = set(base_by_id) - set(cand_by_id)
    if removed:
        _fail(result, f"기존 레코드 {len(removed)}건이 삭제됐습니다.")

    new_ids = set(cand_by_id) - set(base_by_id)
    result.new_count = len(new_ids)
    history_marker = f"[{result.stamp}]" if result.stamp else ""
    update_count = 0
    for sid, old in base_by_id.items():
        new = cand_by_id.get(sid)
        if not new:
            continue
        if dockets_conflict(old[cs.COL_DOCKET], new[cs.COL_DOCKET]):
            _fail(result, f"System ID {sid}의 소송번호가 다른 소송으로 바뀌었습니다: "
                          f"{old[cs.COL_DOCKET]} → {new[cs.COL_DOCKET]}")
        if old[cs.COL_NO] != new[cs.COL_NO]:
            _fail(result, f"System ID {sid}의 No가 변경됐습니다.")
        if not new[cs.COL_HISTORY].startswith(old[cs.COL_HISTORY]):
            _fail(result, f"System ID {sid}의 히스토리가 삭제/개작됐습니다.")
        changed = any(old[c] != new[c] for c in cs.COLUMNS)
        additions = new[cs.COL_HISTORY].count(history_marker) - old[cs.COL_HISTORY].count(history_marker) if history_marker else 0
        if changed:
            if additions <= 0:
                _fail(result, f"System ID {sid} 변경의 히스토리 감사 기록이 없습니다.")
            if new[cs.COL_LAST_UPDATE] != result.stamp:
                _fail(result, f"System ID {sid}의 Last Update가 제안 시각과 다릅니다.")
            update_count += max(additions, 0)
    result.update_count = update_count

    expected_nos = list(range(base.max_no() + 1, base.max_no() + len(new_ids) + 1))
    actual_nos: list[int] = []
    by_docket: dict[str, list[dict[str, str]]] = {}
    for row in candidate.records:
        by_docket.setdefault(cs.normalize_docket(row[cs.COL_DOCKET]), []).append(row)
    for sid in new_ids:
        row = cand_by_id[sid]
        docket = cs.normalize_docket(row[cs.COL_DOCKET])
        if docket and any(r is not row and same_docket_case(r, row) for r in by_docket[docket]):
            _fail(result, f"신규 System ID {sid}의 소송번호가 이미 있습니다: {docket}")
        if not row[cs.COL_NO].isdigit():
            _fail(result, f"신규 System ID {sid}의 No가 숫자가 아닙니다.")
        else:
            actual_nos.append(int(row[cs.COL_NO]))
        missing = [c for c in REQUIRED_NEW_FIELDS if not row[c].strip()]
        if missing:
            _fail(result, f"신규 System ID {sid}의 필수값이 비었습니다: {', '.join(missing)}")
        if history_marker and history_marker not in row[cs.COL_HISTORY]:
            _fail(result, f"신규 System ID {sid}에 등록 히스토리가 없습니다.")
    if sorted(actual_nos) != expected_nos:
        _fail(result, "신규 No가 기존 번호 뒤에 중복 없이 연속해야 합니다.")

    if result.new_count != expected_new or result.update_count != expected_update:
        _fail(
            result,
            f"제목 건수(NEW {expected_new}/UPDATE {expected_update})와 CSV "
            f"검증 건수(NEW {result.new_count}/UPDATE {result.update_count})가 다릅니다.",
        )
    if result.accepted:
        result.reasons.extend([
            "✅ 작성자·브랜치·단일 CSV 변경 정책 통과",
            "✅ 23개 정본 컬럼 스키마와 System ID/No 무결성 통과",
            "✅ 기존 레코드 보존과 히스토리 append-only 규칙 통과",
            "✅ PR 표기 건수와 실제 NEW/UPDATE 건수 일치",
        ])
    return result


class GitHub:
    def __init__(self, repo: str, token: str):
        self.root = f"https://api.github.com/repos/{repo}"
        self.token = token

    def request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> Any:
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(self.root + path, data=data, method=method)
        req.add_header("Authorization", f"Bearer {self.token}")
        req.add_header("Accept", "application/vnd.github+json")
        req.add_header("X-GitHub-Api-Version", "2022-11-28")
        try:
            with urllib.request.urlopen(req, timeout=30) as response:
                raw = response.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"GitHub API {method} {path}: {exc.code} {exc.read().decode()}") from exc

    def blob(self, sha: str) -> bytes:
        data = self.request("GET", f"/git/blobs/{sha}")
        return base64.b64decode(data["content"])


def _allowed_merge_method(gh: "GitHub") -> str:
    """Pick a merge method the repository actually permits.

    Merge/squash/rebase are each toggleable per repo (this one allows only
    rebase — merge commits and squash both return HTTP 405). GitHub guarantees
    at least one is enabled, so read the settings and choose rather than
    hardcoding a method that can start failing when settings change.
    """
    try:
        repo = gh.request("GET", "")  # GET /repos/{owner}/{repo}
    except RuntimeError:
        return "merge"
    for method, flag in (
        ("squash", "allow_squash_merge"),
        ("rebase", "allow_rebase_merge"),
        ("merge", "allow_merge_commit"),
    ):
        if repo.get(flag):
            return method
    return "merge"


def _delete_merged_branch(gh: "GitHub", pr: dict[str, Any], repo: str) -> None:
    """병합된 제안 브랜치를 지운다(그대로 두면 매일 하나씩 쌓인다). 실패해도 검토 결과에는 영향이 없다.

    거절된 제안은 내용이 main 에 없으므로 브랜치를 남겨 둔다.
    """
    head = pr["head"]
    if not head["ref"].startswith("analyzer/") or (head.get("repo") or {}).get("full_name") != repo:
        return
    try:
        gh.request("DELETE", f"/git/refs/heads/{head['ref']}")
    except (RuntimeError, OSError) as exc:
        print(f"브랜치 {head['ref']} 삭제 실패(무시): {exc}")


def _review_pr_object(pr: dict[str, Any], repo: str, token: str, gh: GitHub | None = None) -> ReviewResult:
    """Validate one PR object (as returned by the GitHub API) and act on it.

    The PR is commented with the machine verdict and then merged (accept) or
    closed (reject).  Only trusted base-branch code runs here; PR blobs are
    downloaded through the API and never executed.
    """
    number = pr["number"]
    gh = gh or GitHub(repo, token)
    files = gh.request("GET", f"/pulls/{number}/files?per_page=100")
    candidates = [f for f in files if DATA_RE.fullmatch(f["filename"]) and f["status"] == "added"]

    # Find the latest canonical CSV in the trusted base commit tree.
    tree = gh.request("GET", f"/git/trees/{pr['base']['sha']}?recursive=1")["tree"]
    bases = sorted(
        (x for x in tree if DATA_RE.fullmatch(x["path"]) and x["type"] == "blob"),
        key=lambda x: x["path"],
    )
    with tempfile.TemporaryDirectory() as tmp:
        base_path = Path(tmp, "base.csv")
        candidate_path = Path(tmp, "candidate.csv")
        if bases:
            base_path.write_bytes(gh.blob(bases[-1]["sha"]))
        if candidates:
            candidate_path.write_bytes(gh.blob(candidates[0]["sha"]))
        result = validate_proposal(
            str(base_path), str(candidate_path), title=pr["title"], body=pr.get("body") or "",
            changed_files=files,
            author=pr["user"]["login"], head_ref=pr["head"]["ref"],
        )

    gh.request("POST", f"/issues/{number}/comments", {"body": result.markdown()})
    if result.accepted:
        method = _allowed_merge_method(gh)
        payload: dict[str, Any] = {"merge_method": method, "sha": pr["head"]["sha"]}
        # rebase 병합에는 별도 병합 커밋이 없어 commit_title 이 의미 없다.
        if method in ("squash", "merge"):
            payload["commit_title"] = f"data: auto-accept lawsuit dataset proposal #{number}"
        gh.request("PUT", f"/pulls/{number}/merge", payload)
        _delete_merged_branch(gh, pr, repo)
    else:
        gh.request("PATCH", f"/pulls/{number}", {"state": "closed"})
    return result


def review_github_pr(event_path: str, repo: str, token: str) -> ReviewResult:
    """Review the PR carried by a ``pull_request``/``pull_request_target`` event."""
    event = json.loads(Path(event_path).read_text(encoding="utf-8"))
    return _review_pr_object(event["pull_request"], repo, token)


def review_pr_number(number: int, repo: str, token: str) -> ReviewResult:
    """Review a PR by number.

    Used for inline review right after ``gh pr create`` and by the scheduled
    sweep — both needed because a PR opened by the default ``GITHUB_TOKEN`` does
    not trigger ``pull_request_target`` workflows, so the event path never fires
    for analyzer proposals and they would otherwise stay open forever.
    """
    gh = GitHub(repo, token)
    pr = gh.request("GET", f"/pulls/{number}")
    return _review_pr_object(pr, repo, token, gh=gh)


def sweep(repo: str, token: str) -> int:
    """Review every open analyzer proposal PR that no event ever processed.

    Returns the number of PRs acted on.  Safety net for proposals created by the
    default ``GITHUB_TOKEN`` (which never trigger the event-driven reviewer).
    """
    gh = GitHub(repo, token)
    open_prs = gh.request("GET", "/pulls?state=open&per_page=100") or []
    acted = 0
    for pr in open_prs:
        if pr.get("draft"):
            continue
        if not TITLE_RE.fullmatch((pr.get("title") or "").strip()):
            continue
        number = pr["number"]
        try:
            result = _review_pr_object(pr, repo, token, gh=gh)
        except RuntimeError as exc:
            print(f"PR #{number}: 처리 실패(스킵) — {exc}")
            continue
        verdict = "ACCEPT/MERGE" if result.accepted else "REJECT/CLOSE"
        print(f"PR #{number}: {verdict}")
        acted += 1
    print(f"sweep 완료: {acted}건 처리")
    return acted


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--event", default=os.getenv("GITHUB_EVENT_PATH"))
    parser.add_argument("--repo", default=os.getenv("GITHUB_REPOSITORY"))
    parser.add_argument("--pr", type=int, default=None,
                        help="특정 PR 번호를 직접 검토(이벤트 없이 인라인/수동 처리)")
    parser.add_argument("--sweep", action="store_true",
                        help="열린 analyzer 제안 PR 전체를 훑어 검토·병합/닫기")
    args = parser.parse_args()
    token = os.getenv("GITHUB_TOKEN", "")
    if not args.repo or not token:
        parser.error("--repo and GITHUB_TOKEN are required")

    if args.sweep:
        sweep(args.repo, token)
        return 0
    if args.pr is not None:
        result = review_pr_number(args.pr, args.repo, token)
    else:
        if not args.event:
            parser.error("--event, --pr 또는 --sweep 중 하나가 필요합니다")
        result = review_github_pr(args.event, args.repo, token)
    print(result.markdown())
    return 0 if result.accepted else 1


if __name__ == "__main__":
    raise SystemExit(main())
