import os
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from src import fetch, utils

RSS = (b'<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>'
       b"<item><title>News</title><link>https://a</link></item></channel></rss>")


class FeedTest(unittest.TestCase):
    """실제 로컬 서버로, 응답이 없는 서버에서도 멈추지 않는지 확인한다."""

    def setUp(self):
        p = patch.dict(os.environ, {"no_proxy": "127.0.0.1", "NO_PROXY": "127.0.0.1"})
        p.start()
        self.addCleanup(p.stop)

    def serve(self, handler):
        server = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(server.close)

        def loop():
            while True:
                try:
                    conn, _ = server.accept()
                except OSError:
                    return
                handler(conn)

        threading.Thread(target=loop, daemon=True).start()
        return f"http://127.0.0.1:{server.getsockname()[1]}/rss"

    def test_reads_feed(self):
        def handler(conn):
            conn.recv(4096)
            conn.sendall(b"HTTP/1.0 200 OK\r\nContent-Type: text/xml\r\n\r\n" + RSS)
            conn.close()

        self.assertEqual([e.title for e in fetch.parse_feed(self.serve(handler)).entries], ["News"])

    def test_silent_server_times_out_and_returns_empty(self):
        held = []
        with patch.object(fetch, "FEED_TIMEOUT", 0.3):
            feed = fetch.parse_feed(self.serve(held.append))
        self.assertEqual(feed.entries, [])
        self.assertEqual(len(held), 2)  # 한 번 재시도
        self.assertIsNone(socket.getdefaulttimeout())

    def test_error_response_is_retried(self):
        calls = []

        def handler(conn):
            calls.append(1)
            conn.recv(4096)
            conn.sendall(b"HTTP/1.0 503 Unavailable\r\nContent-Type: text/html\r\n\r\n<html></html>")
            conn.close()

        self.assertEqual(fetch.parse_feed(self.serve(handler)).entries, [])
        self.assertEqual(len(calls), 2)


class UtilsTest(unittest.TestCase):
    def test_env_int_falls_back(self):
        for raw, expected in (("3", 3), ("", 6), (" ", 6), ("abc", 6)):
            with patch.dict(os.environ, {"LOOKBACK_DAYS": raw}):
                self.assertEqual(utils.env_int("LOOKBACK_DAYS", 6), expected)

    def test_step_summary_is_appended(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "summary"
            with patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(path)}):
                utils.write_step_summary("a")
                utils.write_step_summary("b")
            self.assertEqual(path.read_text(encoding="utf-8"), "a\n\nb\n\n")


if __name__ == "__main__":
    unittest.main()
