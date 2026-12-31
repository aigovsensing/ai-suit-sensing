import email
import io
import json
import os
import smtplib
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch

from src import email_sender as es
from src import health_check as hc

SECRET = {"sender": "s@secret.com", "receivers": ["a@secret.com"]}
ENV = {"ENABLE_EMAIL_SENDER": "1", "ENABLE_EMAIL_MORNING": "1", "GMAIL_APP_PASSWORD": "app-password"}


class EmailConfigTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(Path(__file__).parents[1])

    def load(self, value):
        with patch.dict(os.environ, {"EMAIL_CONFIG_JSON": value}), redirect_stdout(io.StringIO()) as out:
            return (*es.load_email_config(), out.getvalue())

    def test_secret_takes_priority(self):
        config, source, _ = self.load(json.dumps(SECRET))
        self.assertEqual((config, source), (SECRET, "secret"))

    def test_missing_or_broken_secret_falls_back_to_file(self):
        for value, warned in (("", False), ("{broken", True), ("[]", True), ('{"receivers": []}', True)):
            config, source, output = self.load(value)
            self.assertEqual(source, "file")
            self.assertTrue(config["sender"])
            self.assertEqual("EMAIL_CONFIG_JSON" in output, warned)
            self.assertNotIn("broken", output)

    def send(self, error=None, content="본문"):
        server = MagicMock()
        server.__enter__.return_value = server
        server.sendmail.side_effect = error
        with patch.dict(os.environ, {**ENV, "EMAIL_CONFIG_JSON": json.dumps(SECRET), "DEBUG": "1",
                                     "GITHUB_OWNER": "o", "GITHUB_REPO": "r", "GITHUB_TOKEN": "t"}), \
                patch.object(es.smtplib, "SMTP", return_value=server), \
                patch("src.github_issue.find_or_create_issue", return_value=1), \
                patch("src.github_issue.create_comment") as comment, \
                redirect_stdout(io.StringIO()) as out:
            result = es.send_email_report("제목", content, report_type="morning")
        issue = comment.call_args.args[-1] if comment.called else ""
        return result, server, out.getvalue(), issue

    def test_secret_receivers_get_the_mail_and_stay_out_of_logs(self):
        result, server, log, _ = self.send()
        self.assertTrue(result)
        self.assertEqual(server.sendmail.call_args.args[1], ["a@secret.com"])
        self.assertNotIn("secret.com", log)

    def test_large_mail_is_sent_under_gmail_clip_limit(self):
        def mailed(rows):
            content = "| 사건 | 원고 |\n|---|---|\n" + "| A v. B | Author |\n" * rows
            result, server, log, _ = self.send(content=content)
            self.assertTrue(result)
            message = email.message_from_string(server.sendmail.call_args.args[2])
            html = next(p for p in message.walk() if p.get_content_type() == "text/html")
            return html.get_payload(decode=True), log

        html, log = mailed(500)
        self.assertLess(len(html), es._GMAIL_CLIP_BYTES)
        self.assertEqual(html.count(b"A v. B"), 500)
        self.assertNotIn("Gmail 에서", log)
        self.assertIn("Gmail 에서", mailed(3000)[1])

    def test_failure_log_and_public_issue_hide_addresses(self):
        result, _, log, issue = self.send(smtplib.SMTPRecipientsRefused({"a@secret.com": (550, b"no a@secret.com")}))
        self.assertFalse(result)
        self.assertIn("SMTPRecipientsRefused", issue)
        self.assertNotIn("secret.com", log + issue)

    def test_health_check_reports_broken_secret(self):
        for value, status in ((json.dumps(SECRET), hc.OK), ("{broken", hc.WARN)):
            with patch.dict(os.environ, {**ENV, "ENABLE_EMAIL_EVENING": "0", "ENABLE_EMAIL_CONSOLIDATED": "0",
                                         "EMAIL_CONFIG_JSON": value}), redirect_stdout(io.StringIO()):
                self.assertEqual(hc.check_email_config()[0], status)


if __name__ == "__main__":
    unittest.main()
