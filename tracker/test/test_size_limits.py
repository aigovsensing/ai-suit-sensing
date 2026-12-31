import unittest
from unittest.mock import MagicMock, patch

from src import email_sender as es
from src import github_issue as gi
from src import report_email as re_mail

TAG = "<!-- report-email:morning:pending -->"


class CommentLimitTest(unittest.TestCase):
    def test_short_comment_is_unchanged(self):
        self.assertEqual(gi.fit_comment("a\n" + TAG), "a\n" + TAG)

    def test_long_comment_fits_and_keeps_tag_and_structure(self):
        body = "<details>\n<summary>기사</summary>\n\n" + "| 기사 | 링크 |\n" * 9000 + "</details>\n\n" + TAG
        fitted = gi.fit_comment(body)
        self.assertLessEqual(len(fitted), gi.COMMENT_LIMIT)
        self.assertTrue(fitted.endswith(TAG))
        self.assertEqual(fitted.count("<details"), fitted.count("</details>"))
        self.assertIn("생략했습니다", fitted)

    def test_one_huge_line_is_still_cut(self):
        self.assertLessEqual(len(gi.fit_comment("가" * 200000)), gi.COMMENT_LIMIT)

    def publish(self, github_body, email_body):
        created = MagicMock(return_value={"id": 1})
        with patch.multiple(re_mail, create_comment=created, update_comment=MagicMock(),
                            is_email_enabled=MagicMock(return_value=True),
                            send_email_report=MagicMock(return_value=True)) as _:
            sent = re_mail.publish_report("o", "r", "t", 1, github_body, email_body, "morning")
        return sent, created.call_args.args[-1]

    def test_oversized_digest_posts_short_version_and_still_mails(self):
        sent, comment = self.publish("x\n" * 40000, "(조간뉴스: 2026-12-31)\n주요 기사")
        self.assertTrue(sent)
        self.assertIn("주요 기사", comment)
        self.assertTrue(comment.endswith(TAG))
        self.assertLess(len(comment), 1000)

    def test_oversized_email_variant_is_cut_too(self):
        _, comment = self.publish("x\n" * 40000, "y\n" * 40000)
        self.assertLessEqual(len(comment), gi.COMMENT_LIMIT)
        self.assertTrue(comment.endswith(TAG))


class EmailSizeTest(unittest.TestCase):
    def html(self, rows):
        content = "| 사건 | 원고 | 피고 | 법원 |\n|---|---|---|---|\n" + "| A v. B | Author | Corp | S.D.N.Y. |\n" * rows
        return es._markdown_to_html(content), es._markdown_to_html(content, compact=True)

    def test_compact_style_is_much_smaller_with_same_text(self):
        from bs4 import BeautifulSoup

        normal, compact = self.html(300)
        self.assertLess(len(compact), len(normal) * 0.7)
        self.assertEqual(BeautifulSoup(normal, "html.parser").text, BeautifulSoup(compact, "html.parser").text)


if __name__ == "__main__":
    unittest.main()
