from __future__ import annotations
"""일시적인 네트워크 오류(연결 실패·타임아웃·429·5xx)를 짧게 재시도한다."""
import time
from typing import Callable

import requests

RETRY_STATUS = (429, 500, 502, 503, 504)
MAX_DELAY = 30  # 이보다 오래 기다리라는 응답(Retry-After)은 재시도하지 않는다


def _retry_after(response) -> float | None:
    try:
        return float(response.headers.get("Retry-After"))
    except (TypeError, ValueError):
        return None


def send_with_retry(
    send: Callable[[], requests.Response],
    attempts: int = 3,
    idempotent: bool = True,
    sleep: Callable[[float], None] | None = None,
) -> requests.Response:
    """
    요청을 보내고 응답을 반환한다. 마지막 시도의 응답/예외는 그대로 호출자에게 전달한다.

    idempotent=False(댓글 등록 등)이면 서버가 처리하지 않은 것이 확실한 경우(연결 실패, 429)만
    재시도한다. 타임아웃이나 5xx 는 이미 처리됐을 수 있어 재시도하면 중복 등록된다.
    """
    sleep = sleep or time.sleep
    errors = (requests.ConnectionError, requests.Timeout) if idempotent else (requests.ConnectTimeout,)
    statuses = RETRY_STATUS if idempotent else (429,)
    for attempt in range(1, attempts + 1):
        delay = float(2 ** attempt)
        try:
            response = send()
        except errors:
            if attempt >= attempts:
                raise
        else:
            if response.status_code not in statuses or attempt >= attempts:
                return response
            delay = _retry_after(response) or delay
            if delay > MAX_DELAY:
                return response
        sleep(delay)
    raise AssertionError("unreachable")
