"""대시보드 화면·통계가 함께 쓰는 값 정리 규칙 (표준 라이브러리만 사용).

CSV 는 사람과 LLM 이 함께 채우므로 같은 뜻의 값이 여러 표기로 들어온다
(미국/US/USA, 'Meta Platforms, Inc.'/Meta ...). 원본 CSV 는 그대로 두고
화면에 내보낼 때만 정리한다.
"""
import re
from collections import Counter

from collector.relevance import ai_related

_COUNTRIES = {
    "미국": ("us", "usa", "u.s.", "u.s.a.", "united states", "united states of america", "미합중국"),
    "한국": ("kr", "korea", "south korea", "republic of korea", "대한민국"),
    "영국": ("uk", "gb", "u.k.", "united kingdom", "england"),
    "독일": ("de", "germany"),
    "프랑스": ("fr", "france"),
    "캐나다": ("ca", "canada"),
    "일본": ("jp", "japan"),
    "중국": ("cn", "china"),
    "인도": ("in", "india"),
    "이탈리아": ("it", "italy"),
    "스페인": ("es", "spain"),
    "이스라엘": ("il", "israel"),
    "호주": ("au", "australia"),
    "스위스": ("ch", "switzerland"),
    "네덜란드": ("nl", "netherlands"),
    "브라질": ("br", "brazil"),
    "헝가리": ("hu", "hungary"),
    "덴마크": ("dk", "denmark"),
    "나이지리아": ("ng", "nigeria"),
}
_COUNTRY_ALIAS = {alias: name for name, aliases in _COUNTRIES.items() for alias in aliases}


def country(value):
    text = str(value or "").strip()
    return _COUNTRY_ALIAS.get(text.lower(), text)


def first_url(value):
    """메모가 섞인 칸에서 첫 웹 주소만 꺼낸다. 없으면 빈 문자열."""
    match = re.search(r"https?://[^\s<>\"'|]+", str(value or ""))
    if not match:
        return ""
    url = match.group().rstrip(".,;")
    # 문장 괄호가 따라온 경우만 떼고, 주소에 포함된 괄호 쌍은 남긴다.
    while url.endswith(")") and url.count(")") > url.count("("):
        url = url[:-1]
    return url


# ---------------------------------------------------------------------------
# 피고
# ---------------------------------------------------------------------------
_SUFFIX = (r"(?:inc|incorporated|llc|l\.l\.c|pbc|ltd|limited|corp|corporation|co|company|"
           r"lp|l\.p|llp|plc|gmbh|ag|a/s|s\.a|n\.v|b\.v|pte|pty)")
_SUFFIX_ONLY = re.compile(rf"^{_SUFFIX}\.?$", re.I)
_SUFFIX_TAIL = re.compile(rf"[\s,]+(?:(?:and|&)\s+)?{_SUFFIX}\.?$", re.I)
# 회사가 아니라 '별지 목록', '성명불상' 등을 뜻하는 값
_NOT_A_PARTY = re.compile(
    r"^(?:unknown|n/?a|none|기타|미상|미확인|불명|-+|does?\b.*|john does?.*|.*\bschedule\s+[\"']?a[\"']?.*|"
    r"(?:the )?(?:individuals|partnerships|unincorporated associations|business entities)\b.*)$", re.I)
_ALIASES = {
    "meta platforms": "Meta", "facebook": "Meta",
    "alphabet": "Google", "alphabet(google)": "Google", "google(alphabet)": "Google",
    "google deepmind": "Google",
    "openai opco": "OpenAI", "openai foundation": "OpenAI", "openai holdings": "OpenAI",
    "openai global": "OpenAI", "openai gp": "OpenAI", "openai group": "OpenAI",
    "openai startup fund": "OpenAI",
    "meta platofrms": "Meta", "x.ai": "xAI", "perplexity ai": "Perplexity",
    "united states of america": "United States",
    "amazon.com": "Amazon", "amazon web services": "Amazon",
    "nvidia": "Nvidia", "openai": "OpenAI", "suno ai": "Suno",
}


def _company(name):
    name = re.sub(r"\bet\.? al\b\.?", "", name, flags=re.I)
    name = re.sub(r"\s*(?:외|등)(?:\s*\d+\s*(?:명|인|개사|사))?$", "", name.strip()).strip(" .\"'")
    while True:
        shorter = _SUFFIX_TAIL.sub("", name).strip(" ,.")
        if shorter == name or not shorter:
            break
        name = shorter
    alias = _ALIASES.get(name.lower())
    if alias:
        return alias
    if len(name) > 4 and name.isupper():
        name = " ".join(w.lower() if w in ("OF", "AND", "THE", "FOR") else w if "." in w else w.capitalize()
                        for w in name.split())
    return name


def defendants(value):
    """'Meta Platforms, Inc., OpenAI, LLC' → ['Meta', 'OpenAI'] (한 소송에서 같은 회사는 한 번만)."""
    names, seen = [], set()
    for part in re.split(r"[,;·\n]", str(value or "")):
        part = part.strip()
        if not part or _SUFFIX_ONLY.match(part) or _NOT_A_PARTY.match(part):
            continue
        name = _company(re.sub(r"^(?:and|&)\s+", "", part, flags=re.I))
        if not name or _NOT_A_PARTY.match(name) or name.lower() in seen:
            continue
        seen.add(name.lower())
        names.append(name)
    return names


# ---------------------------------------------------------------------------
# 분류
# ---------------------------------------------------------------------------
DATA_GROUPS = {
    "Authors/Books": ["book", "text", "novel", "author", "책", "도서", "저서", "글", "문학", "작가"],
    "Music/Recordings": ["music", "audio", "song", "recording", "음악", "음원", "노래", "오디오", "가수"],
    "Visual Art": ["image", "art", "picture", "photo", "drawing", "painting", "이미지", "그림", "사진", "미술", "예술", "작품"],
    "Video/Film": ["video", "movie", "film", "youtube", "비디오", "영상", "영화", "유튜브"],
    "Voice/Likeness": ["voice", "face", "likeness", "biometric", "목소리", "얼굴", "초상", "음성"],
    "News": ["news", "article", "journalism", "뉴스", "기사", "언론"],
    "Publishers": ["publish", "publisher", "press", "출판", "신문사"],
    "Code/Software": ["code", "software", "programming", "github", "코드", "소프트웨어", "프로그래밍", "깃허브"],
}
CLAIM_GROUPS = {
    "Direct copyright": ["direct", "copyright infringement", "저작권 침해", "복제", "무단 사용", "무단 수집"],
    "Vicarious infringement": ["vicarious", "대위"],
    "Contributory infringement": ["contributory", "기여", "방조"],
    "Inducement": ["inducement", "유도", "권장"],
    "DMCA": ["dmca", "digital millennium", "저작권 보호"],
    "Latham Act": ["latham", "lanham", "상표", "부정경쟁"],
    "Sate law claims": ["state law", "common law", "주법", "관습법", "불공정", "퍼블리시티"],
}


def _group(value, groups, other):
    text = str(value or "").strip().lower()
    if not text or text == "unknown":
        return ""
    for name, keywords in groups.items():
        if any(keyword in text for keyword in keywords):
            return name
    return other


def status_group(value):
    """'종결 (2026-05-19)' 처럼 날짜·사유가 붙은 상태를 한 항목으로 모은다."""
    text = re.sub(r"\s*\([^)]*\)", "", str(value or "")).strip()
    if text.lower() == "unknown":
        return ""
    return {"종결": "사건 종결", "판결": "판결 선고", "진행 중": "진행중"}.get(text, text)


_EVIDENCE_FIELDS = ("case_name", "plaintiff", "defendant", "reason", "summary", "history", "result",
                    "remarks", "target_data", "target_product")


def annotate(cases):
    """화면과 통계가 똑같은 분류를 쓰도록 분류 결과를 각 소송에 붙인다."""
    spelling = {}
    for case in cases:
        case["country"] = country(case.get("country"))
        case["url"] = first_url(case.get("url"))
        case["defendants"] = defendants(case.get("defendant"))
        case["claim_group"] = _group(case.get("reason"), CLAIM_GROUPS, "기타")
        case["data_group"] = _group(case.get("target_data"), DATA_GROUPS, "Other")
        case["status_group"] = status_group(case.get("status"))
        case["ai_related"] = ai_related(*(case.get(field) for field in _EVIDENCE_FIELDS))
        for name in case["defendants"]:
            spelling.setdefault(name.lower(), Counter())[name] += 1
    # 대소문자만 다른 회사명은 가장 많이 쓰인 표기로 통일한다.
    best = {key: names.most_common(1)[0][0] for key, names in spelling.items()}
    for case in cases:
        case["defendants"] = [best[name.lower()] for name in case["defendants"]]
    return cases


def statistics(cases, top=15):
    """통계 카드 자료. annotate() 를 거친 소송 목록을 받는다."""
    result = {}
    for key, field in (("claim", "claim_group"), ("defendant", "defendants"), ("country", "country"),
                       ("decision", "status_group"), ("target_data", "data_group")):
        counts, total = Counter(), 0
        for case in cases:
            values = case.get(field) or []
            values = [values] if isinstance(values, str) else values
            values = [v for v in values if v and v.lower() != "unknown"]
            if values:
                total += 1
                counts.update(values)
        result[key] = {"data": dict(counts.most_common(top)), "total": total}
    return result
