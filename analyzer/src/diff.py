"""기존 레코드와 추출 레코드의 필드 단위 변경(diff)을 계산한다."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List

from . import csv_store as cs

# 변경 비교에서 제외하는 컬럼:
#   - No / System ID : 식별자 (변경 대상 아님)
#   - Last Update / 히스토리 : 메타/자동 갱신 컬럼
_IGNORE_FOR_DIFF = {
    cs.COL_NO,
    cs.COL_SYSTEM_ID,
    cs.COL_LAST_UPDATE,
    cs.COL_HISTORY,
}


@dataclass
class FieldChange:
    column: str
    before: str
    after: str


def _norm(v: str) -> str:
    return (v or "").strip()


# 소송을 특정하는 값. 한번 채워지면 바뀔 일이 거의 없는데, 추출 때마다 표기가 달라져
# 올바른 값을 덮어쓰므로 비어 있을 때만 채운다.
_FILL_ONLY = {
    cs.COL_TITLE, cs.COL_DOCKET, cs.COL_FILED, cs.COL_PLAINTIFF, cs.COL_DEFENDANT, cs.COL_COURT, cs.COL_COUNTRY,
}
_PLACEHOLDERS = {"", "-", "unknown", "n/a", "none", "null", "미확인", "미상", "불명", "없음"}


def _is_placeholder(col: str, value: str) -> bool:
    v = value.lower()
    return v in _PLACEHOLDERS or (col == cs.COL_AMOUNT and v == "0") or (
        col in (cs.COL_TITLE, cs.COL_PLAINTIFF) and "미확인 원고" in v
    )


def _amount(value: str) -> str:
    return re.sub(r"[\s,$]", "", value)


def _corrects_filed_date(existing: Dict[str, str], before: str, after: str) -> bool:
    """제기일 자리에 최근 활동일이 들어간 경우가 많아, 소송번호 연도와 맞는 더 이른 날짜만 정정으로 본다."""
    if not all(re.fullmatch(r"\d{4}-\d{2}-\d{2}", v) for v in (before, after)) or after >= before:
        return False
    docket = cs.federal_docket(existing.get(cs.COL_DOCKET, ""))
    return bool(docket) and docket.split(":")[1][:2] == after[2:4]


def _should_update(existing: Dict[str, str], col: str, before: str, after: str) -> bool:
    if after == before or _is_placeholder(col, after):
        return False
    if _is_placeholder(col, before):
        return True
    if col == cs.COL_FILED:
        return _corrects_filed_date(existing, before, after)
    if col in _FILL_ONLY:
        return False
    if col == cs.COL_AMOUNT:
        return bool(re.search(r"\d", after)) and _amount(after) != _amount(before)
    if col == cs.COL_STATUS:
        # "종결 (2026-05-19)" → "종결" 처럼 정보가 줄거나, 진행된 사건이 "소 제기됨"으로 돌아가는 변경은 무시한다.
        return not before.startswith(after) and not (after == "소 제기됨" and before != "준비중")
    return True


def compute_changes(existing: Dict[str, str], extracted: Dict[str, str]) -> List[FieldChange]:
    """변경된 필드 목록을 반환한다.

    추출 레코드에 값이 비어있는 컬럼은 '정보 없음'으로 보고 덮어쓰지 않는다
    (센싱 누락으로 기존 정보를 지우는 사고 방지).
    """
    changes: List[FieldChange] = []
    for col in cs.COLUMNS:
        if col in _IGNORE_FOR_DIFF:
            continue
        after = _norm(extracted.get(col, ""))
        before = _norm(existing.get(col, ""))
        if _should_update(existing, col, before, after):
            changes.append(FieldChange(column=col, before=before, after=after))
    return changes


def history_line(stamp: str, changes: List[FieldChange]) -> str:
    """히스토리 컬럼에 누적할 한 줄을 만든다.

    예) "[2026-06-24 15:30] 진행현황: 소 제기됨 → 진행중; 진행결과:  → 약식판결 기각"
    """
    parts = [f"{c.column}: {c.before or '∅'} → {c.after}" for c in changes]
    return f"[{stamp}] " + "; ".join(parts)
