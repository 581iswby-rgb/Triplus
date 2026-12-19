import json
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from triplus.codex import run_codex_task
from triplus.config import DEFAULT_CONFIG
from triplus.opus import build_prompt, resolve_claude_model, resolve_gemini_model, run_gemini_task, run_opus_review
from triplus.routing import evaluate_route, format_route, rank_codex_models


def _snapshot(gem_pct: float = 85.0, claude_pct: float = 85.0, codex_pct: float = 85.0, allowed: bool = True) -> dict:
    return {
        "antigravity": {"ok": True},
        "codex": {"ok": True, "codex": {"ordinary_usage_allowed": allowed}},
        "routing": {
            "agents": {
                "neon": {"min_remaining_pct": gem_pct, "health": "healthy" if gem_pct >= 20 else "warning"},
                "opus": {"min_remaining_pct": claude_pct, "health": "healthy" if claude_pct >= 20 else "warning"},
                "codex": {"min_remaining_pct": codex_pct, "health": "healthy" if codex_pct >= 20 else "warning"},
            }
        },
    }


class RoutingAndMultiModelTests(unittest.TestCase):
    def _make_executable(self, path: Path, content: str) -> str:
        if sys.platform == "win32":
            popen = subprocess.Popen

            def run_stub(args, **kwargs):
                return popen([sys.executable, *args] if args[0] == str(path) else args, **kwargs)

            launcher = patch.object(subprocess, "Popen", run_stub)
            launcher.start()
            self.addCleanup(launcher.stop)
        path.write_text(content, encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
        return str(path)

    def test_gemini_prefers_4_neon_by_default_and_4_carbon_for_writing(self) -> None:
        code_plan = evaluate_route(task_type="code", tier="T2", quota_snapshot=_snapshot(), cfg=DEFAULT_CONFIG)
        self.assertEqual(code_plan["recommendations"]["gemini"]["family"], "gemini-4-neon")
        self.assertEqual(code_plan["recommendations"]["gemini"]["model"], "gemini-4-neon-medium")
        self.assertEqual(code_plan["engineering_discipline"], "ponytail")

        writing_plan = evaluate_route(task_type="writing", tier="T2", quota_snapshot=_snapshot(), cfg=DEFAULT_CONFIG)
        self.assertEqual(writing_plan["task_type"], "writing")
        self.assertEqual(writing_plan["recommendations"]["gemini"]["family"], "gemini-4-carbon")
        self.assertEqual(writing_plan["recommendations"]["gemini"]["model"], "gemini-4-carbon-medium")
        self.assertEqual(writing_plan["engineering_discipline"], "standard")

        kickoff_prompt, _ = build_prompt("kickoff", "add feature", None)
        final_prompt, _ = build_prompt("final", "verify feature", None)
        self.assertIn("yagni_cuts", kickoff_prompt)
        self.assertIn("Correct", final_prompt)
        self.assertIn("Lean", final_prompt)

    def test_codex_6_2_series_is_downweighted_below_primary_models(self) -> None:
        ranked = rank_codex_models(DEFAULT_CONFIG)
        order = [r["model"] for r in ranked]
        for preferred in ("gpt-6.3-astra", "gpt-6.1-sol", "gpt-6.1-terra", "gpt-6-luna"):
            self.assertLess(order.index(preferred), order.index("gpt-6.2-astra"))
            self.assertLess(order.index(preferred), order.index("gpt-6.2-sol"))
        flagged = {r["model"] for r in ranked if r["downweighted"]}
        self.assertIn("gpt-6.2-astra", flagged)
        self.assertIn("gpt-6.2-sol", flagged)

        for task_type in ("general", "code", "writing", "vision", "review"):
            for tier in ("T1", "T2", "T3"):
                plan = evaluate_route(task_type=task_type, tier=tier, quota_snapshot=_snapshot(), cfg=DEFAULT_CONFIG)
                chosen = plan["recommendations"]["codex"]["model"]
                self.assertFalse(chosen.startswith("gpt-6.2-"), f"Auto-route unexpectedly picked {chosen}")

    def test_vision_routes_to_terra_and_effort_adapts_to_complexity_and_quota(self) -> None:
        vis = evaluate_route(task_type="vision", tier="T2", quota_snapshot=_snapshot(), cfg=DEFAULT_CONFIG)
        self.assertEqual(vis["recommendations"]["codex"]["model"], "gpt-6.1-terra")

        extreme = evaluate_route(
            task_type="code",
            tier="T3",
            complexity="extreme",
            quota_snapshot=_snapshot(),
            cfg=DEFAULT_CONFIG,
        )
        self.assertEqual(extreme["recommendations"]["gemini"]["model"], "gemini-4-neon-xhigh")
        self.assertEqual(extreme["recommendations"]["claude"]["model"], "claude-opus-5-5-high")
        self.assertEqual(extreme["recommendations"]["codex"]["model"], "gpt-6.3-astra")
        self.assertEqual(extreme["recommendations"]["codex"]["effort"], "xhigh")

        low_quota = evaluate_route(
            task_type="code",
            tier="T2",
            quota_snapshot=_snapshot(gem_pct=15.0, claude_pct=15.0, codex_pct=15.0),
            cfg=DEFAULT_CONFIG,
        )
        self.assertEqual(low_quota["recommendations"]["claude"]["family"], "claude-sonnet-5-5")
        self.assertEqual(low_quota["recommendations"]["codex"]["model"], "gpt-6.1-sol")
        self.assertEqual(low_quota["recommendations"]["gemini"]["effort"], "low")
        self.assertIn("Triplus 动态路由建议", format_route(low_quota))

    def test_all_gemini_and_claude_shorthands_resolve_cleanly(self) -> None:
        self.assertEqual(resolve_gemini_model(model="neon", effort="xhigh", task_type="code", cfg=DEFAULT_CONFIG)[2], "gemini-4-neon-xhigh")
        self.assertEqual(resolve_gemini_model(model="carbon", effort="high", task_type="writing", cfg=DEFAULT_CONFIG)[2], "gemini-4-carbon-high")
        self.assertEqual(resolve_gemini_model(model="helium", effort="medium", task_type="general", cfg=DEFAULT_CONFIG)[2], "gemini-helium-medium")
        self.assertEqual(resolve_gemini_model(model="hydrogen", effort="low", task_type="general", cfg=DEFAULT_CONFIG)[2], "gemini-4-hydrogen-low")
        self.assertEqual(resolve_gemini_model(model="orchestrator-neon", effort=None, task_type="general", cfg=DEFAULT_CONFIG)[2], "gemini-pro-orchestrator-neon")
        self.assertEqual(resolve_gemini_model(model="orchestrator-carbon", effort=None, task_type="writing", cfg=DEFAULT_CONFIG)[2], "gemini-pro-orchestrator")

        self.assertEqual(resolve_claude_model(model="opus", effort="high", rcfg=DEFAULT_CONFIG["reviewer"])[2], "claude-opus-5-5-high")
        self.assertEqual(resolve_claude_model(model="sonnet", effort="medium", rcfg=DEFAULT_CONFIG["reviewer"])[2], "claude-sonnet-5-5-medium")
        self.assertEqual(resolve_claude_model(model="claude-sonnet-5-5-low", effort=None, rcfg=DEFAULT_CONFIG["reviewer"])[2], "claude-sonnet-5-5-low")

    def test_gemini_and_sonnet_and_downweighted_codex_mock_execution(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            work = Path(td).resolve() / "proj"
            work.mkdir()

            mock_agy = Path(td).resolve() / "mock_agy.py"
            self._make_executable(
                mock_agy,
                f"""#!{sys.executable}
import json, sys
args = sys.argv[1:]
m = args[args.index("--model") + 1]
if "--json-schema" in args:
    print(json.dumps({{
        "conversation_id": "conv-sonnet-1",
        "status": "SUCCESS",
        "duration_seconds": 0.5,
        "structured_output": {{
            "verdict": "approved",
            "stage": "kickoff",
            "direction_summary": "ok via " + m,
            "tone_and_style": "clear",
            "guardrails": [],
            "risks": [],
            "required_checks": [],
            "revision_requests": []
        }}
    }}))
else:
    print(json.dumps({{
        "conversation_id": "conv-gem-1",
        "status": "SUCCESS",
        "duration_seconds": 0.4,
        "response": "POLISHED_BY_" + m
    }}))
""",
            )

            rc_g, out_g = run_gemini_task(
                prompt="润色技术文档段落",
                task_type="writing",
                effort="medium",
                workdir=work,
                agy_bin=str(mock_agy),
                telemetry_override="",
            )
            self.assertEqual(rc_g, 0, out_g)
            self.assertEqual(out_g["model"], "gemini-4-carbon-medium")
            self.assertEqual(out_g["response"], "POLISHED_BY_gemini-4-carbon-medium")

            rc_c, out_c = run_opus_review(
                prompt="轻量代码评审",
                stage="kickoff",
                model="sonnet",
                effort="medium",
                workdir=work,
                agy_bin=str(mock_agy),
                telemetry_override="",
            )
            self.assertEqual(rc_c, 0, out_c)
            self.assertEqual(out_c["model"], "claude-sonnet-5-5-medium")
            self.assertIn("claude-sonnet-5-5-medium", out_c["review"]["direction_summary"])

            mock_codex = Path(td).resolve() / "mock_codex.py"
            self._make_executable(
                mock_codex,
                f"""#!{sys.executable}
import json, pathlib, sys
args = sys.argv[1:]
out_file = pathlib.Path(args[args.index("-o") + 1])
out_file.write_text("OK_62", encoding="utf-8")
print(json.dumps({{"type": "thread.started", "thread_id": "00000000-0000-7000-8000-000000000002"}}))
print(json.dumps({{"type": "turn.completed", "usage": {{"input_tokens": 1, "output_tokens": 1}}}}))
""",
            )
            rc_x, out_x = run_codex_task(
                model="gpt-6.2-sol",
                effort="low",
                workdir=work,
                prompt="test 6.2 explicit call",
                codex_bin=str(mock_codex),
                telemetry_override="",
            )
            self.assertEqual(rc_x, 0, out_x)
            self.assertTrue(any("调低权重" in w for w in out_x["warnings"]))


if __name__ == "__main__":
    unittest.main()
