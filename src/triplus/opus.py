"""Hardened Antigravity (`agy`) wrapper for Claude review gates & Gemini tasks.

Single shared `invoke_agy()` runner serves both:
- Claude review gates (`run_opus_review` / `run_claude_review`: Opus 5.5 & Sonnet 5.5)
- Gemini tasks (`run_gemini_task`: 4 Neon, 4 Carbon, Helium, 4 Hydrogen, Orchestrator)
"""

from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from .config import DEFAULT_CONFIG, find_agy_binary, load_config, resolve_telemetry_path
from .routing import normalize_task_type
from .security import (
    append_jsonl_locked,
    is_windows_batch_file,
    resolve_windows_batch_to_node,
    validate_safe_id,
    validate_workdir_path,
    windows_subprocess_kwargs,
)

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
) -> tuple[str, bool]:
    parts = [f"[TRIPLUS GEMINI TASK | TYPE: {task_type} | MODE: {mode}]"]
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


def resolve_claude_model(*, model: str | None, effort: str | None, rcfg: dict[str, Any]) -> tuple[str, str, str]:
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
        raise ValueError(f"无效的 Claude 模型 '{model}'。可用族: {sorted(families)}（简写: opus / sonnet）")

    chosen_eff = effort or default_effort
    if chosen_eff in legacy_map:
        return default_family, chosen_eff, str(legacy_map[chosen_eff])
    fam_map = (families.get(default_family) or {}).get("models_by_effort") or {}
    if chosen_eff in fam_map:
        return default_family, chosen_eff, str(fam_map[chosen_eff])
    raise ValueError(f"无效的 effort '{chosen_eff}'，允许值: {sorted(legacy_map)}")


def resolve_gemini_model(*, model: str | None, effort: str | None, task_type: str, cfg: dict[str, Any]) -> tuple[str, str, str]:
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

        proc = subprocess.run(
            cmd,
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
            parsed_outer = json.loads(proc.stdout)
        except json.JSONDecodeError:
            parsed_outer = None

    warnings = [f"输入上下文超过 {max_chars} 字符上限已自动截断，请检查关键证据是否完整。"] if was_truncated else []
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
    try:
        chosen_family, chosen_effort, model_id = resolve_claude_model(model=model, effort=effort, rcfg=rcfg)
    except ValueError as exc:
        return 2, {"ok": False, "error": str(exc)}

    eff_timeout = int(timeout if timeout is not None else rcfg.get("timeout_seconds", 180))
    max_chars = int(rcfg.get("max_prompt_chars", 64000))
    full_prompt, was_truncated = build_prompt(stage, prompt, context_text, max_chars=max_chars)
    fallback_hint = f"可使用 Antigravity 原生 swarm 工具（model='{model_id}'）执行只读审阅。"

    irc, raw = invoke_agy(
        model_id=model_id,
        full_prompt=full_prompt,
        was_truncated=was_truncated,
        max_chars=max_chars,
        mode="plan",
        timeout_seconds=eff_timeout,
        workdir=workdir,
        conversation_id=conversation_id,
        loaded_cfg=loaded,
        agy_bin=agy_bin,
        json_schema=REVIEW_SCHEMA,
        fallback_hint=fallback_hint,
    )
    if irc != 0:
        raw.setdefault("family", chosen_family)
        raw.setdefault("effort", chosen_effort)
        raw.setdefault("stage", stage)
        return irc, raw

    parsed_outer = raw["parsed_outer"]
    review_obj: dict[str, Any] | None = None
    if isinstance(parsed_outer, dict):
        if isinstance(parsed_outer.get("structured_output"), dict):
            review_obj = parsed_outer["structured_output"]
        elif isinstance(parsed_outer.get("response"), str):
            try:
                cand = json.loads(parsed_outer["response"])
                if isinstance(cand, dict):
                    review_obj = cand
            except json.JSONDecodeError:
                review_obj = None

    ok = raw["exit_code"] == 0 and isinstance(parsed_outer, dict) and parsed_outer.get("status") == "SUCCESS" and isinstance(review_obj, dict)
    result: dict[str, Any] = {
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
        result["fallback_hint"] = fallback_hint

    t_path = resolve_telemetry_path(loaded, telemetry_override)
    if t_path is not None:
        append_jsonl_locked(
            t_path,
            {
                "ts": dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
                "role": "opus-reviewer" if chosen_family == "claude-opus-5-5" else "claude-reviewer",
                "model": model_id,
                "effort": chosen_effort,
                "stage": stage,
                "ok": ok,
                "verdict": (review_obj or {}).get("verdict"),
                "duration_seconds": result["duration_seconds"],
                "conversation_id": result["conversation_id"],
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
    context_text: str | None = None,
    workdir: str | Path | None = None,
    conversation_id: str | None = None,
    timeout: int | None = None,
    cfg: dict[str, Any] | None = None,
    telemetry_override: str | None = None,
    agy_bin: str | None = None,
) -> tuple[int, dict[str, Any]]:
    if mode not in ALLOWED_GEMINI_MODES:
        return 2, {"ok": False, "error": f"无效的 mode '{mode}'，允许值: {ALLOWED_GEMINI_MODES}"}

    loaded = cfg if cfg is not None else load_config()
    gcfg = loaded.get("gemini") or DEFAULT_CONFIG["gemini"]
    try:
        norm_task = normalize_task_type(task_type)
        family, chosen_effort, model_id = resolve_gemini_model(model=model, effort=effort, task_type=norm_task, cfg=loaded)
    except ValueError as exc:
        return 2, {"ok": False, "error": str(exc)}

    eff_timeout = int(timeout if timeout is not None else gcfg.get("timeout_seconds", 180))
    max_chars = int(gcfg.get("max_prompt_chars", 64000))
    full_prompt, was_truncated = build_gemini_prompt(prompt, context_text, task_type=norm_task, mode=mode, max_chars=max_chars)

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
        agy_bin=agy_bin,
    )
    if irc != 0:
        raw.setdefault("family", family)
        raw.setdefault("effort", chosen_effort)
        raw.setdefault("task_type", norm_task)
        return irc, raw

    parsed_outer = raw["parsed_outer"]
    ok = raw["exit_code"] == 0 and isinstance(parsed_outer, dict) and parsed_outer.get("status") == "SUCCESS"
    result: dict[str, Any] = {
        "ok": ok,
        "exit_code": raw["exit_code"],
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
        result["error"] = (parsed_outer or {}).get("error") or (raw["stderr_tail"][-1] if raw["stderr_tail"] else None) or f"agy 返回状态异常（rc={raw['exit_code']}）"

    t_path = resolve_telemetry_path(loaded, telemetry_override)
    if t_path is not None:
        append_jsonl_locked(
            t_path,
            {
                "ts": dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
                "role": "gemini-worker",
                "model": model_id,
                "effort": chosen_effort,
                "task_type": norm_task,
                "ok": ok,
                "duration_seconds": result["duration_seconds"],
                "conversation_id": result["conversation_id"],
            },
            max_entries=int((loaded.get("telemetry") or {}).get("max_entries", 500)),
        )
    return (0 if ok else 1), result


run_claude_review = run_opus_review
