"""Security primitives for Triplus: input validation, path guards, redaction, and safe telemetry."""

from __future__ import annotations

import copy
import html
import json
import os
import re
from pathlib import Path
from typing import Any

# Safe identifier pattern for conversation_id / thread_id (prevents leading-dash flag injection)
SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{1,127}$")

# Keys whose values must never appear in telemetry, quota output, or HTML artifacts
SENSITIVE_KEY_SUBSTRINGS = (
    "account_id",
    "accountid",
    "email",
    "token",
    "secret",
    "password",
    "api_key",
    "apikey",
    "authorization",
    "cookie",
    "user_id",
    "userid",
    "org_id",
    "orgid",
)

# High-risk system & credential paths that Codex must never receive as workdir / add-dir
DEFAULT_FORBIDDEN_HOME_SUBDIRS = (
    ".ssh",
    ".gnupg",
    ".aws",
    ".kube",
    ".codex",
    ".gemini",
    ".config/triplus",
    ".config/gcloud",
    ".docker",
    ".npmrc",
    "Library/Keychains",
)

DEFAULT_FORBIDDEN_ABSOLUTE_PATHS = (
    "/",
    "/etc",
    "/private/etc",
    "/System",
    "/usr",
    "/bin",
    "/sbin",
    "/var",
    "/private/var",
    "/Applications",
    "/Library",
    "/dev",
    "/proc",
    "/sys",
    "/root",
)


def validate_safe_id(value: str, field_name: str = "id") -> str:
    """Validate an external session/conversation ID to block CLI flag or control-char injection."""
    if not isinstance(value, str) or not SAFE_ID_RE.match(value):
        raise ValueError(
            f"无效的 {field_name}: 仅允许字母数字开头，由 [A-Za-z0-9._:-] 组成的 2-128 位标识符。"
        )
    return value


def _is_same_or_child(candidate: Path, base: Path) -> bool:
    try:
        candidate.relative_to(base)
        return True
    except ValueError:
        return False


def validate_workdir_path(
    raw_path: str | Path,
    *,
    extra_forbidden: list[str] | tuple[str, ...] = (),
    home_dir: Path | None = None,
) -> Path:
    """Resolve symlinks and reject root, home root, system directories, and credential directories."""
    p = Path(raw_path).expanduser().resolve(strict=False)
    if not p.exists() or not p.is_dir():
        raise ValueError(f"工作目录不存在或不是目录: {p}")

    home = (home_dir or Path.home()).expanduser().resolve(strict=False)

    # Exact match against filesystem root or user home root
    if p == Path(p.anchor) or p == home:
        raise ValueError(f"安全拦截：禁止将根目录或用户主目录（{p}）设为执行目录。")

    # Exact or child match against sensitive system paths (allow temp dirs under /private/var/folders or /tmp)
    tmp_roots = [Path("/tmp").resolve(strict=False)]
    for env_tmp in (os.environ.get("TMPDIR"), "/var/folders", "/private/var/folders"):
        if env_tmp:
            tmp_roots.append(Path(env_tmp).resolve(strict=False))

    in_temp = any(_is_same_or_child(p, tr) for tr in tmp_roots)

    for abs_raw in DEFAULT_FORBIDDEN_ABSOLUTE_PATHS:
        f_path = Path(abs_raw).resolve(strict=False)
        if f_path == Path(f_path.anchor):
            continue
        if in_temp and abs_raw in ("/var", "/private/var"):
            continue
        if _is_same_or_child(p, f_path):
            raise ValueError(f"安全拦截：禁止对系统敏感目录（{f_path}）或其子目录执行写操作。")

    # Sensitive home subdirectories (e.g. ~/.ssh, ~/.codex, ~/.gemini)
    for rel in DEFAULT_FORBIDDEN_HOME_SUBDIRS:
        f_sub = (home / rel).resolve(strict=False)
        if _is_same_or_child(p, f_sub):
            raise ValueError(f"安全拦截：禁止对凭证/配置敏感目录（{f_sub}）执行操作。")

    # User-configured extra forbidden paths
    for custom in extra_forbidden:
        if not custom:
            continue
        f_custom = Path(custom).expanduser().resolve(strict=False)
        if _is_same_or_child(p, f_custom):
            raise ValueError(f"安全拦截：目录 {p} 命中受禁路径配置（{f_custom}）。")

    return p


def redact_sensitive(obj: Any) -> Any:
    """Recursively remove or mask sensitive keys from dictionaries before serialization."""
    if isinstance(obj, dict):
        cleaned: dict[str, Any] = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if any(sub in kl for sub in SENSITIVE_KEY_SUBSTRINGS):
                continue
            cleaned[k] = redact_sensitive(v)
        return cleaned
    if isinstance(obj, list):
        return [redact_sensitive(x) for x in obj]
    return copy.copy(obj)


def escape_html_text(value: Any) -> str:
    """Strict HTML escape helper for server-side templates."""
    return html.escape("" if value is None else str(value), quote=True)


def append_jsonl_locked(path: Path, record: dict[str, Any], *, max_entries: int = 500) -> None:
    """Safely append a sanitized JSONL record with file locking, 0600 permissions, and rotation."""
    path.parent.mkdir(parents=True, exist_ok=True)
    sanitized = redact_sensitive(record)
    line = json.dumps(sanitized, ensure_ascii=False) + "\n"

    flags = os.O_CREAT | os.O_RDWR
    fd = os.open(str(path), flags, 0o600)
    try:
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        with os.fdopen(fd, "r+", encoding="utf-8") as fh:
            fcntl_mod = None
            try:
                import fcntl as fcntl_mod  # type: ignore[no-redef]
                fcntl_mod.flock(fh.fileno(), fcntl_mod.LOCK_EX)
            except (ImportError, OSError):
                fcntl_mod = None
            try:
                fh.seek(0)
                existing = [ln for ln in fh.read().splitlines() if ln.strip()]
                existing.append(line.strip())
                if max_entries > 0 and len(existing) > max_entries:
                    existing = existing[-max_entries:]
                fh.seek(0)
                fh.truncate()
                fh.write("\n".join(existing) + "\n")
                fh.flush()
            finally:
                if fcntl_mod is not None:
                    try:
                        fcntl_mod.flock(fh.fileno(), fcntl_mod.LOCK_UN)
                    except OSError:
                        pass
    except Exception:
        # Telemetry failure must never break orchestration
        pass
