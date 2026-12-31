from __future__ import annotations
"""
조간/석간/통합 정리 메일을 목표 시각에 맞춰 실행시키는 스케줄러.

GitHub Actions 예약 실행은 몇 시간씩 늦거나 누락되기도 해서, 목표 시각에 맞춘 cron
만으로는 석간(21시)이 다음 날 새벽에 나가는 일이 잦았다. 그래서 목표보다 몇 시간 일찍
시작해 목표 시각까지 기다린 뒤, 실제 발송 워크플로를 workflow_dispatch 로 실행한다.

슬롯마다 cron 을 여러 개 두어 일부가 누락돼도 나머지가 맡는다. cron 이 전부 늦을 때를
대비해 다른 워크플로가 끝날 때와 스케줄러가 새로 배포될 때도 시작한다('auto' 실행).
  - 같은 슬롯을 기다리는 앞선 실행이 있으면 바로 종료한다(러너를 중복 점유하지 않음).
  - 목표 시각 이후 대상 워크플로가 이미 실행됐으면 다시 실행하지 않는다.

발송 워크플로 자체가 하루 1회만 발송하도록 되어 있어, 이중 실행돼도 메일은 한 번만 나간다.
표준 라이브러리만 사용한다.
"""
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Callable, List, Optional
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")
WORKFLOW_FILE = "report-scheduler.yml"

# 슬롯: (대상 워크플로, 목표 시각 환경변수, 기본 목표 시각 KST)
SLOTS = {
    "morning": ("lawsuit-monitor.yml", "MORNING_REPORT_HOUR", 7),
    "evening": ("lawsuit-monitor.yml", "EVENING_REPORT_HOUR", 21),
    "consolidated": ("consolidated-email.yml", "", 23),
}

# report-scheduler.yml 의 cron(UTC) → 슬롯. 두 파일의 일치는 테스트로 확인한다.
CRON_SLOTS = {
    "25 16 * * *": "morning",
    "5 18 * * *": "morning",
    "35 19 * * *": "morning",
    "55 20 * * *": "morning",
    "25 6 * * *": "evening",
    "5 8 * * *": "evening",
    "35 9 * * *": "evening",
    "55 10 * * *": "evening",
    "28 8 * * *": "consolidated",
    "8 10 * * *": "consolidated",
    "38 11 * * *": "consolidated",
    "58 12 * * *": "consolidated",
}

_FAILED = ("failure", "cancelled", "timed_out", "startup_failure")

MAX_WAIT = timedelta(hours=5, minutes=45)  # GitHub 작업 최대 6시간보다 짧게
MAX_LATE = timedelta(hours=10)             # 이보다 늦었으면 그날 슬롯은 지난 것으로 본다


def resolve_slot(run_title: str) -> Optional[str]:
    """
    실행 이름에서 슬롯을 찾는다.

    실행 이름은 cron 문자열, 슬롯 이름(수동 실행), 또는 "auto <시각>" 이다. auto 는 그 시각
    이후 가장 가까운 슬롯을 맡는다. 시각이 이름에 있어 다른 실행도 같은 슬롯으로 해석한다.
    """
    title = (run_title or "").strip()
    if title.startswith("auto "):
        try:
            started = datetime.fromisoformat(title[5:].strip().replace("Z", "+00:00"))
        except ValueError:
            return None
        return next_slot(started) if started.tzinfo else None
    return title if title in SLOTS else CRON_SLOTS.get(title)


def next_slot(now: datetime) -> Optional[str]:
    """지금부터 기다릴 수 있는 가장 가까운 슬롯. 없으면 None."""
    now = now.astimezone(KST)
    targets = {slot: pick_target(now, target_hour(slot)) for slot in SLOTS}
    upcoming = {slot: target for slot, target in targets.items() if target and target > now}
    return min(upcoming, key=upcoming.get) if upcoming else None


def target_hour(slot: str) -> int:
    _, env_key, default = SLOTS[slot]
    raw = (os.environ.get(env_key) or "").strip() if env_key else ""
    return int(raw) if raw.isdigit() and int(raw) <= 23 else default


def pick_target(now: datetime, hour: int) -> Optional[datetime]:
    """기다릴 목표 시각, 또는 방금 지난 목표 시각. 둘 다 너무 멀면 None."""
    now = now.astimezone(KST)
    upcoming = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    if upcoming < now:
        upcoming += timedelta(days=1)
    if upcoming - now <= MAX_WAIT:
        return upcoming
    previous = upcoming - timedelta(days=1)
    return previous if now - previous <= MAX_LATE else None


class GitHub:
    def __init__(self, repository: str, token: str):
        self.base = f"https://api.github.com/repos/{repository}/actions/workflows"
        self.token = token

    def _request(self, path: str, payload: Optional[dict] = None) -> dict:
        request = urllib.request.Request(
            f"{self.base}/{path}",
            data=json.dumps(payload).encode() if payload is not None else None,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            body = response.read()
        return json.loads(body) if body else {}

    def runs(self, workflow: str, since: datetime) -> List[dict]:
        created = since.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        query = urllib.parse.urlencode({"created": f">={created}", "per_page": 100})
        return self._request(f"{workflow}/runs?{query}").get("workflow_runs") or []

    def dispatch(self, workflow: str, ref: str) -> None:
        self._request(f"{workflow}/dispatches", {"ref": ref})


def _runs_or_empty(github, workflow: str, since: datetime) -> List[dict]:
    """조회 실패로 발송을 놓치는 것보다 한 번 더 실행하는 편이 안전하므로 빈 목록으로 본다."""
    try:
        return github.runs(workflow, since)
    except Exception as e:
        print(f"[WARNING] {workflow} 실행 이력 조회 실패(계속 진행): {e}")
        return []


def is_first_run(slot: str, target: datetime, github, run_id: int) -> bool:
    """이 목표 시각을 맡은 첫 실행인지 확인한다(지연 알림을 한 번만 보내기 위함)."""
    return not any(
        int(run["id"]) < run_id
        and resolve_slot(run.get("display_title") or "") == slot
        and run.get("conclusion") not in _FAILED
        for run in _runs_or_empty(github, WORKFLOW_FILE, target - timedelta(hours=7))
    )


def run_slot(
    slot: str,
    target: datetime,
    github,
    run_id: int,
    ref: str,
    now: Callable[[], datetime] = lambda: datetime.now(KST),
    sleep: Callable[[float], None] = time.sleep,
) -> str:
    """슬롯을 처리하고 결과("dispatched"/"duplicate"/"already-ran")를 반환한다."""
    workflow = SLOTS[slot][0]
    print(f"'{slot}' 목표 시각: {target:%Y-%m-%d %H:%M} KST → {workflow}", flush=True)

    if now() < target:
        for run in _runs_or_empty(github, WORKFLOW_FILE, now() - timedelta(hours=7)):
            if (
                run.get("status") != "completed"
                and int(run["id"]) < run_id
                and resolve_slot(run.get("display_title") or "") == slot
            ):
                print(f"앞선 실행 {run['id']} 이(가) 이미 대기 중이라 종료합니다.")
                return "duplicate"
        while (remaining := (target - now()).total_seconds()) > 0:
            sleep(min(remaining, 300))

    for run in _runs_or_empty(github, workflow, target):
        if run.get("conclusion") not in _FAILED:
            print(f"목표 시각 이후 {workflow} 이(가) 이미 실행되어 건너뜁니다: {run.get('id')}")
            return "already-ran"

    for attempt in range(1, 5):
        try:
            github.dispatch(workflow, ref)
            print(f"{workflow} 실행을 요청했습니다.")
            return "dispatched"
        except Exception as e:
            print(f"[WARNING] {workflow} 실행 요청 실패({attempt}/4): {e}")
            if attempt == 4:
                raise
            sleep(15 * attempt)
    raise AssertionError("unreachable")


def main() -> int:
    title = os.environ.get("RUN_TITLE") or ""
    slot = resolve_slot(title)
    if slot is None and title.startswith("auto "):
        print("지금부터 기다릴 리포트가 없어 종료합니다.")
        return 0
    if slot is None:
        print(f"[ERROR] 슬롯을 알 수 없습니다: {title!r}")
        return 1
    target = pick_target(datetime.now(KST), target_hour(slot))
    if target is None:
        print(f"'{slot}' 목표 시각과 너무 멀어 실행하지 않습니다.")
        return 0

    github = GitHub(os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"])
    run_id = int(os.environ["GITHUB_RUN_ID"])
    first = is_first_run(slot, target, github, run_id)
    output = os.environ.get("GITHUB_OUTPUT")
    if first and output:
        # 실행 요청이 실패해도 지연 알림은 나가도록 먼저 기록한다.
        with open(output, "a", encoding="utf-8") as f:
            f.write(f"slot={slot}\ntarget={target.isoformat()}\n")
    run_slot(slot, target, github, run_id, os.environ.get("TARGET_REF") or "main")
    return 0


if __name__ == "__main__":
    sys.exit(main())
