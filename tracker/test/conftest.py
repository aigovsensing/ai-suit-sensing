import pytest

from src import courtlistener, retry


@pytest.fixture(autouse=True)
def _no_real_waiting(monkeypatch):
    """재시도 대기 없이 실행하고, 테스트끼리 연속 실패 횟수를 공유하지 않게 한다."""
    monkeypatch.setattr(retry.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(courtlistener, "_consecutive_failures", 0)
