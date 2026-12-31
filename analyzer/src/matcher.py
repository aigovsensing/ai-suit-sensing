"""추출된 소송 레코드를 정본 CSV 와 대조하여 분류한다.

분류 결과:
  - NEW       : 기존 CSV 에 없는 신규 소송
  - UPDATE    : 기존 레코드가 있고 변경된 필드가 있음
  - UNCHANGED : 기존 레코드와 동일 (제안에서 제외)

식별 우선순위:
  1) 도켓번호(소송번호*) 일치 + 같은 사건  → confidence 0.97
  2) System ID 일치                        → confidence 0.95
  3) 사건명 퍼지 매칭(임계값 이상)          → confidence = score/100
     단, 양쪽 도켓번호가 서로 다르면 다른 소송이므로 제외한다.

같은 소송이 여러 이슈에서 추출되면 하나로 합친 뒤 비교한다(먼저 나온 값 우선).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from . import csv_store as cs
from . import diff as diffmod
from .identity import dockets_conflict, ratio, same_docket_case, titles_similar


@dataclass
class MatchResult:
    type: str  # NEW | UPDATE | UNCHANGED
    extracted: Dict[str, str]
    confidence: float
    matched: Optional[Dict[str, str]] = None  # 매칭된 기존 레코드 (UPDATE/UNCHANGED)
    field_changes: Optional[List[diffmod.FieldChange]] = None
    match_key: str = ""


class AmbiguousMatch(Exception):
    """소송번호 없이 사건명만으로는 어느 소송인지 정할 수 없다."""


def _find(
    ex: Dict[str, str], records: List[Dict[str, str]], fuzzy_threshold: float
) -> Tuple[Optional[Dict[str, str]], float]:
    docket = cs.normalize_docket(ex.get(cs.COL_DOCKET, ""))
    if docket:
        same = [
            r for r in records
            if cs.normalize_docket(r.get(cs.COL_DOCKET, "")) == docket and same_docket_case(r, ex)
        ]
        if same:
            return same[-1], 0.97

    sid = (ex.get(cs.COL_SYSTEM_ID, "") or "").strip()
    if sid:
        for r in records:
            if (r.get(cs.COL_SYSTEM_ID, "") or "").strip() == sid:
                return r, 0.95

    title = ex.get(cs.COL_TITLE, "")
    scored = []
    for r in records:
        other = r.get(cs.COL_TITLE, "")
        same_number = docket and cs.normalize_docket(r.get(cs.COL_DOCKET, "")) == docket
        if same_number or dockets_conflict(docket, r.get(cs.COL_DOCKET, "")):
            continue  # 번호가 같은데 여기까지 왔다면 다른 법원의 사건이다.
        if titles_similar(title, other, fuzzy_threshold):
            scored.append((ratio(title, other), r))
    if not scored:
        return None, 0.0
    best_score, best = max(scored, key=lambda x: x[0])
    if not docket and any(
        score == best_score and dockets_conflict(best.get(cs.COL_DOCKET, ""), r.get(cs.COL_DOCKET, ""))
        for score, r in scored
    ):
        raise AmbiguousMatch(title)
    return best, best_score / 100.0


def _merge(target: Dict[str, str], extra: Dict[str, str]) -> None:
    for col, value in extra.items():
        if (value or "").strip() and not (target.get(col, "") or "").strip():
            target[col] = value


def classify(
    extracted_cases: List[Dict[str, str]],
    base: cs.CanonicalCsv,
    fuzzy_threshold: float = 88.0,
) -> List[MatchResult]:
    """추출 레코드 목록을 분류한다."""
    results: List[MatchResult] = []
    by_target: Dict[int, MatchResult] = {}
    new_records: List[Dict[str, str]] = []

    # 소송번호가 있는 레코드를 먼저 처리해야, 번호 없는 같은 사건이 그쪽으로 합쳐진다.
    ordered = sorted(extracted_cases, key=lambda r: not cs.normalize_docket(r.get(cs.COL_DOCKET, "")))
    for original in ordered:
        ex = dict(original)
        try:
            matched, confidence = _find(ex, base.records, fuzzy_threshold)
            pending = None if matched is not None else _find(ex, new_records, fuzzy_threshold)[0]
        except AmbiguousMatch as exc:
            print(f"[!] 같은 이름의 소송이 여러 건이라 건너뜁니다(소송번호 없음): {exc}")
            continue

        if pending is not None:
            _merge(pending, ex)
            continue
        if matched is None:
            new_records.append(ex)
            key = (
                cs.normalize_docket(ex.get(cs.COL_DOCKET, ""))
                or (ex.get(cs.COL_SYSTEM_ID, "") or "").strip()
                or ex.get(cs.COL_TITLE, "")
            )
            results.append(MatchResult(type="NEW", extracted=ex, confidence=0.9, match_key=key))
            continue

        previous = by_target.get(id(matched))
        if previous is not None:
            _merge(previous.extracted, ex)
            previous.confidence = min(previous.confidence, confidence)
            continue
        key = cs.normalize_docket(matched.get(cs.COL_DOCKET, "")) or matched.get(cs.COL_TITLE, "")
        result = MatchResult("UNCHANGED", ex, confidence, matched=matched, match_key=key)
        by_target[id(matched)] = result
        results.append(result)

    for result in by_target.values():
        changes = diffmod.compute_changes(result.matched, result.extracted)
        if changes:
            result.type, result.field_changes = "UPDATE", changes
    return results
