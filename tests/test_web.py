import http.client
import json
import socket
import threading
import unittest

from http.server import ThreadingHTTPServer
from unittest.mock import patch

from triplus.web import create_dashboard_server


class WebDashboardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.mock_snap = {
            "schema_version": "1.0",
            "collected_at_utc": "2026-12-15T10:00:00Z",
            "collected_at_local": "2026-12-15 02:00:00 PST",
            "compact_bar": "N 90% · O 95% · C 70%",
            "antigravity": {
                "ok": True,
                "error": None,
                "gemini": {"five_hour": {"remaining_pct": 90.0}, "weekly": {"remaining_pct": 95.0}},
                "claude": {"five_hour": {"remaining_pct": 95.0}, "weekly": {"remaining_pct": 98.0}},
            },
            "codex": {
                "ok": True,
                "error": None,
                "codex": {
                    "plan_type": "plus",
                    "ordinary_usage_allowed": True,
                    "five_hour": {"remaining_pct": 70.0},
                    "weekly": {"remaining_pct": 80.0},
                    "reset_credits_available": 1,
                },
            },
            "routing": {
                "overall_status": "healthy",
                "warn_threshold_pct": 20.0,
                "critical_threshold_pct": 10.0,
                "agents": {"neon": {}, "opus": {}, "codex": {"recommended_high_model": "gpt-6.3-astra", "locked_low_model": "gpt-6.1-sol"}},
                "advisories": ["ok"],
            },
            "recent_runs": [],
            "bucket_disclosure": "bucket test",
        }
        try:
            self.server = create_dashboard_server(port=0, snapshot_fn=lambda: self.mock_snap)
        except PermissionError as exc:
            # Some offline sandboxes forbid bind(). Keep the same HTTP handler,
            # client, bytes and assertions on a connected local socket pair.
            if exc.errno not in (1, 13):
                raise
            with patch("triplus.web.ThreadingHTTPServer", self._unbound_server):
                self.server = create_dashboard_server(port=0, snapshot_fn=lambda: self.mock_snap)
            self.addCleanup(self.server.server_close)
            self.port = 8765
            self.thread = None
            return
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.thread.join, 2)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def _unbound_server(self, address, handler):
        self.assertEqual(address, ("127.0.0.1", 0))
        return ThreadingHTTPServer(address, handler, bind_and_activate=False)

    def _connection(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(conn.close)
        if self.thread is None:
            def connect_pair():
                client, server = socket.socketpair()
                client.settimeout(5)
                self.server.process_request(server, ("127.0.0.1", self.port))
                conn.sock = client
            conn.connect = connect_pair
        return conn

    def test_loopback_html_and_api_and_security_headers(self) -> None:
        conn = self._connection()
        conn.request("GET", "/", headers={"Host": f"127.0.0.1:{self.port}"})
        resp = conn.getresponse()
        body = resp.read().decode("utf-8")
        self.assertEqual(resp.status, 200)
        self.assertEqual(resp.getheader("X-Content-Type-Options"), "nosniff")
        self.assertEqual(resp.getheader("Cache-Control"), "no-store")
        self.assertIn("default-src 'none'", resp.getheader("Content-Security-Policy") or "")
        self.assertIn("/api/quota", body)
        self.assertIn("Triplus concentric quota rings", body)

        conn.request("GET", "/api/quota", headers={"Host": f"localhost:{self.port}"})
        resp2 = conn.getresponse()
        data = json.loads(resp2.read().decode("utf-8"))
        self.assertEqual(resp2.status, 200)
        self.assertEqual(data["compact_bar"], "N 90% · O 95% · C 70%")
        conn.close()

    def test_rejects_dns_rebinding_host_header(self) -> None:
        conn = self._connection()
        conn.request("GET", "/api/quota", headers={"Host": "evil.attacker.example:8765"})
        resp = conn.getresponse()
        resp.read()
        self.assertEqual(resp.status, 403)
        conn.close()


if __name__ == "__main__":
    unittest.main()
