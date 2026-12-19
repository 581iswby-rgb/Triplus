import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from triplus import cli, quota

ROOT = Path(__file__).resolve().parents[1]


class WidgetTests(unittest.TestCase):
    def collect(self, target, *, ok=True, platform="darwin"):
        window = {"remaining_pct": 42, "reset_iso": "2026-01-01T00:00:00Z", "access_token": "secret"}
        with patch.dict(os.environ, TRIPLUS_WIDGET_CACHE_FILE=str(target)), \
                patch.object(quota.sys, "platform", platform), \
                patch.object(quota, "fetch_antigravity_quota", return_value={"ok": False, "error": "private"}), \
                patch.object(quota, "fetch_codex_quota", return_value={"ok": ok, "codex": {"five_hour": window}}):
            return quota.collect_snapshot(cfg={}, agy_bin="", codex_bin="", runs_file=ROOT / "unused.jsonl")

    def test_private_atomic_snapshot_and_failed_replacement(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "cache" / "snapshot.json"
            snap = self.collect(path)
            content = path.read_text(encoding="utf-8")
            self.assertNotIn("secret", content)
            self.assertNotIn("private", content)
            self.assertNotIn("recent_runs", content)
            cached = json.loads(content)
            self.assertEqual(cached["collected_at_utc"], snap["collected_at_utc"])
            self.assertEqual(cached["codex"]["codex"]["five_hour"],
                             {"remaining_pct": 42, "reset_iso": "2026-01-01T00:00:00Z"})
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            with patch.object(os, "replace", side_effect=PermissionError) as replace:
                self.assertTrue(self.collect(path)["codex"]["ok"])
                replace.assert_called_once()
                self.assertEqual(Path(replace.call_args.args[0]).parent, path.parent)
            self.assertEqual(path.read_text(encoding="utf-8"), content)
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_skip_disabled_failed_and_non_macos(self):
        with tempfile.TemporaryDirectory() as td, patch.object(quota.tempfile, "NamedTemporaryFile") as create:
            path = Path(td) / "snapshot.json"
            self.collect("")
            self.collect("0")
            self.collect(path, ok=False)
            self.collect(path, platform="linux")
            create.assert_not_called()
            self.assertFalse(path.exists())

    @unittest.skipUnless(sys.platform == "darwin", "requires macOS linker and otool")
    def test_widget_entry_points(self):
        binary = os.environ.get("TRIPLUS_WIDGET_BINARY")
        if not binary:
            tmp = tempfile.TemporaryDirectory()
            self.addCleanup(tmp.cleanup)
            app = Path(tmp.name) / "TriplusHUD.app"
            subprocess.run(["bash", ROOT / "macos/TriplusHUD/build_hud.sh", app],
                           check=True, capture_output=True)
            binary = app / "Contents/PlugIns/TriplusWidgetExtension.appex/Contents/MacOS/TriplusWidgetExtension"

        loads = subprocess.check_output(["otool", "-l", binary], text=True)
        symbols = subprocess.check_output(["otool", "-IV", binary], text=True)
        text_base = int(re.search(r"segname __TEXT\s+vmaddr (\w+)", loads)[1], 16)
        entry = int(re.search(r"cmd LC_MAIN\s+cmdsize \d+\s+entryoff (\d+)", loads)[1])
        stubs = symbols.split("(__TEXT,__stubs)")[1].split("Indirect symbols")[0]
        stub = re.search(r"^(0x\w+)\s+\d+\s+_NSExtensionMain$", stubs, re.M)
        self.assertIsNotNone(stub)
        self.assertEqual(text_base + entry, int(stub[1], 16))

        # Swift stores a signed relative pointer to _main in the first four bytes.
        section = re.search(r"sectname __swift5_entry\s+segname __TEXT\s+addr (\w+)\s+size \w+\s+offset (\d+)", loads)
        self.assertIsNotNone(section)
        offset = int(section[2])
        delta = int.from_bytes(Path(binary).read_bytes()[offset:offset + 4], "little", signed=True)
        main = re.search(r"^(\w+) T _main$", subprocess.check_output(["nm", binary], text=True), re.M)
        self.assertEqual(int(section[1], 16) + delta, int(main[1], 16))

    def test_widget_single_line_layout(self):
        source = (ROOT / "macos/TriplusWidget/TriplusWidget.swift").read_text(encoding="utf-8")
        small, medium = source.split("if family == .systemSmall {", 1)[1].split("} else {", 1)
        self.assertRegex(small, r"Text\(names\[i\]\).*\s+\.lineLimit\(1\)\.minimumScaleFactor\(0.85\)")
        self.assertIn("percentage(windows[i]).minimumScaleFactor(0.75)", small)
        self.assertIn("rings(windows, width: 9).frame(maxWidth: 108)", medium)
        self.assertIn("countdown(windows[i]).frame(width: 52", medium)
        fixed = ".fixedSize(horizontal: true, vertical: false)"
        self.assertIn(".lineLimit(1)" + fixed, medium.split("Spacer(minLength:", 1)[0])
        self.assertIn("percentage(windows[i]) " + fixed, " ".join(medium.split()))
        percentage = medium.split("private func percentage", 1)[1].split("private func countdown", 1)[0]
        self.assertIn(".monospacedDigit().lineLimit(1)", percentage)

    def test_widget_themes(self):
        source = (ROOT / "macos/TriplusWidget/TriplusWidget.swift").read_text(encoding="utf-8")
        themes = ["slate", "sage", "graphite", "plum", "triband"]
        cases = re.search(r"enum TriplusTheme[^{]+\{\s*case ([^\n]+)", source)
        self.assertEqual(cases[1].split(", "), themes)
        bundle = source.split("struct TriplusWidgetBundle: WidgetBundle")[1]
        for theme in themes:
            kind = "io.github.triplus.hud.widget.quota" + ("" if theme == "slate" else "." + theme)
            self.assertIn(f'case .{theme}: "{kind}"', source)
            name = "Triplus" + ("" if theme == "slate" else theme.title()) + "QuotaWidget"
            self.assertRegex(source, rf"struct {name}: Widget [^}}]+quotaConfiguration\(\.{theme}\)")
            self.assertIn(f"{name}()", bundle)

    def test_hud_palette_forwarding(self):
        with patch.object(sys, "platform", "darwin"), \
                patch.dict(os.environ, TRIPLUS_HUD_APP=str(ROOT)), \
                patch.object(subprocess, "run") as run, patch("builtins.print"):
            for theme in ("slate", "sage", "graphite", "plum", "triband"):
                for mode in ([], ["--mode", "floating"]):
                    run.reset_mock()
                    self.assertEqual(cli.main(["hud", *mode, "--palette", theme]), 0)
                    expected = ["open", "-n", str(ROOT), "--args"]
                    if mode:
                        expected.append("--floating")
                    run.assert_called_once_with([*expected, "--palette", theme], check=False)
            run.reset_mock()
            with patch("sys.stderr"), self.assertRaises(SystemExit) as error:
                cli.main(["hud", "--palette", "unknown"])
            self.assertEqual(error.exception.code, 2)
            run.assert_not_called()

    def test_widget_bundle_contract(self):
        script = (ROOT / "macos/TriplusHUD/build_hud.sh").read_text(encoding="utf-8")
        widget = (ROOT / "macos/TriplusWidget/TriplusWidget.swift").read_text(encoding="utf-8")
        for token in ("Contents/PlugIns/TriplusWidgetExtension.appex", "-application-extension",
                      "com.apple.widgetkit-extension", "com.apple.security.app-sandbox",
                      "TRIPLUS_CODESIGN_IDENTITY", "TRIPLUS_APP_GROUP"):
            self.assertIn(token, script)
        self.assertLess(script.index("widget.entitlements"), script.index("host.entitlements"))
        for token in ("TriplusWidgetBundle: WidgetBundle", "io.github.triplus.hud.widget.quota",
                      ".systemSmall", ".systemMedium", "triplus-widget-snapshot.json"):
            self.assertIn(token, widget)
        self.assertNotIn("Process()", widget)
