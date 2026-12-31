import io
import os
import smtplib
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch

from src import health_check as hc


class HealthCheckTest(unittest.TestCase):
    def main(self, checks):
        with tempfile.TemporaryDirectory() as tmp:
            path, out = Path(tmp) / "s", io.StringIO()
            with patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(path)}), \
                    patch.object(hc, "CHECKS", checks), redirect_stdout(out):
                code = hc.main()
            return code, path.read_text(encoding="utf-8") + out.getvalue()

    def test_only_failures_fail_the_run(self):
        good = [("a", lambda: (hc.OK, "")), ("b", lambda: (hc.SKIP, "")), ("c", lambda: (hc.WARN, ""))]
        self.assertEqual(self.main(good)[0], 0)
        self.assertEqual(self.main(good + [("d", lambda: (hc.FAIL, ""))])[0], 1)

    def test_transient_error_is_rechecked(self):
        check = MagicMock(side_effect=[OSError(), (hc.OK, "")])
        self.assertEqual(hc.run_check(check, sleep=lambda s: None)[0], hc.OK)

    def test_error_details_do_not_leak_addresses(self):
        def broken():
            raise smtplib.SMTPAuthenticationError(535, b"someone@example.com rejected")

        code, text = self.main([("Gmail", broken)])
        self.assertEqual(code, 1)
        self.assertIn("SMTPAuthenticationError (535)", text)
        self.assertNotIn("example.com", text)

    def test_repository_email_config_is_valid(self):
        env = {"ENABLE_EMAIL_SENDER": "1", "ENABLE_EMAIL_MORNING": "1",
               "ENABLE_EMAIL_EVENING": "1", "ENABLE_EMAIL_CONSOLIDATED": "1"}
        with patch.dict(os.environ, env):
            status, detail = hc.check_email_config()
        self.assertEqual(status, hc.OK, detail)
        self.assertNotIn("@", detail)

    def test_gmail_check_never_sends_mail(self):
        server = MagicMock()
        with patch.dict(os.environ, {"ENABLE_EMAIL_SENDER": "1", "GMAIL_APP_PASSWORD": "p"}), \
                patch.object(hc.smtplib, "SMTP") as smtp:
            smtp.return_value.__enter__.return_value = server
            self.assertEqual(hc.check_gmail_login()[0], hc.OK)
        server.login.assert_called_once()
        server.sendmail.assert_not_called()


if __name__ == "__main__":
    unittest.main()
