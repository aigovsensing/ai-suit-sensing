"""이슈 텍스트에서 구조화된 소송 레코드를 추출한다.

전략:
  1) Gemini LLM 으로 23개 컬럼 스키마에 맞춰 JSON 배열을 추출 (llm.enabled=true)
  2) JSON 스키마 + 도켓번호 정규식으로 검증 → 환각 차단
  3) 검증 실패/저신뢰 레코드는 confidence 를 낮춰 반드시 사람 검토로 보냄

LLM 키가 없거나 비활성화면 빈 목록을 반환하고, 호출부는 fixture 기반 테스트로 대체한다.
"""
from __future__ import annotations

import json
import os
import re
import time
from typing import Dict, List

from . import csv_store as cs

# 무료 티어 폴백 체인: 품질 우선(최신 3.x) → 안정성(무료 쿼터가 큰 2.5) 순으로 내려간다.
# tracker/src/gemini.py 와 동일한 계약(GEMINI_MODEL / GEMINI_MODEL_FALLBACKS)을 따른다.
DEFAULT_FALLBACK_CHAIN = [
    "gemini-3.5-flash-lite",
    "gemini-flash-latest",
    "gemini-3.5-flash",
    "gemini-3.1-flash-lite",
    "gemini-2.5-flash",
]

# Google은 신규 사용자에 대한 2.5 Flash Lite 제공을 종료했다. 저장소 Variable에
# 예전 값이 남아 있어도 404를 반복하지 않도록 현재 대체 모델로 투명하게 치환한다.
RETIRED_MODEL_REPLACEMENTS = {
    "gemini-2.5-flash-lite": "gemini-3.5-flash-lite",
    "models/gemini-2.5-flash-lite": "gemini-3.5-flash-lite",
}


def _supported_model(name: str) -> str:
    return RETIRED_MODEL_REPLACEMENTS.get(name.strip(), name.strip())


def _fallback_models(primary: str) -> List[str]:
    """1차 모델 뒤에 폴백 체인을 붙여 중복 없이 순서를 보존한다."""
    raw = os.environ.get("GEMINI_MODEL_FALLBACKS", "")
    fallbacks = [m.strip() for m in raw.split(",") if m.strip()] or DEFAULT_FALLBACK_CHAIN
    ordered: List[str] = []
    for configured_name in [primary, *fallbacks]:
        name = _supported_model(configured_name)
        if name not in ordered:
            ordered.append(name)
    return ordered

_COUNTRY_ALIASES = {"us": "미국", "usa": "미국", "u.s": "미국", "u.s.a": "미국", "united states": "미국"}


class ExtractionError(RuntimeError):
    """추출에 실패했다. '소송이 없음'(빈 배열)과 구분해야 실패한 날을 알 수 있다."""


class QuotaExhausted(ExtractionError):
    """모든 API 키의 쿼터가 소진됐다. 다음 호출도 실패하므로 더 시도하지 않는다."""

# LLM 에 건네는 추출 스키마(허용 키 = 정본 컬럼의 부분집합)
EXTRACT_KEYS = [
    cs.COL_STATUS,
    cs.COL_TITLE,
    cs.COL_DOCKET,
    cs.COL_FILED,
    cs.COL_PLAINTIFF,
    cs.COL_DEFENDANT,
    cs.COL_TARGET_DATA,
    cs.COL_TARGET_PRODUCT,
    cs.COL_REASON,
    cs.COL_COURT,
    cs.COL_COUNTRY,
    cs.COL_AMOUNT,
    cs.COL_SUMMARY,
    cs.COL_TRACKER,
    cs.COL_RESULT,
    cs.COL_PLAINTIFF_LAWYER,
    cs.COL_DEFENDANT_LAWYER,
]

_PROMPT = """너는 AI 학습데이터 관련 소송 정보를 정리하는 분석가다.
아래 GitHub 이슈 텍스트(자동 센싱 리포트)에서 **개별 소송 사건**을 추출해
JSON 배열로만 출력하라. 다른 설명은 절대 출력하지 마라.

각 원소는 아래 키만 사용한다(모르는 값은 빈 문자열 ""):
{keys}

규칙:
- "소송번호*"는 미국 연방 도켓번호 형식(예: 5:26-cv-06206)으로만 채운다. 불확실하면 "".
- "소송제목 (원고 v. 피고)*"는 "원고 v. 피고" 형태로 정리한다. 원고가 원문에 없어서 사건명이 "v. 피고"처럼 시작하면 "미확인 원고 v. 피고"로 정리하고 "원고" 값은 빈 문자열로 둔다.
- 같은 소송이 여러 번 언급되면 하나로 합친다.
- "소송제기일*"은 원문에 소송 제기일(Date Filed, 접수일)로 적힌 날짜만 쓴다. "최근 도켓 업데이트" 같은 활동일은 제기일이 아니므로 쓰지 말고 ""로 둔다.
- 근거가 약하거나 추정인 값은 비워 둔다(환각 금지).

이슈 텍스트:
\"\"\"
{text}
\"\"\"
"""


UNKNOWN_PLAINTIFF_LABEL = "미확인 원고"
# "v. Oz" / "vs. Oz" 처럼 원고 표기가 빠진 사건명
_LEADING_V_RE = re.compile(r"^\s*v(?:s)?\.?\s+(.+?)\s*$", re.IGNORECASE)
# "원고 v. 피고" 형태의 사건명
_CAPTION_RE = re.compile(r"^\s*(.+?)\s+v(?:s)?\.?\s+(.+?)\s*$", re.IGNORECASE)
# 원고 자리에 실제 이름 대신 들어가는 자리표시자
_PLACEHOLDER_PLAINTIFF_MARKERS = ("미확인", "미상", "unknown", "unspecified", "unnamed")


def _normalize_caption(out: Dict[str, str]) -> None:
    """원고가 빠진 사건명을 정본 관행("미확인 원고 v. 피고")에 맞게 정리한다.

    수집 원문의 사건명이 "v. Oz"처럼 원고 쪽이 비어 오는 경우가 있다(예:
    CourtListener docket 75535596, 4:26-cv-16227). 이때 사건명을 그대로 두면
    "원고 v. 피고" 형식이 깨지므로, 정본 CSV의 기존 관행대로 "미확인 원고 v. 피고"로
    정리한다. 원고 이름을 지어내지는 않는다(빈 값 유지).
    """
    title = out.get(cs.COL_TITLE, "").strip()
    plaintiff = out.get(cs.COL_PLAINTIFF, "").strip()
    defendant = out.get(cs.COL_DEFENDANT, "").strip()

    leading = _LEADING_V_RE.match(title)
    if leading:
        defendant = defendant or leading.group(1).strip()
        title = f"{UNKNOWN_PLAINTIFF_LABEL} v. {leading.group(1).strip()}"
    elif title:
        caption = _CAPTION_RE.match(title)
        if caption:
            left = caption.group(1).strip()
            if not defendant:
                defendant = caption.group(2).strip()
            if not plaintiff and not any(m in left.lower() for m in _PLACEHOLDER_PLAINTIFF_MARKERS):
                plaintiff = left
    elif defendant:
        # 사건명이 비었으면 당사자 값으로 "원고 v. 피고"를 만든다.
        title = f"{plaintiff or UNKNOWN_PLAINTIFF_LABEL} v. {defendant}"

    out[cs.COL_TITLE] = title
    out[cs.COL_DEFENDANT] = defendant
    if plaintiff:
        out[cs.COL_PLAINTIFF] = plaintiff


def _validate(rec: Dict[str, str]) -> Dict[str, str]:
    """레코드를 정본 컬럼 키로 정규화하고 도켓번호를 검증한다."""
    out = cs.empty_record()
    for k, v in rec.items():
        if k in cs.COLUMNS:
            out[k] = ("" if v is None else str(v)).strip()
    # 도켓번호 형식 검증: 패턴 불일치면 비움
    out[cs.COL_DOCKET] = cs.federal_docket(out.get(cs.COL_DOCKET, ""))
    out[cs.COL_COUNTRY] = _COUNTRY_ALIASES.get(out[cs.COL_COUNTRY].lower().strip("."), out[cs.COL_COUNTRY])
    if out[cs.COL_DOCKET] and not out[cs.COL_COUNTRY]:
        out[cs.COL_COUNTRY] = "미국"  # 연방 도켓번호가 있으면 미국 소송이다.
    _normalize_caption(out)
    return out


def _parse_json_array(text: str) -> List[Dict]:
    """LLM 응답에서 JSON 배열을 파싱한다(코드펜스 제거). 배열이 아니거나 잘렸으면 ValueError."""
    t = text.strip()
    t = re.sub(r"^```(?:json)?", "", t).strip()
    t = re.sub(r"```$", "", t).strip()
    start, end = t.find("["), t.rfind("]")
    if start == -1 or end == -1:
        raise ValueError("응답에 JSON 배열이 없습니다")
    return json.loads(t[start : end + 1])


# 무료 티어 분당 5회(RPM) 제한 대비: 호출 간 최소 간격 + 429 지수 백오프.
# 같은 키를 tracker(매시간 센싱)와 공유하므로 여유 있게 잡는다.
_MIN_CALL_INTERVAL_SEC = 15.0
_RETRY_DELAYS_SEC = [60, 120, 240]
_last_call_at = 0.0


def _is_rate_limit_error(exc: Exception) -> bool:
    name = type(exc).__name__
    msg = str(exc)
    if _is_permanent_billing_error(exc):
        return False
    return name == "ResourceExhausted" or "429" in msg or "quota" in msg.lower()


def _is_permanent_billing_error(exc: Exception) -> bool:
    """결제 조치 없이는 모델을 바꿔도 회복되지 않는 오류인지 판별한다."""
    msg = str(exc).lower()
    permanent_billing_terms = (
        "prepayment credits are depleted",
        "billing account",
        "payment required",
        "billing-enabled project",
    )
    return any(term in msg for term in permanent_billing_terms)


def _generate_throttled(gm, prompt: str):
    """호출 간격을 지키며 생성 요청. 429 는 백오프 후 재시도, 그래도 실패하면 raise."""
    global _last_call_at
    for i, delay_on_fail in enumerate([*_RETRY_DELAYS_SEC, None]):
        wait = _MIN_CALL_INTERVAL_SEC - (time.monotonic() - _last_call_at)
        if wait > 0:
            time.sleep(wait)
        try:
            _last_call_at = time.monotonic()
            return gm.generate_content(prompt)
        except Exception as e:  # noqa: BLE001
            if not _is_rate_limit_error(e) or delay_on_fail is None:
                raise
            print(f"[!] Gemini 429(쿼터 초과) — {delay_on_fail}초 후 재시도 ({i + 1}/{len(_RETRY_DELAYS_SEC)})")
            time.sleep(delay_on_fail)


def get_gemini_api_keys() -> List[str]:
    """환경변수에서 GEMINI_API_KEY로 시작하는 모든 키를 이름 오름차순으로 정렬하여 반환한다."""
    keys = []
    for k, v in os.environ.items():
        if k.startswith("GEMINI_API_KEY") and v.strip():
            keys.append((k, v.strip()))
    keys.sort(key=lambda x: x[0])
    return [v for k, v in keys]


def extract_with_llm(text: str, model: str = "gemini-flash-latest") -> List[Dict[str, str]]:
    """Gemini 로 소송 레코드를 추출한다. 결과를 얻지 못하면 ExtractionError.

    같은 키를 tracker(매시간 센싱)와 공유하므로 호출 간 최소 간격을 지키고 429 는
    긴 지수 백오프로 재시도한다(_generate_throttled). 한 모델의 재시도가 모두
    소진되거나 API 키 자체의 쿼터가 소진되면 다음 API 키 및 다음 모델로 넘어간다.
    """
    api_keys = get_gemini_api_keys()
    if not api_keys:
        raise ExtractionError("GEMINI_API_KEY 가 설정되지 않았습니다")
    try:
        import google.generativeai as genai  # type: ignore
    except Exception as exc:
        raise ExtractionError(f"google-generativeai 를 불러올 수 없습니다: {exc}") from exc

    prompt = _PROMPT.format(keys="\n".join(f'- "{k}"' for k in EXTRACT_KEYS), text=text)

    # 환경변수 GEMINI_MODEL 이 있으면 호출부가 넘긴 model 보다 우선한다.
    primary = os.environ.get("GEMINI_MODEL") or model

    exhausted_keys = 0
    for api_key in api_keys:
        genai.configure(api_key=api_key)
        for current_model in _fallback_models(primary):
            try:
                gm = genai.GenerativeModel(current_model)
                resp = _generate_throttled(gm, prompt)
                raw = _parse_json_array(getattr(resp, "text", "") or "")
                return [_validate(r) for r in raw if isinstance(r, dict)]
            except Exception as exc:  # noqa: BLE001 - 폴백 판단용
                msg = str(exc).lower()
                if _is_permanent_billing_error(exc) or "429" in msg or "quota" in msg:
                    print(f"[!] API Key 쿼터 소진 또는 결제 오류. 다음 API Key로 전환합니다.")
                    exhausted_keys += 1
                    break  # 현재 Key 포기, 다음 Key 시도 (모델 루프 탈출)
                # 503, 잘린 응답 등 → 동일 Key의 다음 모델로 폴백
                print(f"[!] {current_model} 추출 실패({type(exc).__name__}). 다음 모델로 전환합니다.")
                continue
    if exhausted_keys == len(api_keys):
        raise QuotaExhausted("모든 API 키의 쿼터가 소진됐습니다")
    raise ExtractionError("모든 모델에서 추출에 실패했습니다")


def extract(text: str, *, llm_enabled: bool = True, model: str = "gemini-flash-latest") -> List[Dict[str, str]]:
    """이슈 텍스트 → 검증된 소송 레코드 목록."""
    return extract_with_llm(text, model=model) if llm_enabled else []
