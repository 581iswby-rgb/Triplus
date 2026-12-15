import json
import os
import stat
import tempfile
import unittest
from pathlib import Path

from triplus.security import (
    append_jsonl_locked,
    escape_html_text,
    redact_sensitive,
    validate_safe_id,
    validate_workdir_path,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


class SecurityTests(unittest.TestCase):
    def test_validate_safe_id_accepts_valid(self) -> None:
        self.assertEqual(validate_safe_id("00000000-0000-7000-8000-000000000001"), "00000000-0000-7000-8000-000000000001")
        self.assertEqual(validate_safe_id("conv_123:abc.45"), "conv_123:abc.45")

    def test_validate_safe_id_rejects_flag_injection(self) -> None:
        bad_ids = [
            "-m",
            "--dangerously-bypass-approvals-and-sandbox",
            "abc; rm -rf /",
            "id with spaces",
            "id\nnewline",
            "",
            "a",
            "x" * 200,
        ]
        for bad in bad_ids:
            with self.assertRaises(ValueError, msg=f"Should reject {bad!r}"):
                validate_safe_id(bad)

    def test_validate_workdir_blocks_root_home_and_sensitive_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_home = Path(td).resolve() / "home"
            fake_home.mkdir()
            ssh_dir = fake_home / ".ssh"
            ssh_dir.mkdir()
            codex_dir = fake_home / ".codex"
            codex_dir.mkdir()
            project_dir = fake_home / "projects" / "demo"
            project_dir.mkdir(parents=True)

            # Allowed project subdir
            self.assertEqual(validate_workdir_path(project_dir, home_dir=fake_home), project_dir.resolve())

            # Blocked: root, fake home, .ssh, .codex, /etc
            for bad in (Path("/"), fake_home, ssh_dir, codex_dir, Path("/etc")):
                if bad.exists():
                    with self.assertRaises(ValueError, msg=f"Should block {bad}"):
                        validate_workdir_path(bad, home_dir=fake_home)

            # Blocked: symlink escaping into ~/.ssh
            sneaky_link = project_dir / "escape_link"
            if os.name == "nt":
                # Junctions do not require Developer Mode or symlink privileges.
                import _winapi
                _winapi.CreateJunction(str(ssh_dir), str(sneaky_link))
            else:
                sneaky_link.symlink_to(ssh_dir)
            with self.assertRaises(ValueError):
                validate_workdir_path(sneaky_link, home_dir=fake_home)

            # Blocked: extra user-configured forbidden path
            secret_proj = fake_home / "vault"
            secret_proj.mkdir()
            with self.assertRaises(ValueError):
                validate_workdir_path(secret_proj, extra_forbidden=[str(secret_proj)], home_dir=fake_home)

    def test_redact_sensitive_strips_nested_keys(self) -> None:
        raw = {
            "accountId": "acct-secret",
            "email": "user@example.com",
            "nested": [{"access_token": "tok", "remaining_pct": 88.5}],
            "ok": True,
        }
        cleaned = redact_sensitive(raw)
        self.assertNotIn("accountId", cleaned)
        self.assertNotIn("email", cleaned)
        self.assertEqual(cleaned["nested"], [{"remaining_pct": 88.5}])
        self.assertTrue(cleaned["ok"])

    def test_escape_html_text(self) -> None:
        self.assertEqual(escape_html_text('<script>"x"&\'</script>'), "&lt;script&gt;&quot;x&quot;&amp;&#x27;&lt;/script&gt;")

    def test_append_jsonl_locked_rotates_and_sets_0600(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            log_path = Path(td).resolve() / "runs.jsonl"
            for i in range(8):
                append_jsonl_locked(log_path, {"idx": i, "accountId": "secret"}, max_entries=5)
            lines = [json.loads(ln) for ln in log_path.read_text(encoding="utf-8").splitlines()]
            self.assertEqual([r["idx"] for r in lines], [3, 4, 5, 6, 7])
            self.assertTrue(all("accountId" not in r for r in lines))
            if os.name == "posix":
                mode = stat.S_IMODE(log_path.stat().st_mode)
                self.assertEqual(mode, 0o600)

    def test_no_personal_paths_or_private_workspace_leaks_in_repo(self) -> None:
        scan_roots = [
            REPO_ROOT / "src",
            REPO_ROOT / "skills",
            REPO_ROOT / "macos",
            REPO_ROOT / "scripts",
            REPO_ROOT / "plugin.json",
            REPO_ROOT / "README.md",
            REPO_ROOT / "SECURITY.md",
            REPO_ROOT / "pyproject.toml",
        ]
        private_path = r"/(?:Users|home)/|(?i:project-\d{3}\b)"
        checked = 0
        for item in scan_roots:
            files = [item] if item.is_file() else [p for p in item.rglob("*") if p.is_file() and "__pycache__" not in p.parts]
            for fpath in files:
                checked += 1
                text = fpath.read_text(encoding="utf-8", errors="ignore")
                self.assertNotRegex(text, private_path, f"Found private path in {fpath}")
        self.assertGreater(checked, 10)


if __name__ == "__main__":
    unittest.main()
