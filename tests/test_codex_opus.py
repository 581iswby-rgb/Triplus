import json
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from triplus.codex import run_codex_task
from triplus.opus import run_opus_review


class CodexAndOpusTests(unittest.TestCase):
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

    def test_codex_blocks_disallowed_model_and_danger_sandbox_and_bad_resume_id(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            work = Path(td).resolve() / "proj"
            work.mkdir()

            rc, out = run_codex_task(model="gpt-9.9-unknown", workdir=work, prompt="hi", telemetry_override="")
            self.assertEqual(rc, 2)
            self.assertIn("白名单", out["error"])

            rc, out = run_codex_task(
                model="gpt-6.3-astra",
                sandbox="danger-full-access",
                workdir=work,
                prompt="hi",
                telemetry_override="",
            )
            self.assertEqual(rc, 2)
            self.assertIn("danger-full-access", out["error"])

            rc, out = run_codex_task(
                model="gpt-6.1-sol",
                workdir=work,
                resume_thread_id="--evil-flag",
                prompt="hi",
                telemetry_override="",
            )
            self.assertEqual(rc, 2)
            self.assertIn("thread_id", out["error"])

            rc, out = run_codex_task(
                model="gpt-6.1-sol",
                workdir=work,
                add_dirs=["/etc"],
                prompt="hi",
                telemetry_override="",
            )
            self.assertEqual(rc, 2)
            self.assertIn("--add-dir", out["error"])

    def test_codex_mock_exec_and_resume_detects_file_changes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            work = Path(td).resolve() / "proj"
            work.mkdir()
            (work / "existing.txt").write_text("v1\n", encoding="utf-8")

            mock_codex = Path(td).resolve() / "mock_codex.py"
            self._make_executable(
                mock_codex,
                f"""#!{sys.executable}
import json, pathlib, sys
args = sys.argv[1:]
out_idx = args.index("-o") + 1
out_file = pathlib.Path(args[out_idx])
prompt = sys.stdin.read()
if "resume" in args:
    assert "--" in args, f"Expected -- separator in {{args}}"
    pathlib.Path("existing.txt").write_text("v2-updated\\n", encoding="utf-8")
    out_file.write_text("RESUMED_OK", encoding="utf-8")
else:
    assert "-s" in args and "workspace-write" in args
    pathlib.Path("created.py").write_text("print('hi')\\n", encoding="utf-8")
    out_file.write_text("EXEC_OK", encoding="utf-8")
print(json.dumps({{"type": "thread.started", "thread_id": "00000000-0000-7000-8000-000000000001"}}))
print(json.dumps({{"type": "turn.completed", "usage": {{"input_tokens": 10, "output_tokens": 5}}}}))
""",
            )

            rc1, r1 = run_codex_task(
                model="gpt-6.1-sol",
                effort="low",
                workdir=work,
                prompt="create file",
                codex_bin=str(mock_codex),
                telemetry_override="",
            )
            self.assertEqual(rc1, 0, r1)
            self.assertEqual(r1["file_changes"]["added"], ["created.py"])
            self.assertEqual(r1["last_message"], "EXEC_OK")

            rc2, r2 = run_codex_task(
                model="gpt-6.1-sol",
                effort="low",
                workdir=work,
                resume_thread_id=r1["thread_id"],
                prompt="update existing",
                codex_bin=str(mock_codex),
                telemetry_override="",
            )
            self.assertEqual(rc2, 0, r2)
            self.assertEqual(r2["mode"], "resume")
            self.assertEqual(r2["file_changes"]["modified"], ["existing.txt"])
            self.assertEqual(r2["last_message"], "RESUMED_OK")

    def test_opus_validates_id_truncates_prompt_and_parses_structured_verdict(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            work = Path(td).resolve() / "proj"
            work.mkdir()

            rc_bad, out_bad = run_opus_review(
                prompt="test",
                conversation_id="--inject",
                workdir=work,
                telemetry_override="",
            )
            self.assertEqual(rc_bad, 2)
            self.assertIn("conversation_id", out_bad["error"])

            mock_agy = Path(td).resolve() / "mock_agy.py"
            self._make_executable(
                mock_agy,
                f"""#!{sys.executable}
import json, sys
args = sys.argv[1:]
assert "--mode" in args and "plan" in args
assert "--disable-slash-commands" not in args
print(json.dumps({{
    "conversation_id": "conv-abc-123",
    "status": "SUCCESS",
    "duration_seconds": 1.2,
    "structured_output": {{
        "verdict": "approved",
        "stage": "kickoff",
        "direction_summary": "ok",
        "tone_and_style": "concise",
        "guardrails": ["no secrets"],
        "risks": [],
        "required_checks": ["run unittest"],
        "revision_requests": []
    }}
}}))
""",
            )
            rc_ok, out_ok = run_opus_review(
                prompt="A" * 2000,
                stage="kickoff",
                effort="low",
                workdir=work,
                cfg={"reviewer": {"max_prompt_chars": 1200, "models_by_effort": {"low": "claude-opus-5-5-low"}}},
                agy_bin=str(mock_agy),
                telemetry_override="",
            )
            self.assertEqual(rc_ok, 0, out_ok)
            self.assertTrue(out_ok["ok"])
            self.assertEqual(out_ok["review"]["verdict"], "approved")
            self.assertTrue(any("截断" in w for w in out_ok["warnings"]))


if __name__ == "__main__":
    unittest.main()
