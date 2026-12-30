"""Offline Windows contract tests. Run on any host, without npm or PowerShell."""

import ast
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from unittest.mock import Mock, patch

from triplus import cli, codex, config, doctor, opus, quota, security

ROOT = Path(__file__).resolve().parents[1]
PROFILE = r"C:\Users\alice"
ENV = {
    "SystemDrive": "C:", "SystemRoot": r"C:\Windows", "windir": r"E:\OS",
    "ProgramFiles": r"D:\Programs", "ProgramFiles(x86)": r"D:\Programs32",
    "ProgramData": r"E:\Shared Data", "USERPROFILE": PROFILE,
    "APPDATA": r"F:\Roaming", "LOCALAPPDATA": r"F:\Local",
}
PROMPT = '& echo PWNED > marker.txt'


class WindowsPathTests(unittest.TestCase):
    def test_forbidden_windows_paths(self):
        blocked = [
            "C:\\", "c:/", "D:\\", "Z:/repo/..", "C:", r"C:relative", r"\Windows",
            r"\\?\C:\Windows", r"\\.\C:\repo", "//?/D:/repo", r"\\server\share", "//server/share/repo",
            r"C:\PROGRA~1", r"D:\work\WINDOW~12\src", r"C:\PROGRA~1\..\repo",
            r"C:\Windows", "c:/wInDoWs/", r"C:\projects\..\Windows\temp", r"%systemROOT%\System32",
            r"e:\os\drivers", r"C:\Program Files", r"c:\program files (X86)\app", r"C:\ProgramData",
            r"D:\Programs", r"d:\Programs32\bin", r"E:\Shared Data\stuff", r"F:\roaming\NPM",
            r"F:\Local\Triplus", PROFILE, PROFILE + "\\", r"%userprofile%\.ssh", r"C:\Windows.\x",
            r"C:\Windows \x", r"D:\vault\file", r"D:\work\file:stream", r"%USERPROFILE%\private",
        ]
        for sub in (".ssh", ".gnupg", ".aws", ".kube", ".codex", ".gemini", ".docker",
                    r"AppData\Roaming\triplus", r"AppData\Local\triplus", r"AppData\Roaming\npm"):
            blocked.extend([PROFILE + "\\" + sub, PROFILE.lower() + "\\" + sub.upper() + "\\child\\"])
        for raw in blocked:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                security.validate_windows_path_rules(raw, env=ENV, extra_forbidden=("d:/Vault/", "~/private"))

    def test_custom_system_drive_and_expansion(self):
        env = dict(ENV, SystemDrive="Z:", SystemRoot=r"Z:\System")
        for raw in ("Z:/", "%SYSTEMDRIVE%/Windows", r"Z:\SYSTEM", "%SystemRoot%/logs"):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                security.validate_windows_path_rules(raw, env=env)

    def test_allowed_windows_paths_and_component_boundaries(self):
        for raw, expected in [
            ("%USERPROFILE%/projects/./x/", PROFILE + r"\projects\x"),
            (r"D:\work\repo", r"D:\work\repo"), ("D:/work/temp/../repo/", r"D:\work\repo"),
            (r"C:\WindowsSDK", r"C:\WindowsSDK"), (PROFILE + r"\.ssh-copy", PROFILE + r"\.ssh-copy"),
            (r"D:\vault2", r"D:\vault2"),
        ]:
            with self.subTest(raw=raw):
                self.assertEqual(security.validate_windows_path_rules(
                    raw, env=ENV, extra_forbidden=[r"D:\vault"]), expected)


class WindowsProcessTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"TRIPLUS_SECRETS_FILE": ""})
        env.start()
        self.addCleanup(env.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.shim = self.root / "agy.CmD"
        self.node = self.root / "node.exe"
        self.entry = self.root / "node_modules" / "mock" / "cli.js"
        self.entry.parent.mkdir(parents=True)
        self.marker = self.root / "marker.txt"

    def test_unresolved_batch_blocks_prompt(self):
        for suffix in (".CmD", ".BAT"):
            shim = self.shim.with_suffix(suffix)
            shim.write_text("@echo off\nunknown %*\n", encoding="utf-8")
            with self.subTest(suffix=suffix), patch("subprocess.run") as run:
                code, result = opus.run_opus_review(
                    prompt=PROMPT, workdir=self.root, agy_bin=str(shim), cfg={}, telemetry_override="")
                self.assertNotEqual(code, 0)
                self.assertFalse(result["ok"])
                self.assertTrue(result["fallback_recommended"])
                self.assertIn("BatBadBut", result["error"])
                self.assertIn("swarm", result["error"])
                run.assert_not_called()
                self.assertFalse(self.marker.exists())

    def test_npm_resolution_requires_existing_local_files(self):
        self.assertFalse(security.is_windows_batch_file("agy.cmd.exe"))
        self.assertTrue(security.is_windows_batch_file(self.shim))
        self.shim.write_text(r'@"%~dp0\node.exe" "%~dp0\node_modules\mock\cli.js" %*', encoding="utf-8")
        self.assertIsNone(security.resolve_windows_batch_to_node(self.shim))
        self.entry.touch()
        with patch("triplus.security.shutil.which", return_value=None):
            self.assertIsNone(security.resolve_windows_batch_to_node(self.shim))
        self.node.touch()
        self.assertEqual(security.resolve_windows_batch_to_node(self.shim), [str(self.node), str(self.entry)])
        self.shim.write_text(r'node "\\server\share\cli.js" %*', encoding="utf-8")
        self.assertIsNone(security.resolve_windows_batch_to_node(self.shim))

    def test_npm_shim_bypassed_and_prompt_is_literal(self):
        self.shim.write_text(
            r'endLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & "%_prog%" "%dp0%\node_modules\mock\cli.js" %*',
            encoding="utf-8")
        self.node.touch()
        # Use Python as a stand-in for Node, keeping the entire argument vector after argv[0].
        self.entry.write_text(
            'import sys\nassert "--print=" in sys.argv[-1] and "& echo PWNED > marker.txt" in sys.argv[-1]\n'
            'print(\'{"status":"SUCCESS","structured_output":{"verdict":"approved"}}\')\n', encoding="utf-8")
        real_run = subprocess.run

        def run_node(argv, **kwargs):
            self.assertEqual(argv[:2], [str(self.node), str(self.entry)])
            self.assertNotIn(str(self.shim), argv)
            self.assertFalse(kwargs.get("shell"))
            return real_run([sys.executable, *argv[1:]], **kwargs)

        with patch("subprocess.run", side_effect=run_node) as run:
            code, result = opus.run_opus_review(
                prompt=PROMPT, workdir=self.root, agy_bin=str(self.shim), cfg={}, telemetry_override="")
            run.assert_called_once()
            self.assertEqual(code, 0, result)
            self.assertFalse(self.marker.exists())

    def test_codex_stdin_only_and_safe_batch_arguments(self):
        self.shim.touch()
        self.entry.touch()
        self.node.touch()
        kwargs = dict(model="gpt-6.1-sol", workdir=self.root, prompt=PROMPT,
                      codex_bin=str(self.shim), cfg={}, telemetry_override="")
        with patch("triplus.codex.git_summary"), patch("subprocess.run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, "", "")
            for prefix in ([str(self.shim)], [str(self.node), str(self.entry)]):
                rc, result = codex.run_codex_task(**kwargs)
                self.assertEqual(rc, 0, result)
                argv = run.call_args.args[0]
                self.assertEqual(argv[:len(prefix)], prefix)
                self.assertNotIn(PROMPT, " ".join(argv))
                self.assertEqual(run.call_args.kwargs["input"], PROMPT)
                self.shim.write_text(r'node "%~dp0node_modules\mock\cli.js" %*', encoding="utf-8")
            self.shim.write_text("unknown %*", encoding="utf-8")
            short_dir = self.root / "RUNNER~1"
            short_dir.mkdir()
            real_mkstemp = tempfile.mkstemp
            with patch("triplus.codex.tempfile.mkstemp",
                       side_effect=lambda **kw: real_mkstemp(dir=short_dir, **kw)):
                run.reset_mock()
                rc, result = codex.run_codex_task(**kwargs)
                self.assertEqual(rc, 0, result)
                argv = run.call_args.args[0]
                self.assertEqual(Path(argv[argv.index("-o") + 1]).parent, short_dir.resolve())
            for name in ("test&dir", "test%dir"):
                with self.subTest(path=name):
                    unsafe = self.root / name
                    unsafe.mkdir()
                    run.reset_mock()
                    rc, _ = codex.run_codex_task(**kwargs, add_dirs=[unsafe])
                    self.assertEqual(rc, 2)
                    run.assert_not_called()

    def test_windows_taskkill_and_wait_fallback(self):
        proc = Mock(pid=1234)
        proc.poll.return_value = None
        proc.wait.side_effect = [subprocess.TimeoutExpired("process", 2), 0]
        with patch.object(os, "name", "nt"), patch.object(subprocess, "CREATE_NO_WINDOW", 123, create=True), \
                patch("subprocess.run") as run:
            quota._terminate_process_tree(proc)
            self.assertEqual(run.call_args.args[0], ["taskkill", "/T", "/F", "/PID", "1234"])
            self.assertEqual(run.call_args.kwargs["creationflags"], 123)
            proc.wait.assert_any_call(timeout=2)
            proc.kill.assert_called_once_with()
        with patch.object(os, "name", "posix"):
            self.assertEqual(security.windows_subprocess_kwargs(), {})


class WindowsConfigurationTests(unittest.TestCase):
    @patch.object(sys, "platform", "win32")
    def test_config_and_state_precedence(self):
        home = Path.home()
        for directory, override, xdg, win, fallback in [
            (config.config_dir, "TRIPLUS_CONFIG_DIR", "XDG_CONFIG_HOME", "APPDATA", ".config"),
            (config.state_dir, "TRIPLUS_STATE_DIR", "XDG_STATE_HOME", "LOCALAPPDATA", ".local/state"),
        ]:
            with self.subTest(override=override), patch.dict(os.environ, {}, clear=True), \
                    patch.object(Path, "home", return_value=home):
                self.assertEqual(directory(), home / fallback / "triplus")
                os.environ[win] = "native"
                self.assertEqual(directory(), Path("native/triplus"))
                os.environ[xdg] = "xdg"
                self.assertEqual(directory(), Path("xdg/triplus"))
                os.environ[override] = "custom"
                self.assertEqual(directory(), Path("custom"))

    @patch.object(sys, "platform", "win32")
    def test_cli_discovery(self):
        with tempfile.TemporaryDirectory() as td, patch("shutil.which", return_value=None) as which, \
                patch.dict(os.environ, {"APPDATA": td, "LOCALAPPDATA": td, "USERPROFILE": td,
                                        "TRIPLUS_AGY_BIN": "", "TRIPLUS_CODEX_BIN": ""}):
            for find, rel in [(config.find_agy_binary, "Programs/Antigravity/resources/app/bin/agy.exe"),
                              (config.find_agy_binary, "npm/agy.cmd"), (config.find_codex_binary, "npm/codex.cmd"),
                              (config.find_codex_binary, ".local/bin/codex.exe")]:
                path = Path(td) / rel
                path.parent.mkdir(exist_ok=True, parents=True)
                path.touch()
                self.assertEqual(find(), str(path))
                path.unlink()
            exe = Path(td) / "codex.exe"
            exe.touch()
            which.side_effect = lambda key: str(exe) if key == "codex.exe" else None
            self.assertEqual(config.find_codex_binary(), str(exe))

    @patch.object(cli, "find_gemini_binary", new=lambda: None)
    @patch.object(sys, "platform", "win32")
    def test_install_and_uninstall_preserve_other_registrations_and_config(self):
        with tempfile.TemporaryDirectory() as td, patch.object(Path, "home", return_value=Path(td)), \
                patch.dict(os.environ, {"TRIPLUS_CONFIG": str(Path(td) / "config.json")}), patch("builtins.print"):
            skills = Path(td) / ".gemini/config/skills.json"
            skills.parent.mkdir(parents=True)
            original = {"entries": [{"path": str(Path(td) / "triplus-other")}], "version": 1}
            skills.write_text(json.dumps(original), encoding="utf-8")
            cfg = config.default_config_path()
            cfg.write_text('{"custom": true}', encoding="utf-8")
            for _ in range(2):
                self.assertEqual(cli.main(["install", "--init-config"]), 0)
                self.assertEqual(len(json.loads(skills.read_text(encoding="utf-8"))["entries"]), 2)
            for _ in range(2):
                self.assertEqual(cli.main(["uninstall"]), 0)
                self.assertEqual(json.loads(skills.read_text(encoding="utf-8")), original)
                self.assertEqual(cfg.read_text(encoding="utf-8"), '{"custom": true}')

    def test_hud_and_doctor_windows_entry_points(self):
        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ, {"SystemRoot": td}), \
                patch.object(sys, "platform", "win32"), patch("subprocess.Popen") as launch:
            script = Path(td) / "TriplusHUD.ps1"
            os.environ["TRIPLUS_WIN_HUD_SCRIPT"] = str(script)
            with patch("builtins.print"):
                self.assertEqual(cli._cmd_hud(Mock(palette=None)), 1)
            launch.assert_not_called()
            script.touch()
            ps = Path(td) / "System32/WindowsPowerShell/v1.0/powershell.exe"
            ps.parent.mkdir(parents=True)
            ps.touch()
            launch.return_value.wait.side_effect = [
                subprocess.TimeoutExpired(cmd="powershell", timeout=1.5),
                0,
            ]
            self.assertEqual(cli._cmd_hud(Mock(palette=None)), 0)
            self.assertEqual(launch.call_args.args[0], [str(ps), "-NoProfile", "-STA", "-File", str(script.resolve())])
            passed_py = launch.call_args.kwargs["env"]["TRIPLUS_HUD_PYTHON"]
            self.assertTrue(Path(passed_py).is_absolute(), passed_py)

            launch.return_value.wait.side_effect = None
            launch.return_value.wait.return_value = 0
            self.assertEqual(cli.main(["hud", "--palette", "sage"]), 0)
            self.assertEqual(launch.call_args.args[0][-2:], ["-Palette", "sage"])

            # ConstrainedLanguage (exit 2) must print visible fallback guidance and return 2
            import io
            from contextlib import redirect_stdout
            launch.return_value.wait.return_value = 2
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc_constrained = cli._cmd_hud(Mock(palette=None))
            self.assertEqual(rc_constrained, 2)
            self.assertIn("triplus quota --summary", buf.getvalue())
            self.assertIn("triplus dashboard", buf.getvalue())

            # Generic early failure (exit 1) must print fallback guidance and return 1
            launch.return_value.wait.return_value = 1
            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                rc_fail = cli._cmd_hud(Mock(palette=None))
            self.assertEqual(rc_fail, 1)
            self.assertIn("exit 1", buf2.getvalue())

            with patch.object(doctor, "find_agy_binary", return_value=None), \
                    patch.object(doctor, "find_gemini_binary", return_value=None), \
                    patch.object(doctor, "find_codex_binary", return_value=None), \
                    patch.object(doctor.platform, "system", return_value="Windows"), \
                    patch.object(doctor.platform, "machine", return_value="AMD64"):
                report = doctor.run_doctor(probe_quota=False, cfg={})
            checks = {c["name"]: c for c in report["checks"]}
            self.assertTrue(checks["windows_powershell"]["ok"])
            self.assertIn("Microsoft Store", checks["windows_appdata_hint"]["detail"])


class WindowsHudTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.path = ROOT / "windows" / "TriplusHUD" / "TriplusHUD.ps1"
        cls.raw = cls.path.read_bytes()
        cls.script = cls.raw.decode("utf-8-sig")

    def test_hud_encoding_and_policy(self):
        self.assertTrue(self.raw.startswith(b"\xef\xbb\xbf"))
        self.assertIn(b"\r\n", self.raw)
        self.assertNotRegex(self.raw.replace(b"\r\n", b""), rb"[\r\n]")
        for banned in (r"kill\s*\(\s*\$true", r"wscript", r"executionpolicy\s+bypass",
                       r"(?:install|import)-module", r"/(?:users|home)/", r"project-\d{3}\b",
                       r"\bconfig\.json", r"\\users\\[^\\]+\\"):
            self.assertNotRegex(self.script, re.compile(banned, re.I))
        self.assertLess(self.script.index("LanguageMode"), self.script.index("Add-Type"))
        self.assertIn("FullLanguage", self.script)
        self.assertIn("exit 2", self.script)

    def test_hud_palette_menu_and_preferences(self):
        self.assertIn("[ValidateSet('slate','sage','graphite','plum','triband')][string]$Palette", self.script)
        for key, label in (("slate", "雾蓝"), ("sage", "松青"), ("graphite", "石墨"),
                           ("plum", "暮紫"), ("triband", "三色")):
            self.assertIn(f"{key} = @{{ label = '{label}'", self.script)
        self.assertIn("$menu.Items.Add('配色主题')", self.script)
        self.assertIn("palette = $state.palette", self.script)
        self.assertIn("$palettes.Contains($prefs.palette)", self.script)
        self.assertIn("$state.palette = $prefs.palette", self.script)
        self.assertLess(self.script.index("        Restore-Preferences"), self.script.index("$state.palette = $Palette"))
        self.assertIn("if ($Palette) { Save-Preferences }", self.script)

    def test_hud_xaml_and_palette(self):
        match = re.search(r"\$xaml\s*=\s*@'\r\n(.*?)\r\n'@", self.script, re.S)
        self.assertIsNotNone(match)
        markup = match[1]
        root = ET.fromstring(markup)
        self.assertNotIn("x:Class", markup)
        self.assertEqual(root.attrib["WindowStyle"], "None")
        self.assertEqual(root.attrib["AllowsTransparency"], "True")
        self.assertEqual(root.attrib["ShowInTaskbar"], "False")
        names = [v for el in root.iter() for k, v in el.attrib.items() if k.endswith("}Name")]
        self.assertEqual(len(names), len(set(names)))
        for name in ("Dial", "Rings", "Surface", "Center", "Model", "Credits", "Clock"):
            self.assertIn(name, names)
        for index in range(3):
            for key in ("Name", "Value", "Swatch", "Role", "Meta"):
                self.assertIn(f"{key}{index}", names)
        for color in ("#527AB0", "#7A9EC7", "#ADC7E0", "#2E4F7A", "#5275A6", "#7D9EC4",
                      "#D19E61", "#CC6B6B", "#B8782E", "#B84747"):
            self.assertIn(color, self.script)
        for symbol in ("[Windows.Markup.XamlReader]::Parse", "ArcSegment", "StrokeEndLineCap",
                       "UserPreferenceChanged", "AppsUseLightTheme", "Unregister-Event", "WorkingArea"):
            self.assertIn(symbol, self.script)

    def test_hud_lifetime_and_quota_contract(self):
        for symbol in (r"Local\io.github.triplus.hud", "AbandonedMutexException", "ReleaseMutex()",
                       "$mutex.Dispose()", "NotifyIcon", "$notifyIcon.Dispose()", "$notifyIcon.Visible = $false",
                       "DispatcherTimer", "BeginInvoke()", "ReadToEndAsync()", "25000", "taskkill.exe",
                       "/T /F /PID", "CreateNoWindow = $true", "-m triplus quota --json", "PYTHONIOENCODING",
                       "PYTHONUTF8", "hud-prefs.json", "RenderTargetBitmap", "PngBitmapEncoder"):
            self.assertIn(symbol, self.script)
        preview = self.script.split("if ($offline) {")[-1].split("exit 0")[0]
        self.assertIn("Export-Preview", preview)
        self.assertNotRegex(preview, r"Start-Refresh|\.Show\(|Initialize-Tray")
        self.assertIn("if (!$offline)", self.script.split("[Threading.Mutex]")[0])
        sample = json.loads((ROOT / "tests/fixtures/hud-snapshot.json").read_text(encoding="utf-8"))
        self.assertEqual(sample["antigravity"]["gemini"]["weekly"]["remaining_pct"], 100)
        self.assertEqual(sample["codex"]["codex"]["weekly"]["remaining_pct"], 0)

    @patch.dict(os.environ, TRIPLUS_WIDGET_CACHE_FILE="")
    def test_quota_json_superset_of_hud_fixture_schema(self):
        """Bidirectional contract: actual collect_snapshot() must satisfy every field used by hud-snapshot.json."""
        sample = json.loads((ROOT / "tests/fixtures/hud-snapshot.json").read_text(encoding="utf-8"))
        ag_mock = {
            "ok": True,
            "error": None,
            "gemini": {
                "five_hour": {"remaining_pct": 84.4, "countdown": "3h 56m"},
                "weekly": {"remaining_pct": 93.8, "countdown": "6d 14h"},
            },
            "claude": {
                "five_hour": {"remaining_pct": 86.2, "countdown": "4h 8m"},
                "weekly": {"remaining_pct": 93.1, "countdown": "6d 23h"},
            },
        }
        cx_mock = {
            "ok": True,
            "error": None,
            "codex": {
                "plan_type": "plus",
                "ordinary_usage_allowed": True,
                "five_hour": {"remaining_pct": 56.0, "countdown": "3h 49m"},
                "weekly": {"remaining_pct": 68.0, "countdown": "4d 18h"},
                "reset_credits_available": 1,
            },
        }
        with patch.object(quota, "fetch_antigravity_quota", return_value=ag_mock), \
                patch.object(quota, "fetch_codex_quota", return_value=cx_mock):
            live = quota.collect_snapshot(agy_bin="agy", codex_bin="codex", runs_file=ROOT / "nonexistent.jsonl")

        self.assertEqual(live.get("schema_version"), "1.0")

        def assert_key_subset(expected, actual, trail="root"):
            if isinstance(expected, dict):
                self.assertIsInstance(actual, dict, trail)
                for k, v in expected.items():
                    self.assertIn(k, actual, f"Missing key {trail}.{k}")
                    assert_key_subset(v, actual[k], f"{trail}.{k}")

        assert_key_subset(sample, live)

    def test_utf8_chinese_child_output(self):
        # Use an ASCII command so that the child code page cannot affect the fixture.
        text = "额度已刷新 · 周限"
        child = f"import sys; sys.stdout.buffer.write({text.encode('utf-8')!r} + bytes([255]))"
        ok, line = doctor._cmd_line([sys.executable, "-c", child])
        self.assertTrue(ok, line)
        self.assertEqual(line, text + "\ufffd")


class RepositoryTests(unittest.TestCase):
    def test_installer_policy(self):
        for name in ("install", "uninstall"):
            data = (ROOT / "scripts" / (name + ".ps1")).read_bytes()
            self.assertTrue(data.startswith(b"\xef\xbb\xbf"))
            script = data.decode("utf-8-sig").lower()
            for banned in ("LocalMachine", "HKLM", "wscript", "Set-MpPreference", "ExecutionPolicy", ".vbs"):
                self.assertNotIn(banned.lower(), script)

    def test_repository_has_no_shell_invocations(self):
        for path in ROOT.rglob("*"):
            if set(path.parts) & {".git", ".venv", "venv", "node_modules", "build", "dist", "__pycache__"}:
                continue
            if not path.is_file() or path.suffix in (".png", ".jpg", ".icns"):
                continue
            source = path.read_text(encoding="utf-8", errors="ignore")
            self.assertIsNone(re.search(r"\bshell\s*=\s*True\b", source), path)
            if path.suffix == ".py":
                for node in ast.walk(ast.parse(source)):
                    if isinstance(node, ast.keyword) and node.arg == "shell":
                        self.assertEqual(getattr(node.value, "value", None), False, path)


if __name__ == "__main__":
    unittest.main()
