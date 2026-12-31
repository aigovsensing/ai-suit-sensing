"""두 레코드가 같은 소송인지 판단하는 규칙. 매칭(matcher)과 PR 검증(pr_review)이 함께 쓴다.

도켓번호는 법원마다 따로 매겨지므로 번호가 같아도 다른 사건일 수 있고, 사건명은 피고가
같으면 원고가 달라도 비슷하게 나온다. 둘 중 하나만 보면 다른 소송을 덮어쓰게 된다.
"""
from __future__ import annotations

import re
from typing import Dict, Optional, Set

from . import csv_store as cs

try:
    from rapidfuzz import fuzz  # type: ignore

    _HAS_RAPIDFUZZ = True
except Exception:  # pragma: no cover - 폴백
    _HAS_RAPIDFUZZ = False


def ratio(a: str, b: str) -> float:
    """0~100 유사도. rapidfuzz 없으면 difflib 폴백."""
    a, b = (a or "").strip().lower(), (b or "").strip().lower()
    if not a or not b:
        return 0.0
    if _HAS_RAPIDFUZZ:
        return float(fuzz.token_sort_ratio(a, b))
    import difflib

    return difflib.SequenceMatcher(None, a, b).ratio() * 100.0


_NOISE = {
    "the", "and", "of", "et", "al", "inc", "llc", "ltd", "corp", "corporation", "co", "company", "pbc", "lp",
    "in", "re", "v", "vs", "a", "an", "dba", "미확인", "원고", "등", "외", "unknown",
}
_CAPTION_RE = re.compile(r"^\s*(.+?)\s+v(?:s)?\.?\s+(.+?)\s*$", re.IGNORECASE)


def _tokens(text: str) -> Set[str]:
    return set(re.findall(r"[^\W_]+", (text or "").lower())) - _NOISE


def _party_similar(a: str, b: str) -> bool:
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return ta == tb
    # "Doe 2" 와 "Doe 5" 는 다른 원고다.
    if {t for t in ta if t.isdigit()} != {t for t in tb if t.isdigit()}:
        return False
    return ta <= tb or tb <= ta or ratio(" ".join(sorted(ta)), " ".join(sorted(tb))) >= 80


def titles_similar(a: str, b: str, threshold: float = 88.0) -> bool:
    """사건명 전체가 비슷하고, 원고와 피고도 각각 비슷한지 본다."""
    if ratio(a, b) < threshold:
        return False
    ca, cb = _CAPTION_RE.match(a or ""), _CAPTION_RE.match(b or "")
    if ca and cb:
        return _party_similar(ca[1], cb[1]) and _party_similar(ca[2], cb[2])
    return True


_STATES = (
    "alabama alaska arizona arkansas california colorado connecticut delaware florida georgia hawaii idaho "
    "illinois indiana iowa kansas kentucky louisiana maine maryland massachusetts michigan minnesota mississippi "
    "missouri montana nebraska nevada ohio oklahoma oregon pennsylvania tennessee texas utah vermont virginia "
    "washington wisconsin wyoming"
).split()
_STATE_ALIASES = {
    "new york": "new york", "new jersey": "new jersey", "new mexico": "new mexico", "new hampshire": "new hampshire",
    "north carolina": "north carolina", "south carolina": "south carolina", "north dakota": "north dakota",
    "south dakota": "south dakota", "rhode island": "rhode island", "west virginia": "west virginia",
    "district of columbia": "dc", "d.d.c": "dc", "s.d.n.y": "new york", "e.d.n.y": "new york",
    "cal.": "california", "캘리포니아": "california", "뉴욕": "new york", "텍사스": "texas", "델라웨어": "delaware",
    "매사추세츠": "massachusetts", "워싱턴": "washington", "일리노이": "illinois", "펜실베이니아": "pennsylvania",
    "플로리다": "florida", "뉴저지": "new jersey", "버지니아": "virginia", "컬럼비아": "dc",
}
_DIRECTIONS = (
    ("n", r"\bn\.\s?d\.|\bnorthern\b|북부"), ("s", r"\bs\.\s?d\.|\bsouthern\b|남부"),
    ("e", r"\be\.\s?d\.|\beastern\b|동부"), ("w", r"\bw\.\s?d\.|\bwestern\b|서부"),
    ("c", r"\bc\.\s?d\.|\bcentral\b|중부"), ("m", r"\bm\.\s?d\.|\bmiddle\b"),
)


def court_key(court: str) -> Optional[str]:
    """미국 연방지방법원 표기를 'n:california' 형태로 바꾼다. 알 수 없으면 None."""
    text = (court or "").lower()
    state = next((v for k, v in _STATE_ALIASES.items() if k in text), None)
    state = state or next((s for s in _STATES if re.search(rf"\b{s}\b", text)), None)
    if not state:
        return None
    return f"{next((d for d, p in _DIRECTIONS if re.search(p, text)), '')}:{state}"


def _courts_differ(a: str, b: str) -> bool:
    ka, kb = court_key(a), court_key(b)
    if not ka or not kb:
        return False  # 표기를 해석할 수 없으면 다르다고 단정하지 않는다.
    (da, sa), (db, sb) = ka.split(":"), kb.split(":")
    return sa != sb or bool(da and db and da != db)


def _parties(rec: Dict[str, str]) -> Set[str]:
    return _tokens(" ".join(rec.get(c, "") or "" for c in (cs.COL_TITLE, cs.COL_PLAINTIFF, cs.COL_DEFENDANT)))


def same_docket_case(a: Dict[str, str], b: Dict[str, str]) -> bool:
    """도켓번호가 같은 두 레코드가 같은 사건인가. 법원이 다르고 당사자도 전혀 겹치지 않으면 다른 사건이다."""
    return not _courts_differ(a.get(cs.COL_COURT, ""), b.get(cs.COL_COURT, "")) or bool(_parties(a) & _parties(b))


def dockets_conflict(a: str, b: str) -> bool:
    """둘 다 연방 도켓번호인데 서로 다르면 True. 분원 번호만 바뀐 재배정(3:→4:)은 같은 사건으로 본다."""
    da, db = cs.federal_docket(a), cs.federal_docket(b)
    return bool(da and db and da.split(":", 1)[1] != db.split(":", 1)[1])
