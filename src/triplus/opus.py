"""Hardened Antigravity (`agy`) wrapper for Claude review gates & Gemini tasks.

Single shared `invoke_agy()` runner serves both:
- Claude review gates (`run_opus_review` / `run_claude_review`: Opus 5.5 & Sonnet 5.5)
- Gemini tasks (`run_gemini_task`: 4 Neon, 4 Carbon, Helium, 4 Hydrogen, Orchestrator)
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from .catalog import cached_model
from .providers import (MODEL_SLUG, available_provider, call_anthropic_api, call_gemini_api,
                        call_openai_api, provider_config)
from .secrets import get_api_key
from .stats import normalize_usage
from .config import DEFAULT_CONFIG, find_agy_binary, find_gemini_binary, load_config, resolve_telemetry_path
from .gemini_cli import (
    ALLOWED_GEMINI_BACKENDS,
    classify_agy_fallback_reason,
    invoke_gemini_cli,
    resolve_gemini_cli_model,
)
from .context import lock_markdown_blocks, unlock_markdown_blocks
from .routing import normalize_task_type
from .security import (
    append_jsonl_locked,
    is_windows_batch_file,
    resolve_windows_batch_to_node,
    validate_safe_id,
    validate_workdir_path,
    windows_subprocess_kwargs,
)

WINDOWS_CMDLINE_MAX = 32000

ALLOWED_STAGES = ("kickoff", "drift", "final")
ALLOWED_GEMINI_MODES = ("plan", "accept-edits", "auto")

CLAUDE_SHORTHANDS: dict[str, str] = {
    "opus": "claude-opus-5-5",
    "opus-5.5": "claude-opus-5-5",
    "claude-opus-5-5": "claude-opus-5-5",
    "sonnet": "claude-sonnet-5-5",
    "sonnet-5.5": "claude-sonnet-5-5",
    "claude-sonnet-5-5": "claude-sonnet-5-5",
}

GEMINI_SHORTHANDS: dict[str, tuple[str, str | None]] = {
    "argon": ("gemini-4-argon", None),
    "3.8-flash": ("gemini-3-8-flash", None),
    "3.7-flash": ("gemini-3-7-flash", None),
    "3.6-flash": ("gemini-3-6-flash", None),
    "3.1-pro": ("gemini-3-1-pro", None),
    "neon": ("gemini-4-neon", None),
    "4-neon": ("gemini-4-neon", None),
    "gemini-4-neon": ("gemini-4-neon", None),
    "carbon": ("gemini-4-carbon", None),
    "4-carbon": ("gemini-4-carbon", None),
    "gemini-4-carbon": ("gemini-4-carbon", None),
    "helium": ("gemini-helium", None),
    "gemini-helium": ("gemini-helium", None),
    "hydrogen": ("gemini-4-hydrogen", None),
    "4-hydrogen": ("gemini-4-hydrogen", None),
    "gemini-4-hydrogen": ("gemini-4-hydrogen", None),
    "orchestrator-neon": ("gemini-orchestrator", "neon"),
    "orchestrator-carbon": ("gemini-orchestrator", "carbon"),
    "orchestrator": ("gemini-orchestrator", "neon"),
}

REVIEW_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "verdict": {
            "type": "string",
            "enum": ["approved", "revise", "block"],
            "description": "approved=放行；revise=调整方向或补齐检查；block=存在前提错误或高风险红线需先确认",
        },
        "stage": {"type": "string", "enum": ["kickoff", "drift", "final"]},
        "direction_summary": {"type": "string"},
        "tone_and_style": {"type": "string"},
        "guardrails": {"type": "array", "items": {"type": "string"}},
        "risks": {"type": "array", "items": {"type": "string"}},
        "required_checks": {"type": "array", "items": {"type": "string"}},
        "revision_requests": {"type": "array", "items": {"type": "string"}},
        "yagni_cuts": {
            "type": "array",
            "items": {"type": "string"},
            "description": "工程任务中可不做、可删除或可复用现有代码替代的冗余范围/抽象",
        },
    },
    "required": [
        "verdict",
        "stage",
        "direction_summary",
        "tone_and_style",
        "guardrails",
        "risks",
        "required_checks",
        "revision_requests",
    ],
    "additionalProperties": False,
}


def _truncate_prompt(text: str, max_chars: int) -> tuple[str, bool]:
    if max_chars > 0 and len(text) > max_chars:
        notice = "\n\n[注意：上下文超过单次命令行参数长度安全上限，已截断尾部；如需完整审阅请缩小范围或分片提交。]\n"
        return text[: max(1000, max_chars - len(notice))] + notice, True
    return text, False


def build_prompt(stage: str, brief: str, context_text: str | None, *, max_chars: int = 64000) -> tuple[str, bool]:
    stage_instructions = {
        "kickoff": (
            "你现在处于【开局方向与基调审核（kickoff）】阶段。"
            "请审视需求前提、总体路线、输出基调、硬性红线与必须独立核验的检查项。"
            "对工程/代码任务须同时按最小完整改动原则（Ponytail 阶梯）把关：追问有没有更小、零多余抽象/依赖的方案，"
            "把可不做、可复用或可删除的冗余范围写入 yagni_cuts；纯文字/报告任务保持自然篇幅，不强行压缩。"
        ),
        "drift": (
            "你现在处于【中途偏航复核（drift）】阶段。"
            "监管方发现了前提冲突、范围偏移或设计取舍争议。请判断是否维持最小方案、回到共享根因修一次，或阻塞请示用户。"
        ),
        "final": (
            "你现在处于【交付终审（final）】阶段。"
            "请按 Correct（正确/边界）→ Safe（安全/防丢数据）→ Scale（并发/负载）→ Tested（非平凡逻辑至少有 1 个失败即报错的精准测试）"
            "→ Fast（明显性能退化）→ Lean（删冗余/合重复/去 YAGNI）顺序核验。"
            "无具体复现案例不报虚警；每条问题须写清触发条件、最小修复（优先删代码或修共享根因）及跳过后果。"
            "不得把“已生成”或“测试运行过”等同于“验收通过”。"
        ),
    }

    parts = [
        f"[TRIPLUS REVIEW GATE | STAGE: {stage}]",
        "角色职责：你仅负责审核方向、基调、边界与交付质量，由监管模型调度执行层落地。",
        "严格只读与无头执行限制：禁止修改任何文件，严禁调用任何终端/Shell 命令（无头审核模式下调用命令会被权限拦截导致失败）；请直接依据以下简报与上下文输出评审结论，不要调用工具。",
        stage_instructions[stage],
        "",
        "=== 任务简报 / 审核对象 ===",
        brief.strip(),
    ]
    if context_text and context_text.strip():
        parts.extend(["", "=== 补充上下文 / 改动与验证证据 ===", context_text.strip()])
    parts.extend(["", "请严格按照 JSON Schema 输出中文结构化审核结论，不要在 JSON 外附加多余文本。"])
    return _truncate_prompt("\n".join(parts), max_chars)


def build_gemini_prompt(
    brief: str,
    context_text: str | None,
    *,
    task_type: str,
    mode: str,
    max_chars: int = 64000,
    locked_prefix: str | None = None,
) -> tuple[str, bool]:
    parts = [f"[TRIPLUS GEMINI TASK | TYPE: {task_type} | MODE: {mode}]"]
    if locked_prefix:
        parts.append(f"保持每个 {{{{{locked_prefix}NNN}}}} 占位符原样且恰好一次；不要编辑、重算或展开。")
    if mode == "plan":
        parts.append("只读无头限制：禁止修改任何文件，严禁调用任何终端/Shell 命令；请直接依据以下简报与上下文输出最终结果。")
    if task_type == "writing":
        parts.append("文风要求：语言直接、平实、自然连贯，避免套模板腔与过度防御性免责表述，直接给出成稿或修订意见。")
    elif task_type in ("code", "vision"):
        parts.append("工程原则（Ponytail）：先读透调用方与边界，取最小完整改动（复用/标准库优先、零多余抽象、绝不削减校验与安全）。")
    parts.extend(["", "=== 任务要求 ===", brief.strip()])
    if context_text and context_text.strip():
        parts.extend(["", "=== 参考上下文 ===", context_text.strip()])
    return _truncate_prompt("\n".join(parts), max_chars)


def _dynamic_model(mid, backend, settings):
    return MODEL_SLUG.fullmatch(mid) and (
        backend == "api" or mid.startswith("gemini-api://") or
        (settings.get("allow_discovered_models", True) and cached_model(mid, ("agy", "api")))
    )


def _api_fallback(error, stderr):
    return classify_agy_fallback_reason(error_text=error, stderr_tail=stderr) or re.search(
        r"\b(?:401|403|unauthenticated|unauthorized|authentication|login)\b|sign in|未登录|认证失败",
        " ".join(map(str, [error, *stderr])), re.I)


def _api_model(raw, family, section, info, writing=False):
    known = DEFAULT_CONFIG[section]["families"]
    if raw and family not in known:
        return raw.removeprefix("gemini-api://")
    return (info.get("writing_model") if writing else None) or info["default_model"]


def resolve_claude_model(*, model: str | None, effort: str | None, rcfg: dict[str, Any], backend: str = "auto") -> tuple[str, str, str]:
    families = rcfg.get("families") or DEFAULT_CONFIG["reviewer"]["families"]
    legacy_map = rcfg.get("models_by_effort") or {
        "low": "claude-opus-5-5-low",
        "medium": "claude-opus-5-5-medium",
        "high": "claude-opus-5-5-high",
    }
    default_effort = str(rcfg.get("default_effort", "medium"))
    default_family = str(rcfg.get("default_family", "claude-opus-5-5"))

    exact = {str(mid): (fam, str(eff)) for fam, info in families.items() for eff, mid in (info.get("models_by_effort") or {}).items()}
    for eff, mid in legacy_map.items():
        exact.setdefault(str(mid), (default_family, str(eff)))

    if model:
        raw = model.strip()
        if raw in exact:
            return exact[raw][0], exact[raw][1], raw
        fam_key = CLAUDE_SHORTHANDS.get(raw.lower(), raw)
        if fam_key in families:
            mmap = families[fam_key].get("models_by_effort") or {}
            chosen_eff = effort or default_effort
            if chosen_eff not in mmap:
                raise ValueError(f"无效的 effort '{chosen_eff}'（{fam_key} 允许值: {sorted(mmap)}）")
            return fam_key, chosen_eff, str(mmap[chosen_eff])
        if _dynamic_model(raw, backend, rcfg):
            return raw, effort or default_effort, raw
        raise ValueError(f"无效的 Claude 模型 '{model}'。可用族: {sorted(families)}（简写: opus / sonnet）")

    chosen_eff = effort or default_effort
    if chosen_eff in legacy_map:
        return default_family, chosen_eff, str(legacy_map[chosen_eff])
    fam_map = (families.get(default_family) or {}).get("models_by_effort") or {}
    if chosen_eff in fam_map:
        return default_family, chosen_eff, str(fam_map[chosen_eff])
    raise ValueError(f"无效的 effort '{chosen_eff}'，允许值: {sorted(legacy_map)}")


def resolve_gemini_model(*, model: str | None, effort: str | None, task_type: str, cfg: dict[str, Any], backend: str = "auto") -> tuple[str, str, str]:
    gcfg = cfg.get("gemini") or DEFAULT_CONFIG["gemini"]
    families = gcfg.get("families") or DEFAULT_CONFIG["gemini"]["families"]
    default_effort = str(gcfg.get("default_effort", "medium"))

    exact = {str(mid): (fam, str(eff)) for fam, info in families.items() for eff, mid in (info.get("models_by_effort") or {}).items()}
    if model:
        raw = model.strip()
        if raw in exact:
            return exact[raw][0], exact[raw][1], raw
        fam, fixed_eff = GEMINI_SHORTHANDS.get(raw.lower(), (raw, None))
        if fam not in families:
            if _dynamic_model(raw, backend, gcfg):
                return raw, effort or default_effort, raw
            raise ValueError(f"未知的 Gemini 模型 '{model}'。可用族: {sorted(families)}（简写: neon/carbon/helium/hydrogen/orchestrator-neon/orchestrator-carbon）")
        mmap = families[fam].get("models_by_effort") or {}
        chosen_eff = fixed_eff or effort or default_effort
        if chosen_eff not in mmap:
            raise ValueError(f"模型族 '{fam}' 不支持 effort '{chosen_eff}'，允许值: {sorted(mmap)}")
        return fam, chosen_eff, str(mmap[chosen_eff])

    writing_fam = str(gcfg.get("writing_family", "gemini-4-carbon"))
    default_fam = str(gcfg.get("default_family", "gemini-4-neon"))
    fam = writing_fam if (task_type == "writing" and writing_fam in families) else default_fam
    if fam not in families:
        fam = next(iter(families))
    mmap = families[fam].get("models_by_effort") or {}
    chosen_eff = effort or default_effort
    if chosen_eff not in mmap and chosen_eff == "xhigh" and "high" in mmap:
        chosen_eff = "high"
    if chosen_eff not in mmap:
        raise ValueError(f"模型族 '{fam}' 不支持 effort '{chosen_eff}'，允许值: {sorted(mmap)}")
    return fam, chosen_eff, str(mmap[chosen_eff])


def invoke_agy(
    *,
    model_id: str,
    full_prompt: str,
    was_truncated: bool,
    max_chars: int,
    mode: str,
    timeout_seconds: int,
    workdir: str | Path | None,
    conversation_id: str | None,
    loaded_cfg: dict[str, Any],
    agy_bin: str | None,
    json_schema: dict[str, Any] | None = None,
    fallback_hint: str | None = None,
) -> tuple[int, dict[str, Any]]:
    """Single hardened execution path for all `agy --print` invocations."""
    ecfg = loaded_cfg.get("executor") or {}
    if conversation_id is not None:
        try:
            conversation_id = validate_safe_id(conversation_id, "conversation_id")
        except ValueError as exc:
            return 2, {"ok": False, "error": str(exc)}

    resolved_workdir: str | None = None
    if workdir is not None:
        try:
            resolved_workdir = str(validate_workdir_path(workdir, extra_forbidden=ecfg.get("forbidden_paths") or []))
        except ValueError as exc:
            return 2, {"ok": False, "error": str(exc)}

    resolved_agy = agy_bin if agy_bin is not None else find_agy_binary(loaded_cfg)
    if not resolved_agy:
        err: dict[str, Any] = {"ok": False, "model": model_id, "error": "未找到 agy 可执行文件"}
        if fallback_hint:
            err.update({"fallback_recommended": True, "fallback_hint": fallback_hint})
        return 1, err

    prefix = [resolved_agy]
    if is_windows_batch_file(resolved_agy):
        direct = resolve_windows_batch_to_node(Path(resolved_agy))
        if not direct:
            err = {
                "ok": False,
                "model": model_id,
                "error": "为防范 Windows .cmd/.bat BatBadBut 注入，已拦截调用。请指向原生 agy.exe 或使用 Antigravity 原生 swarm。",
            }
            if fallback_hint:
                err.update({"fallback_recommended": True, "fallback_hint": fallback_hint})
            return 2, err
        prefix = direct

    started = time.monotonic()
    win_cmdline_clamped = False
    schema_file: Path | None = None
    try:
        cmd = [*prefix, "--model", model_id, "--mode", mode, "--output-format", "json", "--print-timeout", f"{timeout_seconds}s"]
        if json_schema is not None:
            fd, tmp_name = tempfile.mkstemp(prefix="triplus_schema_", suffix=".json")
            schema_file = Path(tmp_name)
            try:
                os.chmod(schema_file, 0o600)
            except OSError:
                pass
            with os.fdopen(fd, "w", encoding="utf-8") as tf:
                json.dump(json_schema, tf, ensure_ascii=False)
            cmd.extend(["--json-schema", str(schema_file)])
        if conversation_id:
            cmd.extend(["--conversation", conversation_id])
        cmd.append(f"--print={full_prompt}")
        if os.name == "nt":
            while len(subprocess.list2cmdline(cmd)) > WINDOWS_CMDLINE_MAX and len(full_prompt) > 1000:
                excess = len(subprocess.list2cmdline(cmd)) - WINDOWS_CMDLINE_MAX
                new_budget = max(1000, len(full_prompt) - max(excess, 512))
                full_prompt, _ = _truncate_prompt(full_prompt, new_budget)
                cmd[-1] = f"--print={full_prompt}"
                win_cmdline_clamped = True
            if win_cmdline_clamped:
                was_truncated = True

        env = os.environ.copy()
        if "GEMINI_API_KEY" not in env and not str(model_id).lower().startswith("claude"):
            key = get_api_key("gemini")[0]
            if key:
                env["GEMINI_API_KEY"] = key
        if any(env.get(var) and env[var] in full_prompt for var in
               ("GEMINI_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "TRIPLUS_CUSTOM_API_KEY")):
            return 2, {"ok": False, "error": "提示或上下文包含 API 密钥，已阻止传入命令行"}
        proc = subprocess.run(
            cmd, env=env,
            cwd=resolved_workdir,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            **windows_subprocess_kwargs(),
            timeout=timeout_seconds + 30,
            check=False,
        )
    except OSError as exc:
        if os.name != "nt":
            raise
        err = {"ok": False, "model": model_id, "error": f"无法启动 agy：{exc}"}
        if fallback_hint:
            err.update({"fallback_recommended": True, "fallback_hint": fallback_hint})
        return 1, err
    except subprocess.TimeoutExpired:
        err = {"ok": False, "model": model_id, "duration_seconds": round(time.monotonic() - started, 2), "error": f"agy 调用超时（>{timeout_seconds}s）"}
        if fallback_hint:
            err.update({"fallback_recommended": True, "fallback_hint": fallback_hint})
        return 1, err
    finally:
        if schema_file and schema_file.exists():
            try:
                schema_file.unlink()
            except OSError:
                pass

    duration = round(time.monotonic() - started, 2)
    stderr_lines = [ln for ln in (proc.stderr or "").splitlines() if ln.strip()]
    parsed_outer: dict[str, Any] | None = None
    if proc.stdout.strip():
        try:
            decoded = json.loads(proc.stdout)
            parsed_outer = decoded if isinstance(decoded, dict) else None
        except json.JSONDecodeError:
            parsed_outer = None

    warnings = [f"输入上下文超过 {max_chars} 字符上限已自动截断，请检查关键证据是否完整。"] if was_truncated else []
    if win_cmdline_clamped:
        warnings.append("Windows 命令行总长接近 32KB 上限，已自动收紧 agy 单次输入以防 WinError 206。")
    return 0, {
        "exit_code": proc.returncode,
        "parsed_outer": parsed_outer,
        "duration_seconds": round(float((parsed_outer or {}).get("duration_seconds") or duration), 2),
        "warnings": warnings,
        "stderr_tail": stderr_lines[-10:],
    }


def run_opus_review(
    *,
    prompt: str,
    stage: str = "kickoff",
    backend: str = "auto",
    api_provider: str | None = None,
    effort: str | None = None,
    model: str | None = None,
    context_text: str | None = None,
    workdir: str | Path | None = None,
    conversation_id: str | None = None,
    timeout: int | None = None,
    cfg: dict[str, Any] | None = None,
    telemetry_override: str | None = None,
    agy_bin: str | None = None,
) -> tuple[int, dict[str, Any]]:
    if stage not in ALLOWED_STAGES:
        return 2, {"ok": False, "error": f"无效的 stage '{stage}'，允许值: {ALLOWED_STAGES}"}

    loaded = cfg if cfg is not None else load_config()
    rcfg = loaded.get("reviewer") or {}
    if backend not in ALLOWED_GEMINI_BACKENDS:
        return 2, {"ok": False, "error": "无效的 backend"}
    prefer = loaded.get("api", {}).get("prefer_mode", "auto")
    auto_api = backend == "auto" and prefer != "cli" and not conversation_id
    binary = agy_bin if agy_bin is not None else find_agy_binary(loaded)
    provider = None
    if backend == "api" or (auto_api and (prefer == "api" or not binary)):
        provider = available_provider("claude", loaded, preferred=api_provider)
    if backend == "api" and not provider:
        return 1, {"ok": False, "error": "请配置 Anthropic 或兼容接口"}
    try:
        if workdir is not None:
            validate_workdir_path(workdir, extra_forbidden=loaded.get("executor", {}).get("forbidden_paths", []))
        chosen_family, chosen_effort, model_id = resolve_claude_model(
            model=None if backend == "gemini-cli" else model, effort=effort, rcfg=rcfg,
            backend="api" if provider else backend)
    except ValueError as exc:
        return 2, {"ok": False, "error": str(exc)}

    eff_timeout = int(timeout if timeout is not None else rcfg.get("timeout_seconds", 180))
    max_chars = int(rcfg.get("max_prompt_chars", 64000))
    full_prompt, was_truncated = build_prompt(stage, prompt, context_text, max_chars=max_chars)
    fallback_hint = f"可使用 Antigravity 原生 swarm 工具（model='{model_id}'）执行只读审阅。"
    actual_backend = "agy"
    if backend == "gemini-cli":
        actual_backend = chosen_family = "gemini-cli"
        if model and not MODEL_SLUG.fullmatch(model):
            return 2, dict(ok=False, error="无效的 CLI 模型")
        irc, raw = invoke_gemini_cli(full_prompt=full_prompt + "\n" + json.dumps(REVIEW_SCHEMA),
            was_truncated=was_truncated, max_chars=max_chars, mode="plan", allow_yolo=False,
            cli_model=model, timeout_seconds=eff_timeout, workdir=workdir, session_id=conversation_id,
            loaded_cfg=loaded)
        if irc:
            return irc, raw
        parsed = raw["parsed"]
        model_id = parsed.get("model") or model or "gemini-cli"
        raw["parsed_outer"] = dict(parsed, status="SUCCESS" if not parsed.get("errors") else "ERROR",
                                   conversation_id=parsed.get("session_id"))
    elif not provider:
        irc, raw = invoke_agy(model_id=model_id, full_prompt=full_prompt, was_truncated=was_truncated,
            max_chars=max_chars, mode="plan", timeout_seconds=eff_timeout, workdir=workdir,
            conversation_id=conversation_id, loaded_cfg=loaded, agy_bin=binary or "",
            json_schema=REVIEW_SCHEMA, fallback_hint=fallback_hint)
        parsed = raw.get("parsed_outer") or {}
        if (auto_api and irc != 2 and (irc or raw["exit_code"] or parsed.get("status") != "SUCCESS")
                and _api_fallback(parsed.get("error") or raw.get("error"), raw.get("stderr_tail", []))):
            provider = available_provider("claude", loaded, preferred=api_provider)
        if irc and not provider:
            raw.update(family=chosen_family, effort=chosen_effort, stage=stage)
            return irc, raw

    if provider:
        if conversation_id:
            return 2, dict(ok=False, error="API 无法续接 conversation_id")
        actual_backend = "api"
        info = provider_config(loaded, provider)
        model_id = _api_model(model, chosen_family, "reviewer", info)
        if not MODEL_SLUG.fullmatch(model_id):
            return 2, dict(ok=False, error="请配置有效的 API 模型")
        params = dict(prompt=full_prompt, model=model_id, api_key=get_api_key(provider)[0] or "",
                      base_url=info["base_url"], effort=chosen_effort, json_schema=REVIEW_SCHEMA, timeout=eff_timeout)
        if provider == "custom_openai":
            irc, parsed = call_openai_api(**params, provider_name=provider)
        else:
            irc, parsed = call_anthropic_api(**params)
        raw = dict(exit_code=irc, parsed_outer=dict(parsed, status="ERROR" if irc else "SUCCESS"),
                   duration_seconds=parsed.get("duration_seconds", 0), stderr_tail=[],
                   warnings=["审核上下文已截断"] if was_truncated else [])
    parsed_outer = raw["parsed_outer"]
    review_obj: dict[str, Any] | None = None
    if isinstance(parsed_outer, dict):
        if isinstance(parsed_outer.get("structured_output"), dict):
            review_obj = parsed_outer["structured_output"]
        elif isinstance(parsed_outer.get("response"), str):
            try:
                cand = json.loads(re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", parsed_outer["response"], flags=re.I))
                if isinstance(cand, dict):
                    review_obj = cand
            except json.JSONDecodeError:
                review_obj = None

    ok = raw["exit_code"] == 0 and isinstance(parsed_outer, dict) and parsed_outer.get("status") == "SUCCESS" and isinstance(review_obj, dict)
    if actual_backend != "agy" and ok and review_obj.get("verdict") not in ("approved", "revise", "block"):
        ok = False
    result: dict[str, Any] = {
        "backend": actual_backend, "provider": provider,
        "ok": ok,
        "exit_code": raw["exit_code"],
        "family": chosen_family,
        "model": model_id,
        "effort": chosen_effort,
        "stage": stage,
        "conversation_id": (parsed_outer or {}).get("conversation_id"),
        "duration_seconds": raw["duration_seconds"],
        "usage": (parsed_outer or {}).get("usage"),
        "review": review_obj,
        "warnings": raw["warnings"],
        "stderr_tail": raw["stderr_tail"],
        "fallback_recommended": not ok,
    }
    if not ok:
        result["error"] = (parsed_outer or {}).get("error") or (raw["stderr_tail"][-1] if raw["stderr_tail"] else None) or f"agy 返回状态异常（rc={raw['exit_code']}）"
        if provider:
            result["error"] = (parsed_outer or {}).get("error") or "API 未返回有效的审核 verdict"
        else:
            result["fallback_hint"] = fallback_hint

    t_path = resolve_telemetry_path(loaded, telemetry_override)
    if t_path is not None:
        append_jsonl_locked(
            t_path,
            {
                "ts": dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
                "backend": actual_backend, "provider": provider,
                "role": "opus-reviewer" if chosen_family == "claude-opus-5-5" else "claude-reviewer",
                "model": model_id,
                "effort": chosen_effort,
                "stage": stage,
                "ok": ok,
                "verdict": (review_obj or {}).get("verdict") if ok else None,
                "duration_seconds": result["duration_seconds"],
                "conversation_id": result["conversation_id"],
                "resumed": bool(conversation_id),
                **({"usage": norm_usage} if (norm_usage := normalize_usage(result.get("usage"))) is not None else {}),
            },
            max_entries=int((loaded.get("telemetry") or {}).get("max_entries", 500)),
        )
    return (0 if ok else 1), result


def run_gemini_task(
    *,
    prompt: str,
    model: str | None = None,
    effort: str | None = None,
    task_type: str | None = None,
    mode: str = "plan",
    backend: str = "auto",
    check_quota: bool | None = None,
    allow_yolo: bool = False,
    cli_model: str | None = None,
    context_text: str | None = None,
    lock_blocks: bool = False,
    workdir: str | Path | None = None,
    conversation_id: str | None = None,
    timeout: int | None = None,
    cfg: dict[str, Any] | None = None,
    telemetry_override: str | None = None,
    agy_bin: str | None = None,
    gemini_bin: str | None = None,
) -> tuple[int, dict[str, Any]]:
    if mode not in ALLOWED_GEMINI_MODES:
        return 2, {"ok": False, "error": f"无效的 mode '{mode}'，允许值: {ALLOWED_GEMINI_MODES}"}
    if backend not in ALLOWED_GEMINI_BACKENDS:
        return 2, {"ok": False, "error": f"无效的 backend '{backend}'，允许值: {ALLOWED_GEMINI_BACKENDS}"}

    loaded = cfg if cfg is not None else load_config()
    gcfg = loaded.get("gemini") or DEFAULT_CONFIG["gemini"]
    fcfg = gcfg.get("cli_fallback") or DEFAULT_CONFIG["gemini"]["cli_fallback"]
    qcfg = loaded.get("quota") or DEFAULT_CONFIG["quota"]

    try:
        norm_task = normalize_task_type(task_type)
    except ValueError as exc:
        return 2, {"ok": False, "error": str(exc)}

    prefer = loaded.get("api", {}).get("prefer_mode", "auto")
    resolved_agy = agy_bin if agy_bin is not None else find_agy_binary(loaded)
    resolved_gemini = gemini_bin if gemini_bin is not None else find_gemini_binary(loaded)
    auto_api = backend == "auto" and prefer != "cli" and not conversation_id
    cli_available = resolved_gemini and fcfg.get("enabled", True)
    if auto_api and (prefer == "api" or (not resolved_agy and not cli_available)) and get_api_key("gemini")[0]:
        backend = "api"
    eff_cli_model = cli_model
    replaced_agy_model: str | None = None
    if backend == "gemini-cli":
        try:
            family, chosen_effort, model_id = resolve_gemini_model(
                model=model, effort=effort, task_type=norm_task, cfg=loaded, backend=backend
            )
            replaced_agy_model = model_id
        except ValueError as exc:
            if model and eff_cli_model is None:
                eff_cli_model = model
                family = "gemini-cli"
                chosen_effort = effort or str(gcfg.get("default_effort", "medium"))
                model_id = model
            else:
                return 2, {"ok": False, "error": str(exc)}
    else:
        try:
            family, chosen_effort, model_id = resolve_gemini_model(
                model=model, effort=effort, task_type=norm_task, cfg=loaded, backend=backend
            )
            replaced_agy_model = model_id
        except ValueError as exc:
            return 2, {"ok": False, "error": str(exc)}

    eff_timeout = int(timeout if timeout is not None else gcfg.get("timeout_seconds", 180))
    cli_timeout = int(timeout if timeout is not None else fcfg.get("timeout_seconds", eff_timeout))
    max_chars = int(gcfg.get("max_prompt_chars", 64000))
    blocks: dict[str, str] = {}
    if lock_blocks:
        if context_text is not None:
            context_text, blocks = lock_markdown_blocks(context_text)
        else:
            prompt, blocks = lock_markdown_blocks(prompt)

    def restore(result: dict[str, Any]) -> dict[str, Any]:
        if blocks:
            response, missing, duplicates = unlock_markdown_blocks(result.get("response") or "", blocks)
            result["response"] = response
            result["locked_blocks"] = dict(count=len(blocks), integrity_ok=not missing and not duplicates,
                                            missing=missing, duplicates=duplicates)
            if missing or duplicates:
                result.setdefault("warnings", []).append("Markdown 锁定块缺失或重复，请检查 locked_blocks。")
        return result

    full_prompt, was_truncated = build_gemini_prompt(
        prompt, context_text, task_type=norm_task, mode=mode, max_chars=max_chars,
        locked_prefix=next(iter(blocks))[2:-5] if blocks else None
    )

    def _record_telemetry(payload: dict[str, Any]) -> None:
        t_path = resolve_telemetry_path(loaded, telemetry_override)
        if t_path is not None:
            append_jsonl_locked(
                t_path,
                payload,
                max_entries=int((loaded.get("telemetry") or {}).get("max_entries", 500)),
            )

    def _run_api():
        if conversation_id:
            return 2, dict(ok=False, error="API 无法续接 conversation_id")
        if workdir is not None:
            try:
                validate_workdir_path(workdir, extra_forbidden=loaded.get("executor", {}).get("forbidden_paths", []))
            except ValueError as exc:
                return 2, dict(ok=False, error=str(exc))
        key = get_api_key("gemini")[0]
        if not key:
            return 1, dict(ok=False, error="请配置 Gemini API 密钥")
        info = provider_config(loaded, "gemini")
        mid = _api_model(model, family, "gemini", info, norm_task == "writing")
        rc, result = call_gemini_api(prompt=full_prompt, model=mid, api_key=key, base_url=info["base_url"],
                                     effort=chosen_effort, timeout=eff_timeout)
        result.update(backend="api", provider="gemini", family=family, model=mid, effort=chosen_effort,
                      exit_code=rc, mode=mode, task_type=norm_task, conversation_id=None, stderr_tail=[],
                      warnings=["输入上下文已截断"] if was_truncated else [])
        result.setdefault("duration_seconds", 0)
        result["usage"] = normalize_usage(result.get("usage"))
        _record_telemetry(dict(ts=dt.datetime.now(dt.timezone.utc).isoformat(), role="gemini-worker",
            backend="api", provider="gemini", model=mid, effort=chosen_effort, task_type=norm_task,
            ok=not rc, duration_seconds=result["duration_seconds"], usage=result["usage"]))
        return rc, restore(result)

    if backend == "api":
        return _run_api()

    def _run_via_gemini_cli(
        *,
        fallback_from: str | None = None,
        fallback_reason: str | None = None,
        extra_warnings: list[str] | None = None,
    ) -> tuple[int, dict[str, Any]]:
        try:
            resolved_cli_m = resolve_gemini_cli_model(
                explicit_cli_model=eff_cli_model, effort=chosen_effort, cfg=loaded
            )
        except ValueError as exc:
            return 2, {"ok": False, "backend": "gemini-cli", "error": str(exc)}

        irc, raw = invoke_gemini_cli(
            full_prompt=full_prompt,
            was_truncated=was_truncated,
            max_chars=max_chars,
            mode=mode,
            allow_yolo=allow_yolo,
            cli_model=resolved_cli_m,
            timeout_seconds=cli_timeout,
            workdir=workdir,
            session_id=conversation_id if fallback_from is None else None,
            loaded_cfg=loaded,
            gemini_bin=gemini_bin,
        )
        if irc != 0:
            raw.setdefault("backend", "gemini-cli")
            raw.setdefault("family", "gemini-cli")
            raw.setdefault("effort", chosen_effort)
            raw.setdefault("task_type", norm_task)
            if fallback_from:
                raw["fallback_from"] = fallback_from
                raw["fallback_reason"] = fallback_reason
                raw["replaced_agy_model"] = replaced_agy_model
            return irc, raw

        parsed = raw["parsed"]
        ok = (
            raw["exit_code"] == 0
            and parsed["status"] in (None, "success")
            and not parsed["errors"]
            and bool((parsed["response"] or "").strip())
        )
        actual_model = parsed["model"] or resolved_cli_m or "gemini-cli (auto)"
        models = (parsed["usage"] or {}).get("models")
        if actual_model in ("auto", "gemini-cli (auto)") and isinstance(models, dict) and len(models) == 1:
            actual_model = next(iter(models))
        warnings = [*(extra_warnings or []), *raw["warnings"]]
        result: dict[str, Any] = {
            "ok": ok,
            "exit_code": raw["exit_code"],
            "backend": "gemini-cli",
            "family": "gemini-cli",
            "model": actual_model,
            "effort": chosen_effort,
            "task_type": norm_task,
            "mode": mode,
            "approval_mode": raw["approval_mode"],
            "conversation_id": parsed["session_id"],
            "session_id": parsed["session_id"],
            "duration_seconds": raw["duration_seconds"],
            "usage": parsed["usage"],
            "response": parsed["response"],
            "warnings": warnings,
            "stderr_tail": raw["stderr_tail"],
        }
        if fallback_from:
            result["fallback_from"] = fallback_from
            result["fallback_reason"] = fallback_reason
            result["replaced_agy_model"] = replaced_agy_model
        if not ok:
            result["error"] = (
                (parsed["errors"][-1] if parsed["errors"] else None)
                or (raw["stderr_tail"][-1] if raw["stderr_tail"] else None)
                or f"gemini CLI 返回状态异常（rc={raw['exit_code']}）"
            )

        _record_telemetry(
            {
                "ts": dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
                "role": "gemini-cli-worker",
                "backend": "gemini-cli",
                "fallback_from": fallback_from,
                "model": actual_model,
                "effort": chosen_effort,
                "task_type": norm_task,
                "ok": ok,
                "duration_seconds": result["duration_seconds"],
                "conversation_id": result["conversation_id"],
                "resumed": bool(conversation_id),
                **({"usage": norm_usage} if (norm_usage := normalize_usage(result.get("usage"))) is not None else {}),
            }
        )
        return (0 if ok else 1), restore(result)

    if backend == "gemini-cli":
        return _run_via_gemini_cli()

    replaces = set(fcfg.get("replaces_families", ["gemini-4-neon"]))
    writing_on_exhausted = bool(fcfg.get("writing_fallback_on_exhausted", True))
    fb_enabled = bool(fcfg.get("enabled", True))
    use_check_quota = bool(fcfg.get("auto_check_quota", False)) if check_quota is None else bool(check_quota)
    if backend == "auto" and use_check_quota and (cli_available or (auto_api and get_api_key("gemini")[0])):
        from .quota import _min_pct, fetch_antigravity_quota

        if agy_bin is None:
            from .quota import collect_snapshot

            ag_snap = collect_snapshot(
                cfg=loaded, gemini_bin=gemini_bin,
                max_age_seconds=float(qcfg.get("cache_ttl_seconds", 60)),
            )["antigravity"]
        else:
            ag_snap = fetch_antigravity_quota(
                dt.datetime.now(dt.timezone.utc),
                agy_bin=resolved_agy,
                timeout=int(qcfg.get("timeout_seconds", 20)),
            )
        ag_ok = bool(ag_snap.get("ok"))
        gem_pct = (
            _min_pct((ag_snap.get("gemini") or {}).get("five_hour"), (ag_snap.get("gemini") or {}).get("weekly"))
            if ag_ok
            else None
        )
        crit_pct = float(qcfg.get("critical_threshold_pct", 10.0))

        pre_reason: str | None = None
        if family in replaces:
            if not ag_ok:
                pre_reason = "agy_unavailable"
            elif gem_pct is not None and gem_pct <= crit_pct:
                pre_reason = f"quota_below_threshold ({gem_pct:.1f}% <= {crit_pct:.0f}%)"
        elif norm_task == "writing" and writing_on_exhausted:
            if not ag_ok:
                pre_reason = "agy_unavailable"
            elif gem_pct is not None and gem_pct <= 0:
                pre_reason = "quota_exhausted (0.0%)"

        if not cli_available and auto_api and (not ag_ok or gem_pct == 0):
            return _run_api()
        if pre_reason:
            if conversation_id:
                return 2, {
                    "ok": False,
                    "backend": "agy",
                    "family": family,
                    "model": model_id,
                    "effort": chosen_effort,
                    "task_type": norm_task,
                    "error": (
                        f"Antigravity 触发 Gemini CLI 替代条件（{pre_reason}），但传入了 --conversation。"
                        "agy 与 gemini CLI 会话 ID 不互通，已阻止跨后端续聊；请去掉 --conversation 并使用 --backend gemini-cli 新开会话。"
                    ),
                }
            if resolved_gemini:
                return _run_via_gemini_cli(
                    fallback_from="agy",
                    fallback_reason=pre_reason,
                    extra_warnings=[
                        f"前置额度检查触发替代（{pre_reason}），已自动由本机 Gemini CLI 替代 {model_id} 运行。"
                    ],
                )

    irc, raw = invoke_agy(
        model_id=model_id,
        full_prompt=full_prompt,
        was_truncated=was_truncated,
        max_chars=max_chars,
        mode=mode,
        timeout_seconds=eff_timeout,
        workdir=workdir,
        conversation_id=conversation_id,
        loaded_cfg=loaded,
        agy_bin=resolved_agy if resolved_agy is not None else "",
    )

    eligible_runtime_fb = (family in replaces) or (norm_task == "writing" and writing_on_exhausted)

    if irc != 0:
        raw.setdefault("backend", "agy")
        raw.setdefault("family", family)
        raw.setdefault("effort", chosen_effort)
        raw.setdefault("task_type", norm_task)
        if (irc != 2 and auto_api and (not cli_available or not eligible_runtime_fb)
                and (not resolved_agy or _api_fallback(raw.get("error"), raw.get("stderr_tail", [])))
                and get_api_key("gemini")[0]):
            return _run_api()
        if backend == "auto" and fb_enabled and eligible_runtime_fb and not resolved_agy:
            if conversation_id:
                raw.setdefault("warnings", []).append(
                    "未找到 agy，但传入了 --conversation，跨后端会话不互通，已阻止自动切换 Gemini CLI。"
                )
            elif resolved_gemini:
                return _run_via_gemini_cli(
                    fallback_from="agy",
                    fallback_reason="agy_unavailable",
                    extra_warnings=[f"未找到 agy，已自动由本机 Gemini CLI 替代 {model_id} 运行。"],
                )
        return irc, raw

    parsed_outer = raw["parsed_outer"]
    ok = raw["exit_code"] == 0 and isinstance(parsed_outer, dict) and parsed_outer.get("status") == "SUCCESS"
    agy_error = (
        None
        if ok
        else (
            (parsed_outer or {}).get("error")
            or (raw["stderr_tail"][-1] if raw["stderr_tail"] else None)
            or f"agy 返回状态异常（rc={raw['exit_code']}）"
        )
    )

    if (not ok and auto_api and (not cli_available or not eligible_runtime_fb)
            and _api_fallback(agy_error, raw["stderr_tail"]) and get_api_key("gemini")[0]):
        return _run_api()

    if not ok and backend == "auto" and fb_enabled and eligible_runtime_fb:
        fb_reason = classify_agy_fallback_reason(error_text=agy_error, stderr_tail=raw["stderr_tail"])
        if fb_reason:
            if conversation_id:
                raw["warnings"] = [
                    *raw["warnings"],
                    "检测到 agy 限额/不可用，但因传入了 agy --conversation，跨后端会话不互通，已阻止自动切换 Gemini CLI；请去掉 --conversation 并显式使用 --backend gemini-cli 新开会话。",
                ]
            elif resolved_gemini:
                return _run_via_gemini_cli(
                    fallback_from="agy",
                    fallback_reason=fb_reason,
                    extra_warnings=[
                        f"agy 调用触发配额/限流失败（{agy_error}），已自动由本机 Gemini CLI 替代 {model_id} 运行。"
                    ],
                )

    result: dict[str, Any] = {
        "ok": ok,
        "exit_code": raw["exit_code"],
        "backend": "agy",
        "family": family,
        "model": model_id,
        "effort": chosen_effort,
        "task_type": norm_task,
        "mode": mode,
        "conversation_id": (parsed_outer or {}).get("conversation_id"),
        "duration_seconds": raw["duration_seconds"],
        "usage": (parsed_outer or {}).get("usage"),
        "response": (parsed_outer or {}).get("response") if isinstance(parsed_outer, dict) else None,
        "warnings": raw["warnings"],
        "stderr_tail": raw["stderr_tail"],
    }
    if not ok:
        result["error"] = agy_error

    _record_telemetry(
        {
            "ts": dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
            "role": "gemini-worker",
            "backend": "agy",
            "model": model_id,
            "effort": chosen_effort,
            "task_type": norm_task,
            "ok": ok,
            "duration_seconds": result["duration_seconds"],
            "conversation_id": result["conversation_id"],
            "resumed": bool(conversation_id),
            **({"usage": norm_usage} if (norm_usage := normalize_usage(result.get("usage"))) is not None else {}),
        }
    )
    return (0 if ok else 1), restore(result)


run_claude_review = run_opus_review
