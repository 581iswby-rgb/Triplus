"""Real-time quota collector & XSS-safe concentric-ring renderer for Triplus.

Hardened for reliability & cross-platform safety:
- Parallel fetch for Antigravity (`agy usage --json`) and Codex (`codex app-server --stdio`).
- Background threads drain stderr & read stdout safely (prevents 64KB stderr pipe deadlock
  and avoids Unix-only `select.select` on pipes).
- Process-group isolation (`start_new_session=True` + `killpg`) prevents orphaned child processes.
- Strict PII redaction & full HTML escaping on all dynamic strings (zero XSS vectors).
"""

from __future__ import annotations

import datetime as dt
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from . import __version__
from .config import DEFAULT_CONFIG, find_agy_binary, find_codex_binary, find_gemini_binary, load_config, resolve_telemetry_path, default_telemetry_path, resolve_quota_cache_path
from .stats import load_runs, normalize_usage, summarize_runs
from .secrets import PROVIDER_ENV_VARS, list_provider_statuses
from .providers import available_provider, provider_config
from .routing import rank_codex_models
from .security import escape_html_text, redact_sensitive, terminate_process_tree as _terminate_process_tree, windows_subprocess_kwargs


def _local_tz() -> dt.tzinfo:
    return dt.datetime.now().astimezone().tzinfo or dt.timezone.utc


def _parse_iso_utc(raw: str | None) -> dt.datetime | None:
    if not raw:
        return None
    s = raw.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        parsed = dt.datetime.fromisoformat(s)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed
    except ValueError:
        return None


def _from_unix_ts(ts: int | float | None) -> dt.datetime | None:
    if ts is None:
        return None
    try:
        return dt.datetime.fromtimestamp(float(ts), tz=dt.timezone.utc)
    except (ValueError, OSError, OverflowError):
        return None


def format_reset(target: dt.datetime | None, now: dt.datetime) -> dict[str, Any]:
    if target is None:
        return {
            "reset_iso": None,
            "reset_local": None,
            "countdown": None,
            "seconds_until_reset": None,
        }
    local_dt = target.astimezone(_local_tz())
    delta_sec = max(0, int((target - now).total_seconds()))
    days, rem = divmod(delta_sec, 86400)
    hours, rem = divmod(rem, 3600)
    mins = rem // 60
    if days > 0:
        countdown = f"{days}d {hours}h"
    elif hours > 0:
        countdown = f"{hours}h {mins}m"
    elif mins > 0:
        countdown = f"{mins}m"
    else:
        countdown = "<1m" if delta_sec > 0 else "已重置"
    return {
        "reset_iso": target.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
        "reset_local": local_dt.strftime("%m-%d %H:%M"),
        "countdown": countdown,
        "seconds_until_reset": delta_sec,
    }


def fetch_antigravity_quota(
    now: dt.datetime,
    *,
    agy_bin: str | None = None,
    timeout: int = 20,
) -> dict[str, Any]:
    if not agy_bin:
        return {"ok": False, "error": "未找到 agy 可执行文件", "gemini": None, "claude": None}
    try:
        proc = subprocess.run(
            [agy_bin, "usage", "--json"],
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
            **windows_subprocess_kwargs(),
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"agy usage 查询超时（>{timeout}s）", "gemini": None, "claude": None}
    except OSError as exc:
        return {"ok": False, "error": f"执行 agy 失败: {exc}", "gemini": None, "claude": None}

    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip().splitlines()
        msg = err[-1] if err else f"exit code {proc.returncode}"
        return {"ok": False, "error": f"agy usage 返回错误: {msg}", "gemini": None, "claude": None}

    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        return {"ok": False, "error": f"无法解析 agy usage JSON: {exc}", "gemini": None, "claude": None}

    groups = payload.get("command", {}).get("data", {}).get("groups", [])
    gemini_data: dict[str, Any] | None = None
    claude_data: dict[str, Any] | None = None

    for g in groups:
        gname = str(g.get("name", ""))
        gdesc = str(g.get("description", ""))
        buckets_out: dict[str, Any] = {}
        for b in g.get("buckets", []):
            win = b.get("window") or b.get("id") or "unknown"
            frac = b.get("remaining_fraction")
            pct = round(float(frac) * 100.0, 1) if isinstance(frac, (int, float)) else None
            reset_info = format_reset(_parse_iso_utc(b.get("reset_time")), now)
            buckets_out[win] = {
                "id": b.get("id"),
                "name": b.get("name"),
                "remaining_pct": pct,
                "used_pct": round(100.0 - pct, 1) if pct is not None else None,
                **reset_info,
            }
        entry = {
            "group_name": gname,
            "models_note": gdesc,
            "five_hour": buckets_out.get("5h"),
            "weekly": buckets_out.get("weekly"),
        }
        lower = gname.lower()
        if "gemini" in lower:
            gemini_data = entry
        elif "claude" in lower or "3p" in lower:
            claude_data = entry

    return {
        "ok": True,
        "error": None,
        "gemini": gemini_data,
        "claude": claude_data,
    }


def _parse_codex_window(win: dict[str, Any] | None, now: dt.datetime) -> dict[str, Any] | None:
    if not isinstance(win, dict):
        return None
    used = win.get("usedPercent")
    used_f = round(float(used), 1) if isinstance(used, (int, float)) else None
    rem_f = round(max(0.0, 100.0 - used_f), 1) if used_f is not None else None
    reset_info = format_reset(_from_unix_ts(win.get("resetsAt")), now)
    return {
        "window_mins": win.get("windowDurationMins"),
        "used_pct": used_f,
        "remaining_pct": rem_f,
        **reset_info,
    }


def _codex_rpc(codex_bin: str, method: str, timeout: int) -> dict[str, Any]:
    proc: subprocess.Popen[str] | None = None
    try:
        popen_kwargs: dict[str, Any] = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "bufsize": 1,
        }
        if os.name == "posix":
            popen_kwargs["start_new_session"] = True

        proc = subprocess.Popen(
            [codex_bin, "app-server", "--stdio"], encoding="utf-8", errors="replace",
            **windows_subprocess_kwargs(), **popen_kwargs,
        )
        assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None

        stdout_q: queue.Queue[str | None] = queue.Queue()
        stderr_tail: list[str] = []

        def _pump_stdout() -> None:
            try:
                assert proc is not None and proc.stdout is not None
                for ln in proc.stdout:
                    stdout_q.put(ln)
            finally:
                stdout_q.put(None)

        def _drain_stderr() -> None:
            try:
                assert proc is not None and proc.stderr is not None
                for ln in proc.stderr:
                    txt = ln.strip()
                    if txt:
                        stderr_tail.append(txt)
                        if len(stderr_tail) > 10:
                            stderr_tail.pop(0)
            except Exception:
                pass

        t_out = threading.Thread(target=_pump_stdout, daemon=True)
        t_err = threading.Thread(target=_drain_stderr, daemon=True)
        t_out.start()
        t_err.start()

        def send(obj: dict[str, Any]) -> None:
            assert proc is not None and proc.stdin is not None
            proc.stdin.write(json.dumps(obj) + "\n")
            proc.stdin.flush()

        deadline = time.monotonic() + timeout

        def read_response(target_id: int) -> dict[str, Any] | None:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                try:
                    line = stdout_q.get(timeout=min(0.5, remaining))
                except queue.Empty:
                    continue
                if line is None:
                    return None
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(msg, dict) and msg.get("id") == target_id:
                    return msg

        send(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "clientInfo": {"name": "triplus", "version": __version__},
                    "capabilities": {"experimentalApi": True},
                },
            }
        )
        init_resp = read_response(1)
        if not init_resp or "error" in init_resp:
            err_msg = (init_resp or {}).get("error") or (stderr_tail[-1] if stderr_tail else "initialize 超时或失败")
            raise ValueError(f"Codex app-server 初始化失败: {err_msg}")

        send({"jsonrpc": "2.0", "method": "initialized", "params": {}})
        params = {"includeHidden": True} if method == "model/list" else {}
        models = []
        seen = set()
        request_id = 2
        while True:
            send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
            response = read_response(request_id)
            if not response or not isinstance(response.get("result"), dict):
                error = (response or {}).get("error") or (stderr_tail[-1] if stderr_tail else "超时")
                raise ValueError(f"{method} 失败: {error}")
            result = response["result"]
            if method != "model/list":
                return result
            models.extend(result.get("data") or [])
            cursor = result.get("nextCursor")
            if not cursor or cursor in seen:
                return {"data": models}
            seen.add(cursor)
            params["cursor"] = cursor
            request_id += 1
    finally:
        if proc is not None:
            _terminate_process_tree(proc)
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass


def fetch_codex_quota(
    now: dt.datetime,
    *,
    codex_bin: str | None = None,
    timeout: int = 20,
    high_model: str = "gpt-6.3-astra",
    low_model: str = "gpt-6.1-sol",
) -> dict[str, Any]:
    if not codex_bin:
        return {"ok": False, "error": "未找到 Codex CLI 可执行文件", "codex": None}

    try:
        res = _codex_rpc(codex_bin, "account/rateLimits/read", timeout)
        primary_rl = res.get("rateLimits") or {}
        by_id_raw = res.get("rateLimitsByLimitId") or {}
        extra_buckets: list[dict[str, Any]] = []
        for lid, item in by_id_raw.items():
            if not isinstance(item, dict):
                continue
            extra_buckets.append(
                {
                    "limit_id": lid,
                    "limit_name": item.get("limitName"),
                    "model_slug": item.get("normalModelSlug"),
                    "five_hour": _parse_codex_window(item.get("primary"), now),
                    "weekly": _parse_codex_window(item.get("secondary"), now),
                }
            )

        reset_credits_raw = res.get("rateLimitResetCredits") or {}
        reset_credits_list = []
        for c in reset_credits_raw.get("credits") or []:
            if not isinstance(c, dict):
                continue
            exp_info = format_reset(_from_unix_ts(c.get("expiresAt")), now)
            reset_credits_list.append(
                {
                    "title": c.get("title"),
                    "status": c.get("status"),
                    "expires_local": exp_info["reset_local"],
                    "expires_countdown": exp_info["countdown"],
                }
            )

        codex_info = {
            "plan_type": primary_rl.get("planType"),
            "ordinary_usage_allowed": res.get("ordinaryUsageAllowed"),
            "spend_control_reached": primary_rl.get("spendControlReached"),
            "rate_limit_reached_type": primary_rl.get("rateLimitReachedType"),
            "models_note": f"Codex 共享池：{high_model}（高难）/ {low_model}（低难与降级）",
            "five_hour": _parse_codex_window(primary_rl.get("primary"), now),
            "weekly": _parse_codex_window(primary_rl.get("secondary"), now),
            "buckets_by_limit_id": extra_buckets,
            "reset_credits_available": int(reset_credits_raw.get("availableCount") or 0),
            "reset_credits": reset_credits_list,
        }
        return {"ok": True, "error": None, "codex": codex_info}
    except Exception as exc:
        return {"ok": False, "error": f"Codex 额度查询异常: {exc}", "codex": None}


def _min_pct(five_h: dict[str, Any] | None, weekly: dict[str, Any] | None) -> float | None:
    vals = []
    for d in (five_h, weekly):
        if isinstance(d, dict) and isinstance(d.get("remaining_pct"), (int, float)):
            vals.append(float(d["remaining_pct"]))
    return min(vals) if vals else None


def _health(pct: float | None, warn: float, crit: float, allowed: bool | None = True) -> str:
    if allowed is False:
        return "critical"
    if pct is None:
        return "unknown"
    if pct <= crit:
        return "critical"
    if pct <= warn:
        return "warning"
    return "healthy"


def compute_routing(
    ag: dict[str, Any],
    codex: dict[str, Any],
    *,
    warn_threshold: float,
    crit_threshold: float,
    high_model: str = "gpt-6.3-astra",
    low_model: str = "gpt-6.1-sol",
    allowed_models: list[str] | None = None,
    cfg: dict[str, Any] | None = None,
    gemini_cli_available: bool = False,
) -> dict[str, Any]:
    loaded = cfg if cfg is not None else DEFAULT_CONFIG
    gcfg = loaded.get("gemini") or DEFAULT_CONFIG["gemini"]
    rcfg = loaded.get("reviewer") or DEFAULT_CONFIG["reviewer"]
    ecfg = loaded.get("executor") or DEFAULT_CONFIG["executor"]

    g = ag.get("gemini") or {}
    c = ag.get("claude") or {}
    x = codex.get("codex") or {}

    neon_min = _min_pct(g.get("five_hour"), g.get("weekly")) if ag.get("ok") else None
    opus_min = _min_pct(c.get("five_hour"), c.get("weekly")) if ag.get("ok") else None
    codex_min = _min_pct(x.get("five_hour"), x.get("weekly")) if codex.get("ok") else None
    codex_allowed = x.get("ordinary_usage_allowed") if codex.get("ok") else None

    neon_health = _health(neon_min, warn_threshold, crit_threshold)
    opus_health = _health(opus_min, warn_threshold, crit_threshold)
    codex_health = _health(codex_min, warn_threshold, crit_threshold, allowed=codex_allowed)

    short_high = high_model.replace("gpt-", "")
    short_low = low_model.replace("gpt-", "")

    if not codex.get("ok"):
        codex_high_rec = "unavailable"
        codex_note = f"Codex 额度读取失败：{codex.get('error')}"
    elif codex_allowed is False or (codex_min is not None and codex_min <= 0):
        codex_high_rec = "paused"
        codex_note = "Codex 普通额度已耗尽，暂停派发或手动检查重置券"
    elif codex_min is not None and codex_min < warn_threshold:
        codex_high_rec = low_model
        codex_note = f"Codex 剩余 {codex_min:.0f}%（<{warn_threshold:.0f}%），建议中低难降级 {short_low} / 6-luna（6.2 系列已降权）"
    else:
        codex_high_rec = high_model
        codex_note = f"Codex 额度充足：高难 {short_high} / 常规 {short_low} / 视觉 6.1-terra（6.2 系列权重已调低）"

    claude_primary = str(rcfg.get("default_family", "claude-opus-5-5"))
    claude_fallback = str(rcfg.get("fallback_family", "claude-sonnet-5-5"))
    if not ag.get("ok"):
        opus_gate_rec = "unavailable"
        claude_rec_family = claude_primary
        opus_note = f"Antigravity 额度读取失败：{ag.get('error')}"
    elif not c and ag.get("source") == "api_budget":
        opus_gate_rec, claude_rec_family, opus_note = "unavailable", claude_primary, "Claude 未连接"
    elif opus_min is not None and opus_min <= crit_threshold:
        opus_gate_rec = "skip-quota-low"
        claude_rec_family = claude_fallback
        opus_note = f"Claude/GPT 桶剩余 {opus_min:.0f}%，暂停自动重审；必要时可人工确认或轻用 {claude_fallback}"
    elif opus_min is not None and opus_min < warn_threshold:
        opus_gate_rec = "kickoff-only-low-medium"
        claude_rec_family = claude_fallback
        opus_note = f"Claude/GPT 桶剩余 {opus_min:.0f}%，T2 优先降级 {claude_fallback}，T3 收紧为开局单门禁"
    else:
        opus_gate_rec = "adaptive"
        claude_rec_family = claude_primary
        opus_note = f"Claude 额度充足：高难/终审优先 {claude_primary}，中轻审可选 {claude_fallback}"

    gem_default = str(gcfg.get("default_family", "gemini-4-neon"))
    gem_writing = str(gcfg.get("writing_family", "gemini-4-carbon"))
    gem_fcfg = gcfg.get("cli_fallback") or DEFAULT_CONFIG["gemini"]["cli_fallback"]
    gem_fb_enabled = bool(gem_fcfg.get("enabled", True)) and (
        "gemini-4-neon" in gem_fcfg.get("replaces_families", ["gemini-4-neon"])
    )
    gem_can_fb = gem_fb_enabled and gemini_cli_available
    gem_note: str | None = None
    if not ag.get("ok"):
        if gem_can_fb:
            gem_policy = "fallback-gemini-cli"
            gem_backend = "gemini-cli"
            gem_note = "Antigravity 不可用，Neon 建议切换本机 Gemini CLI（--backend gemini-cli）替代运行"
        else:
            gem_policy = "unavailable"
            gem_backend = "agy"
    elif neon_min is not None and neon_min <= crit_threshold:
        if gem_can_fb:
            gem_policy = "fallback-gemini-cli"
            gem_backend = "gemini-cli"
            gem_note = (
                f"Antigravity Gemini 桶剩余 {neon_min:.0f}%（<={crit_threshold:.0f}%），"
                "Neon 建议切换本机 Gemini CLI 替代运行（文字任务余额 >0% 时保留 4 Carbon）"
            )
        else:
            gem_policy = "conserve-helium-hydrogen"
            gem_backend = "agy"
            gem_note = (
                f"Antigravity Gemini 桶剩余 {neon_min:.0f}%（<={crit_threshold:.0f}%），"
                "建议降档节能或安装本机 Gemini CLI 作为 Neon 备用后端"
            )
    elif neon_min is not None and neon_min < warn_threshold:
        gem_policy = "conserve-helium-hydrogen"
        gem_backend = "agy"
    else:
        gem_policy = "prefer-neon-carbon"
        gem_backend = "agy"

    if not g and ag.get("source") == "api_budget":
        gem_policy, gem_note = "unavailable", "Gemini 未连接"
    if g.get("source") == "api_budget":
        gem_backend = "api"
        gem_policy = "api-budget"
        gem_default = provider_config(loaded, g["provider"])["default_model"]
        gem_writing = provider_config(loaded, g["provider"]).get("writing_model") or gem_default
        gem_note = f"Gemini API 预算剩余 {neon_min:g}%"
    if c.get("source") == "api_budget":
        claude_rec_family = provider_config(loaded, c["provider"])["default_model"]
        opus_note = f"Claude API 预算剩余 {opus_min:g}%"
    if x.get("source") == "api_budget":
        info = provider_config(loaded, x["provider"])
        low_model = info.get("light_model") or info["default_model"]
        codex_high_rec = info["default_model"] if codex_allowed else "paused"
        codex_note = f"Codex API 预算剩余 {codex_min:g}%"
    ranked = rank_codex_models(loaded)
    if allowed_models is not None:
        allowed_set = set(allowed_models)
        ranked = [r for r in ranked if r["model"] in allowed_set]
        allowed_list = sorted(allowed_models)
    else:
        allowed_list = sorted(r["model"] for r in ranked)
    downweighted_models = [r["model"] for r in ranked if r["downweighted"]]

    levels = [neon_health, opus_health, codex_health]
    if "critical" in levels:
        overall = "critical"
    elif "warning" in levels or "unknown" in levels:
        overall = "warning"
    else:
        overall = "healthy"

    return {
        "overall_status": overall,
        "warn_threshold_pct": warn_threshold,
        "critical_threshold_pct": crit_threshold,
        "agents": {
            "neon": {
                "min_remaining_pct": neon_min,
                "health": neon_health,
                "recommended_policy": gem_policy,
                "active_backend": gem_backend,
                "fallback_cli_available": gemini_cli_available,
                "fallback_enabled": gem_fb_enabled,
                "preferred_general_family": gem_default,
                "preferred_writing_family": gem_writing,
                "available_families": sorted((gcfg.get("families") or {}).keys()),
            },
            "opus": {
                "active_backend": "api" if c.get("source") == "api_budget" else "agy",
                "min_remaining_pct": opus_min,
                "health": opus_health,
                "recommended_policy": opus_gate_rec,
                "preferred_family": claude_primary,
                "fallback_family": claude_fallback,
                "recommended_family": claude_rec_family,
                "available_families": sorted((rcfg.get("families") or {}).keys()),
            },
            "codex": {
                "active_backend": "api" if x.get("source") == "api_budget" else "cli",
                "min_remaining_pct": codex_min,
                "health": codex_health,
                "recommended_high_model": codex_high_rec,
                "locked_low_model": low_model,
                "vision_model": str(ecfg.get("vision_model", "gpt-6.1-terra")),
                "lightweight_model": str(ecfg.get("lightweight_model", "gpt-6-luna")),
                "allowed_models": allowed_list,
                "ranked_models": [r["model"] for r in ranked],
                "downweighted_models": downweighted_models,
            },
        },
        "advisories": [adv for adv in (gem_note, codex_note, opus_note) if adv],
    }


def read_recent_runs(path: Path | None, limit: int = 5) -> list[dict[str, Any]]:
    if not path or not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines()[-limit * 3 :]:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                rows.append(
                    {
                        "ts": obj.get("ts"),
                        "role": obj.get("role"),
                        "model": obj.get("model"),
                        "effort": obj.get("effort"),
                        "ok": obj.get("ok"),
                        "duration_s": obj.get("duration_seconds"),
                        "note": obj.get("summary") or obj.get("verdict") or obj.get("stage"),
                    }
                )
            except json.JSONDecodeError:
                continue
    except OSError:
        return []
    return rows[-limit:][::-1]


def _write_widget_snapshot(snap: dict[str, Any]) -> None:
    """Publish only the five-hour buckets from the already redacted snapshot."""
    override = os.environ.get("TRIPLUS_WIDGET_CACHE_FILE")
    if override is not None and override.strip().lower() in ("", "0", "off", "false"):
        return
    try:
        if override:
            path = Path(override).expanduser()
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        else:
            cache = Path.home() / "Library/Containers/io.github.triplus.hud.widget/Data/Library/Caches"
            if not cache.is_dir():
                return
            path = cache / "triplus-widget-snapshot.json"

        def bucket(provider: str, name: str) -> dict[str, Any]:
            window = (snap[provider].get(name) or {}).get("five_hour") or {}
            return {"five_hour": {k: window.get(k) for k in ("remaining_pct", "reset_iso")}}

        data = {
            "schema_version": snap["schema_version"],
            "collected_at_utc": snap["collected_at_utc"],
            "antigravity": {
                "ok": snap["antigravity"]["ok"],
                "gemini": bucket("antigravity", "gemini"),
                "claude": bucket("antigravity", "claude"),
            },
            "codex": {"ok": snap["codex"]["ok"], "codex": bucket("codex", "codex")},
        }
        tmp = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False)
        try:
            with tmp:
                json.dump(data, tmp, allow_nan=False)
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    except (OSError, RuntimeError, ValueError, TypeError):
        pass  # A protected or unavailable container must never break quota collection.


def _compute_api_budget_window(rows, *, window_seconds: int, budget_tokens: int,
                               now: dt.datetime) -> dict[str, Any]:
    span = dt.timedelta(seconds=window_seconds)
    used, first = 0, None
    for row in rows:
        if row.get("backend", "api") != "api":
            continue
        ts = _parse_iso_utc(str(row.get("ts", "")))
        tokens = (normalize_usage(row.get("usage")) or {}).get("total_tokens", 0)
        if ts and now - span < ts <= now and tokens:
            used += tokens
            first = min(first, ts) if first else ts
    pct = min(100.0, round(used * 100 / budget_tokens, 2)) if budget_tokens > 0 else 100.0
    return dict(remaining_pct=round(100 - pct, 2), used_pct=pct, used_tokens=used,
                budget_tokens=budget_tokens, source="api_budget",
                **format_reset(first + span if first else None, now))


def _apply_api_budgets(cfg, statuses, ag, codex, path, now):
    prefer = cfg.get("api", {}).get("prefer_mode", "auto")
    rows = None
    ag_ok = ag.get("ok")
    for family, target in (("gemini", ag), ("claude", ag), ("codex", codex)):
        if prefer != "api" and (ag_ok if target is ag else codex.get("ok")):
            continue
        provider = available_provider(family, cfg, statuses)
        if not provider:
            continue
        if rows is None:
            rows = load_runs(path, days=7) if path else []
        info = provider_config(cfg, provider)
        selected = [r for r in rows if r.get("backend") == "api" and
                    str(r.get("role", "")).startswith(("opus", "claude") if family == "claude" else family)
                    and r.get("provider", provider) == provider]
        bucket = dict(source="api_budget", provider=provider)
        for name, hours in (("five_hour", 5), ("weekly", 168)):
            bucket[name] = _compute_api_budget_window(selected, window_seconds=hours*3600,
                                                      budget_tokens=int(info[name+"_token_budget"]), now=now)
        if family == "codex":
            remaining = _min_pct(bucket["five_hour"], bucket["weekly"])
            bucket.update(plan_type="api", ordinary_usage_allowed=remaining > 0, reset_credits_available=0,
                          buckets_by_limit_id=[], reset_credits=[])
        target.update(ok=True, source="api_budget", error=None)
        target[family] = bucket


def collect_snapshot(
    *,
    cfg: dict[str, Any] | None = None,
    warn_threshold: float | None = None,
    crit_threshold: float | None = None,
    timeout: int | None = None,
    runs_file: Path | None = None,
    agy_bin: str | None = None,
    codex_bin: str | None = None,
    gemini_bin: str | None = None,
    max_age_seconds: float | None = None,
    cache_file: Path | None = None,
) -> dict[str, Any]:
    loaded = cfg if cfg is not None else load_config()
    qcfg = loaded.get("quota") or {}
    ecfg = loaded.get("executor") or {}

    warn = float(warn_threshold if warn_threshold is not None else qcfg.get("warn_threshold_pct", 20.0))
    crit = float(crit_threshold if crit_threshold is not None else qcfg.get("critical_threshold_pct", 10.0))
    to = int(timeout if timeout is not None else qcfg.get("timeout_seconds", 20))
    high_model = str(ecfg.get("high_difficulty_model", "gpt-6.3-astra"))
    low_model = str(ecfg.get("low_difficulty_model", "gpt-6.1-sol"))
    allowed_models = list((ecfg.get("allowed_models") or {high_model: [], low_model: []}).keys())

    t_path = runs_file if runs_file is not None else resolve_telemetry_path(loaded)
    stats_runs_path = runs_file if runs_file is not None else (resolve_telemetry_path(loaded) or default_telemetry_path())
    now = dt.datetime.now(dt.timezone.utc)
    env_flags = {p: bool(os.environ.get(v, "").strip()) for p, v in PROVIDER_ENV_VARS.items()}
    cache_allowed = cache_file is not None or (agy_bin is None and codex_bin is None)
    cpath = resolve_quota_cache_path(loaded, cache_file) if cache_allowed else None
    if max_age_seconds is not None and max_age_seconds > 0 and cpath is not None:
        try:
            cached = json.loads(cpath.read_text(encoding="utf-8")) if cpath.is_file() else None
            if isinstance(cached, dict) and (cached.get("antigravity", {}).get("ok") or cached.get("codex", {}).get("ok")):
                ts = _parse_iso_utc(cached.get("collected_at_utc"))
                routing = cached.get("routing") or {}
                if (cached.get("api_env_flags", env_flags) == env_flags
                        and not any(cached.get(k, {}).get("source") == "api_budget" for k in ("antigravity", "codex"))
                        and loaded.get("api", {}).get("prefer_mode") != "api"
                        and ts is not None and -5 <= (now - ts).total_seconds() <= max_age_seconds
                        and routing.get("warn_threshold_pct") == warn
                        and routing.get("critical_threshold_pct") == crit):
                    cached["recent_runs"] = read_recent_runs(t_path)
                    cached["stats_summary"] = summarize_runs(load_runs(stats_runs_path, limit=100))
                    cached["from_cache"] = True
                    return redact_sensitive(cached)
        except (OSError, ValueError, TypeError, AttributeError):
            pass

    statuses = list_provider_statuses(loaded)
    resolved_agy = agy_bin if agy_bin is not None else find_agy_binary(loaded)
    resolved_codex = codex_bin if codex_bin is not None else find_codex_binary(loaded)
    resolved_gemini = gemini_bin if gemini_bin is not None else find_gemini_binary(loaded)

    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_ag = pool.submit(fetch_antigravity_quota, now, agy_bin=resolved_agy, timeout=to)
        fut_cx = pool.submit(
            fetch_codex_quota,
            now,
            codex_bin=resolved_codex,
            timeout=to,
            high_model=high_model,
            low_model=low_model,
        )
        ag = fut_ag.result()
        codex = fut_cx.result()

    _apply_api_budgets(loaded, statuses, ag, codex, t_path, now)
    routing = compute_routing(
        ag,
        codex,
        warn_threshold=warn,
        crit_threshold=crit,
        high_model=high_model,
        low_model=low_model,
        allowed_models=allowed_models,
        cfg=loaded,
        gemini_cli_available=bool(resolved_gemini),
    )
    recent_runs = read_recent_runs(t_path)

    def _fmt_pct(d: dict[str, Any] | None) -> str:
        if not isinstance(d, dict) or d.get("remaining_pct") is None:
            return "--"
        return f"{round(d['remaining_pct'])}%"

    g5 = (ag.get("gemini") or {}).get("five_hour")
    c5 = (ag.get("claude") or {}).get("five_hour")
    x5 = (codex.get("codex") or {}).get("five_hour")
    compact = f"N {_fmt_pct(g5)} · O {_fmt_pct(c5)} · C {_fmt_pct(x5)}"

    snap = {
        "schema_version": "1.0",
        "collected_at_utc": now.isoformat().replace("+00:00", "Z"),
        "collected_at_local": now.astimezone(_local_tz()).strftime("%Y-%m-%d %H:%M:%S %Z"),
        "api_providers": statuses,
        "api_env_flags": env_flags,
        "compact_bar": compact,
        "antigravity": ag,
        "codex": codex,
        "routing": routing,
        "recent_runs": recent_runs,
        "stats_summary": summarize_runs(load_runs(stats_runs_path, limit=100)),
        "from_cache": False,
        "bucket_disclosure": (
            "两端接口均按额度桶计量：Antigravity Gemini 桶覆盖 4 Neon / 4 Carbon / Helium / 4 Hydrogen / Orchestrator，"
            "Claude/GPT 桶覆盖 Opus 5.5 / Sonnet 5.5，Codex 共享池覆盖全部 Codex 模型（6.2 系列权重已调低）。"
        ),
    }
    if ag.get("source") == "api_budget" or codex.get("source") == "api_budget":
        snap["bucket_disclosure"] = "API 预算按本机运行记录滚动统计 5 小时和 7 天用量，倒计时指向下一笔用量移出窗口的时间。"
    cleaned = redact_sensitive(snap)
    if (ag.get("ok") or codex.get("ok")) and cpath is not None:
        tmp: str | None = None
        try:
            cpath.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".quota-cache-", suffix=".json", dir=cpath.parent)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                os.chmod(tmp, 0o600)
                json.dump(cleaned, fh, ensure_ascii=False)
            os.replace(tmp, cpath)
        except OSError:
            pass
        finally:
            if tmp is not None:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
    if sys.platform == "darwin" and (ag.get("ok") or codex.get("ok")):
        _write_widget_snapshot(cleaned)
    return cleaned


def format_summary(snap: dict[str, Any]) -> str:
    lines = [
        f"Triplus 额度快照  ({snap['collected_at_local']})",
        f"状态栏简报: {snap['compact_bar']}  |  总体状态: {snap['routing']['overall_status']}",
        "-" * 68,
    ]

    def row(label: str, five: dict[str, Any] | None, week: dict[str, Any] | None, err: str | None) -> str:
        if err:
            return f"{label:<18} ERROR: {err}"
        f_txt = (
            f"{five['remaining_pct']:5.1f}% (重置 {five['countdown'] or '-'})"
            if five and five.get("remaining_pct") is not None
            else "  N/A"
        )
        w_txt = (
            f"{week['remaining_pct']:5.1f}% (重置 {week['countdown'] or '-'})"
            if week and week.get("remaining_pct") is not None
            else "  N/A"
        )
        return f"{label:<18} 5h: {f_txt:<22} 周: {w_txt}"

    ag = snap["antigravity"]
    g = ag.get("gemini") or {}
    c = ag.get("claude") or {}
    cx = snap["codex"]
    x = cx.get("codex") or {}

    lines.append(row("Gemini (API)" if g.get("source") else "Gemini (4 Neon+)", g.get("five_hour"), g.get("weekly"), None if ag.get("ok") else ag.get("error")))
    lines.append(row("Claude (API)" if c.get("source") else "Claude (Opus/Son)", c.get("five_hour"), c.get("weekly"), None if ag.get("ok") else ag.get("error")))
    lines.append(
        row(
            f"Codex ({x.get('plan_type') or 'plus'})",
            x.get("five_hour"),
            x.get("weekly"),
            None if cx.get("ok") else cx.get("error"),
        )
    )
    if cx.get("ok") and x.get("reset_credits_available", 0) > 0:
        lines.append(f"Codex 免费重置券: 可用 {x['reset_credits_available']} 次")
    lines.append("-" * 68)
    for adv in snap["routing"]["advisories"]:
        lines.append(f"路由建议: {adv}")
    lines.append(f"口径说明: {snap['bucket_disclosure']}")
    return "\n".join(lines)


def render_html(snap: dict[str, Any], *, mode: str = "inline", live_api_url: str | None = None) -> str:
    """Generate an XSS-safe concentric-ring HTML dashboard.

    Supports both Antigravity Generative UI (inline/standalone, no external network calls)
    and optional local loopback live-refresh (`live_api_url="/api/quota"`).
    """
    is_standalone = mode == "standalone"
    body_cls = (
        "bg-[var(--background)] text-[var(--foreground)] antialiased p-4 m-0"
        if is_standalone
        else "bg-transparent text-[var(--foreground)] antialiased p-0 m-0"
    )
    # Safe JSON embedding: escape '<', '>', '&', U+2028, U+2029 so script breakout is impossible
    snap_json = (
        json.dumps(redact_sensitive(snap), ensure_ascii=False)
        .replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )
    title_escaped = escape_html_text(f"Triplus Quota Rings · {snap.get('collected_at_local', '')}")
    api_js = json.dumps(live_api_url) if live_api_url else "null"

    # For standalone local browser mode (live_api_url set), provide clean theme fallback CSS without
    # violating Antigravity Generative UI's `:root` rule in inline mode.
    fallback_style = (
        """<style>
    :root {
      color-scheme: light dark;
      --background: #0f1115; --card: #171a21; --foreground: #f3f4f6;
      --muted-foreground: #9ca3af; --border: rgba(255,255,255,0.12);
      --card-border: rgba(255,255,255,0.10); --primary: #527ab0;
      --primary-foreground: #ffffff; --chart-1: #527ab0; --chart-2: #7a9ec7;
      --chart-3: #adc7e0; --warning: #d19e61; --error: #cc6b6b; --success: #6b9e78;
    }
    @media (prefers-color-scheme: light) {
      :root {
        --background: #f8fafc; --card: #ffffff; --foreground: #0f172a;
        --muted-foreground: #64748b; --border: rgba(15,23,42,0.12);
        --card-border: rgba(15,23,42,0.08);
      }
    }
    /* Self-contained layout rules matching the Generative UI utility classes */
    * { box-sizing: border-box; border: 0 solid var(--border); }
    body {
      font: 14px/1.5 -apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI", sans-serif;
      background: var(--background); color: var(--foreground); margin: 0; padding: 20px 16px;
      -webkit-font-smoothing: antialiased;
    }
    #app {
      max-width: 448px; margin: 0 auto; background: var(--card);
      border: 1px solid var(--card-border); border-radius: 16px; padding: 16px 18px;
      box-shadow: 0 8px 24px rgba(0,0,0,0.12);
    }
    .space-y-3 > * + * { margin-top: 12px; }
    .space-y-1 > * + * { margin-top: 4px; }
    .flex { display: flex; }
    .flex-col { flex-direction: column; }
    @media (min-width: 420px) { .sm\\:flex-row { flex-direction: row; } }
    .flex-wrap { flex-wrap: wrap; }
    .items-center { align-items: center; }
    .items-baseline { align-items: baseline; }
    .justify-between { justify-content: space-between; }
    .gap-4 { gap: 16px; } .gap-3 { gap: 12px; } .gap-2 { gap: 8px; }
    .gap-1\\.5 { gap: 6px; } .gap-1 { gap: 4px; }
    .min-w-0 { min-width: 0; } .shrink-0 { flex-shrink: 0; } .w-full { width: 100%; }
    .w-36 { width: 144px; } .h-36 { height: 144px; }
    .w-1\\.5 { width: 6px; } .h-6 { height: 24px; }
    .p-3 { padding: 12px; } .p-0\\.5 { padding: 2px; }
    .py-1 { padding-top: 4px; padding-bottom: 4px; }
    .py-0\\.5 { padding-top: 2px; padding-bottom: 2px; }
    .px-2\\.5 { padding-left: 10px; padding-right: 10px; }
    .px-2 { padding-left: 8px; padding-right: 8px; }
    .pb-2 { padding-bottom: 8px; } .pt-2 { padding-top: 8px; }
    .border { border-width: 1px; border-color: var(--border); }
    .border-t { border-top-width: 1px; border-color: var(--card-border); }
    .border-b { border-bottom-width: 1px; border-color: var(--card-border); }
    .border-\\[var\\(--border\\)\\] { border-color: var(--border); }
    .border-\\[var\\(--card-border\\)\\] { border-color: var(--card-border); }
    .rounded-lg { border-radius: 10px; } .rounded-md { border-radius: 6px; }
    .rounded { border-radius: 4px; } .rounded-full { border-radius: 9999px; }
    .divide-y > * + * { border-top-width: 1px; border-color: var(--card-border); }
    .text-base { font-size: 16px; line-height: 22px; }
    .text-sm { font-size: 14px; line-height: 20px; }
    .text-xs { font-size: 12px; line-height: 17px; }
    .text-\\[var\\(--foreground\\)\\] { color: var(--foreground); }
    .text-\\[var\\(--muted-foreground\\)\\] { color: var(--muted-foreground); }
    .text-\\[var\\(--primary-foreground\\)\\] { color: var(--primary-foreground); }
    .hover\\:text-\\[var\\(--foreground\\)\\]:hover { color: var(--foreground); }
    .font-bold { font-weight: 700; } .font-semibold { font-weight: 600; } .font-medium { font-weight: 500; }
    .font-mono { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
    .tabular-nums { font-variant-numeric: tabular-nums; }
    .truncate { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    button { font: inherit; cursor: pointer; background: transparent; color: inherit; }
    .bg-\\[var\\(--primary\\)\\] { background: var(--primary); color: var(--primary-foreground); }
    h2 { margin: 0 0 4px; }
  </style>"""
        if (is_standalone or live_api_url)
        else ""
    )

    stats_js = """
      let statsCard = '';
      if (SNAP.stats_summary && typeof SNAP.stats_summary === 'object') {
        const s = SNAP.stats_summary;
        const rw = s.rework || {};
        const verdicts = rw.claude_verdicts || {};
        const tokens = s.tokens || {};
        const tokenLine = tokens.runs_with_usage > 0
          ? `Token 总计 ${esc(tokens.total_tokens)} · 输入 ${esc(tokens.input_tokens)} · 输出 ${esc(tokens.output_tokens)} · 缓存命中 ${esc(tokens.cache_hit_pct == null ? '—' : tokens.cache_hit_pct + '%')}`
          : '尚无 token 字段（新运行自动采集）';
        statsCard = `<section class="rounded-lg border border-[var(--card-border)] p-3 space-y-1 text-xs text-[var(--muted-foreground)]">
          <h2 class="text-sm font-semibold text-[var(--foreground)]">运行与效率统计（最近 100 次）</h2>
          <div>总计 ${esc(s.total_runs)} 次 · 成功率 ${esc(s.success_rate_pct)}%</div>
          <div>Codex 返工 ${esc(rw.codex_resume_runs)}/${esc(rw.codex_runs)} (${esc(rw.codex_rework_rate_pct)}%) · Claude approved ${esc(verdicts.approved)} / revise ${esc(verdicts.revise)} / block ${esc(verdicts.block)}</div>
          <div>${tokenLine}</div>
        </section>`;
      }
""" if is_standalone else "      const statsCard = '';"

    external_style = '' if (is_standalone or live_api_url) else '<script src="https://www.gstatic.com/antigravity/web/dev/tailwindcss.min.js"></script>'
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{title_escaped}</title>
  {external_style}
  {fallback_style}
</head>
<body class="{body_cls}">
  <div id="app" class="max-w-md mx-auto py-1 space-y-3 min-w-0"></div>
  <script>
    let SNAP = {snap_json};
    const LIVE_API = {api_js};
    let activeWin = '5h';
    let refreshing = false;

    function esc(v) {{
      return String(v == null ? '' : v)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
    }}

    function isLightTheme() {{
      const cl = document.documentElement.classList;
      if (cl.contains('light')) return true;
      if (cl.contains('dark')) return false;
      return window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches;
    }}

    function bluePalette() {{
      return isLightTheme()
        ? {{ neon: '#2E4F7A', opus: '#5275A6', codex: '#7D9EC4', warn: '#B8782E', crit: '#B84747' }}
        : {{ neon: '#527AB0', opus: '#7A9EC7', codex: '#ADC7E0', warn: '#D19E61', crit: '#CC6B6B' }};
    }}

    function ringColor(baseColor, pct, ok, allowed) {{
      const pal = bluePalette();
      if (!ok || allowed === false) return pal.crit;
      if (pct == null) return 'var(--muted-foreground)';
      if (pct <= SNAP.routing.critical_threshold_pct) return pal.crit;
      if (pct <= SNAP.routing.warn_threshold_pct) return pal.warn;
      return baseColor;
    }}

    function fmtCountdown(iso) {{
      if (!iso) return '满额';
      const diff = Math.max(0, Math.floor((new Date(iso).getTime() - Date.now()) / 1000));
      if (diff <= 0) return '已重置';
      const d = Math.floor(diff / 86400);
      const h = Math.floor((diff % 86400) / 3600);
      const m = Math.floor((diff % 3600) / 60);
      if (d > 0) return `${{d}}d ${{h}}h`;
      if (h > 0) return `${{h}}h ${{m}}m`;
      return `${{Math.max(1, m)}}m`;
    }}

    function fmtPct(v) {{
      if (typeof v !== 'number' || Number.isNaN(v)) return '--';
      return `${{v.toFixed(v % 1 === 0 ? 0 : 1)}}%`;
    }}

    function fmtIntPct(v) {{
      if (typeof v !== 'number' || Number.isNaN(v)) return '--';
      return `${{Math.round(v)}}%`;
    }}

    async function triggerRefresh() {{
      if (!LIVE_API || refreshing) return;
      refreshing = true;
      render();
      try {{
        const res = await fetch(LIVE_API, {{ cache: 'no-store' }});
        if (res.ok) {{
          SNAP = await res.json();
        }}
      }} catch (_e) {{
        // Keep last good snapshot on transient failure
      }} finally {{
        refreshing = false;
        render();
      }}
    }}

    function render() {{
      const ag = SNAP.antigravity || {{}};
      const cx = SNAP.codex || {{}};
      const g = ag.gemini || {{}};
      const c = ag.claude || {{}};
      const x = cx.codex || {{}};
      const r = SNAP.routing || {{}};
      const is5h = activeWin === '5h';
      const secLabel = is5h ? '周' : '5h';

      const pal = bluePalette();
      const rings = [
        {{
          name: 'Neon',
          role: '监管',
          r: 64,
          base: pal.neon,
          act: is5h ? g.five_hour : g.weekly,
          sec: is5h ? g.weekly : g.five_hour,
          ok: !!(ag.ok && (g.five_hour || g.weekly)),
          err: ag.error,
          allowed: true
        }},
        {{
          name: 'Opus',
          role: '审核',
          r: 47,
          base: pal.opus,
          act: is5h ? c.five_hour : c.weekly,
          sec: is5h ? c.weekly : c.five_hour,
          ok: !!(ag.ok && (c.five_hour || c.weekly)),
          err: ag.error,
          allowed: true
        }},
        {{
          name: 'Codex',
          role: '执行',
          r: 30,
          base: pal.codex,
          act: is5h ? x.five_hour : x.weekly,
          sec: is5h ? x.weekly : x.five_hour,
          ok: !!(cx.ok && (x.five_hour || x.weekly)),
          err: cx.error,
          allowed: x.ordinary_usage_allowed !== false
        }}
      ];

      const strokeW = 11;
      const svgCircles = rings.map(item => {{
        const pct = item.ok && item.act && typeof item.act.remaining_pct === 'number' ? item.act.remaining_pct : 0;
        const clamped = Math.max(0, Math.min(100, pct));
        const circ = 2 * Math.PI * item.r;
        const dashOffset = circ * (1 - clamped / 100);
        const col = ringColor(item.base, item.act ? item.act.remaining_pct : null, item.ok, item.allowed);
        return `
          <circle cx="76" cy="76" r="${{item.r}}" fill="none" stroke="${{col}}" stroke-opacity="0.18" stroke-width="${{strokeW}}" />
          ${{clamped > 0.5 ? `<circle cx="76" cy="76" r="${{item.r}}" fill="none" stroke="${{col}}" stroke-width="${{strokeW}}" stroke-linecap="round" stroke-dasharray="${{circ.toFixed(2)}}" stroke-dashoffset="${{dashOffset.toFixed(2)}}" transform="rotate(-90 76 76)" style="transition:stroke-dashoffset .35s ease" />` : ''}}
        `;
      }}).join('');

      const legendRows = rings.map(item => {{
        const pct = item.act ? item.act.remaining_pct : null;
        const secPct = item.sec ? item.sec.remaining_pct : null;
        const col = ringColor(item.base, pct, item.ok, item.allowed);
        const cd = item.act && item.act.reset_iso ? fmtCountdown(item.act.reset_iso) : (item.act && item.act.countdown ? item.act.countdown : '满额');
        const subText = item.ok ? `${{secLabel}} ${{fmtIntPct(secPct)}} · ${{cd}}` : (item.err ? `异常: ${{item.err}}` : '未就绪');
        return `
          <div class="flex items-center justify-between gap-3 py-1">
            <div class="flex items-center gap-2 min-w-0">
              <span class="w-1.5 h-6 rounded-full shrink-0" style="background:${{col}}"></span>
              <div class="min-w-0">
                <div class="flex items-baseline gap-1.5">
                  <span class="text-sm font-semibold">${{esc(item.name)}}</span>
                  <span class="text-xs text-[var(--muted-foreground)]">${{esc(item.role)}}</span>
                </div>
                <div class="text-xs font-mono text-[var(--muted-foreground)] truncate" title="${{esc(subText)}}">
                  ${{esc(subText)}}
                </div>
              </div>
            </div>
            <div class="text-base font-bold font-mono tabular-nums shrink-0" style="color:${{col}}">
              ${{item.ok ? esc(fmtPct(pct)) : '--'}}
            </div>
          </div>
        `;
      }}).join('');

      const codexAgent = (r.agents || {{}}).codex || {{}};
      const highRec = String(codexAgent.recommended_high_model || '--').replace(/^gpt-/, '');
      const lowModel = String(codexAgent.locked_low_model || 'gpt-6.1-sol').replace(/^gpt-/, '');
      const credits = Number(x.reset_credits_available || 0);
      const timeStr = String(SNAP.collected_at_local || '').split(' ')[1] || '';

      const btnCls = (k) => activeWin === k
        ? 'px-2.5 py-0.5 rounded text-xs font-medium bg-[var(--primary)] text-[var(--primary-foreground)]'
        : 'px-2.5 py-0.5 rounded text-xs text-[var(--muted-foreground)] hover:text-[var(--foreground)]';

      const refreshBtn = LIVE_API
        ? `<button id="btn-refresh" class="px-2 py-0.5 rounded text-xs border border-[var(--border)] text-[var(--muted-foreground)] hover:text-[var(--foreground)]">${{refreshing ? '刷新中…' : '刷新'}}</button>`
        : '';

      {stats_js}
      document.getElementById('app').innerHTML = `
        <div class="flex items-center justify-between gap-2 pb-2 border-b border-[var(--card-border)]">
          <div class="text-sm font-semibold">Triplus 剩余额度</div>
          <div class="flex items-center gap-1.5">
            ${{refreshBtn}}
            <div class="flex items-center gap-1 p-0.5 rounded-md border border-[var(--border)]">
              <button data-win="5h" class="${{btnCls('5h')}}">5h</button>
              <button data-win="weekly" class="${{btnCls('weekly')}}">周限</button>
            </div>
          </div>
        </div>

        <div class="flex flex-col sm:flex-row items-center gap-4 py-1">
          <svg viewBox="0 0 152 152" class="w-36 h-36 shrink-0" role="img" aria-label="Triplus concentric quota rings">
            ${{svgCircles}}
            <text x="76" y="80" text-anchor="middle" fill="var(--muted-foreground)" font-size="13" font-family="ui-monospace, SFMono-Regular, monospace" font-weight="600">${{is5h ? '5h' : '周限'}}</text>
          </svg>
          <div class="w-full min-w-0 divide-y divide-[var(--card-border)]">
            ${{legendRows}}
          </div>
        </div>

        <div class="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-[var(--card-border)] text-xs text-[var(--muted-foreground)] font-mono">
          <span>高难 ${{esc(highRec)}} · 低难 ${{esc(lowModel)}}${{credits > 0 ? ` · 券×${{esc(credits)}}` : ''}}</span>
          <span>${{esc(timeStr)}} · ${{(ag.source === 'api_budget' || cx.source === 'api_budget') ? '含 API 预算' : '按官方桶'}}</span>
        </div>
        ${{statsCard}}
      `;

      document.querySelectorAll('button[data-win]').forEach(btn => {{
        btn.addEventListener('click', () => {{
          activeWin = btn.getAttribute('data-win');
          render();
        }});
      }});
      const rb = document.getElementById('btn-refresh');
      if (rb) rb.addEventListener('click', triggerRefresh);
    }}

    render();
    window.addEventListener('themechange', render);
    if (window.matchMedia) {{
      const mq = window.matchMedia('(prefers-color-scheme: light)');
      if (mq.addEventListener) mq.addEventListener('change', render);
    }}
    setInterval(() => {{ if (LIVE_API) triggerRefresh(); else render(); }}, LIVE_API ? 300000 : 30000);
  </script>
</body>
</html>
"""
