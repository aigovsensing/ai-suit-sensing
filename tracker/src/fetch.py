from __future__ import annotations
import socket
import feedparser
from dataclasses import dataclass
from typing import List
from datetime import datetime, timezone
from .queries import NEWS_QUERIES
from .utils import debug_log, log_warning, parse_dt

GOOGLE_NEWS_RSS = "https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"

@dataclass
class NewsItem:
    title: str
    url: str
    published_at: datetime | None
    source: str

FEED_TIMEOUT = 30  # 초

def parse_feed(url: str):
    """
    RSS 를 읽는다. 실패하면 한 번 재시도하고, 그래도 안 되면 빈 피드를 반환한다.

    feedparser 는 타임아웃을 지정할 수 없어 응답이 멈추면 작업 전체가 멈춘다. 요청 방식은
    그대로 두고 소켓 기본 타임아웃만 잠시 적용한다.
    """
    previous = socket.getdefaulttimeout()
    socket.setdefaulttimeout(FEED_TIMEOUT)
    try:
        error = None
        for _ in range(2):
            try:
                feed = feedparser.parse(url)
            except Exception as e:
                error = e
                continue
            status = feed.get("status", 200)
            if feed.entries or (status < 400 and not feed.get("bozo")):
                return feed
            error = f"HTTP {status}" if status >= 400 else feed.get("bozo_exception")
        reason = error if isinstance(error, str) else type(error).__name__
        log_warning(f"Google 뉴스 RSS 조회 실패: {reason}")
        return feedparser.FeedParserDict(entries=[])
    finally:
        socket.setdefaulttimeout(previous)

def fetch_news() -> List[NewsItem]:
    items: List[NewsItem] = []
    seen: set[str] = set()

    for q in NEWS_QUERIES:
        debug_log(f"Fetching news for query: {q}")
        feed_url = GOOGLE_NEWS_RSS.format(q=q.replace(" ", "%20"))
        feed = parse_feed(feed_url)
        debug_log(f"Found {len(feed.entries)} entries for query: {q}")

        for e in feed.entries:
            title = getattr(e, "title", "").strip()
            link = getattr(e, "link", "").strip()
            published = parse_dt(getattr(e, "published", None))
            source = ""
            if hasattr(e, "source") and e.source:
                source = getattr(e.source, "title", "") or ""
            if not link or link in seen:
                continue
            seen.add(link)
            items.append(NewsItem(title=title, url=link, published_at=published, source=source))

    items.sort(key=lambda x: x.published_at or datetime(1970, 1, 1, tzinfo=timezone.utc), reverse=True)
    return items
