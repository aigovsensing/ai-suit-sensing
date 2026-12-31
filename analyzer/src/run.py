"""Analyzer 엔트리포인트 (CLI).

서브커맨드:
  analyze   이슈 수집→추출→대조→제안 생성. (검토 방식 A) 후보 CSV + PR 요약도 생성.
  review    CLI 대화형 검토(방식 B). changeset 의 decision 을 편집.
  apply     accept 된 제안을 정본 CSV 에 반영하여 새 버전 CSV 생성.

정본 CSV 는 analyze 단계에서 절대 변경하지 않는다.
"""
from __future__ import annotations

import argparse
import copy
import datetime as _dt
import json
import os
import re
import sys

import yaml

# 패키지/단독 실행 모두 지원
try:
    from . import csv_store as cs
    from . import ingest, extract, matcher, changeset as csmod, apply as applymod, report
    from .relevance import ai_related
except ImportError:  # python src/run.py 로 직접 실행 시
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from src import csv_store as cs
    from src import ingest, extract, matcher, changeset as csmod, apply as applymod, report
    from src.relevance import ai_related

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)  # analyzer/


def _now_stamp() -> str:
    return _dt.datetime.now().strftime("%Y%m%d_%H%M")


def _now_iso() -> str:
    return _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def load_config(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def _issue_limit(limit: int, base_path: str, today: _dt.date | None = None) -> int:
    """며칠간 갱신이 없었다면(실행 실패 등) 그동안의 이슈까지 거슬러 읽는다. 최대 7건."""
    m = re.search(r"aisuit_(\d{8})", os.path.basename(base_path))
    if not m:
        return limit
    gap = ((today or _dt.date.today()) - _dt.datetime.strptime(m[1], "%Y%m%d").date()).days
    return max(limit, min(gap + 2, 7))


def _extract_all(chunks: list, cfg: dict) -> tuple:
    """(추출 레코드, 실패한 묶음 수). 일부가 실패해도 나머지 결과는 살린다."""
    extracted, failed = [], 0
    for i, text in enumerate(chunks):
        try:
            extracted.extend(extract.extract(text, llm_enabled=cfg["llm"]["enabled"], model=cfg["llm"]["model"]))
        except extract.QuotaExhausted as exc:
            failed += len(chunks) - i
            print(f"::warning::{exc}. 남은 {len(chunks) - i}개 묶음을 건너뜁니다.")
            break
        except extract.ExtractionError as exc:
            failed += 1
            print(f"::warning::이슈 분석 실패({i + 1}/{len(chunks)}): {exc}")
    return extracted, failed


def _no_ai_evidence(record: dict, texts: list) -> bool:
    """이슈에서 이 사건을 언급한 줄과 추출된 값 어디에도 AI 관련 단서가 없으면 True.

    사건을 언급한 줄을 찾지 못하면 판단할 근거가 없으므로 False(등록 대상 유지)를 돌려준다.
    """
    if ai_related(*record.values()):
        return False
    keys = [k.lower() for k in (record.get(cs.COL_DOCKET), record.get(cs.COL_TITLE)) if (k or "").strip()]
    lines = [line for text in texts for line in text.splitlines() if any(k in line.lower() for k in keys)]
    return bool(lines) and not ai_related(*lines)


def _resolve(p: str) -> str:
    return p if os.path.isabs(p) else os.path.normpath(os.path.join(ROOT, p))


# ── analyze ────────────────────────────────────────────────────────────────
def cmd_analyze(args) -> int:
    cfg = load_config(args.config)
    data_dir = _resolve(cfg["data_dir"])
    proposals_dir = _resolve(cfg["proposals_dir"])
    os.makedirs(proposals_dir, exist_ok=True)

    base_path = args.base_csv or cs.latest_csv_path(data_dir)
    if not base_path:
        print(f"[!] 기준 CSV를 찾을 수 없습니다: {data_dir}", file=sys.stderr)
        return 2
    base = cs.load(base_path)
    print(f"[i] 기준 CSV: {base_path} ({len(base.records)}건)")

    # 0) 추출 결과 직접 주입 (테스트/재현용) — LLM/이슈 수집 생략
    if args.extracted_json:
        with open(args.extracted_json, encoding="utf-8") as f:
            extracted = json.load(f)
        source_issue = f"file://{args.extracted_json}"
        return _finish_analyze(cfg, base, base_path, extracted, source_issue, args)

    # 1) 이슈 텍스트 확보 (로컬 fixture 또는 GitHub)
    source_issue = "N/A"
    if args.issue_file:
        with open(args.issue_file, encoding="utf-8") as f:
            text = f.read()
        source_issue = f"file://{args.issue_file}"
        texts = [text]
    else:
        gh = cfg["github"]
        bundles = ingest.fetch_issues(
            gh["owner"], gh["repo"], gh["issue_label"],
            state=gh.get("issue_state", "all"), limit=_issue_limit(args.limit, base_path),
        )
        if not bundles:
            print("[i] 분석할 이슈가 없습니다.")
            return 0
        source_issue = bundles[0].url
        texts = [chunk for b in bundles for chunk in b.chunks()]

    # 2) 추출
    extracted, failed = _extract_all(texts, cfg)
    return _finish_analyze(cfg, base, base_path, extracted, source_issue, args, failed, texts)


def _finish_analyze(cfg, base, base_path, extracted, source_issue, args, failed=0, texts=()) -> int:
    """추출 이후 단계: 대조 → 제안 생성 → (옵션) 후보 CSV."""
    data_dir = _resolve(cfg["data_dir"])
    proposals_dir = _resolve(cfg["proposals_dir"])
    print(f"[i] 추출된 소송 레코드: {len(extracted)}건")

    # 3) 대조 — 사건명이 없으면 어느 소송인지 알 수 없으므로 뺀다.
    usable = [r for r in extracted if (r.get(cs.COL_TITLE) or "").strip()]
    results = matcher.classify(extracted, base, fuzzy_threshold=cfg["matching"]["fuzzy_threshold"])

    # 필수값(국가)이 빈 신규 1건 때문에 PR 전체가 거절되지 않도록 그 레코드만 뺀다.
    incomplete = [r for r in results if r.type == "NEW" and not (r.extracted.get(cs.COL_COUNTRY) or "").strip()]
    results = [r for r in results if r not in incomplete]
    skipped = len(extracted) - len(usable) + len(incomplete)
    if skipped:
        print(f"::warning::필수값(사건명·국가)이 없는 레코드 {skipped}건을 제외했습니다.")

    # CourtListener 검색에는 AI 와 무관한 소장도 섞여 나온다. 단서가 없는 신규 사건은 등록하지 않되,
    # 사람이 확인할 수 있게 목록을 남긴다. 이미 등록된 사건의 업데이트는 그대로 둔다.
    unrelated = [r for r in results if r.type == "NEW" and _no_ai_evidence(r.extracted, texts)]
    results = [r for r in results if r not in unrelated]
    if unrelated:
        print(f"[i] AI 관련 단서가 없어 등록하지 않은 신규 소송 {len(unrelated)}건:")
        for r in unrelated:
            print(f"    - {r.extracted.get(cs.COL_TITLE)} ({r.extracted.get(cs.COL_DOCKET) or '번호 없음'})")

    # 4) 제안 생성
    changeset = csmod.build_changeset(
        results, source_issue=source_issue, base_csv=base_path, generated_at=_now_iso()
    )
    changeset["unrelated"] = [
        {"title": r.extracted.get(cs.COL_TITLE, ""), "docket": r.extracted.get(cs.COL_DOCKET, "")} for r in unrelated
    ]
    stamp = _now_stamp()
    cs_path = os.path.join(proposals_dir, f"changeset_{stamp}.json")
    csmod.save_changeset(changeset, cs_path)
    md = report.changeset_markdown(changeset)
    md_path = os.path.join(proposals_dir, f"changeset_{stamp}.md")
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(md)

    print(f"[i] 제안: NEW {changeset['summary']['new']} / UPDATE {changeset['summary']['update']}")
    print(f"[✓] changeset: {cs_path}")
    print(f"[✓] 요약(MD):  {md_path}")

    # 5) (방식 A) 후보 CSV 생성: 모든 제안을 accepted 로 적용 → PR용
    has_changes = bool(changeset["summary"]["new"] or changeset["summary"]["update"])
    candidate_csv = ""
    if args.write_candidate and has_changes:
        candidate = copy.deepcopy(changeset)
        for p in candidate["proposals"]:
            p["decision"] = "accepted"
        new_base = applymod.apply_changeset(copy.deepcopy(base), candidate, stamp=stamp)[0]
        candidate_csv = cs.make_new_csv_name(data_dir, stamp)
        cs.save(new_base, candidate_csv)
        print(f"[✓] 후보 CSV: {candidate_csv}  → PR로 올려 검토(merge=accept/close=reject)")

    # 고신뢰 자동 머지 판정: '모든' 제안의 신뢰도가 임계값 이상일 때만 true.
    # NEW 는 confidence 0.9 고정이므로 신규 소송이 포함된 날은 항상 사람 검토(HITL).
    auto_threshold = float(cfg.get("matching", {}).get("auto_accept_min_confidence", 0.95))
    confidences = [float(p.get("confidence", 0.0)) for p in changeset["proposals"]]
    min_confidence = min(confidences) if confidences else None
    auto_merge = bool(has_changes and confidences and min_confidence >= auto_threshold)

    # 워크플로우(방식 A)가 읽을 산출물 경로/요약
    last_run = {
        "stamp": stamp,
        "has_changes": has_changes,
        "new": changeset["summary"]["new"],
        "update": changeset["summary"]["update"],
        "changeset": cs_path,
        "markdown": md_path,
        "candidate_csv": candidate_csv,
        "base_csv": base_path,
        "min_confidence": min_confidence,
        "auto_merge_threshold": auto_threshold,
        "auto_merge": auto_merge,
        "failed_chunks": failed,
        "total_chunks": len(texts),
        "unrelated": len(unrelated),
    }
    with open(os.path.join(proposals_dir, "last_run.json"), "w", encoding="utf-8") as f:
        json.dump(last_run, f, ensure_ascii=False, indent=2)
    return 0


# ── review (방식 B) ─────────────────────────────────────────────────────────
def cmd_review(args) -> int:
    changeset = csmod.load_changeset(args.changeset)
    for p in changeset["proposals"]:
        print("\n" + "=" * 60)
        print(f"[{p['type']}] id={p['id']} key={p['match_key']} conf={p['confidence']}")
        if p["type"] == "NEW":
            r = p["record"]
            print(f"  제목: {r.get(cs.COL_TITLE)}")
            print(f"  도켓: {r.get(cs.COL_DOCKET)} | 제소일: {r.get(cs.COL_FILED)}")
            print(f"  피고: {r.get(cs.COL_DEFENDANT)}")
        else:
            for fc in p.get("field_changes", []):
                print(f"  {fc['column']}: {fc['before'] or '∅'} → {fc['after']}")
        ans = input("  accept/reject/skip [a/r/s]? ").strip().lower()
        p["decision"] = {"a": "accepted", "r": "rejected"}.get(ans, "pending")
    csmod.save_changeset(changeset, args.changeset)
    print(f"\n[✓] 검토 결과 저장: {args.changeset}")
    return 0


# ── apply (방식 B) ──────────────────────────────────────────────────────────
def cmd_apply(args) -> int:
    cfg = load_config(args.config)
    data_dir = _resolve(cfg["data_dir"])
    changeset = csmod.load_changeset(args.changeset)
    base_path = changeset.get("base_csv") or cs.latest_csv_path(data_dir)
    base = cs.load(base_path)

    accepted = sum(1 for p in changeset["proposals"] if p.get("decision") == "accepted")
    if accepted == 0:
        print("[i] accept 된 제안이 없어 반영할 내용이 없습니다.")
        return 0

    stamp = _now_stamp()
    new_base, log = applymod.apply_changeset(base, changeset, stamp=stamp)
    out_csv = cs.make_new_csv_name(data_dir, stamp)
    cs.save(new_base, out_csv)
    print("\n".join(log))
    print(f"[✓] 반영 완료 ({accepted}건) → {out_csv}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="analyzer")
    ap.add_argument("--config", default=os.path.join(ROOT, "config.yaml"))
    sub = ap.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("analyze", help="이슈 분석 → 제안 생성 (+후보 CSV)")
    a.add_argument("--issue-file", help="로컬 이슈 텍스트 파일(테스트용)")
    a.add_argument("--extracted-json", help="추출 결과 JSON 직접 주입(LLM 생략, 테스트/재현용)")
    a.add_argument("--base-csv", help="기준 CSV 경로(기본: 최신)")
    a.add_argument("--limit", type=int, default=3, help="수집할 이슈 수")
    a.add_argument("--write-candidate", action="store_true", help="PR용 후보 CSV 생성")
    a.set_defaults(func=cmd_analyze)

    r = sub.add_parser("review", help="CLI 대화형 검토(방식 B)")
    r.add_argument("changeset", help="changeset json 경로")
    r.set_defaults(func=cmd_review)

    ap2 = sub.add_parser("apply", help="accept된 제안 반영(방식 B)")
    ap2.add_argument("changeset", help="changeset json 경로")
    ap2.set_defaults(func=cmd_apply)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
