import os
import re

from datetime import datetime, timezone
from dateutil import parser as dtparser

def debug_log(msg: str):
    """
    DEBUG 환경 변수가 '1'일 때만 메세지를 출력합니다.
    """
    if os.environ.get("DEBUG") == "1":
        print(f"[DEBUG] {msg}")

def log_warning(msg: str) -> None:
    """
    항상 출력하는 경고. GitHub Actions 에서는 실행 결과 화면에 경고로 표시된다.
    (debug_log 는 DEBUG=1 일 때만 보여, 삼켜진 오류를 알아챌 수 없었다.)
    """
    if os.environ.get("GITHUB_ACTIONS") == "true":
        text = str(msg).replace("%", "%25").replace("\r", "").replace("\n", "%0A")
        print(f"::warning::{text}", flush=True)
    else:
        print(f"[WARNING] {msg}", flush=True)

def env_int(name: str, default: int) -> int:
    """정수 환경 변수. 미설정·빈 문자열(Actions Variable 미등록)·잘못된 값이면 기본값."""
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        log_warning(f"{name}={raw!r} 은(는) 숫자가 아니어서 기본값 {default} 을(를) 사용합니다.")
        return default

def write_step_summary(markdown: str) -> None:
    """GitHub Actions 실행 결과 화면(Summary)에 표시한다. 로컬에서는 아무것도 하지 않는다."""
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(markdown.rstrip() + "\n\n")
    except OSError as e:
        log_warning(f"실행 요약을 기록하지 못했습니다: {e}")

def slugify_case_name(name: str) -> str:
    """
    Case name을 URL에 적합한 slug 형태로 변환합니다.
    """
    name = (name or "").lower()
    name = name.replace("v.", "v")
    name = re.sub(r"[^a-z0-9\s-]", "", name)
    name = re.sub(r"\s+", "-", name)
    name = re.sub(r"-+", "-", name)
    return name.strip("-")

def parse_dt(s: str | None) -> datetime | None:
    """문자열 날짜를 datetime으로 파싱하며, 타임존이 없는 경우 UTC를 강제합니다."""
    if not s:
        return None
    try:
        dt = dtparser.parse(s)
        if not dt.tzinfo:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None
