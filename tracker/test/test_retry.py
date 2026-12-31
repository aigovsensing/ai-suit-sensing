import smtplib
import unittest
from unittest.mock import MagicMock, patch

import requests

from src import courtlistener, email_sender
from src.retry import send_with_retry


def response(status, retry_after=None):
    r = requests.Response()
    r.status_code = status
    r._content = b'{"ok": true}'
    if retry_after:
        r.headers["Retry-After"] = str(retry_after)
    return r


class RetryTest(unittest.TestCase):
    def send(self, *results, **kwargs):
        self.waits = []
        self.sender = MagicMock(side_effect=results)
        return send_with_retry(self.sender, sleep=self.waits.append, **kwargs)

    def test_transient_errors_are_retried(self):
        ok = response(200)
        self.assertIs(self.send(response(503), requests.Timeout(), ok), ok)
        self.assertEqual(self.waits, [2, 4])

    def test_last_failure_reaches_the_caller(self):
        self.assertEqual(self.send(*[response(500)] * 3).status_code, 500)
        with self.assertRaises(requests.ConnectionError):
            self.send(*[requests.ConnectionError()] * 3)

    def test_client_errors_are_not_retried(self):
        self.assertEqual(self.send(response(401)).status_code, 401)

    def test_retry_after_is_respected_but_not_forever(self):
        self.send(response(429, 7), response(200))
        self.assertEqual(self.waits, [7])
        self.assertEqual(self.send(response(429, 3600)).status_code, 429)
        self.assertEqual(self.waits, [])

    def test_posting_is_not_repeated_when_it_may_have_succeeded(self):
        self.assertEqual(self.send(response(502), idempotent=False).status_code, 502)
        with self.assertRaises(requests.ReadTimeout):
            self.send(requests.ReadTimeout(), idempotent=False)
        self.assertEqual(self.send(requests.ConnectTimeout(), response(201), idempotent=False).status_code, 201)


class CourtListenerOutageTest(unittest.TestCase):
    def test_stops_retrying_during_outage_and_recovers(self):
        with patch.object(courtlistener.requests, "get", return_value=response(503)) as get:
            for _ in range(5):
                self.assertIsNone(courtlistener._get("https://x"))
            self.assertEqual(get.call_count, 3 * 3 + 2)
        with patch.object(courtlistener.requests, "get", return_value=response(200)):
            self.assertEqual(courtlistener._get("https://x"), {"ok": True})
        self.assertEqual(courtlistener._consecutive_failures, 0)


class SmtpConnectTest(unittest.TestCase):
    def connect(self, login_results):
        server = MagicMock()
        server.login.side_effect = login_results
        with patch.object(email_sender.smtplib, "SMTP", return_value=server) as smtp:
            try:
                return email_sender._connect_smtp("h", 587, "s", "p"), smtp.call_count
            except smtplib.SMTPException as e:
                return e, smtp.call_count

    def test_dropped_connection_is_retried(self):
        result, calls = self.connect([smtplib.SMTPServerDisconnected("x"), None])
        self.assertEqual(calls, 2)
        self.assertNotIsInstance(result, Exception)

    def test_wrong_password_is_not_retried(self):
        result, calls = self.connect([smtplib.SMTPAuthenticationError(535, b"bad")])
        self.assertIsInstance(result, smtplib.SMTPAuthenticationError)
        self.assertEqual(calls, 1)


if __name__ == "__main__":
    unittest.main()
