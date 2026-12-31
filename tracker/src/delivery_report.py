from __future__ import annotations
"""
메일 정시 발송 주간 리포트: 지난 며칠간 조간·석간·통합 정리가 언제 발송됐는지 모아
Actions 실행 화면과 Slack 으로 보여준다(delivery-report.yml).

발송 시각은 이슈 댓글의 발송 완료 기록으로 판단한다(report_email.delivered_at).
"""
import os
import sys
from datetime import datetime, timedelta
from typing import List, Optional

from .delivery_check import GRACE, KST, LABELS
from .email_sender import is_email_enabled
from .github_issue import list_comments, list_issues_by_label
from .report_email import delivered_at, delivery_state
from .report_scheduler import target_hour
from .slack import post_to_slack
from .utils import env_int, write_step_summary

ON_TIME, LATE, UNSENT, UNKNOWN = "on_time", "late", "unsent", "unknown"


def classify(target: datetime, sent: Optional[datetime], state: str) -> str:
    if sent:
        return ON_TIME if sent <= target + GRACE else LATE
    return UNSENT if state == "pending" else UNKNOWN


def _cell(status: str, target: datetime, sent: Optional[datetime]) -> str:
    if status == UNSENT:
        return "❌ 미발송"
    if status == UNKNOWN:
        return "➖ 기록 없음"
    sent = sent.astimezone(KST)
    next_day = "다음 날 " if sent.date() > target.date() else ""
    return f"{'✅' if status == ON_TIME else '⏰'} {next_day}{sent:%H:%M}"


def build_report(owner: str, repo: str, token: str, today: datetime, days: int) -> tuple[str, str]:
    """(실행 화면용 표, Slack 용 요약)을 만든다. 오늘은 아직 진행 중이라 제외한다."""
    base = os.environ.get("ISSUE_TITLE_BASE", "AI학습데이터 저작권 소송 모니터링")
    label = os.environ.get("ISSUE_LABEL", "ai-lawsuit-monitor")
    slots = [slot for slot in LABELS if is_email_enabled(slot)]
    issues = list_issues_by_label(owner, repo, token, label, state="all", per_page=min(100, days + 10))
    rows: List[str] = []
    counts = {slot: {ON_TIME: 0, LATE: 0, UNSENT: 0, UNKNOWN: 0} for slot in slots}

    for offset in range(days, 0, -1):
        day = today - timedelta(days=offset)
        prefix = f"{base} ({day:%Y-%m-%d} "
        number = next((int(i["number"]) for i in issues if (i.get("title") or "").startswith(prefix)), None)
        comments = list_comments(owner, repo, token, number) if number else []
        cells = []
        for slot in slots:
            target = day.replace(hour=target_hour(slot), minute=0, second=0, microsecond=0)
            sent = delivered_at(comments, slot)
            status = classify(target, sent, delivery_state(comments, slot))
            counts[slot][status] += 1
            cells.append(_cell(status, target, sent))
        issue = f"[#{number}](https://github.com/{owner}/{repo}/issues/{number})" if number else "없음"
        rows.append(f"| {day:%m-%d} | {' | '.join(cells)} | {issue} |")

    header = " | ".join(f"{LABELS[s]} ({target_hour(s):02d}:00)" for s in slots)
    table = (
        f"## 📬 최근 {days}일 메일 발송 시각\n\n| 날짜 | {header} | 이슈 |\n|{'---|' * (len(slots) + 2)}\n"
        + "\n".join(rows)
        + f"\n\n✅ 목표 시각 후 {GRACE.seconds // 60}분 이내 · ⏰ 지연 · ❌ 게시됐으나 미발송 · ➖ 발송 기록 없음"
    )
    lines = []
    for slot in slots:
        c = counts[slot]
        extra = [f"{name} {c[key]}" for key, name in ((LATE, "지연"), (UNSENT, "미발송"), (UNKNOWN, "기록 없음")) if c[key]]
        lines.append(f"• {LABELS[slot]}: 정시 {c[ON_TIME]}/{days}" + (f" ({', '.join(extra)})" if extra else ""))
    return table, f"📬 *최근 {days}일 메일 정시 발송*\n" + "\n".join(lines)


def main() -> int:
    if not any(is_email_enabled(slot) for slot in LABELS):
        print("이메일 발송이 꺼져 있어 리포트를 만들지 않습니다.")
        return 0
    days = min(max(env_int("REPORT_DAYS", 7), 1), 30)
    table, summary = build_report(
        os.environ["GITHUB_OWNER"], os.environ["GITHUB_REPO"], os.environ["GITHUB_TOKEN"],
        datetime.now(KST), days,
    )
    print(table)
    write_step_summary(table)
    if os.environ.get("RUN_URL"):
        summary += f"\n자세히: {os.environ['RUN_URL']}"
    post_to_slack(os.environ["SLACK_WEBHOOK_URL"], summary)
    return 0


if __name__ == "__main__":
    sys.exit(main())
