#!/usr/bin/env python3
"""
generate_reports.py — AI 월간 보고서 정적 사전 생성기 (GitHub Pages 용)

백엔드(FastAPI)의 POST /api/report/generate 는 서버 + Gemini API 키가 필요해
정적 호스팅에서 실행할 수 없다. 대신 **빌드 시점(GitHub Actions)** 에 Gemini 로
월별 보고서를 미리 생성해 정적 JSON 으로 저장하면, 런타임에는 백엔드 없이도
프론트엔드가 해당 파일을 받아 그대로 표시할 수 있다.

출력:
    docs/api/report/<type>/<YYYY-MM>.json   = {"report": "<markdown>"}
    docs/api/report/manifest.json           = 캐시(입력 해시) — 변경분만 재생성

동작:
    - GEMINI_API_KEY 가 없으면 아무것도 하지 않고 정상 종료(exit 0).
      → 키 없는 로컬/포크 빌드에서도 사이트 빌드는 깨지지 않는다.
    - 최신 데이터셋(기본) 기준으로 각 report type 의 "데이터가 있는" 월을
      최신순 REPORT_MAX_MONTHS 개까지 생성한다.
    - 입력(해당 월 레코드) 해시가 이전과 같고 출력 파일이 있으면
      Gemini 호출을 건너뛴다(비용/쿼터 절약).

환경변수:
    GEMINI_API_KEY          (필수) Gemini API 키
    GEMINI_MODEL            1차 모델 (기본 gemini-flash-latest)
    GEMINI_MODEL_FALLBACKS  폴백 모델 CSV
    REPORT_TYPES            기본 "filing_date,last_update"
    REPORT_MAX_MONTHS       타입별 최신 N개월 (기본 24)
    REPORT_DATASET          특정 CSV 파일명(기본: 최신)
    REPORT_TIME_BUDGET      이 시간(초)이 지나면 남은 달은 다음 실행으로 미룬다(0=제한 없음)

주의: 프롬프트/폴백 로직은 dashboard/backend/main.py 의 generate_report 와
      동일해야 한다. 백엔드를 수정하면 이 파일도 함께 갱신할 것.
"""
import argparse
import hashlib
import json
import os
import sys
import time
from collections import Counter

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DASHBOARD_DIR = os.path.dirname(SCRIPT_DIR)
REPO_ROOT = os.path.dirname(DASHBOARD_DIR)
DATA_DIR = os.path.join(DASHBOARD_DIR, "data")

sys.path.insert(0, DASHBOARD_DIR)
import pandas as pd  # noqa: E402
from collector.normalize import defendants  # noqa: E402
from collector.relevance import ai_related  # noqa: E402


# --- backend/main.py 와 동일한 폴백 체인 -----------------------------------
DEFAULT_FALLBACK_CHAIN = [
    "gemini-3.5-flash-lite",
    "gemini-flash-latest",
    "gemini-3.5-flash",
    "gemini-3.1-flash-lite",
    "gemini-2.5-flash",
]
RETIRED_MODEL_REPLACEMENTS = {
    "gemini-2.5-flash-lite": "gemini-3.5-flash-lite",
    "models/gemini-2.5-flash-lite": "gemini-3.5-flash-lite",
}

def _supported_model(name):
    return RETIRED_MODEL_REPLACEMENTS.get(name.strip(), name.strip())


def get_gemini_fallback_models():
    primary = os.environ.get("GEMINI_MODEL", "gemini-flash-latest")
    raw = os.environ.get("GEMINI_MODEL_FALLBACKS", "")
    fallbacks = [m.strip() for m in raw.split(",") if m.strip()] or DEFAULT_FALLBACK_CHAIN
    ordered = []
    for configured_name in [primary, *fallbacks]:
        name = _supported_model(configured_name)
        if name not in ordered:
            ordered.append(name)
    return ordered


def _is_transient_gemini_error(err) -> bool:
    e = str(err).lower()
    return any(
        s in e
        for s in ("429", "resource_exhausted", "500", "502", "503", "504", "unavailable", "internal")
    )


def find_col_in_df(keys, df):
    for k in keys:
        for col in df.columns:
            if k.lower() == col.lower():
                return col
    for k in keys:
        for col in df.columns:
            if k.lower() in col.lower():
                if k == "피고" and "원고" in col:
                    continue
                if k == "원고" and "피고" in col:
                    continue
                return col
    return None


def parse_dates(series):
    """'2026-07-02', '2026.7.2', '20260728_0431' 이 섞인 칸을 날짜로 바꾼다."""
    parts = series.astype(str).str.extract(r"((?:19|20)\d{2})[-./]?\s?(\d{1,2})[-./]?\s?(\d{1,2})")
    parts.columns = ["year", "month", "day"]
    return pd.to_datetime(parts, errors="coerce")


def top_defendants(df, n=5):
    col = find_col_in_df(["피고", "Defendant", "피고*"], df)
    if not col:
        return {}
    counts = Counter(name for value in df[col] for name in defendants(value))
    return dict(counts.most_common(n))


# 보고서에 쓰이지 않는 칸. 빼지 않으면 사건이 많은 달의 입력이 지나치게 길어진다.
_UNUSED_COLUMNS = ("System ID", "히스토리", "변호사", "Tracker", "관련 주소")


def report_rows(filtered_df):
    keep = [c for c in filtered_df.columns
            if not str(c).startswith("Unnamed") and not any(word in str(c) for word in _UNUSED_COLUMNS)]
    rows = filtered_df[keep].copy()
    for col in keep:
        if pd.api.types.is_datetime64_any_dtype(rows[col]):
            rows[col] = rows[col].dt.strftime("%Y-%m-%d")
        else:
            rows[col] = rows[col].astype(str).str.slice(0, 1200)
    return rows


def build_prompt(df, filtered_df, month):
    """backend/main.py generate_report 의 프롬프트를 그대로 구성한다."""
    total_cases_all = len(df)
    top_5_defendants = top_defendants(df)

    date_col_year = find_col_in_df(["소송제기일", "Filing Date"], df)
    if date_col_year:
        yearly_series = parse_dates(df[date_col_year])
        yearly_trend = yearly_series.dt.year.value_counts().sort_index().to_dict()
    else:
        yearly_trend = {}

    case_summary = report_rows(filtered_df).to_json(orient="records", force_ascii=False)

    prompt = f"""
첨부한 데이터는 {month} 기준 AI 데이터 소송 관련 데이터베이스입니다.
이 데이터를 바탕으로 전문적인 'AI 데이터 소송 월간 동향 보고서'를 작성해 주세요.

[제공된 데이터 - {month} 상세: 총 {len(filtered_df)}건. 건수는 반드시 이 숫자를 사용하세요.]
{case_summary}

[전체 데이터베이스 통계 정보]
- 전체 누적 소송 건수: {total_cases_all}
- 누적 피고 순위 Top 5: {top_5_defendants}
- 연도별 소송 증가 추이: {yearly_trend}

보고서에는 다음 항목이 반드시 포함되어야 합니다:

1. Executive Summary:
   - 해당 월({month})의 신규 소송 건수 요약.
   - 가장 핵심적인 법적 트렌드(예: TPM 우회, 저작권 침해, 무단 스크래핑 등) 요약.

2. 신규 소송 현황 분석:
   - 신규 소송의 총 건수, 주요 피고 기업, 국가별 분포를 표(Table)로 정리.
   - 소송 목록을 날짜순으로 정리하고, 각 소송의 핵심 쟁점(핵심 논거)을 기술.

3. 유형별 심층 분석:
   - 데이터에서 가장 높은 비중을 차지하는 소송 유형(예: YouTube 무단 스크래핑, 개인정보 침해 등)을 그룹화하여 분석.
   - 특정 기업(예: OpenAI, Google, Runway AI 등)에 소송이 집중된 경우 그 원인과 증거(내부 문서 유출 등)를 상세히 기술.

4. 글로벌 동향 및 특이 사례:
   - 미국 외 국가(유럽 GDPR, 한국 방송사 소송 등)에서 발생한 주요 소송의 의미 분석.
   - 퍼블리시티권이나 AI 음성 합성 같은 신규 소송 유형이 있다면 별도로 강조.

5. 통계 및 전망:
   - 전체 데이터베이스를 기준으로 한 연도별 소송 증가 추이와 누적 피고 순위 Top 5 도출.
   - 향후 법적 판결이 업계에 미칠 영향이나 주목해야 할 모니터링 포인트(Monitoring Points) 제시.

[보고서 형식 및 지침]
- 가독성을 위해 표(Table), 불렛 포인트, 섹션 구분을 명확히 사용하세요.
- 톤앤매너는 전문적인 기술 전략 보고서 스타일로 작성하세요.
- 한국어로 작성하고 마크다운(Markdown) 형식을 유지하세요.
- 별도의 대제목(## {month} 보고서 등)은 생략하고 바로 '1. Executive Summary'부터 시작하세요.
"""
    return prompt


def generate_one(genai, df, filtered_df, month):
    """Gemini 호출(재시도+폴백). 성공 시 markdown 문자열, 실패 시 None."""
    prompt = build_prompt(df, filtered_df, month)
    safety_settings = [
        {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_NONE"},
        {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_NONE"},
        {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_NONE"},
        {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_NONE"},
    ]
    max_retries = 3
    base_delay = 2.0
    last_error = None
    truncated = None
    for current_model in get_gemini_fallback_models():
        for attempt in range(max_retries):
            try:
                model = genai.GenerativeModel(model_name=current_model, safety_settings=safety_settings)
                response = model.generate_content(prompt)
                if response.candidates and response.candidates[0].content.parts:
                    if int(getattr(response.candidates[0], "finish_reason", 1) or 1) == 2:  # MAX_TOKENS
                        print(f"        … {month}: {current_model} 응답이 길이 제한으로 잘림 → 다음 모델")
                        truncated = truncated or response.text
                        break
                    print(f"        ✓ {month} via {current_model}")
                    return response.text
                print(f"        ! {month}: 응답 차단/후보 없음")
                return None
            except Exception as e:  # noqa: BLE001
                last_error = e
                print(f"        … {month} (model={current_model}, try {attempt + 1}/{max_retries}): {e}")
                if _is_transient_gemini_error(e) and attempt < max_retries - 1:
                    time.sleep(base_delay * (2 ** attempt))
                    continue
                break
    if truncated:
        return truncated + "\n\n> ⚠️ 분량 제한으로 보고서 뒷부분이 생략되었습니다."
    print(f"        ✗ {month}: 모든 폴백 실패 ({last_error})")
    return None


def load_df(csv_path):
    df = pd.read_csv(csv_path, skiprows=2).fillna("")
    title_col = find_col_in_df(["소송제목 (원고 v. 피고)*", "소송제목 (원고 v. 피고)", "Case Name"], df)
    if title_col:
        df = df[df[title_col].astype(str).str.strip() != ""]
    return df


def ai_only(df):
    """AI 단서가 있는 사건만 남긴다. 무관한 소송이 섞이면 동향과 순위가 왜곡된다."""
    keep = [c for c in df.columns if "변호사" not in str(c)]
    mask = [ai_related(*row) for row in df[keep].itertuples(index=False, name=None)]
    return df[mask].copy()


def scope_note(total, used):
    return f"\n\n---\n> ℹ️ 등록된 소송 {total}건 중 AI 관련 표현이 있는 {used}건을 기준으로 작성했습니다." if used < total else ""


def month_input_hash(filtered_df):
    """그 달의 사건이 바뀐 경우에만 달라진다.

    전체 누적 건수까지 넣으면 매일 모든 달이 '변경됨'이 되어 보고서를 전부 다시 만들게 된다.
    """
    payload = report_rows(filtered_df).to_json(orient="records", force_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(REPO_ROOT, "docs"))
    args = ap.parse_args()
    docs = os.path.abspath(args.out)

    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        print("[reports] GEMINI_API_KEY 미설정 → 보고서 사전 생성을 건너뜁니다(정상).")
        return 0

    try:
        import google.generativeai as genai
    except ImportError:
        print("[reports] google-generativeai 패키지가 없어 건너뜁니다. `pip install google-generativeai`")
        return 0
    genai.configure(api_key=api_key)

    types = [t.strip() for t in os.environ.get("REPORT_TYPES", "filing_date,last_update").split(",") if t.strip()]
    max_months = int(os.environ.get("REPORT_MAX_MONTHS", "24"))

    csv_files = sorted([f for f in os.listdir(DATA_DIR) if f.endswith(".csv")], reverse=True)
    if not csv_files:
        print("[reports] 데이터 CSV 없음")
        return 0
    dataset = os.environ.get("REPORT_DATASET") or csv_files[0]
    csv_path = os.path.join(DATA_DIR, dataset)
    print(f"[reports] 데이터셋: {dataset} | types={types} | max_months={max_months}")

    df = load_df(csv_path)
    total = len(df)
    df = ai_only(df)
    note = scope_note(total, len(df))
    print(f"[reports] AI 단서가 있는 사건 {len(df)}/{total}건 사용")

    report_root = os.path.join(docs, "api", "report")
    os.makedirs(report_root, exist_ok=True)
    manifest_path = os.path.join(report_root, "manifest.json")
    manifest = {}
    if os.path.exists(manifest_path):
        try:
            manifest = json.load(open(manifest_path, encoding="utf-8"))
        except Exception:
            manifest = {}

    date_cols = {
        "filing_date": ["소송제기일", "Filing Date"],
        "last_update": ["Last Update(업로드 시 제외)", "Last Update", "최근 업데이트"],
    }

    budget = float(os.environ.get("REPORT_TIME_BUDGET") or 0)
    started = time.monotonic()

    def save_manifest():
        # 도중에 중단돼도 그때까지 만든 보고서를 다시 만들지 않도록 매번 저장한다.
        with open(manifest_path, "w", encoding="utf-8") as f:
            json.dump(manifest, f, ensure_ascii=False, indent=0)

    generated = skipped = failed = postponed = 0
    for rtype in types:
        col = find_col_in_df(date_cols.get(rtype, []), df)
        if not col:
            print(f"[reports] type={rtype}: 날짜 컬럼 없음 → 건너뜀")
            continue
        dser = parse_dates(df[col])
        months = sorted({m for m in dser.dt.strftime("%Y-%m").dropna() if m and m != "NaT"}, reverse=True)
        months = months[:max_months]
        out_dir = os.path.join(report_root, rtype)
        os.makedirs(out_dir, exist_ok=True)
        print(f"[reports] type={rtype} ({col}) → {len(months)}개월")

        dfm = df.copy()
        dfm[col] = dser
        for month in months:
            filtered = dfm[dfm[col].dt.strftime("%Y-%m") == month]
            if filtered.empty:
                continue
            out_path = os.path.join(out_dir, f"{month}.json")
            mkey = f"{rtype}/{month}"
            h = month_input_hash(filtered)
            if manifest.get(mkey) == h and os.path.exists(out_path):
                skipped += 1
                continue
            if budget and time.monotonic() - started > budget:
                postponed += 1
                continue
            md = generate_one(genai, df, filtered, month)
            if md is None:
                failed += 1
                continue
            with open(out_path, "w", encoding="utf-8") as f:
                json.dump({"report": md + note}, f, ensure_ascii=False)
            manifest[mkey] = h
            save_manifest()
            generated += 1

    save_manifest()

    print(f"[reports] 완료: 생성 {generated} · 캐시적중 {skipped} · 실패 {failed} · 다음 실행으로 미룸 {postponed}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
