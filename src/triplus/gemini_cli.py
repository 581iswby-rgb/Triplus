"""Hardened standalone Gemini CLI (`@google/gemini-cli`) fallback wrapper for Triplus.

Used when Antigravity (`agy`) Gemini bucket quota is depleted/low (default <= critical_threshold_pct
for `gemini-4-neon`, or exhausted/erroring for writing tasks) or when explicitly selected via
`triplus gemini --backend gemini-cli`.

Security guarantees:
- Delivers prompts strictly on stdin (never places prompt text in CLI argv).
- Maps `--mode plan` -> `--approval-mode plan`, `--mode accept-edits` -> `auto_edit`, and
  blocks `--approval-mode yolo` unless the caller explicitly passes `--allow-yolo`.
- Validates `--workdir` and `--conversation` (session ID) using the shared security guards.
- Resolves Windows npm `.cmd`/`.bat` shims directly to `[node.exe, entry.js]` to block BatBadBut.
- Enforces subprocess timeouts with process-group / Windows `taskkill /T /F` tree cleanup.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any

from .config import DEFAULT_CONFIG, find_gemini_binary
from .security import (
    is_windows_batch_file,
    resolve_windows_batch_to_node,
    terminate_process_tree,
    validate_safe_id,
    validate_workdir_path,
    windows_subprocess_kwargs,
)

ALLOWED_GEMINI_BACKENDS = ("auto", "agy", "gemini-cli", "api")
SAFE_CLI_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")

_AGY_QUOTA_ERROR_PATTERNS = (
    re.compile(r"\b429\b"),
    re.compile(r"resource[_\s-]?exhausted", re.I),
    re.compile(r"\bquota[\s_-]*(?:is[\s_-]+)?(?:exceeded|exhausted|depleted|limit|insufficient)\b", re.I),
    re.compile(r"\b(?:insufficient|exceeded|exhausted)[\s_-]+quota\b", re.I),
    re.compile(r"\brate[_\s-]?limit(?:ed|ing|[\s_-]+exceeded)?\b", re.I),
    re.compile(r"too many requests", re.I),
    re.compile(r"insufficient\s+capacity", re.I),
    re.compile(r"(?:额度|配额|限额)(?:已)?(?:不足|用完|耗尽|超限)|超出(?:配额|限额)|触发限流"),
)


def classify_agy_fallback_reason(
    *,
    error_text: str | dict[str, Any] | None = None,
    stderr_tail: list[str] | None = None,
    agy_missing: bool = False,
) -> str | None:
    """Return a fallback reason string if an agy failure qualifies for Gemini CLI fallback."""
    if agy_missing:
        return "agy_unavailable"
    combined = "\n".join(
        str(part) for part in (error_text or "", *(stderr_tail or ())) if part
    )
    if not combined:
        return None
    if any(pat.search(combined) for pat in _AGY_QUOTA_ERROR_PATTERNS):
        return "agy_quota_exhausted"
    return None


def map_mode_to_approval(mode: str, *, allow_yolo: bool = False) -> tuple[str, list[str]]:
    """Map Triplus gemini `--mode` to Gemini CLI `--approval-mode` without silent escalation."""
    if mode == "plan":
        return "plan", []
    if mode == "accept-edits":
        return "auto_edit", []
    if mode == "auto":
        if allow_yolo:
            return "yolo", []
        return "auto_edit", [
            "安全降级：Gemini CLI 后端禁止静默启用 yolo，已将 --mode auto 映射为 --approval-mode auto_edit"
            "（如确需全自动批准，请显式传入 --allow-yolo）。"
        ]
    raise ValueError(f"无效的 Gemini CLI mode '{mode}'")


def resolve_gemini_cli_model(
    *,
    explicit_cli_model: str | None,
    effort: str | None,
    cfg: dict[str, Any],
) -> str | None:
    """Resolve optional `-m` model slug for Gemini CLI (None => let CLI use its default/Auto model)."""
    raw: str | None = explicit_cli_model
    if raw is None:
        gcfg = cfg.get("gemini") or DEFAULT_CONFIG["gemini"]
        fcfg = gcfg.get("cli_fallback") or DEFAULT_CONFIG["gemini"]["cli_fallback"]
        mmap = fcfg.get("models_by_effort") or {}
        if effort and effort in mmap:
            raw = mmap[effort]
    if raw is None:
        return None
    cleaned = str(raw).strip()
    if not cleaned or cleaned.lower() in ("auto", "default"):
        return None
    if not SAFE_CLI_MODEL_RE.match(cleaned):
        raise ValueError(
            f"无效的 Gemini CLI 模型名 '{cleaned}'：仅允许字母数字开头，由 [A-Za-z0-9._:/-] 组成。"
        )
    return cleaned


def _extract_text_content(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
        return "".join(parts)
    return ""


def parse_gemini_cli_output(raw_stdout: str) -> dict[str, Any]:
    """Parse Gemini CLI `--output-format stream-json` (JSONL) or single-object `json` output."""
    text = (raw_stdout or "").strip()
    if not text:
        return {
            "session_id": None,
            "model": None,
            "response": None,
            "usage": None,
            "status": None,
            "errors": [],
            "event_count": 0,
        }

    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if text.startswith("{"):
        try:
            obj = json.loads(text)
            if isinstance(obj, dict) and "type" not in obj and ("response" in obj or "error" in obj or "stats" in obj):
                errs: list[str] = []
                if obj.get("error"):
                    err_val = obj["error"]
                    errs.append(str(err_val.get("message") or err_val) if isinstance(err_val, dict) else str(err_val))
                return {
                    "session_id": obj.get("session_id"),
                    "model": obj.get("model"),
                    "response": obj.get("response") if isinstance(obj.get("response"), str) else None,
                    "usage": obj.get("stats") if isinstance(obj.get("stats"), dict) else None,
                    "status": "error" if errs else str(obj.get("status") or "success").lower(),
                    "errors": errs,
                    "event_count": 1,
                }
        except json.JSONDecodeError:
            pass

    session_id: str | None = None
    model: str | None = None
    usage: dict[str, Any] | None = None
    status: str | None = None
    result_response: str | None = None
    delta_chunks: list[str] = []
    full_messages: list[str] = []
    errors: list[str] = []
    event_count = 0

    for line in lines:
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(ev, dict):
            continue
        event_count += 1
        etype = str(ev.get("type") or "").lower()
        if etype == "init":
            if ev.get("session_id"):
                session_id = str(ev["session_id"])
            if ev.get("model"):
                model = str(ev["model"])
        elif etype == "message":
            role = str(ev.get("role") or "").lower()
            if role in ("assistant", "model"):
                chunk = _extract_text_content(ev.get("content"))
                if chunk:
                    if ev.get("delta"):
                        delta_chunks.append(chunk)
                    else:
                        full_messages.append(chunk)
        elif etype == "error" and ev.get("severity") != "warning":
            err_field = ev.get("error")
            msg = ev.get("message") or (err_field.get("message") if isinstance(err_field, dict) else err_field)
            errors.append(str(msg or json.dumps(ev, ensure_ascii=False)))
        elif etype == "result":
            if ev.get("session_id"):
                session_id = str(ev["session_id"])
            if ev.get("status"):
                status = str(ev["status"]).lower()
            if isinstance(ev.get("stats"), dict):
                usage = ev["stats"]
            if isinstance(ev.get("response"), str) and ev["response"]:
                result_response = ev["response"]
            if ev.get("error"):
                err_val = ev["error"]
                errors.append(str(err_val.get("message") or err_val) if isinstance(err_val, dict) else str(err_val))

    if result_response is not None:
        response: str | None = result_response
    elif delta_chunks:
        response = "".join(delta_chunks)
    elif full_messages:
        response = "".join(full_messages)
    else:
        response = None

    return {
        "session_id": session_id,
        "model": model,
        "response": response,
        "usage": usage,
        "status": status,
        "errors": errors,
        "event_count": event_count,
    }


def invoke_gemini_cli(
    *,
    full_prompt: str,
    was_truncated: bool,
    max_chars: int,
    mode: str,
    allow_yolo: bool,
    cli_model: str | None,
    timeout_seconds: int,
    workdir: str | Path | None,
    session_id: str | None,
    loaded_cfg: dict[str, Any],
    gemini_bin: str | None = None,
) -> tuple[int, dict[str, Any]]:
    """Single hardened execution path for standalone Gemini CLI headless invocations."""
    ecfg = loaded_cfg.get("executor") or {}
    gcfg = loaded_cfg.get("gemini") or DEFAULT_CONFIG["gemini"]
    fcfg = gcfg.get("cli_fallback") or DEFAULT_CONFIG["gemini"]["cli_fallback"]

    if session_id is not None:
        try:
            session_id = validate_safe_id(session_id, "conversation_id")
        except ValueError as exc:
            return 2, {"ok": False, "backend": "gemini-cli", "error": str(exc)}

    try:
        resolved_workdir = str(validate_workdir_path(
            Path.cwd() if workdir is None else workdir,
            extra_forbidden=ecfg.get("forbidden_paths") or [],
        ))
        approval_mode, mode_warnings = map_mode_to_approval(mode, allow_yolo=allow_yolo)
    except ValueError as exc:
        return 2, {"ok": False, "backend": "gemini-cli", "error": str(exc)}

    resolved_gemini = gemini_bin if gemini_bin is not None else find_gemini_binary(loaded_cfg)
    if not resolved_gemini:
        return 1, {
            "ok": False,
            "backend": "gemini-cli",
            "error": "未找到独立 gemini CLI 可执行文件（可安装 @google/gemini-cli 或设置 TRIPLUS_GEMINI_BIN）",
        }

    prefix = [resolved_gemini]
    if is_windows_batch_file(resolved_gemini):
        direct = resolve_windows_batch_to_node(Path(resolved_gemini))
        if not direct:
            return 2, {
                "ok": False, "backend": "gemini-cli",
                "error": "无法解析 Gemini CLI 批处理入口，请使用标准 npm 启动器或原生可执行文件。",
            }
        prefix = direct

    cmd = [*prefix, "--output-format", "stream-json", "--approval-mode", approval_mode]
    if cli_model:
        cmd.extend(["-m", cli_model])
    if bool(fcfg.get("sandbox", False)):
        cmd.append("-s")
    if session_id:
        cmd.extend(["--resume", session_id])

    started = time.monotonic()
    popen_kwargs: dict[str, Any] = {
        "stdin": subprocess.PIPE,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "cwd": resolved_workdir,
    }
    if os.name == "posix":
        popen_kwargs["start_new_session"] = True

    proc: subprocess.Popen[str] | None = None
    try:
        proc = subprocess.Popen(cmd, **windows_subprocess_kwargs(), **popen_kwargs)
        stdout_str, stderr_str = proc.communicate(input=full_prompt, timeout=timeout_seconds)
    except OSError as exc:
        return 1, {
            "ok": False,
            "backend": "gemini-cli",
            "error": f"无法启动 gemini CLI：{exc}",
        }
    except subprocess.TimeoutExpired:
        if proc is not None:
            terminate_process_tree(proc)
        return 1, {
            "ok": False,
            "backend": "gemini-cli",
            "duration_seconds": round(time.monotonic() - started, 2),
            "error": f"gemini CLI 调用超时（>{timeout_seconds}s）",
        }
    finally:
        if proc is not None:
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass

    duration = round(time.monotonic() - started, 2)
    stderr_lines = [ln for ln in (stderr_str or "").splitlines() if ln.strip()]
    parsed = parse_gemini_cli_output(stdout_str or "")

    warnings = list(mode_warnings)
    if was_truncated:
        warnings.append(f"输入上下文超过 {max_chars} 字符上限已自动截断，请检查关键证据是否完整。")

    return 0, {
        "exit_code": proc.returncode,
        "parsed": parsed,
        "approval_mode": approval_mode,
        "cli_model": cli_model,
        "duration_seconds": duration,
        "warnings": warnings,
        "stderr_tail": stderr_lines[-10:],
    }
