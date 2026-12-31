from __future__ import annotations
"""
메일 지연 알림: 목표 시각에서 30분이 지나도 발송 완료 기록이 없으면 Slack 으로 알린다.

report-scheduler.yml 의 check-delivery 작업에서 실행한다. 발송 여부는 이슈 댓글에 남는
발송 상태 태그로 판단한다(report_email.delivery_state).
"""
import os
import sys
import time
from datetime import datetime, timedelta
from typing import Callable, Optional
from zoneinfo import ZoneInfo

from .email_sender import is_email_enabled
from .github_issue import list_comments, list_issues_by_label
from .report_email import delivery_state
from .slack import post_to_slack

KST = ZoneInfo("Asia/Seoul")
GRACE = timedelta(minutes=30)
LABELS = {"morning": "🗓️ 조간", "evening": "🧠 석간", "consolidated": "📑 통합 정리"}
_REASONS = {
    "pending": "리포트 댓글은 게시됐지만 이메일 발송이 완료되지 않았습니다. 다음 실행에서 자동으로 재발송합니다.",
    "missing": "발송 완료 기록이 없습니다. 실행이 지연·실패했거나, 발송할 데이터가 없었을 수 있습니다.",
}


def _find_issue(owner: str, repo: str, token: str, day: datetime) -> Optional[int]:
    base = os.environ.get("ISSUE_TITLE_BASE", "AI학습데이터 저작권 소송 모니터링")
    label = os.environ.get("ISSUE_LABEL", "ai-lawsuit-monitor")
    prefix = f"{base} ({day:%Y-%m-%d} "
    for issue in list_issues_by_label(owner, repo, token, label, state="all", per_page=20):
        if (issue.get("title") or "").startswith(prefix):
            return int(issue["number"])
    return None


def check_delivery(
    slot: str,
    target: datetime,
    owner: str,
    repo: str,
    token: str,
    webhook: str,
    now: Callable[[], datetime] = lambda: datetime.now(KST),
    sleep: Callable[[float], None] = time.sleep,
) -> str:
    """유예 시간까지 기다린 뒤 발송 상태("sent"/"pending"/"missing"/"disabled")를 반환한다."""
    if not is_email_enabled(slot):
        print(f"'{slot}' 이메일이 비활성화 상태라 확인하지 않습니다.")
        return "disabled"

    target = target.astimezone(KST)
    while (remaining := (target + GRACE - now()).total_seconds()) > 0:
        sleep(min(remaining, 300))

    issue_no = _find_issue(owner, repo, token, target)
    state = delivery_state(list_comments(owner, repo, token, issue_no), slot) if issue_no else "missing"
    print(f"'{slot}' {target:%Y-%m-%d %H:%M} KST 발송 상태: {state}")
    if state == "sent":
        return state

    base = f"https://github.com/{owner}/{repo}"
    links = [f"실행 기록: {base}/actions"]
    if issue_no:
        links.insert(0, f"이슈: {base}/issues/{issue_no}")
    post_to_slack(
        webhook,
        f"⚠️ *{LABELS[slot]} 메일 지연* — {target:%Y-%m-%d %H:%M} 발송 예정이었으나 "
        f"{now().astimezone(KST):%H:%M} 현재 발송되지 않았습니다.\n{_REASONS[state]}\n" + "\n".join(links),
    )
    return state


def main() -> int:
    check_delivery(
        os.environ["SLOT"],
        datetime.fromisoformat(os.environ["TARGET"]),
        os.environ["GITHUB_OWNER"],
        os.environ["GITHUB_REPO"],
        os.environ["GITHUB_TOKEN"],
        os.environ["SLACK_WEBHOOK_URL"],
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
