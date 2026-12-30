"""Hardened Codex Plus execution & supervision wrapper for Triplus.

Security & performance guarantees:
- Enforces configurable Codex model allowlist (all visible Codex models, with `gpt-6.2-*` downweighted by default).
- Enforces `workspace-write` sandbox by default (blocks `danger-full-access` without explicit opt-in).
- Resolves symlinks and blocks system & credential directories on both `--workdir` and `--add-dir`.
- Validates `--resume` thread IDs to block CLI flag injection.
- Two-stage fast directory snapshot (metadata pass + targeted SHA-256) avoids stalling on large repos.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from .config import DEFAULT_CONFIG, find_codex_binary, load_config, resolve_telemetry_path
from .catalog import cached_model
from .providers import MODEL_SLUG, available_provider, call_openai_api, provider_config, validate_api_base_url
from .secrets import get_api_key
from .routing import EFFORT_LADDER, is_codex_downweighted
from .stats import normalize_usage
from .security import (
    append_jsonl_locked,
    is_reparse_point,
    is_windows_batch_file,
    resolve_windows_batch_to_node,
    validate_safe_id,
    validate_workdir_path,
    windows_subprocess_kwargs,
)

ALLOWED_VERBOSITIES = ("low", "medium", "high")
ALLOWED_REASONING_SUMMARIES = ("auto", "concise", "detailed", "none")

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".mypy_cache", ".pytest_cache", ".tox"}
SKIP_FILES = {".DS_Store"}
MAX_SNAPSHOT_FILES = 30000
MAX_HASH_BYTES = 10 * 1024 * 1024


def _sha256_file(fpath: Path) -> str:
    h = hashlib.sha256()
    with fpath.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def snapshot_metadata(root: Path) -> tuple[dict[str, tuple[int, int, str]], bool]:
    """Fast first-pass manifest: {relpath: (size, mtime_ns, kind_or_link_target)}."""
    manifest: dict[str, tuple[int, int, str]] = {}
    capped = False
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        if os.name == "nt":
            # os.walk on older Python versions can descend into junctions.
            safe_dirs = []
            for directory in dirnames:
                try:
                    if not is_reparse_point(Path(dirpath) / directory):
                        safe_dirs.append(directory)
                except OSError:
                    continue
            dirnames[:] = safe_dirs
        for fname in sorted(filenames):
            if fname in SKIP_FILES:
                continue
            if len(manifest) >= MAX_SNAPSHOT_FILES:
                capped = True
                return manifest, capped
            fpath = Path(dirpath) / fname
            rel = str(fpath.relative_to(root))
            try:
                st = fpath.lstat()
                if os.name == "nt" and is_reparse_point(fpath):
                    continue
                if os.path.islink(fpath):
                    manifest[rel] = (st.st_size, st.st_mtime_ns, f"symlink:{os.readlink(fpath)}")
                else:
                    manifest[rel] = (st.st_size, st.st_mtime_ns, "file")
            except OSError:
                continue
    return manifest, capped


def _hash_small_tree(root: Path, meta: dict[str, tuple[int, int, str]]) -> dict[str, str]:
    """Optional pre-hash for small repos (<= 500 files, total <= 32MB) to catch same-size same-mtime edits."""
    if len(meta) > 500:
        return {}
    total_bytes = sum(sz for sz, _, kind in meta.values() if kind == "file")
    if total_bytes > 32 * 1024 * 1024:
        return {}
    hashes: dict[str, str] = {}
    for rel, (sz, _, kind) in meta.items():
        if kind == "file" and sz <= MAX_HASH_BYTES:
            try:
                hashes[rel] = _sha256_file(root / rel)
            except OSError:
                continue
    return hashes


def diff_snapshots(
    root: Path,
    before_meta: dict[str, tuple[int, int, str]],
    before_hashes: dict[str, str],
    after_meta: dict[str, tuple[int, int, str]],
) -> dict[str, list[str]]:
    b_keys = set(before_meta.keys())
    a_keys = set(after_meta.keys())
    added = sorted(a_keys - b_keys)
    deleted = sorted(b_keys - a_keys)
    modified: list[str] = []

    for k in sorted(a_keys & b_keys):
        b_sz, b_mt, b_kind = before_meta[k]
        a_sz, a_mt, a_kind = after_meta[k]
        if b_kind != a_kind or b_sz != a_sz:
            modified.append(k)
            continue
        if b_kind == "file":
            if k in before_hashes and a_sz <= MAX_HASH_BYTES:
                try:
                    if _sha256_file(root / k) != before_hashes[k]:
                        modified.append(k)
                except OSError:
                    if b_mt != a_mt:
                        modified.append(k)
            elif b_mt != a_mt:
                modified.append(k)

    return {"added": added, "modified": modified, "deleted": deleted}


def git_summary(workdir: Path) -> dict[str, Any] | None:
    try:
        inside = subprocess.run(
            ["git", "-C", str(workdir), "rev-parse", "--is-inside-work-tree"],
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
            **windows_subprocess_kwargs(),
            timeout=5,
            check=False,
        )
        if inside.returncode != 0 or inside.stdout.strip() != "true":
            return None
        status = subprocess.run(
            ["git", "-C", str(workdir), "status", "--short"],
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
            **windows_subprocess_kwargs(),
            timeout=5,
            check=False,
        )
        stat = subprocess.run(
            ["git", "-C", str(workdir), "diff", "--stat"],
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
            **windows_subprocess_kwargs(),
            timeout=5,
            check=False,
        )
        return {
            "status_short": [ln for ln in status.stdout.splitlines() if ln.strip()],
            "diff_stat": [ln for ln in stat.stdout.splitlines() if ln.strip()],
        }
    except Exception:
        return None


def parse_events(raw_stdout: str) -> dict[str, Any]:
    thread_id: str | None = None
    usage: dict[str, Any] | None = None
    errors: list[str] = []
    event_count = 0
    turn_count = 0

    for line in raw_stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        event_count += 1
        etype = ev.get("type")
        if etype == "thread.started" and ev.get("thread_id"):
            thread_id = str(ev["thread_id"])
        elif etype == "turn.completed":
            turn_count += 1
            if isinstance(ev.get("usage"), dict):
                if usage is None:
                    usage = dict(ev["usage"])
                else:
                    for key in ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens", "total_tokens"):
                        value = ev["usage"].get(key)
                        if isinstance(value, int) and not isinstance(value, bool):
                            cur = usage.get(key)
                            base = cur if (isinstance(cur, int) and not isinstance(cur, bool)) else 0
                            usage[key] = base + value
        elif etype in ("error", "turn.failed"):
            msg = ev.get("message") or (ev.get("error") or {}).get("message") or json.dumps(ev, ensure_ascii=False)
            errors.append(str(msg))

    return {
        "thread_id": thread_id,
        "usage": usage,
        "errors": errors,
        "event_count": event_count,
        "turn_count": turn_count,
    }


def run_codex_task(
    *,
    model: str,
    workdir: str | Path,
    prompt: str,
    effort: str | None = None,
    images: list[str | Path] | None = None,
    verbosity: str | None = None,
    reasoning_summary: str | None = None,
    sandbox: str | None = None,
    allow_danger_full_access: bool = False,
    add_dirs: list[str | Path] | None = None,
    resume_thread_id: str | None = None,
    ephemeral: bool = False,
    timeout: int | None = None,
    events_out: str | Path | None = None,
    cfg: dict[str, Any] | None = None,
    telemetry_override: str | None = None,
    codex_bin: str | None = None,
    backend: str = "auto",
    oss_provider: str | None = None,
    api_provider: str | None = None,
) -> tuple[int, dict[str, Any]]:
    loaded = cfg if cfg is not None else load_config()
    ecfg = loaded.get("executor") or {}
    allowed_models: dict[str, list[str]] = ecfg.get("allowed_models", DEFAULT_CONFIG["executor"]["allowed_models"])
    default_efforts: dict[str, str] = ecfg.get("default_effort_by_model") or DEFAULT_CONFIG["executor"]["default_effort_by_model"]
    extra_forbidden = ecfg.get("forbidden_paths") or []
    downweighted, model_weight = is_codex_downweighted(model, loaded)

    if backend not in ("auto", "cli", "api") or oss_provider not in (None, "ollama", "lmstudio"):
        return 2, {"ok": False, "error": "无效的 backend 或 oss_provider"}
    if backend == "api" and oss_provider:
        return 2, {"ok": False, "error": "--oss 只能用于 Codex CLI"}
    resolved_codex = codex_bin if codex_bin is not None else find_codex_binary(loaded)
    prefer = loaded.get("api", {}).get("prefer_mode", "auto")
    try_api = backend == "api" or (backend == "auto" and not oss_provider and not resume_thread_id and prefer != "cli"
                                  and (prefer == "api" or not resolved_codex))
    provider = available_provider("codex", loaded, preferred=api_provider) if try_api else None
    if backend == "api" and not provider:
        return 1, {"ok": False, "error": "请配置 OpenAI 或兼容接口"}
    if not MODEL_SLUG.fullmatch(model) and (provider or model not in allowed_models):
        return 2, {"ok": False, "error": "无效的模型 ID"}
    supported = allowed_models.get(model)
    if provider:
        supported = EFFORT_LADDER
    elif (supported is None and ecfg.get("allow_discovered_models", True)
          and set(allowed_models) == set(DEFAULT_CONFIG["executor"]["allowed_models"])):
        entry = cached_model(model, ["codex"], loaded)
        if oss_provider or entry:
            supported = (entry or {}).get("efforts") or EFFORT_LADDER
    if supported is None:
        return 2, {"ok": False, "error": f"策略拦截：模型 '{model}' 不在当前配置白名单内。允许的模型: {sorted(allowed_models)}"}

    chosen_effort = effort or default_efforts.get(model, "medium" if "medium" in supported else next(iter(supported), "medium"))
    if chosen_effort not in supported:
        return 2, {"ok": False, "error": f"无效的 effort '{chosen_effort}'（{model} 支持: {sorted(supported)}）"}

    chosen_verbosity = verbosity if verbosity is not None else ecfg.get("default_verbosity")
    chosen_summary = reasoning_summary if reasoning_summary is not None else ecfg.get("default_reasoning_summary")
    for label, value, allowed in (("verbosity", chosen_verbosity, ALLOWED_VERBOSITIES),
                                   ("reasoning-summary", chosen_summary, ALLOWED_REASONING_SUMMARIES)):
        if value is not None and value not in allowed:
            return 2, {"ok": False, "error": f"无效的 {label} '{value}'"}

    # 2. Sandbox check
    chosen_sandbox = sandbox or str(ecfg.get("default_sandbox", "workspace-write"))
    if chosen_sandbox not in ("read-only", "workspace-write", "danger-full-access"):
        return 2, {"ok": False, "error": f"无效的 sandbox '{chosen_sandbox}'"}
    if chosen_sandbox == "danger-full-access" and not allow_danger_full_access:
        return 2, {
            "ok": False,
            "error": "安全拦截：禁止默认使用 danger-full-access。如确需高权限跨目录执行，须经人工审批并显式传入 --allow-danger-full-access。",
        }

    # 3. Workdir & add-dir boundary check (with symlink resolution & sensitive directory blocklist)
    try:
        resolved_wd = validate_workdir_path(workdir, extra_forbidden=extra_forbidden)
    except ValueError as exc:
        return 2, {"ok": False, "error": str(exc)}

    resolved_add_dirs: list[Path] = []
    for extra in add_dirs or []:
        try:
            resolved_add_dirs.append(validate_workdir_path(extra, extra_forbidden=extra_forbidden))
        except ValueError as exc:
            return 2, {"ok": False, "error": f"--add-dir 校验失败: {exc}"}

    resolved_images: list[Path] = []
    for raw_img in images or []:
        try:
            img_candidate = Path(raw_img).expanduser()
            if not img_candidate.is_absolute():
                in_wd = resolved_wd / img_candidate
                img_candidate = in_wd if in_wd.exists() else (Path.cwd() / img_candidate)
            validate_workdir_path(img_candidate.parent, extra_forbidden=extra_forbidden)
            if (not img_candidate.exists() or img_candidate.is_dir()
                    or (os.name == "nt" and is_reparse_point(img_candidate))):
                raise ValueError(f"不是可读取的普通文件: {img_candidate}")
            resolved_img = img_candidate.resolve()
            validate_workdir_path(resolved_img.parent, extra_forbidden=extra_forbidden)
            if not resolved_img.is_file():
                raise ValueError(f"不是普通文件: {resolved_img}")
            resolved_images.append(resolved_img)
        except (OSError, ValueError, RuntimeError) as exc:
            return 2, {"ok": False, "error": f"--image 校验失败: {exc}"}

    # 4. Validate resume thread_id
    if resume_thread_id is not None:
        try:
            resume_thread_id = validate_safe_id(resume_thread_id, "thread_id")
        except ValueError as exc:
            return 2, {"ok": False, "error": str(exc)}

    eff_timeout = int(timeout if timeout is not None else ecfg.get("timeout_seconds", 600))
    if provider:
        if resume_thread_id:
            return 2, {"ok": False, "error": "API 无法续接 Codex CLI thread_id"}
        info = provider_config(loaded, provider)
        if (model in DEFAULT_CONFIG["executor"]["allowed_models"]
                and (provider == "custom_openai" or info["base_url"].rstrip("/") in
                     ("https://api.openai.com", "https://api.openai.com/v1"))):
            model = info["default_model"] or model
        if not MODEL_SLUG.fullmatch(model):
            return 2, {"ok": False, "error": "无效的 API 模型 ID"}
        rc, result = call_openai_api(prompt=prompt, model=model, effort=chosen_effort, images=resolved_images,
                                     api_key=get_api_key(provider)[0] or "", provider_name=provider,
                                     base_url=info["base_url"], timeout=eff_timeout)
        result.update(backend="api", provider=provider, model=model, mode="api", effort=chosen_effort,
                      exit_code=rc, sandbox=chosen_sandbox, workdir=str(resolved_wd), thread_id=None,
                      last_message=result.get("response", ""), file_changes=dict(added=[], modified=[], deleted=[]),
                      git=None, event_count=0, errors=[result["error"]] if rc else [], stderr_tail=[],
                      warnings=["直接 API 模式仅返回模型回复，不执行本地 Shell 工具或修改文件。"])
        result.setdefault("duration_seconds", 0)
        result["usage"] = normalize_usage(result.get("usage"))
        path = resolve_telemetry_path(loaded, telemetry_override)
        if path:
            append_jsonl_locked(path, dict(ts=dt.datetime.now(dt.timezone.utc).isoformat(), role="codex-executor",
                backend="api", mode="api", provider=provider, model=model, effort=chosen_effort, ok=not rc,
                duration_seconds=result["duration_seconds"], usage=result["usage"]),
                max_entries=int((loaded.get("telemetry") or {}).get("max_entries", 500)))
        return rc, result
    if not resolved_codex:
        return 1, {"ok": False, "error": "未找到 Codex CLI 可执行文件"}

    # 5. Fast two-stage pre-run snapshot
    before_meta, before_capped = snapshot_metadata(resolved_wd)
    before_hashes = _hash_small_tree(resolved_wd, before_meta)

    last_msg_path: Path | None = None
    started = time.monotonic()
    try:
        fd, tmp_name = tempfile.mkstemp(prefix="triplus_codex_msg_", suffix=".txt")
        os.close(fd)
        last_msg_path = Path(tmp_name).resolve()
        try:
            os.chmod(last_msg_path, 0o600)
        except OSError:
            pass

        if resume_thread_id:
            cmd = [
                resolved_codex,
                "exec",
                "resume",
                "-m",
                model,
                "--effort",
                chosen_effort,
                "-c",
                f'sandbox_mode="{chosen_sandbox}"',
                "--skip-git-repo-check",
                "--json",
                "-o",
                str(last_msg_path),
            ]
            if ephemeral:
                cmd.append("--ephemeral")
        else:
            cmd = [
                resolved_codex,
                "exec",
                "-m",
                model,
                "--effort",
                chosen_effort,
                "-s",
                chosen_sandbox,
                "-C",
                str(resolved_wd),
                "--skip-git-repo-check",
                "--json",
                "-o",
                str(last_msg_path),
            ]
            for extra_dir in resolved_add_dirs:
                cmd.extend(["--add-dir", str(extra_dir)])
            if ephemeral:
                cmd.append("--ephemeral")

        if oss_provider:
            # --oss belongs to exec, before the optional resume subcommand.
            cmd[2:2] = ["--oss", "--local-provider", oss_provider]
        if chosen_verbosity is not None:
            cmd.extend(["--verbosity", chosen_verbosity])
        if chosen_summary is not None:
            cmd.extend(["--reasoning-summary", chosen_summary])
        for img_p in resolved_images:
            cmd.extend(["-i", str(img_p)])
        cmd.extend(["--", resume_thread_id, "-"] if resume_thread_id else ["-"])

        if is_windows_batch_file(resolved_codex):
            direct = resolve_windows_batch_to_node(Path(resolved_codex))
            if direct:
                cmd[:1] = direct
            else:
                # cmd.exe can interpret metacharacters even with a list of args.
                # Only the two fixed TOML assignments may contain quotes.
                safe = re.compile(r'[\w .:/\\=~-]+|(?:model_reasoning_effort|sandbox_mode)="[\w.-]+"')
                if (not re.fullmatch(r"[\w][\w./:-]*", model)
                        or not all(safe.fullmatch(str(arg)) for arg in cmd)):
                    return 2, {"ok": False, "error": "安全拦截：Codex 批处理参数不安全，请使用原生 codex.exe。"}

        env = os.environ.copy()
        if "OPENAI_API_KEY" not in env and not oss_provider:
            key = get_api_key("openai")[0]
            if key:
                env["OPENAI_API_KEY"] = key
        if env.get("OPENAI_API_KEY") and not oss_provider:
            base = provider_config(loaded, "openai")["base_url"]
            if base != DEFAULT_CONFIG["api"]["openai"]["base_url"]:
                env["OPENAI_BASE_URL"] = base
            if "OPENAI_BASE_URL" in env:
                try:
                    env["OPENAI_BASE_URL"] = validate_api_base_url(env["OPENAI_BASE_URL"])
                except ValueError as exc:
                    return 2, {"ok": False, "error": str(exc)}
        proc = subprocess.run(
            cmd,
            env=env,
            input=prompt,
            cwd=str(resolved_wd),
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
            **windows_subprocess_kwargs(),
            timeout=eff_timeout,
            check=False,
        )
        duration = round(time.monotonic() - started, 2)
        last_message = last_msg_path.read_text(encoding="utf-8").strip() if last_msg_path.exists() else ""
    except subprocess.TimeoutExpired:
        duration = round(time.monotonic() - started, 2)
        after_meta, _ = snapshot_metadata(resolved_wd)
        changes = diff_snapshots(resolved_wd, before_meta, before_hashes, after_meta)
        return 1, {
            "ok": False,
            "error": f"Codex 执行超时（>{eff_timeout}s）",
            "model": model,
            "effort": chosen_effort,
            "sandbox": chosen_sandbox,
            "workdir": str(resolved_wd),
            "duration_seconds": duration,
            "file_changes": changes,
        }
    finally:
        if last_msg_path and last_msg_path.exists():
            try:
                last_msg_path.unlink()
            except OSError:
                pass

    if events_out:
        ep = Path(events_out)
        ep.parent.mkdir(parents=True, exist_ok=True)
        ep.write_text(proc.stdout, encoding="utf-8")

    after_meta, after_capped = snapshot_metadata(resolved_wd)
    changes = diff_snapshots(resolved_wd, before_meta, before_hashes, after_meta)
    ev_info = parse_events(proc.stdout)
    stderr_lines = [ln for ln in (proc.stderr or "").splitlines() if ln.strip()]

    warnings: list[str] = []
    if downweighted:
        warnings.append(
            f"提示：模型 '{model}' 在当前偏好中已调低权重（weight={model_weight}），"
            f"常规任务建议优先使用 {ecfg.get('high_difficulty_model', 'gpt-6.3-astra')} / "
            f"{ecfg.get('low_difficulty_model', 'gpt-6.1-sol')}。"
        )
    if before_capped or after_capped:
        warnings.append(f"工作目录文件数超过 {MAX_SNAPSHOT_FILES}，文件快照已截断，请以 git status 为准。")
    if chosen_sandbox == "read-only" and (changes["added"] or changes["modified"] or changes["deleted"]):
        warnings.append("告警：read-only 模式下检测到工作目录文件变化，请立即人工核查！")

    ok = proc.returncode == 0 and not ev_info["errors"]
    result: dict[str, Any] = {
        "ok": ok,
        "exit_code": proc.returncode,
        "backend": "cli",
        "mode": "resume" if resume_thread_id else "exec",
        "model": model,
        "effort": chosen_effort,
        "sandbox": chosen_sandbox,
        "workdir": str(resolved_wd),
        "thread_id": ev_info["thread_id"] or resume_thread_id,
        "duration_seconds": duration,
        "usage": ev_info["usage"],
        "last_message": last_message,
        "file_changes": changes,
        "git": git_summary(resolved_wd),
        "event_count": ev_info["event_count"],
        "errors": ev_info["errors"],
        "warnings": warnings,
        "stderr_tail": stderr_lines[-15:],
    }

    t_path = resolve_telemetry_path(loaded, telemetry_override)
    if t_path is not None:
        max_entries = int((loaded.get("telemetry") or {}).get("max_entries", 500))
        append_jsonl_locked(
            t_path,
            {
                "ts": dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
                "role": "codex-executor",
                "model": model,
                "effort": chosen_effort,
                "sandbox": chosen_sandbox,
                "ok": ok,
                "duration_seconds": duration,
                "thread_id": result["thread_id"],
                "mode": result["mode"],
                "turns": ev_info["turn_count"],
                **({"usage": norm_usage} if (norm_usage := normalize_usage(ev_info["usage"])) is not None else {}),
                "summary": f"+{len(changes['added'])} ~{len(changes['modified'])} -{len(changes['deleted'])}",
            },
            max_entries=max_entries,
        )

    return (0 if ok else 1), result
