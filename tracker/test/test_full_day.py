"""
하루 전체 흐름 회귀 테스트: 실제 코드로 조간 → 석간 → 통합 정리를 실행하고, 네트워크(GitHub,
CourtListener, 뉴스, Slack, SMTP)만 메모리 대역으로 바꾼다. 여러 번 실행되거나 중간에 실패해도
메일이 종류별로 정확히 한 번 나가는지 확인한다.
"""
import contextlib
import json
import os
import re
import smtplib
import sys
import tempfile
import unittest
from datetime import datetime
from email import message_from_string
from email.header import decode_header, make_header
from pathlib import Path
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import feedparser
import requests

from src import run

KST = ZoneInfo("Asia/Seoul")
TRACKER = Path(__file__).parents[1]
HIT = {
    "docket_id": 1, "caseName": "Author v. AI Corp", "docketNumber": "1:26-cv-00001",
    "dateFiled": "2026-12-30", "suitNature": "820 Copyright", "court": "S.D.N.Y.",
    "absolute_url": "/docket/1/author-v-ai-corp/",
}

DOCKET = {
    "id": 1, "case_name": "Author v. AI Corp", "docket_number": "1:26-cv-00001", "court": "nysd",
    "date_filed": "2026-12-30", "nature_of_suit": "820 Copyright", "absolute_url": HIT["absolute_url"],
}


def reply(data, status=200):
    r = requests.Response()
    r.status_code = status
    r._content = json.dumps(data).encode()
    return r


class World:
    """메모리 안의 GitHub 이슈, 메일함, Slack."""

    def __init__(self):
        self.issues, self.comments, self.slack, self.mails = [], {}, [], []
        self.smtp_down = False

    def get(self, url, params=None, **_):
        params = params or {}
        if "courtlistener.com/api/rest/v4/search" in url:
            return reply({"results": [dict(HIT)]})
        if re.search(r"/dockets/1/$", url):
            return reply(dict(DOCKET))
        if m := re.search(r"/issues/(\d+)/comments$", url):
            return reply(self.comments[int(m[1])] if params.get("page", 1) == 1 else [])
        if url.endswith("/issues"):
            state = params.get("state", "open")
            return reply([i for i in reversed(self.issues)
                          if i["label"] == params["labels"] and state in ("all", i["state"])])
        return reply({}, 404)

    def post(self, url, json=None, **_):
        if m := re.search(r"/issues/(\d+)/comments$", url):
            comment = {"id": sum(map(len, self.comments.values())) + 1, "body": json["body"],
                       "html_url": "https://c", "user": {"login": "github-actions[bot]"},
                       "author_association": "NONE"}
            self.comments[int(m[1])].append(comment)
            return reply(comment, 201)
        if url.endswith("/issues"):
            issue = {"number": len(self.issues) + 1, "title": json["title"], "state": "open",
                     "label": json["labels"][0]}
            self.issues.append(issue)
            self.comments[issue["number"]] = []
            return reply(issue, 201)
        if "slack" in url:
            self.slack.append(json["text"])
            return reply({})
        return reply({}, 404)

    def patch(self, url, json=None, **_):
        number = int(url.rsplit("/", 1)[1])
        if "/issues/comments/" in url:
            next(c for cs in self.comments.values() for c in cs if c["id"] == number).update(json)
        else:
            next(i for i in self.issues if i["number"] == number).update(json)
        return reply({})

    def smtp(self, *_, **__):
        if self.smtp_down:
            raise smtplib.SMTPServerDisconnected("down")
        server = MagicMock()
        server.__enter__.return_value = server
        server.sendmail.side_effect = lambda sender, to, text: self.mails.append(
            str(make_header(decode_header(message_from_string(text)["Subject"]))))
        return server


class FullDayTest(unittest.TestCase):
    def setUp(self):
        self.world = w = World()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(TRACKER)
        env = {
            "PATH": os.environ.get("PATH", ""), "GITHUB_OWNER": "o", "GITHUB_REPO": "r",
            "GITHUB_TOKEN": "t", "SLACK_WEBHOOK_URL": "https://hooks.slack.com/x",
            "COURTLISTENER_TOKEN": "t", "GEMINI_AISUIT_TREND_DAYS": "3", "ENABLE_EMAIL_SENDER": "1",
            "GMAIL_APP_PASSWORD": "p", "DATASET_CATALOG_PATH": str(Path(tmp.name) / "catalog.csv"),
            "GITHUB_STEP_SUMMARY": str(Path(tmp.name) / "summary"),
            # Actions Variable 을 만들지 않으면 빈 문자열로 전달된다.
            "LOOKBACK_DAYS": "", "MORNING_REPORT_HOUR": "", "EVENING_REPORT_HOUR": "",
        }
        self.summary = Path(env["GITHUB_STEP_SUMMARY"])
        for p in (
            patch.dict(os.environ, env, clear=True),
            patch.object(requests, "get", w.get), patch.object(requests, "post", w.post),
            patch.object(requests, "patch", w.patch), patch.object(requests, "head", lambda *a, **k: reply({}, 404)),
            patch.object(smtplib, "SMTP", w.smtp),
            patch.object(feedparser, "parse", lambda url: feedparser.FeedParserDict(entries=[], bozo=False)),
        ):
            p.start()
            self.addCleanup(p.stop)

    def at(self, text, action=None):
        moment = datetime.fromisoformat(text).replace(tzinfo=KST)

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return moment.astimezone(tz) if tz else moment.replace(tzinfo=None)

        modules = [m for name, m in list(sys.modules.items())
                   if name.startswith("src.") and getattr(m, "datetime", None) is datetime]
        with contextlib.ExitStack() as stack:
            for module in modules:
                stack.enter_context(patch.object(module, "datetime", Clock))
            (action or run.main)()

    def kinds(self):
        return ["통합" if "통합" in s else "석간" if "석간" in s else "조간" if "조간" in s else s
                for s in self.world.mails]

    def test_each_mail_is_sent_exactly_once_a_day(self):
        self.at("2026-12-31T06:30")                                   # 조간 시각 전
        self.assertEqual(self.kinds(), [])
        self.at("2026-12-31T07:00")
        self.assertEqual(self.kinds(), ["조간"])
        for hour in ("08:25", "12:25", "18:25"):
            self.at(f"2026-12-31T{hour}")
        self.at("2026-12-31T20:59", run.send_consolidated_email)      # 석간 전에는 보내지 않음
        self.assertEqual(self.kinds(), ["조간"])
        self.at("2026-12-31T21:00")
        self.at("2026-12-31T21:25")
        self.assertEqual(self.kinds(), ["조간", "석간"])
        self.at("2026-12-31T23:00", run.send_consolidated_email)
        self.at("2027-01-01T03:10", run.send_consolidated_email)      # 백업 실행
        self.assertEqual(self.kinds(), ["조간", "석간", "통합"])
        self.at("2027-01-01T07:00")                                   # 다음 날: 이슈 교체
        self.assertEqual(self.kinds(), ["조간", "석간", "통합", "조간"])
        self.assertEqual([i["state"] for i in self.world.issues], ["closed", "open"])

    def test_failed_mail_is_resent_once_by_next_run(self):
        self.world.smtp_down = True
        self.at("2026-12-31T07:00")
        self.assertEqual(self.kinds(), [])
        self.world.smtp_down = False
        self.at("2026-12-31T08:25")
        self.at("2026-12-31T09:25")
        self.assertEqual(self.kinds(), ["조간"])

    def test_evening_missed_until_next_day_is_still_sent(self):
        self.at("2026-12-31T07:00")
        self.at("2027-01-01T00:30")
        self.assertEqual(self.kinds(), ["조간", "석간"])

    def test_run_summary_links_to_the_issue(self):
        self.at("2026-12-31T07:00")
        text = self.summary.read_text(encoding="utf-8")
        self.assertIn("[#1](https://github.com/o/r/issues/1)", text)
        self.assertTrue(self.world.slack)


if __name__ == "__main__":
    unittest.main()
