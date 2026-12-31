from __future__ import annotations
"""
운영 점검: 메일·데이터 수집에 필요한 외부 연결과 설정을 한 번에 확인한다(health-check.yml).

메일을 보내거나 이슈·데이터를 바꾸지 않는다. 필수 항목이 실패하면 종료 코드 1을 반환하고,
workflow-alert.yml 이 Slack 으로 알린다. 공개 로그이므로 이메일 주소 등은 출력하지 않는다.
"""
import os
import smtplib
import sys
import time
from typing import Callable, List, Tuple

import requests

from .email_sender import _mask_secret, _resolve_receivers, is_email_enabled, load_email_config
from .utils import write_step_summary

OK, FAIL, SKIP, WARN = "✅ 정상", "❌ 실패", "➖ 사용 안 함", "⚠️ 주의"
REPORT_TYPES = ("morning", "evening", "consolidated")
Result = Tuple[str, str]


def _enabled_reports() -> List[str]:
    return [t for t in REPORT_TYPES if is_email_enabled(t)]


def check_email_config() -> Result:
    enabled = _enabled_reports()
    if not enabled:
        return SKIP, "이메일 발송이 꺼져 있습니다"
    config, source = load_email_config()
    if not config.get("sender"):
        return FAIL, "발신자(sender)가 없습니다"
    empty = [t for t in enabled if not _resolve_receivers(config, t)]
    if empty:
        return FAIL, f"수신자가 없는 리포트: {', '.join(empty)}"
    counts = ", ".join(f"{t} {len(_resolve_receivers(config, t))}명" for t in enabled)
    if os.environ.get("EMAIL_CONFIG_JSON") and source != "secret":
        return WARN, f"EMAIL_CONFIG_JSON 값이 잘못되어 email.json 을 사용 중 ({counts})"
    return OK, f"{counts} ({'Secret' if source == 'secret' else 'email.json'})"


def check_gmail_login() -> Result:
    if not _enabled_reports():
        return SKIP, "이메일 발송이 꺼져 있습니다"
    password = os.environ.get("GMAIL_APP_PASSWORD")
    if not password:
        return FAIL, "GMAIL_APP_PASSWORD 가 없습니다"
    config, _ = load_email_config()
    with smtplib.SMTP(config.get("smtp_host", "smtp.gmail.com"), config.get("smtp_port", 587), timeout=20) as s:
        s.starttls()
        s.login(config["sender"], password)
    return OK, "로그인 성공(메일은 보내지 않음)"


def check_github() -> Result:
    r = requests.get(
        f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}/issues",
        headers={"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}"},
        params={"labels": os.environ.get("ISSUE_LABEL", "ai-lawsuit-monitor"), "state": "all", "per_page": 1},
        timeout=20,
    )
    r.raise_for_status()
    issues = r.json()
    return (OK, f"최근 이슈: {issues[0]['title']}") if issues else (WARN, "모니터링 이슈가 없습니다")


def check_courtlistener() -> Result:
    from .courtlistener import SEARCH_URL, _headers

    if not os.environ.get("COURTLISTENER_TOKEN"):
        return FAIL, "COURTLISTENER_TOKEN 이 없습니다"
    r = requests.get(SEARCH_URL, headers=_headers(), params={"q": "copyright", "type": "r"}, timeout=30)
    if r.status_code == 429:
        return WARN, "요청 한도 초과(429). 잠시 뒤 자동으로 풀립니다"
    r.raise_for_status()
    return OK, "검색 응답 정상"


def check_news() -> Result:
    from .fetch import parse_feed

    feed = parse_feed("https://news.google.com/rss/search?q=copyright&hl=en-US&gl=US&ceid=US:en")
    return (OK, f"기사 {len(feed.entries)}건") if feed.entries else (FAIL, "기사를 가져오지 못했습니다")


def check_gemini() -> Result:
    if not os.environ.get("GEMINI_API_KEY"):
        return SKIP, "GEMINI_API_KEY 가 없습니다"
    from google import genai

    from .gemini import get_gemini_fallback_models

    client, available, missing = genai.Client(api_key=os.environ["GEMINI_API_KEY"]), [], []
    for model in get_gemini_fallback_models():
        try:
            client.models.get(model=model)
            available.append(model)
        except Exception as e:
            if getattr(e, "code", None) != 404:
                raise
            missing.append(model)
    if not available:
        return FAIL, "사용할 수 있는 모델이 없습니다"
    if missing:
        return WARN, f"없어진 모델: {', '.join(missing)} (사용 가능: {', '.join(available)})"
    return OK, f"모델 {len(available)}개 사용 가능(생성 한도는 확인하지 않음)"


def check_slack() -> Result:
    if not os.environ.get("SLACK_WEBHOOK_URL"):
        return FAIL, "SLACK_WEBHOOK_URL 이 없습니다"
    if os.environ.get("SEND_SLACK_TEST") != "true":
        return OK, "설정됨(전송은 확인하지 않음)"
    from .slack import post_to_slack

    post_to_slack(os.environ["SLACK_WEBHOOK_URL"], "✅ 운영 점검 테스트 메시지입니다.")
    return OK, "테스트 메시지 전송 성공"


CHECKS: List[Tuple[str, Callable[[], Result]]] = [
    ("이메일 설정", check_email_config),
    ("Gmail 로그인", check_gmail_login),
    ("GitHub 이슈", check_github),
    ("CourtListener", check_courtlistener),
    ("Google 뉴스", check_news),
    ("Gemini", check_gemini),
    ("Slack", check_slack),
]


def run_check(check: Callable[[], Result], sleep: Callable[[float], None] = time.sleep) -> Result:
    """일시적인 오류로 잘못 알리지 않도록 예외는 두 번까지 다시 확인한다."""
    for attempt in range(1, 4):
        try:
            return check()
        except Exception as e:
            # 예외 메시지에는 요청 URL·주소가 섞일 수 있어 종류와 상태 코드만 표시한다.
            code = getattr(getattr(e, "response", None), "status_code", None) or getattr(e, "smtp_code", None)
            detail = type(e).__name__ + (f" ({code})" if code else "")
            if attempt == 3 or isinstance(e, smtplib.SMTPAuthenticationError):
                return FAIL, _mask_secret(detail)
        sleep(5 * attempt)
    raise AssertionError("unreachable")


def main() -> int:
    results = [(name, *run_check(check)) for name, check in CHECKS]
    for name, status, detail in results:
        print(f"{status} {name}: {detail}")
    write_step_summary(
        "## 🩺 운영 점검\n\n| 항목 | 상태 | 내용 |\n|---|---|---|\n"
        + "\n".join(f"| {n} | {s} | {d.replace('|', '/')} |" for n, s, d in results)
    )
    return 1 if any(status == FAIL for _, status, _ in results) else 0


if __name__ == "__main__":
    sys.exit(main())
