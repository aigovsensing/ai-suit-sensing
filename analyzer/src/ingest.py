"""tracker 가 생성한 GitHub Issue(및 누적 댓글)를 수집한다.

label(기본 ai-lawsuit-monitor) 로 이슈를 찾고, 본문 + 모든 댓글을 합쳐
분석 대상 텍스트 블록으로 반환한다.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Dict, List

import requests


def _headers(token: str) -> Dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


@dataclass
class IssueBundle:
    number: int
    title: str
    url: str
    body: str
    comments: List[str] = field(default_factory=list)

    def full_text(self) -> str:
        """본문 + 댓글을 하나의 분석 텍스트로 합친다."""
        blocks = [f"# ISSUE #{self.number}: {self.title}", self.body or ""]
        for i, c in enumerate(self.comments, 1):
            blocks.append(f"\n--- COMMENT {i} ---\n{c}")
        return "\n".join(blocks)


    def chunks(self, max_chars: int = 60000, max_chunks: int = 4) -> List[str]:
        """LLM 한 번에 보낼 크기로 댓글 경계에서 나눈다. 최근 댓글이 든 묶음이 먼저 온다."""
        head = f"# ISSUE #{self.number}: {self.title}"
        texts = [self.body, *self.comments]
        # 내용 없는 안내 댓글과 발송 표시용 댓글은 보내지 않는다.
        texts = [t for t in texts if len(re.sub(r"<!--.*?-->", "", t or "", flags=re.S).strip()) > 40]
        pieces = [t[i : i + max_chars] for t in texts for i in range(0, len(t), max_chars)]

        chunks: List[str] = []
        current: List[str] = []
        for piece in reversed(pieces):
            if current and sum(map(len, current)) + len(piece) > max_chars:
                chunks.append("\n\n---\n\n".join([head, *reversed(current)]))
                current = []
            current.append(piece)
        if current:
            chunks.append("\n\n---\n\n".join([head, *reversed(current)]))
        if len(chunks) > max_chunks:
            print(f"[!] 이슈 #{self.number}: 내용이 많아 최근 {max_chunks}/{len(chunks)}묶음만 분석합니다.")
        return chunks[:max_chunks]


def _fetch_comments(url: str, token: str) -> List[str]:
    bodies: List[str] = []
    for page in range(1, 11):
        r = requests.get(url, headers=_headers(token), params={"per_page": 100, "page": page}, timeout=30)
        r.raise_for_status()
        batch = r.json()
        bodies.extend(c.get("body") or "" for c in batch)
        if len(batch) < 100:
            break
    return bodies


def fetch_issues(
    owner: str,
    repo: str,
    label: str,
    *,
    token: str = "",
    state: str = "all",
    limit: int = 5,
) -> List[IssueBundle]:
    """label 로 이슈를 찾아 본문+댓글을 채운 IssueBundle 목록을 반환한다."""
    token = token or os.environ.get("GITHUB_TOKEN", "")
    if not token:
        raise RuntimeError("GITHUB_TOKEN 환경변수가 필요합니다.")

    base = f"https://api.github.com/repos/{owner}/{repo}/issues"
    r = requests.get(
        base,
        headers=_headers(token),
        params={"state": state, "labels": label, "per_page": limit, "sort": "updated"},
        timeout=30,
    )
    r.raise_for_status()

    bundles: List[IssueBundle] = []
    for it in r.json():
        if "pull_request" in it:  # PR 제외
            continue
        b = IssueBundle(
            number=int(it["number"]),
            title=it.get("title", ""),
            url=it.get("html_url", ""),
            body=it.get("body") or "",
        )
        b.comments = _fetch_comments(it["comments_url"], token)
        bundles.append(b)
    return bundles
