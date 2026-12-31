import os
import time
import hmac
import hashlib
import pymysql
import pandas as pd
import logging
import sys
from fastapi import FastAPI, Query, HTTPException, Request
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from typing import Optional, List
from collector.builder import build_from_api, build_from_csv
from collector.normalize import statistics
from scripts.generate_reports import ai_only, build_prompt, parse_dates, scope_note
import google.generativeai as genai
from docx import Document
from io import BytesIO
from fastapi.responses import StreamingResponse
import json
import datetime
import subprocess

# 로깅 설정: 시간 정보를 포함하도록 포맷 지정
LOG_FORMAT = '%(asctime)s %(levelname)s: %(message)s'
DATE_FORMAT = '%Y-%m-%d %H:%M:%S'

logging.basicConfig(
    level=logging.INFO,
    format=LOG_FORMAT,
    datefmt=DATE_FORMAT,
    stream=sys.stdout
)

# uvicorn의 기본 로깅 설정을 덮어씌워 시간 정보가 표시되도록 함
for name in ["uvicorn", "uvicorn.error", "uvicorn.access"]:
    log = logging.getLogger(name)
    log.handlers = []  # 기존 핸들러 제거
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter(LOG_FORMAT, datefmt=DATE_FORMAT))
    log.addHandler(handler)
    log.propagate = False

logger = logging.getLogger(__name__)

def get_all_gemini_keys() -> List[str]:
    """환경변수에서 GEMINI_API_KEY로 시작하는 모든 키를 이름 오름차순으로 반환한다."""
    keys = []
    for k, v in os.environ.items():
        if k.startswith("GEMINI_API_KEY") and v.strip():
            keys.append((k, v.strip()))
    keys.sort(key=lambda x: x[0])
    return [v for k, v in keys]

# Gemini Config
available_api_keys = get_all_gemini_keys()
if available_api_keys:
    logger.info(f"Found {len(available_api_keys)} Gemini API Key(s) for rotation.")
else:
    logger.warning("GEMINI_API_KEY not found. Report generation will fail.")

# 무료 티어 폴백 체인: 품질 우선(최신 3.x) → 안정성(무료 쿼터가 큰 2.5) 순.
# tracker/analyzer-tba 와 동일한 계약(GEMINI_MODEL / GEMINI_MODEL_FALLBACKS)을 따른다.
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

def _supported_model(name: str) -> str:
    return RETIRED_MODEL_REPLACEMENTS.get(name.strip(), name.strip())


def get_gemini_fallback_models():
    """1차 모델(GEMINI_MODEL) 뒤에 폴백 체인을 붙여 중복 없이 순서를 보존한다."""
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
    """429(쿼터 소진) 또는 일시적 서버 오류(500/502/503/504) 여부."""
    e = str(err).lower()
    return any(
        s in e
        for s in ("429", "resource_exhausted", "500", "502", "503", "504", "unavailable", "internal")
    )

app = FastAPI()

# ---------------------------------------------------------------------------
# 간이 로그인 게이트
# 외부에 노출된 대시보드에 아무나 접속하지 못하도록 최소한의 공용 암호를 요구한다.
# 암호는 DASHBOARD_PASSWORD 환경변수로 바꿀 수 있고, 미설정 시 guest2848.
# 세션은 암호에서 파생한 HMAC 토큰 쿠키로 유지되므로 서버 재시작에도 유효하다.
# ---------------------------------------------------------------------------
DASHBOARD_PASSWORD = os.environ.get("DASHBOARD_PASSWORD", "guest2848")
_AUTH_COOKIE = "dashboard_auth"
_AUTH_MAX_AGE = 7 * 24 * 3600  # 7일


def _auth_token() -> str:
    return hmac.new(DASHBOARD_PASSWORD.encode(), b"ai-suit-dashboard-auth-v1", hashlib.sha256).hexdigest()


def _is_authenticated(request: Request) -> bool:
    return hmac.compare_digest(request.cookies.get(_AUTH_COOKIE, ""), _auth_token())


@app.middleware("http")
async def require_login(request: Request, call_next):
    if request.url.path == "/login" or _is_authenticated(request):
        return await call_next(request)
    # 브라우저 fetch(API) 요청은 리다이렉트 대신 401을 돌려줘야 화면에서 오류를 알 수 있다.
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": "로그인이 필요합니다."}, status_code=401)
    return RedirectResponse(url="/login", status_code=302)


@app.get("/login")
def login_page():
    return FileResponse(os.path.join(_frontend_dir, "login.html"))


@app.post("/login")
async def login(request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    password = str(body.get("password", ""))
    if not hmac.compare_digest(password.encode(), DASHBOARD_PASSWORD.encode()):
        return JSONResponse({"detail": "암호가 올바르지 않습니다."}, status_code=401)
    response = JSONResponse({"ok": True})
    response.set_cookie(_AUTH_COOKIE, _auth_token(), max_age=_AUTH_MAX_AGE, httponly=True, samesite="lax")
    return response


@app.get("/logout")
def logout():
    response = RedirectResponse(url="/login", status_code=302)
    response.delete_cookie(_AUTH_COOKIE)
    return response


def get_conn():
    return pymysql.connect(
        host="mariadb",
        user="root",
        password="password",
        database="ai_lawsuits",
        cursorclass=pymysql.cursors.DictCursor
    )

def get_data_dir():
    """Helper to find the data directory robustly using absolute paths"""
    # This file is in backend/main.py, so project root is one level up
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    data_dir = os.path.join(base_dir, "data")
    return data_dir

def find_col_in_df(keys, df):
    """Helper to find a column in a dataframe based on multiple potential names"""
    # 1. Try exact match first
    for k in keys:
        for col in df.columns:
            if k.lower() == col.lower():
                return col
    
    # 2. Try partial match, but avoid columns containing both '원고' and '피고' if we are looking for only one
    for k in keys:
        for col in df.columns:
            if k.lower() in col.lower():
                # If searching for '피고', avoid '원고 v. 피고'
                if k == "피고" and "원고" in col:
                    continue
                if k == "원고" and "피고" in col:
                    continue
                return col
    return None

@app.get("/api/cases")
def get_cases(file_name: Optional[str] = Query(None, description="Name of the CSV file in ./data/ to use")):
    """
    Main endpoint to fetch cases. 
    1. If file_name is provided and exists in ./data/, load from CSV.
    2. Otherwise, fetch live data from CourtListener API.
    """
    if file_name:
        csv_path = os.path.join(get_data_dir(), file_name)
        if os.path.exists(csv_path):
            try:
                data = build_from_csv(csv_path)
                return {"source": "csv", "file": file_name, "count": len(data), "data": data}
            except Exception as e:
                raise HTTPException(status_code=500, detail=f"Error processing CSV: {str(e)}")
        else:
            raise HTTPException(status_code=404, detail=f"File {file_name} not found in ./data/")
    
    # Default: Fetch from API
    try:
        data = build_from_api()
        return {"source": "api", "query": "artificial intelligence", "count": len(data), "data": data}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error fetching from API: {str(e)}")

@app.get("/api/version")
def get_version():
    """
    Returns the current application version based on git tags and commit hash.
    """
    try:
        import shutil
        if not shutil.which('git'):
            return {"version": "git-not-found", "commit": "unknown"}

        # Avoid 'dubious ownership' error in Docker
        subprocess.run(["git", "config", "--global", "--add", "safe.directory", "/app"], check=False)
        
        # Get the latest tag
        try:
            version = subprocess.check_output(["git", "tag", "--sort=-v:refname"], 
                                             stderr=subprocess.STDOUT, 
                                             cwd="/app").decode("utf-8").split('\n')[0].strip()
            if not version:
                 version = subprocess.check_output(["git", "describe", "--tags", "--always"], 
                                                  stderr=subprocess.STDOUT, 
                                                  cwd="/app").decode("utf-8").strip()
        except:
            version = subprocess.check_output(["git", "describe", "--tags", "--always"], 
                                              stderr=subprocess.STDOUT, 
                                              cwd="/app").decode("utf-8").strip()
            
        commit = subprocess.check_output(["git", "rev-parse", "HEAD"], 
                                         stderr=subprocess.STDOUT, 
                                         cwd="/app").decode("utf-8").strip()
        
        # Get commit date in "May 3 19:14:33 2026" format
        try:
            # Use LC_ALL=C to ensure English month names
            env = os.environ.copy()
            env["LC_ALL"] = "C"
            date = subprocess.check_output(["git", "show", "-s", "--format=%cd", "--date=format:%b %-d %H:%M:%S %Y", "HEAD"], 
                                          stderr=subprocess.STDOUT, 
                                          cwd="/app",
                                          env=env).decode("utf-8").strip()
        except:
            date = "unknown-date"
            
        return {"version": version, "commit": commit, "date": date}
    except Exception as e:
        logger.error(f"Error getting git version: {str(e)}")
        # Return error info in version field to help debugging
        return {"version": f"error: {str(e)[:50]}", "commit": "unknown", "date": "unknown"}

@app.get("/api/db-cases")
def get_db_cases():
    """Fallback to original database functionality with proper connection closing"""
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT * FROM lawsuits ORDER BY file_date DESC")
        data = cur.fetchall()
        return {"source": "database", "count": len(data), "data": data}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")
    finally:
        conn.close()

@app.get("/api/files")
def list_data_files():
    """Helper to see available CSVs"""
    data_dir = get_data_dir()
    if not os.path.exists(data_dir):
        return []
    # Return files sorted by name descending (latest first)
    return sorted([f for f in os.listdir(data_dir) if f.endswith(".csv")], reverse=True)

@app.get("/api/statistics")
def get_statistics(file_name: Optional[str] = Query(None)):
    """
    Returns aggregated statistics for the dashboard.
    """
    if file_name:
        csv_path = os.path.join(get_data_dir(), file_name)
        if not os.path.exists(csv_path):
            raise HTTPException(status_code=404, detail="File not found")
        cases = build_from_csv(csv_path)
    else:
        # Fallback to default
        cases = build_from_api()

    # 정적 사이트(scripts/build_pages.py)와 같은 계산을 쓴다.
    return statistics(cases)

@app.post("/api/report/generate")
def generate_report(request: dict):
    """
    Generates a monthly report using Gemini.

    NOTE: 동기(`def`) 엔드포인트로 선언해 FastAPI가 스레드풀에서 실행하도록 한다.
    내부의 `model.generate_content()`는 수십 초가 걸릴 수 있는 블로킹 호출이라,
    `async def`로 두면 이벤트 루프가 통째로 멈춰 다른 요청 처리가 막히고
    연결이 끊겨 클라이언트에서 NetworkError가 발생할 수 있다.
    """
    report_type = request.get("type")
    month = request.get("month") # YYYY-MM
    file_name = request.get("file_name")

    if not get_all_gemini_keys():
        raise HTTPException(status_code=500, detail="Gemini API Key not configured")

    if file_name:
        csv_path = os.path.join(get_data_dir(), file_name)
        if os.path.exists(csv_path):
            # Skip first 2 lines based on format: 1. Title, 2. Extraction Date
            df = pd.read_csv(csv_path, skiprows=2).fillna("")
            # Filter empty rows
            title_col_filter = find_col_in_df(["소송제목 (원고 v. 피고)*", "소송제목 (원고 v. 피고)", "Case Name"], df)
            if title_col_filter:
                df = df[df[title_col_filter].astype(str).str.strip() != ""]
        else:
            raise HTTPException(status_code=404, detail="File not found")
    else:
        data = build_from_api()
        df = pd.DataFrame(data)

    total = len(df)
    df = ai_only(df)
    note = scope_note(total, len(df))

    # Filter by month
    if report_type == "filing_date":
        date_col = find_col_in_df(["소송제기일", "Filing Date"], df)
    else:
        # Use explicit column name provided in the mission
        date_col = find_col_in_df(["Last Update(업로드 시 제외)", "Last Update", "최근 업데이트"], df)

    if not date_col:
        raise HTTPException(status_code=400, detail=f"Date column for {report_type} not found")

    df[date_col] = parse_dates(df[date_col])
    filtered_df = df[df[date_col].dt.strftime('%Y-%m') == month]

    if filtered_df.empty:
        return {"report": f"### {month} 월간 소송 현황 보고서\n\n해당 월에 해당하는 데이터가 없습니다."}

    # 정적 사이트의 사전 생성 보고서와 같은 프롬프트를 쓴다.
    prompt = build_prompt(df, filtered_df, month)

    # Safety settings matching reference
    safety_settings = [
        {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_NONE"},
        {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_NONE"},
        {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_NONE"},
        {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_NONE"},
    ]

    # rate limit(429)·일시적 서버 오류(503 등)에 대비해 모델별 지수 백오프 재시도를 하고,
    # 소진 시 폴백 체인(다음 모델)으로 넘어간다.
    max_retries = 3
    base_delay = 2.0  # seconds
    last_error = None

    for current_key in get_all_gemini_keys():
        genai.configure(api_key=current_key)
        for current_model in get_gemini_fallback_models():
            for attempt in range(max_retries):
                try:
                    model = genai.GenerativeModel(
                        model_name=current_model,
                        safety_settings=safety_settings,
                    )
                    response = model.generate_content(prompt)

                    if response.candidates and response.candidates[0].content.parts:
                        logger.info(f"Report generated successfully for {month} ({report_type}) via {current_model}")
                        return {"report": response.text + note}

                    logger.error("Gemini response blocked or no candidates. This might be due to content safety filters.")
                    return {"report": "### 보고서 생성 실패\n\nGemini AI의 응답이 차단되었습니다. 데이터의 민감도 설정을 확인하거나, 질문 내용을 검토해주세요."}

                except Exception as e:  # noqa: BLE001 - 폴백/재시도 판단용
                    last_error = e
                    logger.warning(f"Gemini API Error (model={current_model}, attempt={attempt + 1}/{max_retries}): {e}")
                    if _is_transient_gemini_error(e) and attempt < max_retries - 1:
                        time.sleep(base_delay * (2 ** attempt))
                        continue
                    break
            
            # 재시도 소진 후 에러 검사: 429(쿼터 소진) 또는 결제 오류이면 다음 Key로 전환
            if last_error:
                e_str = str(last_error).lower()
                if "429" in e_str or "quota" in e_str or "prepayment" in e_str or "billing" in e_str:
                    logger.warning("Quota or billing error detected. Switching to next API Key.")
                    break # 현재 Key의 모델 루프 탈출 -> 다음 Key 시도

    logger.error(f"Gemini API Error (모든 Key 및 폴백 모델 실패): {last_error}")
    raise HTTPException(status_code=500, detail=f"Gemini API Error: {last_error}")

@app.post("/api/report/download")
async def download_report(request: dict):
    """
    Converts markdown report to docx and returns for download.
    """
    report_content = request.get("content")
    title = request.get("title", "Monthly_Litigation_Report")
    
    doc = Document()
    doc.add_heading(title, 0)
    
    lines = report_content.split('\n')
    for line in lines:
        if line.startswith('# '):
            doc.add_heading(line.lstrip('#').strip(), level=1)
        elif line.startswith('## '):
            doc.add_heading(line.lstrip('#').strip(), level=2)
        elif line.startswith('### '):
            doc.add_heading(line.lstrip('#').strip(), level=3)
        elif line.strip().startswith('- ') or line.strip().startswith('* '):
            doc.add_paragraph(line.strip()[2:], style='List Bullet')
        elif line.strip():
            doc.add_paragraph(line)

    target_stream = BytesIO()
    doc.save(target_stream)
    target_stream.seek(0)
    
    filename = f"{title}_{datetime.datetime.now().strftime('%Y%m%d')}.docx"
    
    return StreamingResponse(
        target_stream,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )

# Mount frontend static files
# 프로젝트 루트(= dashboard/)를 main.py 위치 기준 절대경로로 계산한다.
# 상대경로(directory="frontend/css")는 실행 위치(CWD)에 의존해, 모노레포로
# 폴더를 옮긴 뒤 다른 위치에서 실행하면 정적 파일이 404가 날 수 있다.
# → 모든 정적 마운트/응답을 _base_dir 기준 절대경로로 통일해 CWD와 무관하게 동작.
_base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_frontend_dir = os.path.join(_base_dir, "frontend")

app.mount("/css", StaticFiles(directory=os.path.join(_frontend_dir, "css")), name="css")
app.mount("/js", StaticFiles(directory=os.path.join(_frontend_dir, "js")), name="js")
app.mount("/assets", StaticFiles(directory=os.path.join(_frontend_dir, "assets")), name="assets")
app.mount("/img", StaticFiles(directory=os.path.join(_base_dir, "img")), name="img")
app.mount("/timeline", StaticFiles(directory=os.path.join(_base_dir, "timeline")), name="timeline")
# 매뉴얼 문서(api_guide.md / user_guide.md 등)는 frontend/manual/ 에 있다.
# 이 마운트가 없으면 /manual/* 요청이 404 → "Documentation file not found"로 실패한다.
app.mount("/manual", StaticFiles(directory=os.path.join(_frontend_dir, "manual")), name="manual")

@app.get("/")
def read_root():
    # 첫 화면 = 메인 현황판(전체 현황) → 세부 분석은 지도 대시보드(/map.html)로 이동
    return FileResponse(os.path.join(_frontend_dir, "overview.html"))

@app.get("/map.html")
def read_map():
    return FileResponse(os.path.join(_frontend_dir, "index.html"))

@app.get("/lineage.html")
def read_lineage():
    return FileResponse(os.path.join(_frontend_dir, "lineage.html"))

@app.get("/overview.html")
def read_overview():
    return FileResponse(os.path.join(_frontend_dir, "overview.html"))
