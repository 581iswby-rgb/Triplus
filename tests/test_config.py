import json
import os
import stat
import tempfile
import unittest
from pathlib import Path

from triplus.config import DEFAULT_CONFIG, load_config, write_default_config


class ConfigTests(unittest.TestCase):
    def test_default_config_locks_models_and_sandbox(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = load_config(Path(td) / "nonexistent.json")
            self.assertEqual(cfg["schema_version"], "2.0")
            self.assertEqual(cfg["gemini"]["default_family"], "gemini-4-neon")
            self.assertEqual(cfg["gemini"]["writing_family"], "gemini-4-carbon")
            self.assertIn("claude-opus-5-5", cfg["reviewer"]["families"])
            self.assertIn("claude-sonnet-5-5", cfg["reviewer"]["families"])
            cx_models = cfg["executor"]["allowed_models"]
            for expected in ("gpt-6.3-astra", "gpt-6.1-sol", "gpt-6.1-terra", "gpt-6-luna", "gpt-6.2-astra", "gpt-6.2-sol"):
                self.assertIn(expected, cx_models)
            weights = cfg["executor"]["model_weights"]
            self.assertGreater(weights["gpt-6.3-astra"], weights["gpt-6.2-astra"])
            self.assertGreater(weights["gpt-6.1-sol"], weights["gpt-6.2-sol"])
            self.assertGreater(weights["gpt-6-luna"], weights["gpt-6.2-astra"])
            self.assertEqual(cfg["executor"]["default_sandbox"], "workspace-write")
            self.assertEqual(cfg["quota"]["warn_threshold_pct"], 20.0)

    def test_user_override_replaces_allowed_models_and_merges_siblings(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg_file = Path(td) / "config.json"
            cfg_file.write_text(
                json.dumps(
                    {
                        "quota": {"warn_threshold_pct": 25.0},
                        "executor": {"allowed_models": {"custom-model": ["low", "high"]}},
                    }
                ),
                encoding="utf-8",
            )
            cfg = load_config(cfg_file)
            self.assertEqual(cfg["quota"]["warn_threshold_pct"], 25.0)
            self.assertEqual(cfg["quota"]["critical_threshold_pct"], DEFAULT_CONFIG["quota"]["critical_threshold_pct"])
            self.assertEqual(list(cfg["executor"]["allowed_models"].keys()), ["custom-model"])

    def test_write_default_config_preserves_existing_unless_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg_file = Path(td) / "sub" / "config.json"
            write_default_config(cfg_file)
            self.assertTrue(cfg_file.is_file())
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(cfg_file.stat().st_mode), 0o600)
            cfg_file.write_text('{"quota": {"warn_threshold_pct": 33}}\n', encoding="utf-8")
            write_default_config(cfg_file, overwrite=False)
            self.assertEqual(load_config(cfg_file)["quota"]["warn_threshold_pct"], 33)
            write_default_config(cfg_file, overwrite=True)
            self.assertEqual(load_config(cfg_file)["quota"]["warn_threshold_pct"], 20.0)


if __name__ == "__main__":
    unittest.main()
