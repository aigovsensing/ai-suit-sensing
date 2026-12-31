from __future__ import annotations
"""
워크플로 실패 알림: 자동 실행이 실패하면 Slack 으로 알린다(workflow-alert.yml).

같은 워크플로가 계속 실패할 때 알림이 쏟아지지 않도록 연속 1·3회째와 10회마다만 알린다.
"""
import os
import sys
from datetime import datetime
from typing import List

import requests

from .retry import send_with_retry
from .slack import post_to_slack

API = "https://api.github.com"
FAILED = ("failure", "timed_out", "startup_failure")
# 시간 제한을 넘긴 작업도 'cancelled' 로 끝난다. 대기열에서 밀려 취소된 실행(작업 시간 없음)과
# 구분하기 위해, 이보다 오래 실행되다 취소된 작업이 있을 때만 실패로 본다.
STUCK_MINUTES = 9


def _get(path: str, token: str, **params) -> dict:
    r = send_with_retry(lambda: requests.get(
        f"{API}/repos/{path}",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
        params=params, timeout=20,
    ))
    r.raise_for_status()
    return r.json()


def is_stuck(jobs: List[dict]) -> bool:
    for job in jobs:
        start, end = job.get("started_at"), job.get("completed_at")
        if job.get("conclusion") in ("cancelled", "timed_out") and start and end:
            took = datetime.fromisoformat(end.replace("Z", "+00:00")) - datetime.fromisoformat(
                start.replace("Z", "+00:00"))
            if took.total_seconds() >= STUCK_MINUTES * 60:
                return True
    return False


def consecutive_failures(runs: List[dict], run_id: int) -> int:
    """run_id 를 포함해 직전까지 연속으로 실패한 횟수(최신순 목록 기준)."""
    count = 1
    for run in runs:
        if int(run["id"]) >= run_id or run.get("conclusion") in (None, "cancelled", "skipped"):
            continue
        if run["conclusion"] not in FAILED:
            break
        count += 1
    return count


def should_alert(count: int) -> bool:
    return count in (1, 3) or count % 10 == 0


def main() -> int:
    repo, token = os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"]
    run_id, name = int(os.environ["RUN_ID"]), os.environ["RUN_NAME"]
    conclusion = os.environ["RUN_CONCLUSION"]

    if conclusion == "cancelled":
        if not is_stuck(_get(f"{repo}/actions/runs/{run_id}/jobs", token, per_page=100).get("jobs") or []):
            print("대기열에서 밀렸거나 바로 취소된 실행이라 알리지 않습니다.")
            return 0
        reason = "시간 제한을 넘겼거나 실행 도중 취소됐습니다"
    else:
        reason = "실패했습니다"

    try:
        runs = _get(f"{repo}/actions/workflows/{os.environ['WORKFLOW_ID']}/runs", token,
                    branch="main", per_page=50).get("workflow_runs") or []
        count = consecutive_failures(runs, run_id)
    except Exception as e:  # 이력을 못 읽어도 알림은 보낸다
        print(f"[WARNING] 실행 이력 조회 실패: {e}")
        count = 1
    if not should_alert(count):
        print(f"연속 {count}회 실패 - 이미 알렸으므로 건너뜁니다.")
        return 0
    repeated = f" (연속 {count}회)" if count > 1 else ""
    post_to_slack(
        os.environ["SLACK_WEBHOOK_URL"],
        f"🚨 *{name}* 자동 실행이 {reason}{repeated}.\n로그: {os.environ['RUN_URL']}",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
