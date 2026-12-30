"""Security primitives for Triplus: input validation, path guards, redaction, and safe telemetry."""

from __future__ import annotations

import copy
import html
import json
import ntpath
import os
import re
import shutil
import signal
import stat
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path, PureWindowsPath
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
    ".local/state/triplus",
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


def _expand_windows_vars(value: str, env: Mapping[str, str]) -> str:
    return re.sub(r"%([^%]+)%", lambda m: env.get(m[1].upper(), m[0]), value)


def validate_windows_path_rules(
    raw_path: str, *, env: Mapping[str, str] | None = None, extra_forbidden: Sequence[str] = ()
) -> str:
    """Check a fully qualified Windows path without consulting the host filesystem."""
    variables = {k.upper(): v for k, v in (os.environ if env is None else env).items() if v}
    raw = _expand_windows_vars(raw_path, variables).replace("/", "\\")
    if raw.startswith("\\\\") or not re.match(r"^[a-zA-Z]:\\", raw):
        raise ValueError("安全拦截：仅允许本地盘符绝对路径，禁止设备和 UNC 路径。")
    if re.search(r"~[0-9]+", raw):
        raise ValueError("安全拦截：禁止 Windows 8.3 短文件名。")
    if re.search(r'[:*?"<>|\x00-\x1f]', raw[2:]) or any(
        part not in (".", "..") and part.endswith((" ", ".")) for part in raw.split("\\")
    ):
        raise ValueError("安全拦截：Windows 路径含非法字符或尾随空格、句点。")

    path = PureWindowsPath(ntpath.normpath(raw))
    profile = variables.get("USERPROFILE")
    if path == path.parent or (profile and path == PureWindowsPath(ntpath.normpath(profile))):
        raise ValueError("安全拦截：禁止盘符根目录或用户主目录。")

    drive = variables.get("SYSTEMDRIVE", "C:").rstrip("\\/")
    blocked = [drive + "\\" + name for name in ("Windows", "Program Files", "Program Files (x86)", "ProgramData")]
    for key in ("SYSTEMROOT", "WINDIR", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "PROGRAMDATA"):
        if key in variables:
            blocked.append(variables[key])
    if profile:
        for rel in (*DEFAULT_FORBIDDEN_HOME_SUBDIRS, r"AppData\Roaming\triplus",
                    r"AppData\Local\triplus", r"AppData\Roaming\npm"):
            blocked.append(ntpath.join(profile, rel))
    for key, sub in (("APPDATA", "npm"), ("APPDATA", "triplus"), ("LOCALAPPDATA", "triplus")):
        if key in variables:
            blocked.append(ntpath.join(variables[key], sub))
    for key in ("TRIPLUS_CONFIG_DIR", "TRIPLUS_STATE_DIR"):
        if key in variables:
            blocked.append(variables[key])
    for item in (*blocked, *extra_forbidden):
        if not item:
            continue
        base = _expand_windows_vars(str(item), variables).replace("/", "\\")
        if profile and (base == "~" or base.startswith("~\\")):
            base = ntpath.join(profile, base[2:])
        if path.is_relative_to(PureWindowsPath(ntpath.normpath(base))):
            raise ValueError(f"安全拦截：禁止 Windows 敏感目录及其子目录（{base}）。")
    return str(path)


def is_reparse_point(path: Path) -> bool:
    """Include junctions on Python versions without Path.is_junction()."""
    return bool(getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def is_windows_batch_file(binary_path: str | Path) -> bool:
    return str(binary_path).rstrip(" .").lower().endswith((".cmd", ".bat"))


# npm cmd-shim uses a literal node command or the _prog variable.
_NODE_CALL = re.compile(
    r'(?:^|[&|])[ \t]*@?(?:call[ \t]+)?'
    r'(?P<node>"[^"\r\n]+"|[^\s"]+)[ \t]+'
    r'(?P<js>"[^"\r\n]+\.js"|[^\s"]+\.js)[ \t]*(?:%\*)?[ \t]*$',
    re.IGNORECASE | re.MULTILINE,
)


def _shim_path(token: str, directory: Path) -> Path | None:
    token = token.strip('"').replace("\\", "/")
    if token.startswith("//") or "\0" in token:
        return None
    prefix = re.match(r"^%(?:~dp0|dp0%)/?", token, re.I)
    if prefix:
        token = token[prefix.end():]
        if ":" in token or token.startswith("/"):
            return None
    if "%" in token or ".." in token.split("/"):
        return None
    return directory / token


def resolve_windows_batch_to_node(batch_path: Path) -> list[str] | None:
    """Recognize a fixed local npm entry point. Never interpret batch commands."""
    if not is_windows_batch_file(batch_path) or str(batch_path).replace("/", "\\").startswith("\\\\"):
        return None
    try:
        batch = batch_path.resolve(strict=True)
        if not batch.is_file() or batch.stat().st_size > 65536:
            return None
        directory = batch.parent
        entries = set()
        for match in _NODE_CALL.finditer(batch.read_text(encoding="utf-8-sig")):
            command = match["node"].strip('"')
            if command.lower() in ("node", "node.exe", "%_prog%"):
                node = directory / "node.exe"
                if not node.is_file():
                    found = shutil.which("node.exe")
                    if not found or not Path(found).is_absolute() or str(found).replace("/", "\\").startswith("\\\\"):
                        return None
                    node = Path(found)
            else:
                node = _shim_path(command, directory)
            entry = _shim_path(match["js"], directory)
            if not node or node.name.lower() != "node.exe" or not entry:
                return None
            node = node.resolve(strict=True)
            entry = entry.resolve(strict=True)
            if node.name.lower() != "node.exe" or entry.suffix.lower() != ".js" or not entry.is_relative_to(directory):
                return None
            if any(str(f).replace("/", "\\").startswith("\\\\") or not f.is_file() for f in (node, entry)):
                return None
            entries.add((str(node), str(entry)))
        return list(entries.pop()) if len(entries) == 1 else None
    except (OSError, ValueError, RuntimeError):
        return None


def windows_subprocess_kwargs() -> dict[str, Any]:
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    return {}


def terminate_process_tree(proc: subprocess.Popen[Any]) -> None:
    """Best-effort termination of a subprocess and its children across POSIX and Windows."""
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                capture_output=True, encoding="utf-8", errors="replace",
                timeout=5, check=False, **windows_subprocess_kwargs(),
            )
        elif os.name == "posix":
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        else:
            proc.terminate()
    except (OSError, subprocess.TimeoutExpired):
        try:
            proc.terminate()
        except OSError:
            pass
    try:
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        try:
            if os.name == "posix":
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            else:
                proc.kill()
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass
        try:
            proc.wait(timeout=1)
        except Exception:
            pass


def validate_workdir_path(
    raw_path: str | Path,
    *,
    extra_forbidden: list[str] | tuple[str, ...] = (),
    home_dir: Path | None = None,
) -> Path:
    """Resolve symlinks and reject root, home root, system directories, and credential directories."""
    if os.name == "nt":
        env = {k.upper(): v for k, v in os.environ.items()}
        if home_dir is not None:
            env["USERPROFILE"] = str(home_dir)
        else:
            env.setdefault("USERPROFILE", str(Path.home()))
        expanded = Path(_expand_windows_vars(str(raw_path), env)).expanduser()
        # Check before resolve() can erase a short name or follow a junction.
        candidate = expanded if expanded.is_absolute() else Path.cwd() / expanded
        validate_windows_path_rules(str(candidate), env=env, extra_forbidden=extra_forbidden)
        try:
            for component in (*reversed(candidate.parents), candidate):
                if component == component.parent:
                    continue
                if is_reparse_point(component):
                    raise ValueError(f"安全拦截：工作目录含重解析点或 junction（{component}）。")
            p = candidate.resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise ValueError(f"无法验证 Windows 工作目录：{candidate}") from exc
        validate_windows_path_rules(str(p), env=env, extra_forbidden=extra_forbidden)
    else:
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
        if os.name == "nt":
            custom = _expand_windows_vars(str(custom), env)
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
            if kl == "tokens" and isinstance(v, dict):
                # Retain only numeric dashboard aggregates, never credentials.
                cleaned[k] = {
                    name: count for name, count in v.items()
                    if (name in {"runs_with_usage", "cache_read_input_tokens", "input_tokens", "cached_tokens", "output_tokens", "thinking_tokens", "total_tokens"}
                        and type(count) is int and count >= 0)
                    or (name == "cache_hit_pct" and (count is None or (type(count) in (int, float) and count == count and count >= 0)))
                }
                continue
            token_count = (kl in {"cache_read_input_tokens", "used_tokens", "budget_tokens", "five_hour_token_budget",
                                   "weekly_token_budget", "cache_read_tokens", "input_tokens", "cached_tokens", "output_tokens", "thinking_tokens", "total_tokens"}
                           and type(v) is int and v >= 0)
            if any(sub in kl for sub in SENSITIVE_KEY_SUBSTRINGS) and not token_count:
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
