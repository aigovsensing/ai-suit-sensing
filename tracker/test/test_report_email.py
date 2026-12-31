import os
import unittest
from unittest.mock import MagicMock, patch

from src import github_issue, news_digest, report_email, run
from src.news_digest import _Article, _Cluster, _render_category, to_email_markdown

PENDING = "<!-- report-email:morning:pending -->"
SENT = "<!-- report-email:morning:sent -->"
BODY = "## 🗓️ (조간뉴스: 2026-12-31) 6일간의 AI학습데이터 소송 동향\n\n본문"
BOT = {"login": "github-actions[bot]"}
ENABLED = {"ENABLE_EMAIL_SENDER": "1", "ENABLE_EMAIL_MORNING": "1", "ENABLE_EMAIL_EVENING": "1"}


class _FakeIssue:
    """이슈 댓글을 메모리에 보관하는 GitHub API 대역."""

    def __init__(self):
        self.comments = []

    def create(self, owner, repo, token, issue_no, body):
        comment = {"id": len(self.comments) + 1, "body": body, "user": BOT}
        self.comments.append(comment)
        return comment

    def update(self, owner, repo, token, comment_id, body):
        self.comments[comment_id - 1]["body"] = body


class ReportEmailTest(unittest.TestCase):
    def setUp(self):
        self.issue = _FakeIssue()
        self.send = MagicMock(return_value=True)
        for p in (
            patch.dict(os.environ, ENABLED),
            patch.object(report_email, "create_comment", self.issue.create),
            patch.object(report_email, "update_comment", self.issue.update),
            patch.object(report_email, "send_email_report", self.send),
            patch.object(report_email.time, "sleep"),
        ):
            p.start()
            self.addCleanup(p.stop)

    def publish(self):
        return report_email.publish_report("o", "r", "t", 1, BODY, BODY, "morning", 6)

    def retry(self, comments=None, report_type="morning"):
        return report_email.retry_unsent_report(
            "o", "r", "t", self.issue.comments if comments is None else comments,
            report_type, "https://example.com/1", 6,
        )

    def test_success_is_marked_sent_and_never_resent(self):
        self.assertTrue(self.publish())
        self.assertEqual(self.issue.comments[0]["body"], f"{BODY}\n\n{SENT}")
        self.assertFalse(self.retry())
        self.assertEqual(self.send.call_count, 1)

    def test_failed_email_is_resent_once_with_same_content(self):
        self.send.return_value = False
        self.assertFalse(self.publish())
        self.assertFalse(self.retry())  # 여전히 실패 → pending 유지
        self.assertTrue(self.issue.comments[0]["body"].endswith(PENDING))

        self.send.return_value = True
        self.assertTrue(self.retry())
        self.assertFalse(self.retry())
        self.assertEqual(self.send.call_count, 3)
        subject, body = self.send.call_args.args
        self.assertEqual(subject, "[AI 학습데이터 소송] 2026-12-31 조간 | 소송 동향 (최근 6일간)")
        self.assertEqual(body, BODY)
        self.assertEqual(len(self.issue.comments), 1)

    def test_exception_while_sending_leaves_report_pending(self):
        self.send.side_effect = OSError("smtp down")
        self.assertFalse(self.publish())
        self.assertTrue(self.issue.comments[0]["body"].endswith(PENDING))

    def test_marking_sent_is_retried(self):
        flaky = MagicMock(side_effect=[OSError("502"), None])
        with patch.object(report_email, "update_comment", flaky):
            self.assertTrue(self.publish())
        self.assertEqual(flaky.call_count, 2)

    def test_disabled_email_posts_untracked_comment(self):
        with patch.dict(os.environ, {"ENABLE_EMAIL_MORNING": "0"}):
            self.assertFalse(self.publish())
        self.assertEqual(self.issue.comments[0]["body"], BODY)
        self.assertFalse(self.retry())  # 나중에 켜도 지난 리포트는 보내지 않는다
        self.send.assert_not_called()

    def test_ignores_legacy_other_type_quoted_and_untrusted_comments(self):
        tagged = f"{BODY}\n\n{PENDING}"
        self.assertFalse(self.retry([{"id": 1, "body": BODY, "user": BOT}]))
        self.assertFalse(self.retry([{"id": 1, "body": tagged, "user": BOT}], "evening"))
        self.assertFalse(self.retry([{"id": 1, "body": f"{tagged}\n답글", "user": BOT}]))
        outsider = {"id": 1, "body": tagged, "user": {"login": "x"}, "author_association": "NONE"}
        self.assertFalse(self.retry([outsider]))
        self.send.assert_not_called()


class EmailMarkdownConversionTest(unittest.TestCase):
    def test_converted_comment_equals_original_email_version(self):
        clusters = []
        for i in range(news_digest.TOP_N + 3):
            arts = [
                _Article(title=f"기사 {i}-{j}", raw_title="", url=f"https://n.example/{i}/{j}", source="s", published_at=None)
                for j in range(i % 3 + 1)
            ]
            clusters.append(_Cluster(arts))
        url = "https://github.com/o/r/issues/1"
        with patch.object(news_digest, "translate_to_korean", return_value=""):
            github_md = _render_category("2.1 (국내)", clusters)
            email_md = _render_category("2.1 (국내)", clusters, for_email=True, issue_url=url)
        self.assertIn("<details>", github_md)
        self.assertEqual(to_email_markdown(github_md, url), email_md)


class ListCommentsPaginationTest(unittest.TestCase):
    def test_reads_every_page(self):
        def get(url, headers, params, timeout):
            start = (params["page"] - 1) * params["per_page"]
            return MagicMock(json=lambda: [{"id": i} for i in range(start, min(start + 100, 130))])

        with patch.object(github_issue.requests, "get", side_effect=get):
            self.assertEqual(len(github_issue.list_comments("o", "r", "t", 1)), 130)


class CallSiteTest(unittest.TestCase):
    """run.main / 이슈 Close 경로가 실제로 재발송을 호출하는지 확인한다."""

    def test_run_resends_both_reports_without_regenerating(self):
        comments = [
            {"id": 1, "body": f"{BODY}\n\n{PENDING}", "user": BOT},
            {"id": 2, "body": "## 🧠 (석간뉴스: 2026-12-31) 요약\n\n<!-- report-email:evening:pending -->", "user": BOT},
        ]
        env = {
            **ENABLED, "GITHUB_OWNER": "o", "GITHUB_REPO": "r", "GITHUB_TOKEN": "t",
            "SLACK_WEBHOOK_URL": "https://slack.invalid", "DEBUG": "1", "LOOKBACK_DAYS": "6",
            "GEMINI_AISUIT_TREND_DAYS": "6", "MORNING_REPORT_HOUR": "0", "EVENING_REPORT_HOUR": "0",
            "GENERATE_STATS": "0", "PREVIOUS_ITEM_DEDUP_DAYS": "", "GEMINI_DAILY_REPORT_IMAGEGEN": "",
            "DATASET_CATALOG_PATH": "",
        }
        empty = {name: MagicMock(return_value=[]) for name in (
            "build_complaint_documents_from_hits",
            "build_case_summaries_from_hits", "build_case_summaries_from_docket_numbers",
            "build_case_summaries_from_case_titles", "build_documents_from_docket_ids",
            "fetch_news", "load_known_cases", "build_lawsuits_from_news", "close_other_daily_issues",
        )}
        send, update, generate = MagicMock(return_value=True), MagicMock(), MagicMock()
        with patch.dict(os.environ, env), patch.multiple(
            run, search_all_queries=MagicMock(return_value=([], 0)),
            find_or_create_issue=MagicMock(return_value=1), create_comment=MagicMock(),
            list_comments=MagicMock(return_value=comments), post_to_slack=MagicMock(),
            generate_trend_summary=generate, **empty,
        ), patch.object(report_email, "send_email_report", send), \
                patch.object(report_email, "update_comment", update), \
                patch("src.trend.generate_daily_report_from_data", generate):
            run.main()
        self.assertEqual(
            [c.kwargs["report_type"] for c in send.call_args_list], ["morning", "evening"]
        )
        self.assertEqual([c.args[3] for c in update.call_args_list], [1, 2])
        generate.assert_not_called()

    def test_close_path_resends_evening(self):
        comments = [{"id": 7, "body": "(석간뉴스: 2026-12-30)\n\n<!-- report-email:evening:pending -->", "user": BOT}]
        send, update = MagicMock(return_value=True), MagicMock()
        with patch.dict(os.environ, ENABLED), patch.multiple(
            github_issue,
            list_issues_by_label=MagicMock(return_value=[{"title": "T (2026-12-30 Wed)", "number": 5}]),
            list_comments=MagicMock(return_value=comments), create_comment=MagicMock(),
            generate_consolidated_report=MagicMock(return_value="x"), comment_and_close_issue=MagicMock(),
        ), patch.object(report_email, "send_email_report", send), \
                patch.object(report_email, "update_comment", update):
            closed = github_issue.close_other_daily_issues("o", "r", "t", "l", "T", "T (2026-12-31 Thu)", 6, "u")
        self.assertEqual(closed, [5])
        send.assert_called_once()
        self.assertEqual(update.call_args.args[3], 7)


if __name__ == "__main__":
    unittest.main()
