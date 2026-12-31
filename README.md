# ai-suit-sensing

> **AI 학습 데이터 무단 사용(비인가 AI 학습 데이터)에 따른 저작권 침해 소송들을 자동으로 센싱 → 분석/정리 → 시각화하는 통합 플랫폼**

뉴스와 법원 DB에서 AI 저작권 소송을 자동으로 **수집(센싱)** 하고, AI로 **분석·정리**한 뒤, 인터랙티브 대시보드로 **시각화**합니다. 기존에 분리되어 있던 두 저장소를 하나의 모노레포(monorepo)로 통합하고, 그 사이의 수동 정리 단계를 자동화하는 분석기를 추가했습니다.

<p align="center">
  <img src="./dashboard/img/dashboard.png" alt="AI Litigation Dashboard" width="80%">
  <br>
  <em>▲ dashboard — 소송 현황 인터랙티브 히트맵</em>
</p>

---

## 🧩 한눈에 보기

세 개의 컴포넌트가 **하나의 파이프라인**으로 연결됩니다.

```mermaid
flowchart LR
    subgraph SRC["🌐 데이터 소스"]
        RSS["뉴스<br/>(Google RSS)"]
        CL["법원 DB<br/>(CourtListener / RECAP)"]
    end

    subgraph PIPE["ai-suit-sensing 모노레포"]
        direction LR
        T["📡 tracker<br/><b>센싱</b><br/>수집·탐지"]
        A["🧪 analyzer<br/><b>분석·정리</b><br/>제안 생성 → 자동 검토·병합"]
        D["📊 dashboard<br/><b>시각화</b><br/>열람·추적·조회"]
        T -->|GitHub Issue 리포트| A
        A -->|"정본 CSV (자동 검증 통과분)"| D
    end

    RSS --> T
    CL --> T

    style T fill:#dbeafe,stroke:#3b82f6,color:#1e3a8a
    style A fill:#fef3c7,stroke:#f59e0b,color:#78350f
    style D fill:#dcfce7,stroke:#22c55e,color:#14532d
```

| 컴포넌트 | 역할 | 한 줄 설명 | 원본 저장소 |
|---|---|---|---|
| [`tracker/`](./tracker) | 📡 **센싱** | 뉴스·법원 DB에서 AI 소송을 자동 수집해 GitHub Issue/Slack 리포트로 발행 | [aigovsensing/ai-suit-tracker-v02](https://github.com/aigovsensing/ai-suit-tracker-v02) |
| [`analyzer/`](./analyzer) | 🧪 **분석·정리** | 이슈 리포트를 정본 CSV와 대조해 변경 제안 생성 → 자동 리뷰어가 안전 기준 검증 후 자동 반영 | 본 모노레포 신규 추가 |
| [`dashboard/`](./dashboard) | 📊 **시각화** | 정리된 CSV를 지도 히트맵·리니지 그래프·통계로 시각화 | [aigovsensing/ai-suit-dashboard](https://github.com/aigovsensing/ai-suit-dashboard) |

| [📡 `tracker` — 센싱 리포트](./tracker) | [🧪 `analyzer` — 변경 제안 PR](./analyzer) | [📊 `dashboard` — 시각화](./dashboard) |
| :---: | :---: | :---: |
| ![Tracker — GitHub Issue 소송 센싱 리포트](./tracker/img/github_issue.png) | ![Analyzer — 변경 제안 PR (자동 검증·병합)](./analyzer/img/analyzer_pr.png) | ![Dashboard — 소송 현황 인터랙티브 히트맵](./dashboard/img/dashboard.png) |

---

## 🎯 최종 목표 — 완전 무인 자동화 루프 (Fully Autonomous Loop)

이 프로젝트의 **최종 목표**는 `tracker`(센싱) → `analyzer`(분석·정리) → `dashboard`(시각화)의 전 과정을
**사람 개입 없이 완전 무인·자동으로 순환**시키는 것입니다. 수집부터 정본 CSV 반영, 공개 대시보드
재배포까지 모두 GitHub Actions 위에서 자율적으로 돌며, 사람은 결과물(대시보드·이메일·이슈)을 **열람만**
하면 됩니다.

> **"무인"은 "무검증"이 아닙니다.** 소송 데이터는 법적 민감 정보이므로, 사람의 판단을 없애는 대신
> **판단 기준을 코드로 못박아 자동 집행**합니다. 정본 보존·스키마·건수·출처 추적성 등 기계적 안전
> 기준을 **모두 통과한 변경만 자동 merge**되고, 하나라도 어긋나면 사유를 댓글로 남기고 **자동 close**됩니다.

```mermaid
flowchart LR
    subgraph LOOP["♻️ 무인 자동화 루프 (사람 개입 0)"]
        direction LR
        T["📡 tracker<br/><b>센싱</b><br/>cron 이중·삼중 슬롯"]
        A["🧪 analyzer<br/><b>분석·제안</b><br/>매일 cron"]
        R["✅ 자동 리뷰어<br/><b>검증·병합/닫기</b><br/>인라인 + sweep + autopilot"]
        D["📊 dashboard<br/><b>재빌드·배포</b><br/>pages.yml / auto_pull.sh"]
        T -->|"GitHub Issue"| A
        A -->|"제안 PR"| R
        R -->|"정본 CSV merge"| D
        D -.->|"다음 주기 센싱"| T
    end
    style T fill:#dbeafe,stroke:#3b82f6,color:#1e3a8a
    style A fill:#fef3c7,stroke:#f59e0b,color:#78350f
    style R fill:#ede9fe,stroke:#8b5cf6,color:#4c1d95
    style D fill:#dcfce7,stroke:#22c55e,color:#14532d
```

| 단계 | 무인화 장치 | 사람 개입 |
|---|---|---|
| 📡 **센싱** | [`lawsuit-monitor.yml`](./.github/workflows/lawsuit-monitor.yml) — cron 이중·삼중 슬롯으로 지연·누락에도 그날 안에 발행 | 없음 |
| 🧪 **분석·제안** | [`analyzer.yml`](./.github/workflows/analyzer.yml) — 매일 KST 10:07 이슈 분석 → 변경 제안 PR 자동 생성 | 없음 |
| ✅ **검토·반영** | 제안 PR 생성 직후 **인라인 자동 리뷰** + [`analyzer-pr-sweep.yml`](./.github/workflows/analyzer-pr-sweep.yml)(누락분 안전망). 일반 PR용 [`pr-autopilot.yml`](./.github/workflows/pr-autopilot.yml)은 GitHub가 공개 저장소에서 `pull_request_target`을 기본 차단해 현재 동작하지 않음 | 제안 PR은 없음 (기계 검증), 일반 PR은 직접 병합 |
| 📊 **배포·시각화** | [`pages.yml`](./.github/workflows/pages.yml) — `main` push마다 GitHub Pages 자동 재빌드 / 운영 서버는 [`auto_pull.sh`](./dashboard/scripts/auto_pull.sh) cron(5분) | 없음 |
| 🩺 **감시** | [`workflow-alert.yml`](./.github/workflows/workflow-alert.yml) — 자동 실행 실패 시 Slack 알림 / [`health-check.yml`](./.github/workflows/health-check.yml) — 매일 Gmail·CourtListener·Gemini 등 연결 점검 / [`delivery-report.yml`](./.github/workflows/delivery-report.yml) — 매주 메일 정시 발송 현황 | 알림을 받으면 확인 |

<details>
<summary>왜 <b>인라인 + sweep</b> 이중 장치인가? (GitHub 트리거 제약 우회)</summary>

`analyzer.yml`은 기본 `GITHUB_TOKEN`으로 PR을 생성합니다. GitHub 정책상 **기본 토큰이 만든 이벤트는
`pull_request_target` 워크플로를 트리거하지 않으므로**, 이벤트 기반 리뷰어만으로는 analyzer PR이 영원히
검토되지 않고 열린 채 남습니다. 이를 막기 위해 ①PR을 만든 **같은 잡에서 즉시 인라인 리뷰**하고,
②혹시 누락된 PR까지 **예약 sweep**(매시 :17)이 훑어 처리합니다. 병합 방식은 저장소가 허용하는
방법(현재 이 저장소는 `rebase`)을 런타임에 자동 선택하므로 저장소 설정이 바뀌어도 깨지지 않습니다.
</details>

---

## 🤔 무엇을 먼저 써야 하나요?

목적에 따라 진입점이 다릅니다. 처음이라면 **대시보드**부터 띄워보는 것을 권장합니다.

| 하고 싶은 것 | 시작할 컴포넌트 | 바로가기 |
|---|---|---|
| **설치 없이** 웹에서 바로 대시보드를 보고 싶다 | `dashboard` (GitHub Pages) | [🌐 aigovsensing.github.io/ai-suit-sensing](https://aigovsensing.github.io/ai-suit-sensing/) |
| 수집된 소송 데이터를 **지도/그래프로 보고 싶다** | `dashboard` | [▶ 빠른 시작](#1-dashboard--대시보드-띄우기-가장-쉬움) |
| 최신 소송을 **자동으로 수집·추적하고 싶다** | `tracker` | [▶ 빠른 시작](#2-tracker--소송-센싱-실행) |
| 수집된 이슈를 **CSV로 정리·반영하고 싶다** | `analyzer` | [▶ 빠른 시작](#3-analyzer--이슈를-csv로-정리) |

---

## 🚀 빠른 시작 (Quick Start)

> **공통 요구사항**: Python 3.10+ (tracker/analyzer는 3.11 권장), git. 일부 AI 기능은 `GEMINI_API_KEY`가 필요합니다([Google AI Studio](https://aistudio.google.com/)에서 무료 발급).

```bash
git clone https://github.com/<owner>/ai-suit-sensing.git
cd ai-suit-sensing
```

### 1. `dashboard` — 대시보드 띄우기 (가장 쉬움)

> **⚡ 설치가 싫다면?** 서버 없이 GitHub Pages 로 배포된 라이브 대시보드를 바로 열어보세요 →
> **<https://aigovsensing.github.io/ai-suit-sensing/>** (방법 C 참고)

저장소에 포함된 샘플 CSV로 즉시 시각화를 볼 수 있습니다.

```bash
# 방법 A) Docker (권장) — http://localhost:8007 접속
docker-compose -f dashboard/docker/docker-compose.yml up -d

# 방법 B) 로컬 실행
cd dashboard
pip install -r requirements.txt
uvicorn backend.main:app --host 0.0.0.0 --port 8007 --reload
```

→ 브라우저에서 **http://localhost:8007** 접속 → 첫 화면 **메인 현황판**(전체 현황)을 본 뒤 → **지도 대시보드**(`/map.html`)에서 히트맵/리니지/통계 세부 탐색.
자세한 내용은 [dashboard/README.md](./dashboard/README.md).

**방법 C) GitHub Pages (서버·설치 불필요)** — 개인 서버(Ubuntu)나 Docker 없이 **GitHub 인프라 + Actions**만으로 대시보드를 공개 호스팅합니다. 빌드 시점에 `data/*.csv`를 정적 JSON으로 미리 계산하고, **AI 월간 보고서(Gemini)도 Actions가 `GEMINI_API_KEY`로 사전 생성**하므로 백엔드 없이 열람/조작이 가능합니다.

```bash
# 로컬에서 정적 사이트 빌드 (레포 루트 docs/ 생성)
pip install pandas
python dashboard/scripts/build_pages.py
```

→ 저장소 **Settings → Pages → Source**를 **GitHub Actions**로 설정하면 `main` push 마다 [`.github/workflows/pages.yml`](./.github/workflows/pages.yml)가 자동 재빌드·배포합니다. 접속 주소는 **<https://aigovsensing.github.io/ai-suit-sensing/>**.
활성화 방법·제약(로그인 게이트 없음, 정적 배포 특성)은 [docs/README.md](./docs/README.md) 참고.

**운영 서버라면 (1회 설정)** — `analyzer` PR이 merge 될 때 갱신되는 정본 CSV를 자동 반영하려면, 서버 호스트에서 [`auto_pull.sh`](./dashboard/scripts/auto_pull.sh)를 cron에 등록합니다. 5분마다 `git pull`(fast-forward만)을 수행하며, backend가 요청 시마다 `data/*.csv`를 직접 읽으므로 재시작은 필요 없습니다.

```bash
# <repo>를 서버의 실제 저장소 경로로 바꿔 실행 (기존 crontab 유지 + 한 줄 추가)
(crontab -l 2>/dev/null; echo "*/5 * * * * <repo>/dashboard/scripts/auto_pull.sh") | crontab -

# 확인: crontab -l / 로그: tail ~/.cache/ai-suit-sensing/auto_pull.log
```

### 2. `tracker` — 소송 센싱 실행

로컬에서 한 번 수집해보거나, GitHub Actions로 매일 자동 실행할 수 있습니다.

```bash
cd tracker
pip install -r requirements.txt

# 최소 환경변수 (리포트 발행용)
export GITHUB_OWNER=...  GITHUB_REPO=...  GITHUB_TOKEN=...
export SLACK_WEBHOOK_URL=...        # Slack 알림용
export GEMINI_API_KEY=...           # (선택) AI 요약·의미론적 중복제거

python -m src.run
```

→ 실행하면 **GitHub Issue**와 **Slack**에 통합 리포트가 발행됩니다.
정기 자동 실행은 [`.github/workflows/lawsuit-monitor.yml`](./.github/workflows/lawsuit-monitor.yml)(스케줄)로 동작합니다.
전체 환경변수·옵션은 [tracker/README.md](./tracker/README.md).

### 3. `analyzer` — 이슈를 CSV로 정리

`tracker`가 만든 GitHub Issue를 분석해 정본 CSV 변경 제안을 만듭니다.

```bash
cd analyzer
pip install -r requirements.txt
export GEMINI_API_KEY=...   # LLM 추출용
export GITHUB_TOKEN=...      # 이슈 수집용

# 분석 → 제안 생성 (이 단계에서는 정본 CSV를 바꾸지 않음)
python -m src.run analyze --limit 3 --write-candidate

# CLI로 검토(accept/reject) 후 승인분만 반영
python -m src.run review proposals/changeset_<stamp>.json
python -m src.run apply  proposals/changeset_<stamp>.json
```

→ [`.github/workflows/analyzer.yml`](./.github/workflows/analyzer.yml)가 후보 CSV PR을 생성하고,
같은 워크플로의 인라인 리뷰와 [`analyzer-pr-sweep.yml`](./.github/workflows/analyzer-pr-sweep.yml)이 스키마·정본 보존·건수·추적성을 자동 검증해 **merge=accept / close=reject**로 처리합니다.
자세한 내용은 [analyzer/README.md](./analyzer/README.md)와 [구현 계획서](./analyzer/implementation-plan.md).

---

## 🔄 데이터 흐름 (Data Flow)

`analyzer`는 기존의 **수동 분석·정리 단계를 자동화**합니다. 소송 데이터는 법적 민감 정보이므로 사람의 판단을 없애는 대신, 정본 보존·스키마·건수·출처 추적성 등 **안전 기준을 코드로 못박아 자동 집행**합니다. 모든 기준을 통과한 변경만 정본 CSV에 자동 반영되고, 하나라도 어긋나면 사유를 남기고 자동 반려됩니다 (*정책은 사람이 정하고, 집행은 기계가 하는 자동 루프*).

```mermaid
sequenceDiagram
    autonumber
    participant SRC as 🌐 뉴스 / 법원 DB
    participant T as 📡 tracker
    participant GI as 🐙 GitHub Issue
    participant A as 🧪 analyzer
    participant R as ✅ 자동 리뷰어 (기계 검증)
    participant CSV as 🗂️ 정본 CSV
    participant D as 📊 dashboard

    SRC->>T: 주기 센싱 (cron)
    T->>GI: 통합 리포트 발행
    GI->>A: 이슈 분석 (LLM 구조화)
    A->>A: 정본 CSV 대조 → NEW / UPDATE 분류
    A->>R: 변경 제안 PR 자동 생성 → 즉시 자동 검토
    alt 안전 기준 통과 → merge = accept
        R->>CSV: 새 타임스탬프 버전으로 자동 반영
    else 기준 위반 → close = reject
        R-->>A: 사유 댓글 후 자동 반려
    end
    CSV->>D: CSV 기반 시각화·조회
```

> **핵심 원칙**: *제안·검증·반영이 모두 자동, 안전 기준을 통과한 변경만 반영.* 빈 값은 덮어쓰지 않고(센싱 누락 보호), 변경 이력은 히스토리 컬럼에 누적하며, 정본 CSV는 덮어쓰지 않고 새 타임스탬프 버전으로 저장합니다. 보존·스키마·건수·추적성 검증을 모두 통과하면 merge하고, 하나라도 실패하면 사유를 댓글로 남기고 close합니다.

---

## ⚙️ 동작 흐름 (Operation Flow)

매일 GitHub Actions가 아래 순서로 실행합니다. 각 단계는 독립적으로 실패를 흡수하므로(조간/석간/이메일/Slack 중 하나가 실패해도 나머지는 계속 진행), 한 단계의 오류가 전체 파이프라인을 멈추지 않습니다. 수집 결과가 0건이면(DEBUG=0) 그 회차의 발행은 조용히 건너뜁니다.

```mermaid
sequenceDiagram
    autonumber
    participant CRON as ⏰ Actions cron
    participant T as 📡 tracker
    participant SRC as 🌐 뉴스·법원 DB
    participant GI as 🐙 GitHub Issue
    participant GM as ✨ Gemini
    participant N as 📧 이메일·Slack
    participant A as 🧪 analyzer
    participant D as 📊 dashboard

    CRON->>T: KST 08~17시 매시간 실행<br/>(그 외 시간대는 3시간마다)
    T->>SRC: CourtListener·RECAP 검색 + Google News RSS 수집
    SRC-->>T: 소송 문서·도켓·기사 목록
    T->>T: 중복 제거 (당일 + 이전 이슈 댓글 대조)
    T->>GI: 일자별 이슈에 신규/업데이트 리포트 댓글 누적
    T->>GI: 전날 이슈 자동 Close (통합 리포트·석간뉴스 백필)
    T->>GM: 당일 첫 실행 시 동향 요약 요청
    GM-->>GI: 🗓️ 조간뉴스 댓글 (최근 N일 동향)
    T->>N: 조간뉴스 이메일 발송 + Slack 요약 전송
    T->>GM: KST 21시 이후 실행 시 당일 요약 요청
    GM-->>GI: 🧠 석간뉴스 댓글 (당일 소송건 요약)
    T->>N: 석간뉴스 이메일 발송
    CRON->>T: KST 23:00 실행
    T->>N: 📑 당일 소송건들 통합 정리 자료 이메일 발송
    CRON->>A: 매일 KST 10:00 실행
    A->>GI: 최근 이슈 리포트 수집·분석 (LLM 구조화)
    A->>A: 정본 CSV 대조 → NEW/UPDATE 변경 제안 PR 생성
    Note over A,D: 🤖 자동 리뷰어가 안전 기준 검증 → 통과 시 자동 merge (사람 개입 0)
    D->>D: 갱신된 CSV를 대시보드로 시각화 (localhost:8007, 로그인 필요)
```

1. **센싱** — `tracker`가 KST 08~17시에는 매시간, 그 외에는 3시간마다 CourtListener·RECAP과 Google News RSS에서 AI 학습데이터 소송을 수집합니다.
2. **리포트** — 당일·이전 이슈 댓글과 대조해 중복을 제거한 뒤, 일자별 GitHub 이슈(`AI학습데이터 저작권 소송 모니터링 (YYYY-MM-DD)`)에 신규/업데이트 건을 댓글로 누적합니다.
3. **조간·석간·통합 정리** — 당일 첫 실행에서 Gemini가 🗓️ 조간뉴스(최근 N일 동향)를, KST 21시 이후 실행에서 🧠 석간뉴스(당일 요약)를 생성해 이슈 댓글과 이메일로 발행합니다. KST 23:00([`report-scheduler.yml`](./.github/workflows/report-scheduler.yml)이 정시에 실행하는 [`.github/workflows/consolidated-email.yml`](./.github/workflows/consolidated-email.yml))에는 당일 이슈 댓글을 취합한 📑 **당일 소송건들 통합 정리 자료**를 이메일로 추가 발송합니다(당일 이슈에 석간뉴스가 존재할 때만 발송). 이 **3종 이메일은 각각 독립 스위치**(`ENABLE_EMAIL_MORNING`/`ENABLE_EMAIL_EVENING`/`ENABLE_EMAIL_CONSOLIDATED`, 기본 활성)로 발송 여부를 켜고 끌 수 있으며, 상위에 마스터 스위치 `ENABLE_EMAIL_SENDER`가 있습니다.
4. **마감** — 다음 날 새 이슈가 생성되면 전날 이슈는 통합 리포트(통계/테이블)를 남기고 자동 Close 됩니다. 석간뉴스가 미발행 상태라면 이 시점에 백필합니다.
5. **정리** — 매일 KST 10:00 `analyzer`가 쌓인 이슈 리포트를 분석해 정본 CSV 대비 변경 제안 PR을 생성합니다. 자동 리뷰어가 정본 보존·스키마·건수·추적성을 검증해 통과 시 merge, 실패 시 사유를 남기고 close합니다.
6. **시각화** — 승인되어 갱신된 정본 CSV를 `dashboard`(FastAPI, `:8007`)가 지도 히트맵·통계·소송 목록으로 시각화합니다. 운영 서버는 [`dashboard/scripts/auto_pull.sh`](./dashboard/scripts/auto_pull.sh)(cron, 5분 주기)가 `main`을 자동 반영하므로 merge 후 별도 조작이 필요 없습니다. 접속에는 로그인 암호가 필요합니다.

---

## 📦 구성 요소 상세

### 1. [`tracker/`](./tracker) — 소송 센싱 (수집/탐지)

뉴스 사이트(Google RSS)와 소송 DB(CourtListener / RECAP)를 센싱하여, 비인가 AI 학습 데이터 관련 소송을 자동으로 추적·분석하는 도구입니다. GitHub Actions 스케줄(cron)로 주기 실행되며, 수집 결과는 **GitHub Issue**와 **Slack**으로 통합 리포트 형태로 발행됩니다.

**주요 기능**
- **다각도 소송 추적**: CourtListener(RECAP)에서 소장(Complaint/Petition) 위주로 수집하고, RSS 뉴스로 최신 소식을 보강합니다.
- **비인가 학습 감지 레벨(0~100)**: 소장 내용을 분석해 저작권 직접 언급·무단 수집·학습 직접 언급·상업적 이용 여부를 점수화/시각화합니다.
- **지능형 중복 제거(Dedup)**: 이슈 내/이슈 간 중복 제거에 더해, BM25 + Gemini Embedding 기반 의미론적 중복 제거를 수행합니다.
- **Gemini 동향 요약**: 수집 데이터를 바탕으로 트렌드 요약과 일일 시각 리포트를 생성합니다.
- **실시간 알림 & 자동 이슈 관리**: Slack 알림과 일자별 이슈 생성/마감을 자동화합니다.

**기술 스택**: Python 3.11, feedparser, requests, BeautifulSoup/lxml, pypdf, `google-generativeai` / `google-genai`(Gemini), rank_bm25

<details>
<summary>디렉터리 구성</summary>

```
tracker/
├── src/                  # 핵심 로직
│   ├── run.py              # 엔트리포인트 (python -m src.run)
│   ├── courtlistener.py    # CourtListener/RECAP 수집
│   ├── fetch.py / extract.py  # 뉴스(RSS) 수집·본문 추출
│   ├── complaint_parse.py  # 소장 파싱·감지 레벨 산출
│   ├── dedup.py            # 중복 제거(BM25 + Embedding)
│   ├── gemini.py / trend.py   # Gemini 요약·동향 분석
│   ├── github_issue.py / slack.py / email_sender.py  # 리포트 발행
│   └── render.py / stats.py   # 리포트 렌더링·통계
├── data/                 # 시드 데이터(known_cases.yml 등)
├── docs/                 # 문서 및 이미지 리포트 산출물
├── test/                 # 테스트
└── requirements.txt
```
</details>

자세한 내용은 [tracker/README.md](./tracker/README.md) 참고.

### 2. [`analyzer/`](./analyzer) — 센싱→정리 자동화기 (기계 검증 기반 무인 반영)

`tracker`가 GitHub Issue로 보고한 소송 내용을 분석하여, 기존 정본 CSV(`dashboard/data/*.csv`)와 대조하고 **신규 추가 / 기존 레코드 업데이트** 변경 제안을 생성합니다. PR 반영 판정도 일관된 기계적 안전 기준으로 자동화됩니다.

**핵심 원칙**: *제안과 안전성 검증은 자동, 기준 통과 시만 자동 반영.*

**주요 기능**
- **이슈 분석 → 구조화**: Gemini로 이슈 텍스트에서 소송 레코드를 추출하고, 도켓번호 정규식·스키마 검증으로 환각을 차단합니다.
- **정본 CSV 대조**: 도켓번호(소송번호)→System ID→사건명 퍼지매칭 우선순위로 `NEW` / `UPDATE` / `UNCHANGED`를 분류합니다.
- **변경 제안(changeset) 생성**: 필드 단위 before→after 와 신뢰도를 담은 제안을 만들되, 이 단계까지는 정본 CSV를 변경하지 않습니다.
- **검토 방식 A(권장): GitHub PR** — 후보 CSV를 PR로 자동 생성, **merge=accept / close=reject**. git 이력으로 감사 추적·되돌리기가 가능합니다.
- **검토 방식 B(보조): CLI** — `review`(accept/reject) → `apply`(승인분만 반영).
- **안전한 반영**: 빈 값은 덮어쓰지 않고(센싱 누락 보호), 변경 이력은 히스토리 컬럼에 누적하며, 정본 CSV는 덮어쓰지 않고 새 타임스탬프 버전으로 저장합니다.

**기술 스택**: Python 3.11, `google-generativeai`(Gemini), pandas, rapidfuzz, GitHub REST / Actions

<details>
<summary>디렉터리 구성</summary>

```
analyzer/
├── implementation-plan.md  # 설계/로드맵
├── config.yaml             # 경로·임계값·모델 설정
├── src/
│   ├── ingest.py             # GitHub Issue + 댓글 수집
│   ├── extract.py            # 이슈 텍스트 → 구조화 레코드(Gemini + 검증)
│   ├── csv_store.py          # 정본 CSV 로드/저장(round-trip)
│   ├── matcher.py            # NEW/UPDATE/UNCHANGED 분류
│   ├── diff.py / changeset.py # 변경 계산·제안 직렬화
│   ├── apply.py / report.py  # 승인분 반영·PR 본문 생성
│   └── run.py                # CLI (analyze/review/apply)
└── tests/                  # round-trip / 파이프라인 E2E 테스트
```
</details>

자세한 내용은 [analyzer/README.md](./analyzer/README.md) 와 [구현 계획서](./analyzer/implementation-plan.md) 참고.

### 3. [`dashboard/`](./dashboard) — 소송 현황 시각화 (열람/추적/조회)

`tracker`가 센싱하고 `analyzer`(또는 사람)가 정리한 소송 데이터를 `data/*.csv` 파일로 저장하면, `dashboard`는 이 `.csv` 데이터를 기반으로 소송 현황을 **열람·추적·조회**하고, 지도 히트맵·리니지 그래프·통계로 **시각화**하는 분석 플랫폼입니다.

**주요 기능**
- **인터랙티브 소송 히트맵**: 대륙별 줌인과 피고·학습 데이터 분야(Theme)별 다차원 필터링을 제공합니다.
- **리니지 그래프(Lineage)**: 원고·피고·데이터셋·AI 제품 간 관계를 시각화하고 특정 대상 포커싱 분석을 지원합니다.
- **통계 & 시계열 추이**: 청구 내용·피고·판결 결과별 실시간 집계와 시계열 트렌드 차트를 제공합니다.
- **Gemini 월간 보고서**: 소송 데이터 기반 법적 트렌드 보고서를 자동 생성합니다. 정적 배포에서는 빌드 시점에 Actions가 미리 생성해 제공합니다.
- **UX**: 다국어(KO/EN), 반응형 디자인, 최신 데이터셋 자동 시각화를 지원합니다.
- **두 가지 배포 방식**: ① 백엔드(FastAPI, `:8007`) 실행 — 로그인·임의 월 보고서 즉석 생성 등 전기능, ② **GitHub Pages 정적 배포** — 서버 없이 `docs/`를 빌드해 공개 호스팅([docs/README.md](./docs/README.md)).

**기술 스택**: FastAPI(Python 3.10+) + Uvicorn, MariaDB(또는 SQLite fallback), Vanilla JS / React 18 / Cytoscape.js, Gemini API, Docker / docker-compose, GitHub Pages + Actions(정적 배포)

<details>
<summary>디렉터리 구성</summary>

```
dashboard/
├── backend/      # FastAPI 라우터 및 비즈니스 로직 (main.py)
├── collector/    # 데이터 수집·정제(ELT): courtlistener / builder / processor / storage
├── data/         # 소송 데이터 CSV (aisuit_YYYYMMDD[_HHMM].csv)
├── database/     # 스키마(schema.sql) 등 DB 정의
├── frontend/     # 대시보드 UI (지도/그래프/통계)
├── timeline/     # 타임라인 시각화
├── docker/       # Docker / docker-compose 구성
├── scripts/      # 운영 스크립트
└── requirements.txt
```
</details>

자세한 내용은 [dashboard/README.md](./dashboard/README.md) 참고.

---

## 🤖 Gemini 무료 티어 & 폴백 전략

세 컴포넌트(`tracker` / `analyzer-tba` / `dashboard`)는 모두 **동일한 계약**으로 Gemini를 호출합니다. 신용카드 없이 [Google AI Studio](https://aistudio.google.com/)에서 무료 발급한 API 키만으로 운영하는 것을 기본 전제로 하며, 무료 쿼터가 소진되어도 자동 폴백으로 파이프라인이 멈추지 않도록 설계했습니다.

### API 키 설정

무료 API 키를 발급받아 다음 위치에 등록합니다.

- **GitHub Actions**: `Settings → Secrets and variables → Actions` 에 Secret `GEMINI_API_KEY` (또는 `GEMINI_API_KEY_xxxx`) 등록
- **로컬 실행**: 환경변수 `export GEMINI_API_KEY=...`

키가 없으면 AI 기능(요약·추출·보고서)만 건너뛰고 나머지 파이프라인은 정상 동작합니다. 다중 키를 등록하여 쿼터 소진에 대비할 수 있습니다 (아래 팁 참고).

> 💡 **Tip (다중 계정 키 자동 폴백 방어)**
> 무료 쿼터(RPD) 소진에 대비해 여러 개의 구글 계정으로 발급받은 API 키를 등록하려면, 환경변수명을 `GEMINI_API_KEY`로 시작하게 지정하세요. (예: `GEMINI_API_KEY`, `GEMINI_API_KEY_idaaa`, `GEMINI_API_KEY_idbbb` 등).  
> 시스템은 변수명을 **알파벳 오름차순**으로 정렬하여 순차적으로 시도하며, 한 키의 쿼터가 소진되면 즉시 다음 키를 사용해 LLM을 호출하므로 파이프라인이 멈추지 않습니다.

### 모델 선택 & 폴백 체인

기본 1차 모델은 `gemini-flash-latest`(최신 Flash로 자동 해석)입니다. 1차 모델이 **429(쿼터 소진)** 또는 **일시적 오류**로 실패하면, **품질 우선(최신 3.x) → 안정성(무료 쿼터가 큰 2.5)** 순서로 자동 폴백합니다.

```
gemini-3.5-flash-lite → gemini-flash-latest → gemini-3.5-flash → gemini-3.1-flash-lite → gemini-2.5-flash
       (품질 우선, 최신)  ─────────────────────────────────────────▶  (안정성 우선, 무료 쿼터 큼)
```

| 환경변수 | 역할 | 기본값 |
|---|---|---|
| `GEMINI_API_KEY` | 무료 API 키 (필수) | — |
| `GEMINI_MODEL` | 1차 모델 재정의 | `gemini-flash-latest` |
| `GEMINI_MODEL_FALLBACKS` | 폴백 체인 재정의 (쉼표 구분) | 위 4단계 체인 |

> `GEMINI_MODEL` 로 지정한 1차 모델은 항상 체인 맨 앞에 놓이고 중복은 제거됩니다. GitHub Actions에서는 `GEMINI_MODEL` 을 **Variable**(Secret 아님)로 두면 편리합니다.

### 재시도 & 쿼터 보호

- **일시적 오류 자동 복구**: `429`·`503`·`502`·`500`·`504` 발생 시 각 모델에서 **지수 백오프**(2s→4s→8s, 모델당 최대 3회)로 재시도한 뒤, 소진되면 다음 폴백 모델로 넘어갑니다.
- **투명한 실패 처리**: 모든 모델·재시도가 실패하면 조용히 죽지 않고, 최종 시도 모델과 오류 코드를 담은 경고를 리포트/응답에 남깁니다.

### 무료 티어 쿼터 (참고)

Google은 정확한 무료 RPD(일일 요청 수)를 더 이상 공개 문서에 명시하지 않으며, 각자의 AI Studio 대시보드에서만 확인됩니다. 경험적 관측치:

| 모델 | 특징 | 무료 일일 쿼터(대략) |
|---|---|---|
| `gemini-3.5-flash` | 최신·고품질 | 작음 |
| `gemini-2.5-flash` | 안정적 | ~250 RPD |
| `gemini-3.5-flash-lite` | 최신 경량 Flash 모델 | 프로젝트 설정에 따라 다름 |

> 폐기된 `gemini-2.5-flash-lite`는 신규 사용자에게 404를 반환합니다. 설정에 이전 이름이 남아 있어도 코드에서 `gemini-3.5-flash-lite`로 자동 교정합니다.

구현 위치: `tracker/src/gemini.py`(`get_gemini_fallback_models`), `analyzer-tba/src/extract.py`(`extract_with_llm`), `dashboard/backend/main.py`(`get_gemini_fallback_models`).

---

## 🗂️ 저장소 구조

```
ai-suit-sensing/
├── tracker/        # 소송 센싱 도구 (CourtListener/RECAP & News Extractor)
├── analyzer/   # 센싱→정리 자동화기 (기계 검증 기반 무인 반영, PR 워크플로우)
├── dashboard/      # 소송 현황 대시보드 (AI Litigation Dashboard)
│   └── scripts/    #  ├ build_pages.py     : 정적 사이트 빌더 (docs/ 생성)
│                   #  └ generate_reports.py: Gemini 월간 보고서 사전 생성
├── docs/           # GitHub Pages 정적 배포 산출물 (aigovsensing.github.io/ai-suit-sensing)
├── .github/workflows/
│   ├── lawsuit-monitor.yml   # tracker 자동 센싱 (스케줄)
│   ├── consolidated-email.yml # 📑 당일 소송건들 통합 정리 자료 이메일 (KST 23:00)
│   ├── report-scheduler.yml  # ⏰ 조간·석간·통합 정리를 목표 시각에 실행
│   ├── workflow-alert.yml    # 🚨 자동 실행 실패 시 Slack 알림
│   ├── health-check.yml      # 🩺 외부 연결·설정 점검 (매일/수동)
│   ├── delivery-report.yml   # 📬 메일 정시 발송 주간 리포트
│   ├── tests.yml             # 단위 테스트·워크플로 문법 검사 (push/PR)
│   ├── analyzer.yml      # analyzer 제안 → PR 생성 (수동/스케줄)
│   └── pages.yml         # dashboard → GitHub Pages 빌드·배포 (main push)
├── LICENSE
└── README.md
```

각 하위 프로젝트의 설치/실행 방법, 환경 변수, 기술 스택은 해당 디렉터리의 `README.md`를 참고하세요.

## 📄 라이선스

[LICENSE](./LICENSE) 파일을 참고하세요.
