import datetime as dt
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from triplus.quota import collect_snapshot, compute_routing, fetch_codex_quota, render_html


class QuotaTests(unittest.TestCase):
    def _make_executable(self, path: Path, content: str) -> str:
        if sys.platform == "win32":
            # CreateProcess does not interpret a Python shebang. Still run a real child.
            popen = subprocess.Popen

            def run_stub(args, **kwargs):
                return popen([sys.executable, *args] if args[0] == str(path) else args, **kwargs)

            launcher = patch.object(subprocess, "Popen", run_stub)
            launcher.start()
            self.addCleanup(launcher.stop)
        path.write_text(content, encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
        return str(path)

    def test_codex_app_server_heavy_stderr_does_not_deadlock(self) -> None:
        """Simulate a noisy codex app-server emitting >90KB on stderr before responding."""
        with tempfile.TemporaryDirectory() as td:
            stub = Path(td) / "mock_codex.py"
            self._make_executable(
                stub,
                f"""#!{sys.executable}
import json, sys
sys.stderr.write("NOISY_STDERR_LINE_" + ("X" * 95000) + "\\n")
sys.stderr.flush()
for line in sys.stdin:
    msg = json.loads(line)
    m = msg.get("method")
    if m == "initialize":
        print(json.dumps({{"jsonrpc": "2.0", "id": msg["id"], "result": {{"ok": True}}}}), flush=True)
    elif m == "account/rateLimits/read":
        print(json.dumps({{
            "jsonrpc": "2.0",
            "id": msg["id"],
            "result": {{
                "accountId": "SHOULD_BE_REDACTED",
                "ordinaryUsageAllowed": True,
                "rateLimits": {{
                    "planType": "plus",
                    "primary": {{"usedPercent": 40, "windowDurationMins": 300, "resetsAt": 1900000000}},
                    "secondary": {{"usedPercent": 25, "windowDurationMins": 10080, "resetsAt": 1900500000}}
                }},
                "rateLimitsByLimitId": {{}},
                "rateLimitResetCredits": {{"availableCount": 1, "credits": []}}
            }}
        }}), flush=True)
""",
            )
            now = dt.datetime.now(dt.timezone.utc)
            res = fetch_codex_quota(now, codex_bin=str(stub), timeout=10)
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["codex"]["five_hour"]["remaining_pct"], 60.0)
            self.assertEqual(res["codex"]["weekly"]["remaining_pct"], 75.0)
            self.assertNotIn("SHOULD_BE_REDACTED", json.dumps(res))

    def test_low_quota_triggers_downgrade_and_critical_routing(self) -> None:
        ag_ok = {
            "ok": True,
            "gemini": {"five_hour": {"remaining_pct": 85.0}, "weekly": {"remaining_pct": 90.0}},
            "claude": {"five_hour": {"remaining_pct": 8.0}, "weekly": {"remaining_pct": 50.0}},
        }
        cx_low = {
            "ok": True,
            "codex": {
                "ordinary_usage_allowed": True,
                "five_hour": {"remaining_pct": 15.0},
                "weekly": {"remaining_pct": 60.0},
            },
        }
        routing = compute_routing(ag_ok, cx_low, warn_threshold=20.0, crit_threshold=10.0)
        self.assertEqual(routing["agents"]["codex"]["recommended_high_model"], "gpt-6.1-sol")
        self.assertEqual(routing["agents"]["codex"]["health"], "warning")
        self.assertEqual(routing["agents"]["opus"]["recommended_policy"], "skip-quota-low")
        self.assertEqual(routing["overall_status"], "critical")

    def test_html_escapes_xss_payloads_in_snapshot(self) -> None:
        snap = {
            "schema_version": "1.0",
            "collected_at_utc": "2026-12-15T10:00:00Z",
            "collected_at_local": "2026-12-15 02:00:00 PST",
            "compact_bar": "N -- · O -- · C --",
            "antigravity": {"ok": False, "error": "</script><img src=x onerror=alert(1)>", "gemini": None, "claude": None},
            "codex": {"ok": False, "error": "<script>alert('xss')</script>", "codex": None},
            "routing": {
                "overall_status": "warning",
                "warn_threshold_pct": 20.0,
                "critical_threshold_pct": 10.0,
                "agents": {"neon": {}, "opus": {}, "codex": {"recommended_high_model": "<bad>", "locked_low_model": "gpt-6.1-sol"}},
                "advisories": [],
            },
            "recent_runs": [],
            "bucket_disclosure": "test",
        }
        doc = render_html(snap, mode="inline")
        self.assertNotIn("</script><img", doc)
        self.assertNotIn("<script>alert('xss')</script>", doc)
        self.assertIn("\\u003c/script\\u003e", doc)
        self.assertIn("function esc(v)", doc)

    @patch.dict(os.environ, TRIPLUS_WIDGET_CACHE_FILE="")
    def test_partial_failure_isolation_via_collect_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bad_agy = Path(td) / "bad_agy.py"
            self._make_executable(bad_agy, f"#!{sys.executable}\nimport sys; sys.exit(1)\n")
            good_codex = Path(td) / "good_codex.py"
            self._make_executable(
                good_codex,
                f"""#!{sys.executable}
import json, sys
for line in sys.stdin:
    msg = json.loads(line)
    if msg.get("method") == "initialize":
        print(json.dumps({{"jsonrpc": "2.0", "id": msg["id"], "result": {{}}}}), flush=True)
    elif msg.get("method") == "account/rateLimits/read":
        print(json.dumps({{"jsonrpc": "2.0", "id": msg["id"], "result": {{
            "ordinaryUsageAllowed": True,
            "rateLimits": {{"planType": "plus", "primary": {{"usedPercent": 20, "windowDurationMins": 300}}, "secondary": {{"usedPercent": 10, "windowDurationMins": 10080}}}},
            "rateLimitsByLimitId": {{}},
            "rateLimitResetCredits": {{"availableCount": 0, "credits": []}}
        }}}}), flush=True)
""",
            )
            snap = collect_snapshot(agy_bin=str(bad_agy), codex_bin=str(good_codex), runs_file=Path(td) / "none.jsonl")
            self.assertFalse(snap["antigravity"]["ok"])
            self.assertTrue(snap["codex"]["ok"])
            self.assertEqual(snap["codex"]["codex"]["five_hour"]["remaining_pct"], 80.0)


if __name__ == "__main__":
    unittest.main()
