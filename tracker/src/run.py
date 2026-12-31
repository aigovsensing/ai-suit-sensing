from __future__ import annotations
import os
import re
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

import sys
from .fetch import fetch_news
from .extract import load_known_cases, build_lawsuits_from_news
from .render import render_markdown
from .github_issue import find_or_create_issue, create_comment, close_other_daily_issues
from .github_issue import list_comments, list_issues_by_label
from .slack import post_to_slack
from .utils import debug_log, env_int, log_warning, slugify_case_name, write_step_summary
from .dedup import apply_deduplication
from .courtlistener import (
    search_all_queries,
    build_complaint_documents_from_hits,
    build_case_summaries_from_hits,
    build_case_summaries_from_docket_numbers,
    build_case_summaries_from_case_titles,
    build_documents_from_docket_ids,
)
from .queries import COURTLISTENER_QUERIES
from .trend import generate_trend_summary
from .gemini import get_gemini_model_display_name
from .email_sender import send_email_report
from .report_email import CONSOLIDATED_MARKER, publish_report, retry_unsent_report

def _merge_hits(hits: list) -> list:
    """같은 소송이 여러 검색어로 나오면 하나로 합친다. 찾은 문서(소장 등)는 모두 보존한다."""
    merged = {}
    for hit in hits:
        # 이름이 같은 다른 소송(Doe v. OpenAI 등)이 합쳐지지 않도록 도켓 ID를 우선한다.
        key = hit.get("docket_id") or (hit.get("caseName") or hit.get("title"), hit.get("docketNumber"), hit.get("absolute_url"))
        old = merged.get(key)
        if old:
            documents = []
            for doc in [*(old.get("recap_documents") or []), *(hit.get("recap_documents") or [])]:
                if doc not in documents:
                    documents.append(doc)
            hit = {**old, **{k: v for k, v in hit.items() if v}}
            if documents:
                hit["recap_documents"] = documents
        merged[key] = hit
    return list(merged.values())


def main() -> None:
    # 0) 환경 변수 로드
    owner = os.environ.get("GITHUB_OWNER")
    repo = os.environ.get("GITHUB_REPO")
    gh_token = os.environ.get("GITHUB_TOKEN")
    slack_webhook = os.environ.get("SLACK_WEBHOOK_URL")

    if not all([owner, repo, gh_token, slack_webhook]):
        missing = [k for k, v in {"GITHUB_OWNER": owner, "GITHUB_REPO": repo, "GITHUB_TOKEN": gh_token, "SLACK_WEBHOOK_URL": slack_webhook}.items() if not v]
        raise ValueError(f"필수 환경 변수가 누락되었습니다: {', '.join(missing)}")

    base_title = os.environ.get("ISSUE_TITLE_BASE", "AI학습데이터 저작권 소송 모니터링")
    # CourtListener에 Date Filed 이후 늦게 등록되는 건도 놓치지 않도록
    # 기본 수집 범위를 6일로 유지한다. 필요하면 LOOKBACK_DAYS로 조정할 수 있다.
    lookback_days = env_int("LOOKBACK_DAYS", 6)
    
    # KST 기준 날짜 생성
    now_kst = datetime.now(ZoneInfo("Asia/Seoul"))
    run_ts_kst = now_kst.strftime("%Y-%m-%d %H:%M")
    weekdays_en = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    weekday_str = weekdays_en[now_kst.weekday()]
    issue_day_kst = f"{now_kst.strftime('%Y-%m-%d')} {weekday_str}"
    issue_title = f"{base_title} ({issue_day_kst})"
    debug_log(f"KST 기준 실행시각: {run_ts_kst}")
    
    issue_label = os.environ.get("ISSUE_LABEL", "ai-lawsuit-monitor")

    # 1) CourtListener 검색
    hits, failed_queries = search_all_queries(COURTLISTENER_QUERIES, days=lookback_days)
    
    # 중복 제거
    hits = _merge_hits(hits)

    cl_docs = build_complaint_documents_from_hits(hits, days=lookback_days)
    # RECAP 도켓(사건) 요약: "법원 사건(도켓) 확인 건수"로 사용
    cl_cases = build_case_summaries_from_hits(hits)

    # 2) 뉴스 수집
    news = fetch_news()
    known = load_known_cases()
    lawsuits = build_lawsuits_from_news(news, known, lookback_days=lookback_days)

    # 2-1) 뉴스 테이블의 소송번호(도켓번호)로 RECAP 도켓/문서 확장
    docket_numbers = {}
    for s in lawsuits:
        if (s.case_number or "").strip() and s.case_number != "미확인":
            docket_numbers[s.case_number] = f"{docket_numbers.get(s.case_number, '')} {s.case_title} {s.article_title}"
    extra_cases = build_case_summaries_from_docket_numbers(docket_numbers)

    # 2-2) 소송번호가 없더라도, '소송제목'(추정 케이스명)으로 도켓 확장
    case_titles = [s.case_title for s in lawsuits if (s.case_title or "").strip() and s.case_title != "미확인"]
    extra_cases_by_title = build_case_summaries_from_case_titles(case_titles)

    merged_cases = {c.docket_id: c for c in (cl_cases + extra_cases + extra_cases_by_title)}
    cl_cases = list(merged_cases.values())

    # 문서도 docket id 기반으로 추가 시도(Complaint 우선, 없으면 fallback)
    docket_ids = list(merged_cases.keys())
    extra_docs = build_documents_from_docket_ids(docket_ids, days=lookback_days)
    merged_docs = {}
    for d in (cl_docs + extra_docs):
        key = (d.docket_id, d.doc_number, d.date_filed, d.document_url)
        merged_docs[key] = d
    cl_docs = list(merged_docs.values())

    # 검색 스니펫만으로는 긴 소장 뒤쪽의 데이터셋 주장을 놓치므로, 실제 PDF에서
    # 추출한 본문을 동일 도켓 hit에 결합해 신규 소송/데이터셋 현황 생성에 사용한다.
    from .dataset_status import enrich_hits_with_complaint_documents
    hits = enrich_hits_with_complaint_documents(hits, cl_docs)

    # 데이터셋 카탈로그(웹 대시보드 '데이터셋 현황')는 리포트 발행과 분리해 매 실행 갱신한다.
    try:
        from .dataset_status import record_dataset_catalog
        n = record_dataset_catalog(hits, cl_docs)
        debug_log(f"데이터셋 카탈로그 갱신: 이번 실행 식별 {n}종")
    except Exception as e:
        log_warning(f"데이터셋 카탈로그 갱신 실패(무시): {e}")

    docket_case_count = len(cl_cases)
    
    # =====================================================
    # FIX: RECAP 문서 건수 계산 방식 수정
    # 해결: cl_docs에 있는 것 + cl_cases 중 complaint_link가 있는 Docket ID 합산
    # =====================================================
    unique_dockets_with_docs = set()
    for d in cl_docs:
        if d.docket_id:
            unique_dockets_with_docs.add(d.docket_id)
    for c in cl_cases:
        if c.complaint_link and c.docket_id:
            unique_dockets_with_docs.add(c.docket_id)
    
    recap_doc_count = len(unique_dockets_with_docs)

    # =====================================================
    # NEW: DEBUG 모드 및 데이터 유무에 따른 실행 구조 개선
    # - DEBUG=1: 데이터가 없어도 항상 출력 (디버깅용)
    # - DEBUG=0 (기본): 데이터(News, Cases)가 모두 0건이면 출력/통지 건너뜀
    # =====================================================
    is_debug = os.environ.get("DEBUG") == "1"
    if not is_debug and len(lawsuits) == 0 and docket_case_count == 0:
        debug_log(f"데이터가 없으며 DEBUG=0이므로 리포트 생성 및 전송을 건너뜁니다. (News: 0, Cases: 0)")
        write_step_summary(_run_summary(run_ts_kst, 0, 0, failed_queries))
        return

    # 3) 렌더링
    md = render_markdown(
        lawsuits,
        cl_docs,
        cl_cases,
        recap_doc_count,
        lookback_days=lookback_days,
    )



    # 4) GitHub Issue 작업
    issue_no = find_or_create_issue(owner, repo, gh_token, issue_title, issue_label)

    issue_url = f"https://github.com/{owner}/{repo}/issues/{issue_no}"

    # =========================================================
    # Baseline 비교 로직 (매 댓글 실시간 중복 제거 강화)
    # =========================================================
    # 1. 현재 이슈의 기존 댓글 (오늘 이미 보고된 내용 확인)
    current_comments = list_comments(owner, repo, gh_token, issue_no)
    
    # 2. 이전 이슈들의 댓글도 베이스라인에 포함 (Cross-Issue 연속성 유지)
    # [Mission] PREVIOUS_ITEM_DEDUP_DAYS 설정 기간만큼 이전 이슈들을 탐색하여 중복 필터링
    from .github_issue import list_issues_by_label
    
    dedup_days_str = os.environ.get("PREVIOUS_ITEM_DEDUP_DAYS")
    prev_comments = []
    
    if dedup_days_str:
        try:
            dedup_days = int(dedup_days_str)
            debug_log(f"최근 {dedup_days}개 이전 이슈를 베이스라인으로 사용하여 중복을 필터링합니다.")
            
            recent_issues = list_issues_by_label(owner, repo, gh_token, issue_label, state="all", per_page=dedup_days + 5)
            # 현재 이슈보다 번호가 작은 이슈들만 필터링
            other_issues = [it for it in recent_issues if int(it["number"]) < issue_no]
            other_issues.sort(key=lambda x: int(x["number"]), reverse=True)
            
            # 설정한 일수만큼 이전 이슈 탐색
            for it in other_issues[:dedup_days]:
                p_no = int(it["number"])
                debug_log(f"이전 이슈 #{p_no}의 댓글을 베이스라인에 추가합니다.")
                prev_comments.extend(list_comments(owner, repo, gh_token, p_no))
        except ValueError:
            debug_log(f"유효하지 않은 PREVIOUS_ITEM_DEDUP_DAYS 값: {dedup_days_str}. 이전 이슈 중복 체크를 건너뜁니다.")
    else:
        debug_log("PREVIOUS_ITEM_DEDUP_DAYS가 설정되지 않았습니다. 이전 이슈와의 중복 체크를 수행하지 않습니다.")
        
    # 오늘 수집된 댓글 + 어제 최종 댓글들을 모두 합쳐서 중복 제거 기준으로 사용
    all_baseline_comments = current_comments + prev_comments
    
    md, new_news_count, new_cases_count = apply_deduplication(md, all_baseline_comments)
    
    # 새로운 소식이 하나도 없는지 여부 확인
    no_new_updates = (new_news_count == 0 and new_cases_count == 0)

    if no_new_updates:
        md = "새로운 소식들이 없습니다."
    else:
        # 실행 시각(KST)을 상단에 배치
        md = f"## 🖥️ AI 학습데이터 저작권 소송 (실행시각: {run_ts_kst} KST)\n\n" + md

    # 이전 날짜 이슈 Close
    closed_nums = close_other_daily_issues(owner, repo, gh_token, issue_label, base_title, issue_title, issue_no, issue_url)
    if closed_nums:
        debug_log(f"이전 날짜 이슈 자동 Close: {closed_nums}")
    
    debug_log(f"📊 수집 및 분석 완료 (최근 {lookback_days}일)")
    debug_log(f"  ├ News: {len(lawsuits)}건")
    debug_log(f"  └ Cases (CourtListener+RECAP): {docket_case_count}건 (문서 {recap_doc_count}건)")

    # 4-2) Gemini를 통한 핵심 동향 요약 추가 (첫 번째 댓글로 등록)
    # [Mission] 첫 번째 리포트(댓글이 없는 경우)이거나 새로운 소식이 있는 경우 Gemini 분석 수행
    trend_lookback = os.environ.get("GEMINI_AISUIT_TREND_DAYS")
    if trend_lookback:
        try:
            # 숫자가 아닌 값이 들어올 경우(예: 'true', 'on') lookback_days를 기본값으로 사용
            try:
                trend_days = int(trend_lookback)
            except ValueError:
                trend_days = lookback_days
                debug_log(f"GEMINI_AISUIT_TREND_DAYS가 숫자가 아니므로 LOOKBACK_DAYS({lookback_days})를 사용합니다.")

            # [FIX] 해당 기간(trend_days)의 동향 요약이 이미 있는지 확인 (중복 출력 방지 및 설정 변경 반영)
            trend_title_marker = f"{trend_days}일간의 AI학습데이터 소송 동향"
            trend_already_exists = any(trend_title_marker in (c.get("body") or "") for c in current_comments)

            # 조간뉴스 발행 기준 시각(KST, 0~23). 미설정 시 기본 07시.
            # 이 시각 이전(예: 새벽) 실행에서는 조간을 생성/발송하지 않고, 지정 시각 이후
            # '첫 실행'에서 하루 1회 발행한다(trend_already_exists 로 중복 방지).
            morning_hour_raw = (os.environ.get("MORNING_REPORT_HOUR") or "").strip()
            morning_hour = int(morning_hour_raw) if morning_hour_raw.isdigit() else 7

            if not trend_already_exists and now_kst.hour < morning_hour:
                debug_log(f"조간뉴스 발행 기준 시각({morning_hour}시) 이전이라 조간 생성을 건너뜁니다. (현재 {now_kst.hour}시 KST)")
            elif not trend_already_exists:
                debug_log(f"Gemini 동향 요약 기능 활성화 (설정 기간: {trend_days}일)")
                trend_summary = generate_trend_summary(lawsuits, cl_cases, trend_days, report_date=now_kst.strftime('%Y-%m-%d'))
                if trend_summary:
                    # 3개 카테고리(1.Gemini 요약 / 2.국내외 기사 / 3.신규 소송) 일관 구조로 조립.
                    # GitHub 댓글용/이메일용 본문을 함께 생성(2.더보기 처리만 다름).
                    from .digest_assembly import assemble_digest
                    github_body, email_body = assemble_digest(
                        trend_summary,
                        report_date=now_kst.strftime('%Y-%m-%d'),
                        cl_lookback_days=lookback_days,
                        issue_url=issue_url,
                        hits=hits,
                        failed_queries=failed_queries,
                        complaint_documents=cl_docs,
                    )
                    publish_report(
                        owner, repo, gh_token, issue_no, github_body, email_body, "morning", trend_days
                    )
            else:
                # 이미 게시된 조간의 이메일이 실패했다면 이메일만 재발송한다.
                retry_unsent_report(
                    owner, repo, gh_token, current_comments, "morning", issue_url, trend_days
                )
        except Exception as e:
            log_warning(f"조간뉴스 생성 중 오류 발생: {e}")
    else:
        # 이미 안내 메시지나 동향 요약이 있는지 확인
        trend_any_exists = any("AI학습데이터 소송 동향" in (c.get("body") or "") for c in current_comments)
        if not trend_any_exists:
            skip_message = (
                "> [!NOTE]\n"
                "> **🤖 Gemini 인텔리전트 동향 요약 기능 안내**\n"
                f"> \"🗓️ (조간뉴스) {lookback_days}일간의 AI학습데이터 소송 동향\"이 Skip 처리되었습니다. \n"
                "> 이 기능을 사용하려면 [README.md](./README.md) 파일을 참고하여 관련 환경변수를 추가해 주세요. ✨"
            )
            create_comment(owner, repo, gh_token, issue_no, skip_message)
            debug_log("Gemini 동향 요약 Skip 안내 메시지 등록 완료")

    # 4-3) 통계 및 추이 리포트 추가 (옵션)
    if os.environ.get("GENERATE_STATS") == "1":
        from .stats import generate_trend_report
        # 통계 리포트가 이미 오늘 등록되었는지 확인 (중복 방지)
        stats_already_exists = any("AI 소송 발생 건수 추이 보고서" in (c.get("body") or "") for c in current_comments)
        if not stats_already_exists:
            debug_log("통계 및 추이 리포트 생성 중...")
            stats_report = generate_trend_report()
            create_comment(owner, repo, gh_token, issue_no, stats_report)
            debug_log(f"Issue #{issue_no} 통계 리포트 댓글 업로드 완료")

    # 4-4) 메인 리포트 등록 (마지막 댓글로 등록)
    comment_body = f"\n\n{md}"
    create_comment(owner, repo, gh_token, issue_no, comment_body)
    debug_log(f"Issue #{issue_no} 메인 리포트 댓글 업로드 완료")

    # 4-5) 석간뉴스(당일 저녁 요약) — KST 저녁(기본 21시) 이후 실행 시 '당일 이슈'에 발행
    # 기존에는 다음 날 이슈 Close 시점(익일 새벽)에만 생성돼 늦게 나갔음. 저녁 실행에서
    # 미리 생성하고, Close 시점에는 이미 있으면 건너뛴다(중복 방지, github_issue.py 참고).
    try:
        # 빈 문자열/비숫자(예: GitHub Actions에서 Variable 미설정 시 "")이면 기본 21시
        evening_hour_raw = (os.environ.get("EVENING_REPORT_HOUR") or "").strip()
        evening_hour = int(evening_hour_raw) if evening_hour_raw.isdigit() else 21
        if now_kst.hour >= evening_hour:
            fresh_comments = list_comments(owner, repo, gh_token, issue_no)
            evening_already = any("(석간뉴스" in (c.get("body") or "") for c in fresh_comments)
            if not evening_already:
                from .dedup import get_consolidated_data
                from .trend import generate_daily_report_from_data
                u_news, u_cases, meta = get_consolidated_data(fresh_comments)
                daily_summary = generate_daily_report_from_data(
                    u_news, u_cases, report_date=now_kst.strftime('%Y-%m-%d'), meta=meta
                )
                if daily_summary:
                    # 3개 카테고리(1.Gemini 요약 / 2.국내외 기사 / 3.신규 소송) 일관 구조로 조립.
                    from .digest_assembly import assemble_digest
                    github_body, email_body = assemble_digest(
                        daily_summary,
                        report_date=now_kst.strftime('%Y-%m-%d'),
                        cl_lookback_days=lookback_days,
                        issue_url=issue_url,
                        hits=hits,
                        failed_queries=failed_queries,
                        complaint_documents=cl_docs,
                    )
                    publish_report(
                        owner, repo, gh_token, issue_no, github_body, email_body, "evening"
                    )
            else:
                debug_log("석간뉴스가 이미 당일 이슈에 존재하여 생성을 건너뜁니다.")
                # 이미 게시된 석간의 이메일이 실패했다면 이메일만 재발송한다.
                retry_unsent_report(owner, repo, gh_token, fresh_comments, "evening", issue_url)
    except Exception as e:
        log_warning(f"석간뉴스(당일 저녁) 생성 중 오류: {e}")

    # 5) Slack 요약 전송
    # ============================================
    # Slack 출력 개선 (최종 포맷)
    # ============================================
    timestamp = datetime.now(ZoneInfo("Asia/Seoul")).strftime("%Y-%m-%d %H:%M KST")

    slack_dedup_news = None
    slack_dedup_cases = None

    if "### 중복 제거 요약:" in md:
        m_news = re.search(
            r"└ News (.+)",
            md,
        )

        m_cases = re.search(
            r"└ Cases (.+)",
            md,
        )

        if m_news:
            line = m_news.group(1).strip()
            # GitHub용 강조(**)와 🔴 제거 (Slack용으로 재구성하기 위함)
            line = line.replace("**", "").replace(" 🔴", "")
            # New 수치가 0보다 크면 강조 (Bolding + 🔴)
            slack_dedup_news = re.sub(
                r"(\d+)\s+\(New\)",
                lambda m: f"*{m.group(1)} (New)*" + (" :red_circle:" if int(m.group(1)) > 0 else ""),
                line
            )

        if m_cases:
            line = m_cases.group(1).strip()
            # GitHub용 강조(**)와 🔴 제거
            line = line.replace("**", "").replace(" 🔴", "")
            slack_dedup_cases = re.sub(
                r"(\d+)\s+\(New\)",
                lambda m: f"*{m.group(1)} (New)*" + (" :red_circle:" if int(m.group(1)) > 0 else ""),
                line
            )



    if no_new_updates:
        # 새로운 소식이 없는 경우 아주 간단하게 전송
        slack_body = "새로운 소식들이 없습니다."
    else:
        slack_lines = []

        slack_lines.append(":bar_chart: AI 소송 모니터링")
        slack_lines.append(f"🕒 {timestamp}")
        slack_lines.append("")

        # 🔁 Dedup Summary
        if slack_dedup_news and slack_dedup_cases:
            slack_lines.append(":arrows_counterclockwise: Dedup Summary")
            slack_lines.append(f"└ News {slack_dedup_news}")
            slack_lines.append(f"└ Cases {slack_dedup_cases}")
            slack_lines.append("")

        # 📈 Collection Status
        slack_lines.append(":chart_with_upwards_trend: Collection Status")
        slack_lines.append(f"└ News: {len(lawsuits)}")
        slack_lines.append(
            f"└ Cases: {docket_case_count} (Docs: {recap_doc_count})"
        )
        slack_lines.append("")

        # 🔗 GitHub
        slack_lines.append(f":link: GitHub: <{issue_url}|#{issue_no}>")

        # 🆕 최신 RECAP 문서 (820 Copyright) - Top 3
        copyright_cases = []
        for c in cl_cases:
            nos = str(c.nature_of_suit or "").strip()
            if "820" in nos or "copyright" in nos.lower():
                copyright_cases.append(c)

        top_cases = sorted(
            copyright_cases,
            key=lambda x: x.recent_updates if x.recent_updates != "미확인" else "",
            reverse=True
        )[:3]

        if top_cases:
            slack_lines.append("")
            slack_lines.append(":new: 최신 RECAP 문서 (820 Copyright)")

            for c in top_cases:
                date = c.recent_updates if c.recent_updates != "미확인" else "N/A"
                name = c.case_name
                # slug 생성 (utils의 공통 함수 사용)
                slug = slugify_case_name(name)
                docket_url = f"https://www.courtlistener.com/docket/{c.docket_id}/{slug}/"
                
                slack_lines.append(f"• {date} | <{docket_url}|{name}>")
        
        slack_body = "\n".join(slack_lines)

    write_step_summary(_run_summary(
        run_ts_kst, len(lawsuits), docket_case_count, failed_queries,
        new=(new_news_count, new_cases_count), issue=(issue_no, issue_url),
    ))

    try:
        post_to_slack(slack_webhook, slack_body)
        debug_log(f"Slack 전송 완료")
    except Exception as e:
        log_warning(f"Slack 전송 실패: {type(e).__name__}")


def _run_summary(run_ts, news, cases, failed_queries, new=None, issue=None) -> str:
    """Actions 실행 결과 화면에 표시할 요약."""
    rows = [("실행 시각", f"{run_ts} KST"), ("뉴스", f"{news}건"), ("법원 사건", f"{cases}건")]
    if new:
        rows.append(("새 소식", f"뉴스 {new[0]}건 · 사건 {new[1]}건"))
    if failed_queries:
        rows.append(("⚠️ CourtListener 검색 실패", f"{failed_queries}건"))
    rows.append(("이슈", f"[#{issue[0]}]({issue[1]})" if issue else "수집된 데이터가 없어 게시하지 않음"))
    return "## 📡 소송 모니터링\n\n| 항목 | 결과 |\n|---|---|\n" + "\n".join(f"| {k} | {v} |" for k, v in rows)


def send_consolidated_email() -> None:
    """
    '📑 당일 소송건들 통합 정리 자료'를 이메일로 발송하는 독립 엔트리포인트.

    KST 저녁(별도 워크플로 cron)에 실행되어, 대상 이슈의 모든 댓글을 취합한 통합 정리
    리포트를 이메일로 보낸다.

    대상 이슈 선택:
      - 오늘 → 어제 순으로 '석간뉴스가 발행된' 이슈를 찾아 그 이슈를 대상으로 한다.
        (GitHub 예약 실행이 지연돼 KST 자정을 넘겨 새벽에 돌면 '오늘' 이슈는 아직
         없거나 석간이 없다. 이때 어제 이슈로 폴백해 미발송을 방지한다.)
    가드/멱등:
      - 석간이 발행된 이슈에만 발송(순서 보장).
      - 발송 성공 시 이슈에 숨김 마커(HTML 주석)를 남겨 하루 1회만 발송(중복 방지).
    """
    from .dedup import generate_consolidated_report

    owner = os.environ.get("GITHUB_OWNER")
    repo = os.environ.get("GITHUB_REPO")
    gh_token = os.environ.get("GITHUB_TOKEN")
    if not all([owner, repo, gh_token]):
        missing = [k for k, v in {"GITHUB_OWNER": owner, "GITHUB_REPO": repo, "GITHUB_TOKEN": gh_token}.items() if not v]
        raise ValueError(f"필수 환경 변수가 누락되었습니다: {', '.join(missing)}")

    base_title = os.environ.get("ISSUE_TITLE_BASE", "AI학습데이터 저작권 소송 모니터링")
    issue_label = os.environ.get("ISSUE_LABEL", "ai-lawsuit-monitor")

    # 대상 이슈 찾기 — 예약 실행이 GitHub 지연으로 KST 자정을 넘겨 '다음 날 새벽'에
    # 실행되면, 오늘 이슈는 아직 생성 전이거나 석간이 없다(→ 과거엔 여기서 skip 되어
    # 통합 정리 이메일이 미발송됐다). 이를 막기 위해 오늘 → 어제 순으로 '석간이 발행된'
    # 이슈를 찾아, 지연되어도 통합 정리가 반드시 대상 이슈 기준으로 발송되게 한다.
    now_kst = datetime.now(ZoneInfo("Asia/Seoul"))
    weekdays_en = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

    def _title_for(d: datetime) -> str:
        return f"{base_title} ({d.strftime('%Y-%m-%d')} {weekdays_en[d.weekday()]})"

    # 전일 이슈는 이미 Close 됐을 수 있으므로 state='all' 로 조회(최근 생성순).
    issues = list_issues_by_label(owner, repo, gh_token, issue_label, state="all", per_page=50)
    by_title = {it.get("title"): it for it in issues}

    issue_no = None
    comments: list[dict] = []
    target_date = now_kst
    for offset in (0, 1):  # 오늘 → 어제
        d = now_kst - timedelta(days=offset)
        it = by_title.get(_title_for(d))
        if not it:
            continue
        no = int(it["number"])
        cmts = list_comments(owner, repo, gh_token, no)
        # 석간뉴스가 이미 발행된 뒤에만 통합 정리를 보낸다(순서 보장).
        if any("(석간뉴스" in (c.get("body") or "") for c in cmts):
            issue_no, comments, target_date = no, cmts, d
            break

    if issue_no is None:
        debug_log("통합 정리 이메일: 석간이 발행된 당일/전일 이슈를 찾지 못해 발송을 건너뜁니다.")
        return

    # 멱등: 이미 이 이슈로 통합 정리를 발송했다면(숨김 마커) 재발송하지 않는다.
    # (지연 실행·수동 재실행이 겹쳐도 하루 1회만 나가도록 보장)
    if any(CONSOLIDATED_MARKER in (c.get("body") or "") for c in comments):
        debug_log(f"통합 정리 이메일: 이슈 #{issue_no}에 이미 발송 기록이 있어 건너뜁니다.")
        return

    report = generate_consolidated_report(comments)
    if not report or report.strip() == "수집된 리포트 내용이 없습니다.":
        debug_log("통합 정리 이메일: 취합할 리포트 내용이 없어 발송을 건너뜁니다.")
        return

    # 제일 처음(최상단)에 '소송사건에 연관된 데이터셋 현황' 섹션을 배치한다(가장 중요한 정보).
    # 통합 리포트는 당일 이슈 댓글에서 데이터셋을 식별하되, 각 항목에 원본 댓글이나
    # 댓글 속 소장 링크를 붙여 사용자가 식별 근거를 역추적할 수 있게 한다.
    # (이메일 제목은 고정 문자열, 헤더는 '당일 소송건들 통합 정리 자료' 마커를 검색하므로
    #  섹션을 맨 앞에 둬도 정상 동작한다.)
    try:
        from .dataset_status import build_dataset_status_section_from_comments
        dataset_status = build_dataset_status_section_from_comments(comments)
        if dataset_status:
            report = dataset_status.rstrip() + "\n\n---\n\n" + report.lstrip()
    except Exception as e:
        debug_log(f"통합 정리: 데이터셋 현황 섹션 생성 실패(무시): {e}")

    subject = f"[AI 학습데이터 소송] {target_date.strftime('%Y-%m-%d')} 당일 소송건들 통합 정리 자료"
    try:
        sent = send_email_report(subject, report, report_type="consolidated")
        if sent:
            debug_log(f"Issue #{issue_no} 당일 소송건들 통합 정리 이메일 발송 완료")
            # 발송 '성공' 시에만 멱등 마커를 남겨(숨김 HTML 주석) 재발송을 막는다.
            try:
                create_comment(owner, repo, gh_token, issue_no, CONSOLIDATED_MARKER)
            except Exception as me:
                debug_log(f"통합 정리: 발송 마커 등록 실패(무시): {me}")
    except Exception as email_err:
        print(f"[ERROR] 통합 정리 이메일 발송 중 예외 발생: {email_err}")


if __name__ == "__main__":
    # 인자로 'consolidated-email'을 주면 통합 정리 이메일만 발송(KST 23시, 별도 워크플로).
    if len(sys.argv) > 1 and sys.argv[1] == "consolidated-email":
        send_consolidated_email()
    else:
        main()
