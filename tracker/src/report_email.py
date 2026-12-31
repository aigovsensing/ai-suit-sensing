from __future__ import annotations
"""
조간/석간 리포트의 '댓글 게시 + 이메일 발송 + 실패 시 재발송' 모듈.

리포트 댓글의 맨 끝에 이메일 발송 상태를 숨김 태그(HTML 주석)로 기록한다.

    <!-- report-email:morning:pending -->   게시됨, 이메일은 아직 발송되지 않음
    <!-- report-email:morning:sent -->      이메일 발송 완료

댓글 존재 여부만으로 중복을 막으면, 댓글 게시 후 이메일이 실패했을 때 다음 실행이
"이미 발행됨"으로 보고 건너뛰어 그날 메일이 영영 나가지 않는다. 다음 실행은 pending
태그가 남은 댓글을 찾아, Gemini 재호출 없이 그 댓글 내용 그대로 이메일만 다시 보낸다.

태그가 없는 댓글(이 기능 도입 전 댓글, 발송 스위치가 꺼진 상태로 게시된 댓글)은
재발송하지 않는다.
"""
import time
from datetime import datetime
from typing import List, Optional

from .email_sender import get_subject_for_report, is_email_enabled, send_email_report
from .github_issue import COMMENT_LIMIT, create_comment, fit_comment, update_comment
from .news_digest import to_email_markdown
from .utils import debug_log

# 통합 정리는 댓글 본문이 아니라 별도 댓글로 발송 완료를 기록한다(run.send_consolidated_email).
CONSOLIDATED_MARKER = "<!-- consolidated-email-sent -->"

_MARK_ATTEMPTS = 3
_TRUSTED_ASSOCIATIONS = {"OWNER", "MEMBER", "COLLABORATOR"}


def _tag(report_type: str, state: str) -> str:
    return f"<!-- report-email:{report_type}:{state} -->"


def _is_trusted_author(comment: dict) -> bool:
    """공개 저장소이므로, 외부인이 태그를 흉내 낸 댓글을 메일로 내보내지 않도록 거른다."""
    login = (comment.get("user") or {}).get("login")
    return (
        login == "github-actions[bot]"
        or comment.get("author_association") in _TRUSTED_ASSOCIATIONS
    )


def delivery_state(comments: List[dict], report_type: str) -> str:
    """이슈 댓글에 남은 발송 기록: "sent"(발송됨) / "pending"(게시만 됨) / "missing"(기록 없음)."""
    bodies = [(c.get("body") or "").rstrip() for c in comments or [] if _is_trusted_author(c)]
    if report_type == "consolidated":
        return "sent" if any(CONSOLIDATED_MARKER in b for b in bodies) else "missing"
    for state in ("sent", "pending"):
        if any(b.endswith(_tag(report_type, state)) for b in bodies):
            return state
    return "missing"


def delivered_at(comments: List[dict], report_type: str) -> Optional[datetime]:
    """이메일 발송을 완료한 시각(발송 기록을 남긴 시각). 기록이 없으면 None."""
    for comment in comments or []:
        body = (comment.get("body") or "").rstrip()
        if not _is_trusted_author(comment):
            continue
        if report_type == "consolidated":
            stamp = comment.get("created_at") if CONSOLIDATED_MARKER in body else None
        else:
            stamp = comment.get("updated_at") if body.endswith(_tag(report_type, "sent")) else None
        if stamp:
            return datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    return None


def _mark_sent(
    owner: str, repo: str, token: str, comment_id: Optional[int], body: str, report_type: str
) -> None:
    """pending → sent. 실패하면 다음 실행에서 중복 발송되므로 몇 차례 재시도한다."""
    for attempt in range(1, _MARK_ATTEMPTS + 1):
        try:
            if comment_id is None:
                raise ValueError("댓글 ID를 알 수 없음")
            update_comment(owner, repo, token, comment_id, f"{body}\n\n{_tag(report_type, 'sent')}")
            return
        except Exception as e:
            error = e
            if comment_id is None:
                break
            if attempt < _MARK_ATTEMPTS:
                time.sleep(attempt)
    print(
        f"[ERROR] '{report_type}' 이메일은 발송됐으나 발송 완료 표시에 실패했습니다. "
        f"다음 실행에서 중복 발송될 수 있습니다: {error}"
    )


def _send(email_body: str, report_type: str, trend_days: int) -> bool:
    try:
        subject = get_subject_for_report(email_body, report_type, trend_days)
        return bool(send_email_report(subject, email_body, report_type=report_type))
    except Exception as e:
        print(f"[ERROR] '{report_type}' 이메일 발송 중 예외 발생: {e}")
        return False


def publish_report(
    owner: str,
    repo: str,
    token: str,
    issue_no: int,
    github_body: str,
    email_body: str,
    report_type: str,
    trend_days: int = 3,
) -> bool:
    """리포트를 이슈 댓글로 게시하고 이메일을 보낸다. 이메일 발송 성공 여부를 반환한다."""
    body = github_body.rstrip()
    if len(body) > COMMENT_LIMIT - 100:
        # 기사 전체 목록 때문에 한도를 넘으면, 주요 기사만 담은 이메일용 본문을 게시한다.
        body = f"{email_body.rstrip()}\n\n> ℹ️ 전체 기사 목록은 GitHub 댓글 길이 한도를 넘어 생략했습니다."
        body = fit_comment(body)
    if not is_email_enabled(report_type):
        create_comment(owner, repo, token, issue_no, body)
        debug_log(f"'{report_type}' 이메일 발송이 비활성화 상태라 댓글만 게시했습니다.")
        return False

    comment = create_comment(
        owner, repo, token, issue_no, f"{body}\n\n{_tag(report_type, 'pending')}"
    )
    debug_log(f"Issue #{issue_no} '{report_type}' 리포트 댓글 업로드 완료")
    if not _send(email_body, report_type, trend_days):
        debug_log(f"'{report_type}' 이메일 미발송 — 다음 실행에서 재시도합니다.")
        return False
    _mark_sent(owner, repo, token, (comment or {}).get("id"), body, report_type)
    return True


def retry_unsent_report(
    owner: str,
    repo: str,
    token: str,
    comments: List[dict],
    report_type: str,
    issue_url: Optional[str] = None,
    trend_days: int = 3,
) -> bool:
    """게시됐지만 이메일이 나가지 않은 리포트가 있으면 이메일만 다시 보낸다."""
    if not is_email_enabled(report_type):
        return False

    pending = _tag(report_type, "pending")
    sent_any = False
    for comment in comments or []:
        text = (comment.get("body") or "").rstrip()
        # 인용 답글 등 본문 중간에 태그가 섞인 경우를 피하려고 맨 끝만 본다.
        if not text.endswith(pending) or not _is_trusted_author(comment):
            continue
        body = text[: -len(pending)].rstrip()
        debug_log(f"'{report_type}' 이메일 미발송 댓글 발견 — 이메일을 재발송합니다.")
        if _send(to_email_markdown(body, issue_url), report_type, trend_days):
            _mark_sent(owner, repo, token, comment.get("id"), body, report_type)
            sent_any = True
    return sent_any
