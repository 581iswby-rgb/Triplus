import copy
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from triplus import cli, config, doctor, opus, quota
from triplus.config import DEFAULT_CONFIG
from triplus.gemini_cli import classify_agy_fallback_reason, parse_gemini_cli_output
from triplus.routing import evaluate_route, format_route


def _snap(gem_pct: float | None = 85.0, *, ag_ok: bool = True, cli_avail: bool = True) -> dict:
    return {
        "antigravity": {"ok": ag_ok},
        "codex": {"ok": True, "codex": {"ordinary_usage_allowed": True}},
        "routing": {
            "agents": {
                "neon": {
                    "min_remaining_pct": gem_pct,
                    "health": "healthy" if (gem_pct or 0) > 20 else "critical",
                    "fallback_cli_available": cli_avail,
                },
                "opus": {"min_remaining_pct": 85.0, "health": "healthy"},
                "codex": {"min_remaining_pct": 85.0, "health": "healthy"},
            }
        },
    }


class GeminiCliFallbackTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {
            "TRIPLUS_CONFIG": str(Path(tmp.name) / "nonexistent-config.json"),
            "TRIPLUS_SECRETS_FILE": "",
            "TRIPLUS_QUOTA_CACHE_FILE": "",
        })
        env.start()
        self.addCleanup(env.stop)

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

    def test_routing_1a_2a_3a_thresholds_and_writing_preservation(self) -> None:
        # 15% (between crit 10% and warn 20%): stays on agy and steps down effort
        mid = evaluate_route(task_type="code", tier="T2", quota_snapshot=_snap(15.0), cfg=DEFAULT_CONFIG)
        self.assertEqual(mid["recommendations"]["gemini"]["backend"], "agy")
        self.assertEqual(mid["recommendations"]["gemini"]["family"], "gemini-4-neon")
        self.assertEqual(mid["recommendations"]["gemini"]["effort"], "low")

        # 10% (<= crit 10%): Neon switches to gemini-cli with auto model (3A)
        crit_code = evaluate_route(task_type="code", tier="T2", quota_snapshot=_snap(10.0), cfg=DEFAULT_CONFIG)
        g_code = crit_code["recommendations"]["gemini"]
        self.assertEqual(g_code["backend"], "gemini-cli")
        self.assertEqual(g_code["model"], "gemini-cli (auto)")
        self.assertIsNone(g_code["cli_model"])
        self.assertEqual(g_code["replaces_agy_family"], "gemini-4-neon")
        self.assertIn("backend=gemini-cli", format_route(crit_code))

        # 2A: writing at 5% (> 0%) stays on agy 4 Carbon (degraded to low)
        crit_write = evaluate_route(task_type="writing", tier="T2", quota_snapshot=_snap(5.0), cfg=DEFAULT_CONFIG)
        g_write = crit_write["recommendations"]["gemini"]
        self.assertEqual(g_write["backend"], "agy")
        self.assertEqual(g_write["family"], "gemini-4-carbon")
        self.assertEqual(g_write["model"], "gemini-4-carbon-low")

        # 2A: writing at 0% falls back to gemini-cli
        zero_write = evaluate_route(task_type="writing", tier="T2", quota_snapshot=_snap(0.0), cfg=DEFAULT_CONFIG)
        self.assertEqual(zero_write["recommendations"]["gemini"]["backend"], "gemini-cli")
        self.assertEqual(zero_write["recommendations"]["gemini"]["replaces_agy_family"], "gemini-4-carbon")

        # Antigravity down: switches to gemini-cli
        ag_down = evaluate_route(task_type="general", tier="T2", quota_snapshot=_snap(None, ag_ok=False), cfg=DEFAULT_CONFIG)
        self.assertEqual(ag_down["recommendations"]["gemini"]["backend"], "gemini-cli")

        # Custom configured cli model per effort (3A opt-in pin)
        custom_cfg = copy.deepcopy(DEFAULT_CONFIG)
        custom_cfg["gemini"]["cli_fallback"]["models_by_effort"]["high"] = "gemini-2.5-pro"
        pinned = evaluate_route(task_type="code", tier="T3", quota_snapshot=_snap(8.0), cfg=custom_cfg)
        self.assertEqual(pinned["recommendations"]["gemini"]["cli_model"], "gemini-2.5-pro")
        self.assertEqual(pinned["recommendations"]["gemini"]["model"], "gemini-2.5-pro")

    def test_quota_compute_routing_surfaces_neon_cli_fallback(self) -> None:
        ag_low = {
            "ok": True,
            "gemini": {"five_hour": {"remaining_pct": 8.0}, "weekly": {"remaining_pct": 50.0}},
            "claude": {"five_hour": {"remaining_pct": 80.0}, "weekly": {"remaining_pct": 80.0}},
        }
        cx_ok = {
            "ok": True,
            "codex": {"ordinary_usage_allowed": True, "five_hour": {"remaining_pct": 80.0}, "weekly": {"remaining_pct": 80.0}},
        }
        routing = quota.compute_routing(
            ag_low, cx_ok, warn_threshold=20.0, crit_threshold=10.0, gemini_cli_available=True
        )
        neon = routing["agents"]["neon"]
        self.assertEqual(neon["active_backend"], "gemini-cli")
        self.assertEqual(neon["recommended_policy"], "fallback-gemini-cli")
        self.assertTrue(neon["fallback_cli_available"])
        self.assertTrue(any("Gemini CLI" in adv for adv in routing["advisories"]))

    def test_parse_gemini_cli_stream_json_and_single_json(self) -> None:
        stream = "\n".join([
            json.dumps({"type": "init", "session_id": "gem-sess-1", "model": "gemini-2.5-pro"}),
            json.dumps({"type": "message", "role": "assistant", "content": "Hello ", "delta": True}),
            json.dumps({"type": "message", "role": "assistant", "content": "World", "delta": True}),
            json.dumps({"type": "result", "status": "success", "stats": {"total_tokens": 42}}),
        ])
        parsed = parse_gemini_cli_output(stream)
        self.assertEqual(parsed["session_id"], "gem-sess-1")
        self.assertEqual(parsed["model"], "gemini-2.5-pro")
        self.assertEqual(parsed["response"], "Hello World")
        self.assertEqual(parsed["usage"]["total_tokens"], 42)
        self.assertEqual(parsed["status"], "success")

        single = json.dumps({"response": "SINGLE_OK", "stats": {"tokens": 7}})
        parsed_single = parse_gemini_cli_output(single)
        self.assertEqual(parsed_single["response"], "SINGLE_OK")
        self.assertEqual(parsed_single["status"], "success")

    def test_fallback_requires_an_actual_quota_error(self) -> None:
        self.assertIsNone(classify_agy_fallback_reason(error_text="cannot open quota.json"))
        self.assertEqual(classify_agy_fallback_reason(error_text={"code": 429}), "agy_quota_exhausted")

    def test_empty_replacement_list_disables_neon_fallback(self) -> None:
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["gemini"]["cli_fallback"]["replaces_families"] = []
        route = evaluate_route(task_type="code", tier="T2", quota_snapshot=_snap(5), cfg=cfg)
        self.assertEqual(route["recommendations"]["gemini"]["backend"], "agy")
        routing = quota.compute_routing(
            {"ok": True, "gemini": {"five_hour": {"remaining_pct": 5.0}}}, {"ok": False},
            warn_threshold=20.0, crit_threshold=10.0, gemini_cli_available=True, cfg=cfg,
        )
        self.assertEqual(routing["agents"]["neon"]["active_backend"], "agy")

    def test_cli_response_validation_and_model_detection(self) -> None:
        with tempfile.TemporaryDirectory() as td, patch("subprocess.Popen") as popen:
            work = Path(td).resolve()
            popen.return_value.returncode = 0
            for output in ({"type": "init"}, {"response": "  "}, {"status": "error", "response": "partial"}):
                popen.return_value.communicate.return_value = (json.dumps(output), "")
                rc, out = opus.run_gemini_task(
                    prompt="test", backend="gemini-cli", workdir=work, gemini_bin="gemini", telemetry_override="",
                )
                self.assertEqual(rc, 1, out)
                self.assertFalse(out["ok"])
            payload = {"model": "auto", "response": "完成", "stats": {"models": {"selected-model": {}}}}
            popen.return_value.communicate.return_value = (json.dumps(payload, indent=2), "")
            rc, out = opus.run_gemini_task(
                prompt="test", backend="gemini-cli", workdir=work, gemini_bin="gemini", telemetry_override="",
            )
            self.assertEqual(rc, 0, out)
            self.assertEqual(out["model"], "selected-model")
            self.assertEqual(out["response"], "完成")

    def test_unresolved_batch_is_not_launched(self) -> None:
        with tempfile.TemporaryDirectory() as td, patch("subprocess.Popen") as popen:
            work = Path(td).resolve()
            shim = work / "gemini.cmd"
            shim.write_text("@echo off", encoding="utf-8")
            rc, out = opus.run_gemini_task(
                prompt="test", backend="gemini-cli", workdir=work, gemini_bin=str(shim), telemetry_override="",
            )
            self.assertEqual(rc, 2, out)
            self.assertIn("批处理入口", out["error"])
            popen.assert_not_called()

    def test_modified_skill_copy_is_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as td, patch.object(Path, "home", return_value=Path(td)), \
                patch.object(Path, "symlink_to", side_effect=OSError):
            src = Path(td) / "skill"
            src.mkdir()
            (src / "SKILL.md").write_text("original", encoding="utf-8")
            target, status = cli._sync_gemini_cli_skill(src)
            self.assertEqual(status, "copied")
            self.assertEqual(cli._sync_gemini_cli_skill(src)[1], "copied")
            (target / "SKILL.md").write_text("edited", encoding="utf-8")
            with self.assertRaises(ValueError):
                cli._sync_gemini_cli_skill(src)
            self.assertEqual(cli._sync_gemini_cli_skill(src, remove=True)[1], "preserved-unmanaged")
            self.assertEqual((target / "SKILL.md").read_text(encoding="utf-8"), "edited")
            (target / "SKILL.md").write_text("original", encoding="utf-8")
            self.assertEqual(cli._sync_gemini_cli_skill(src, remove=True)[1], "removed")
            self.assertFalse(target.exists())

    def test_runtime_auto_fallback_from_agy_quota_error_and_session_guard(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            work = Path(td).resolve() / "proj"
            work.mkdir()
            telemetry = Path(td).resolve() / "runs.jsonl"

            mock_agy_429 = Path(td).resolve() / "mock_agy_429.py"
            self._make_executable(
                mock_agy_429,
                f"""#!{sys.executable}
import json, sys
print(json.dumps({{"status": "ERROR", "error": "429 RESOURCE_EXHAUSTED: Gemini bucket quota exceeded"}}))
sys.exit(1)
""",
            )

            mock_gemini = Path(td).resolve() / "mock_gemini.py"
            self._make_executable(
                mock_gemini,
                f"""#!{sys.executable}
import json, sys
args = sys.argv[1:]
prompt = sys.stdin.read()
assert "--output-format" in args and "stream-json" in args
assert "--approval-mode" in args
assert "-m" not in args, f"3A default should omit -m, got {{args}}"
mode = args[args.index("--approval-mode") + 1]
print(json.dumps({{"type": "init", "session_id": "gem-fallback-1", "model": "auto-gemini"}}))
print(json.dumps({{"type": "message", "role": "assistant", "content": f"CLI_OK:{{mode}}:{{'REVIEW' in prompt}}", "delta": True}}))
print(json.dumps({{"type": "result", "status": "success", "stats": {{"total_tokens": 12}}}}))
""",
            )

            # 1. Auto fallback succeeds when agy hits 429
            rc, out = opus.run_gemini_task(
                prompt="REVIEW architecture",
                task_type="code",
                effort="medium",
                mode="plan",
                backend="auto",
                workdir=work,
                agy_bin=str(mock_agy_429),
                gemini_bin=str(mock_gemini),
                telemetry_override=str(telemetry),
            )
            self.assertEqual(rc, 0, out)
            self.assertEqual(out["backend"], "gemini-cli")
            self.assertEqual(out["fallback_from"], "agy")
            self.assertEqual(out["fallback_reason"], "agy_quota_exhausted")
            self.assertEqual(out["replaced_agy_model"], "gemini-4-neon-medium")
            self.assertEqual(out["response"], "CLI_OK:plan:True")
            self.assertEqual(out["conversation_id"], "gem-fallback-1")
            logged = json.loads(telemetry.read_text(encoding="utf-8").splitlines()[-1])
            self.assertEqual(logged["backend"], "gemini-cli")
            self.assertEqual(logged["fallback_from"], "agy")

            # 2. Cross-backend session guard: agy conversation_id must NEVER be passed to gemini --resume
            rc_conv, out_conv = opus.run_gemini_task(
                prompt="continue",
                task_type="code",
                conversation_id="agy-conv-123",
                backend="auto",
                workdir=work,
                agy_bin=str(mock_agy_429),
                gemini_bin=str(mock_gemini),
                telemetry_override="",
            )
            self.assertEqual(rc_conv, 1)
            self.assertEqual(out_conv["backend"], "agy")
            self.assertTrue(any("跨后端会话不互通" in w for w in out_conv["warnings"]))

            # 3. --mode auto safely degrades to auto_edit unless --allow-yolo is passed
            rc_auto, out_auto = opus.run_gemini_task(
                prompt="REVIEW",
                mode="auto",
                backend="gemini-cli",
                workdir=work,
                gemini_bin=str(mock_gemini),
                telemetry_override="",
            )
            self.assertEqual(rc_auto, 0, out_auto)
            self.assertEqual(out_auto["approval_mode"], "auto_edit")
            self.assertEqual(out_auto["response"], "CLI_OK:auto_edit:True")
            self.assertTrue(any("yolo" in w for w in out_auto["warnings"]))

            rc_yolo, out_yolo = opus.run_gemini_task(
                prompt="REVIEW",
                mode="auto",
                allow_yolo=True,
                backend="gemini-cli",
                workdir=work,
                gemini_bin=str(mock_gemini),
                telemetry_override="",
            )
            self.assertEqual(rc_yolo, 0, out_yolo)
            self.assertEqual(out_yolo["approval_mode"], "yolo")

            # 4. Flag injection on --cli-model is rejected
            rc_bad, out_bad = opus.run_gemini_task(
                prompt="hi",
                backend="gemini-cli",
                cli_model="--approval-mode=yolo",
                workdir=work,
                gemini_bin=str(mock_gemini),
                telemetry_override="",
            )
            self.assertEqual(rc_bad, 2)
            self.assertIn("无效的 Gemini CLI 模型名", out_bad["error"])

    def test_check_quota_pre_fallback_skips_agy_when_below_critical(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            work = Path(td).resolve() / "proj"
            work.mkdir()

            mock_gemini = Path(td).resolve() / "mock_gemini.py"
            self._make_executable(
                mock_gemini,
                f"""#!{sys.executable}
import json, sys
_ = sys.stdin.read()
print(json.dumps({{"response": "PRECHECK_CLI_OK", "stats": {{"total_tokens": 5}}}}))
""",
            )
            low_ag = {
                "ok": True,
                "gemini": {"five_hour": {"remaining_pct": 8.0}, "weekly": {"remaining_pct": 40.0}},
                "claude": {"five_hour": {"remaining_pct": 90.0}, "weekly": {"remaining_pct": 90.0}},
            }
            with patch("triplus.quota.fetch_antigravity_quota", return_value=low_ag), \
                    patch("triplus.opus.invoke_agy") as mock_agy_call:
                rc, out = opus.run_gemini_task(
                    prompt="audit code",
                    task_type="code",
                    check_quota=True,
                    workdir=work,
                    agy_bin="/nonexistent-unused",
                    gemini_bin=str(mock_gemini),
                    telemetry_override="",
                )
            self.assertEqual(rc, 0, out)
            mock_agy_call.assert_not_called()
            self.assertEqual(out["backend"], "gemini-cli")
            self.assertEqual(out["response"], "PRECHECK_CLI_OK")

            # Cross-backend session guard also applies in pre-check mode
            with patch("triplus.quota.fetch_antigravity_quota", return_value=low_ag), \
                    patch("triplus.opus.invoke_agy") as mock_agy_call2:
                rc_guard, out_guard = opus.run_gemini_task(
                    prompt="audit code",
                    task_type="code",
                    check_quota=True,
                    conversation_id="agy-conv-999",
                    workdir=work,
                    agy_bin="/nonexistent-unused",
                    gemini_bin=str(mock_gemini),
                    telemetry_override="",
                )
            self.assertEqual(rc_guard, 2)
            self.assertIn("会话 ID 不互通", out_guard["error"])
            mock_agy_call2.assert_not_called()

    def test_timeout_terminates_gemini_cli_process_tree(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            work = Path(td).resolve() / "proj"
            work.mkdir()
            sleeper = Path(td).resolve() / "mock_slow_gemini.py"
            self._make_executable(
                sleeper,
                f"""#!{sys.executable}
import sys, time
_ = sys.stdin.read()
time.sleep(10)
""",
            )
            rc, out = opus.run_gemini_task(
                prompt="slow task",
                backend="gemini-cli",
                timeout=1,
                workdir=work,
                gemini_bin=str(sleeper),
                telemetry_override="",
            )
            self.assertEqual(rc, 1)
            self.assertFalse(out["ok"])
            self.assertIn("超时", out["error"])

    def test_windows_gemini_discovery_and_npm_shim_stdin_safety(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            # 1. Discovery on win32 finds %APPDATA%/npm/gemini.cmd
            npm_cmd = root / "npm" / "gemini.cmd"
            npm_cmd.parent.mkdir(parents=True)
            npm_cmd.touch()
            with patch.object(sys, "platform", "win32"), patch("shutil.which", return_value=None), \
                    patch.dict(os.environ, {"APPDATA": str(root), "LOCALAPPDATA": str(root), "USERPROFILE": str(root), "TRIPLUS_GEMINI_BIN": ""}):
                self.assertEqual(config.find_gemini_binary(), str(npm_cmd))

            # 2. npm shim bypassed to node.exe + prompt delivered strictly on stdin
            shim = root / "gemini.CmD"
            node = root / "node.exe"
            entry = root / "node_modules" / "@google" / "gemini-cli" / "cli.js"
            entry.parent.mkdir(parents=True)
            node.touch()
            entry.touch()
            shim.write_text(
                r'@"%~dp0\node.exe" "%~dp0\node_modules\@google\gemini-cli\cli.js" %*',
                encoding="utf-8",
            )
            evil_prompt = "& echo PWNED > marker.txt"
            with patch("subprocess.Popen") as mock_popen:
                mock_popen.return_value.communicate.return_value = (
                    json.dumps({"response": "SAFE_OK", "stats": {}}),
                    "",
                )
                mock_popen.return_value.returncode = 0
                mock_popen.return_value.stdin = None
                mock_popen.return_value.stdout = None
                mock_popen.return_value.stderr = None
                rc, out = opus.run_gemini_task(
                    prompt=evil_prompt,
                    backend="gemini-cli",
                    workdir=root,
                    gemini_bin=str(shim),
                    telemetry_override="",
                )
            self.assertEqual(rc, 0, out)
            argv = mock_popen.call_args.args[0]
            self.assertEqual(argv[:2], [str(node), str(entry)])
            self.assertNotIn(evil_prompt, " ".join(argv))
            self.assertIn(evil_prompt, mock_popen.return_value.communicate.call_args.kwargs["input"])

    def test_install_uninstall_with_gemini_cli_skill_and_doctor_non_degrading(self) -> None:
        with tempfile.TemporaryDirectory() as td, patch.object(Path, "home", return_value=Path(td)), \
                patch.dict(os.environ, {"TRIPLUS_CONFIG": str(Path(td) / "config.json")}), patch("builtins.print"):
            # Install with Gemini CLI skill registration
            self.assertEqual(cli.main(["install", "--with-gemini-cli", "--init-config"]), 0)
            skill_target = Path(td) / ".gemini" / "skills" / "triplus"
            self.assertTrue((skill_target / "SKILL.md").is_file())

            # Doctor sees gemini_cli_skill as PASS and stays overall OK when optional gemini_cli is absent
            with patch.object(doctor, "find_agy_binary", return_value="/fake/agy"), \
                    patch.object(doctor, "find_codex_binary", return_value="/fake/codex"), \
                    patch.object(doctor, "find_gemini_binary", return_value=None), \
                    patch.object(doctor, "_cmd_line", return_value=(True, "1.0.0")):
                rep = doctor.run_doctor(probe_quota=False, cfg=DEFAULT_CONFIG)
            checks = {c["name"]: c for c in rep["checks"]}
            self.assertFalse(checks["gemini_cli"]["ok"])
            self.assertTrue(checks["gemini_cli_skill"]["ok"])
            self.assertTrue(rep["ok"], rep)

            # Uninstall with --with-gemini-cli removes managed skill cleanly
            self.assertEqual(cli.main(["uninstall", "--with-gemini-cli"]), 0)
            self.assertFalse(skill_target.exists() or skill_target.is_symlink())

            # Unmanaged directory must be preserved on uninstall
            skill_target.mkdir(parents=True)
            (skill_target / "custom.txt").write_text("keep", encoding="utf-8")
            self.assertEqual(cli.main(["uninstall", "--with-gemini-cli"]), 0)
            self.assertTrue((skill_target / "custom.txt").is_file())


if __name__ == "__main__":
    unittest.main()
