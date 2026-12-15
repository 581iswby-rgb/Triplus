"""Hardened Claude Opus 5.5 direction & tone review gate wrapper for Triplus."""

from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from .config import find_agy_binary, load_config, resolve_telemetry_path
from .security import (
    append_jsonl_locked,
    is_windows_batch_file,
    resolve_windows_batch_to_node,
    validate_safe_id,
    validate_workdir_path,
    windows_subprocess_kwargs,
)

ALLOWED_STAGES = ("kickoff", "drift", "final")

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


def build_prompt(stage: str, brief: str, context_text: str | None, *, max_chars: int = 64000) -> tuple[str, bool]:
    stage_instructions = {
        "kickoff": (
            "你现在处于【开局方向与基调审核（kickoff）】阶段。"
            "请审视需求前提、逻辑跳跃、总体路线、输出基调、硬性红线，以及监管方验收执行成果时必须独立核验的检查项。"
        ),
        "drift": (
            "你现在处于【中途偏航复核（drift）】阶段。"
            "监管方发现了前提冲突、范围偏移或设计取舍争议。请判断是否维持原基调、要求返工修正，或阻塞并请示用户。"
        ),
        "final": (
            "你现在处于【交付终审（final）】阶段。"
            "请对照开局审定的方向、基调、红线与监管方提供的实际改动及独立验证证据，审核是否达到交付标准。"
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

    joined = "\n".join(parts)
    truncated = False
    if max_chars > 0 and len(joined) > max_chars:
        truncated = True
        notice = "\n\n[注意：上下文超过单次命令行参数长度安全上限，已截断尾部；如需完整审阅请缩小范围或分片提交。]\n"
        keep = max(1000, max_chars - len(notice))
        joined = joined[:keep] + notice
    return joined, truncated


def run_opus_review(
    *,
    prompt: str,
    stage: str = "kickoff",
    effort: str | None = None,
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
    ecfg = loaded.get("executor") or {}
    models_map = rcfg.get("models_by_effort") or {
        "low": "claude-opus-5-5-low",
        "medium": "claude-opus-5-5-medium",
        "high": "claude-opus-5-5-high",
    }

    chosen_effort = effort or str(rcfg.get("default_effort", "medium"))
    if chosen_effort not in models_map:
        return 2, {"ok": False, "error": f"无效的 effort '{chosen_effort}'，允许值: {sorted(models_map.keys())}"}
    model_id = str(models_map[chosen_effort])

    if conversation_id is not None:
        try:
            conversation_id = validate_safe_id(conversation_id, "conversation_id")
        except ValueError as exc:
            return 2, {"ok": False, "error": str(exc)}

    resolved_workdir: str | None = None
    if workdir is not None:
        try:
            wd = validate_workdir_path(workdir, extra_forbidden=ecfg.get("forbidden_paths") or [])
            resolved_workdir = str(wd)
        except ValueError as exc:
            return 2, {"ok": False, "error": str(exc)}

    resolved_agy = agy_bin if agy_bin is not None else find_agy_binary(loaded)
    if not resolved_agy:
        return 1, {
            "ok": False,
            "model": model_id,
            "effort": chosen_effort,
            "stage": stage,
            "error": "未找到 agy 可执行文件",
            "fallback_recommended": True,
            "fallback_hint": f"可使用 Antigravity 原生 swarm 工具添加 model='{model_id}' 的只读审核员。",
        }

    prefix = [resolved_agy]
    if is_windows_batch_file(resolved_agy):
        direct = resolve_windows_batch_to_node(Path(resolved_agy))
        if not direct:
            return 2, {
                "ok": False, "model": model_id, "effort": chosen_effort, "stage": stage,
                "error": "为防范 Windows .cmd/.bat BatBadBut 注入，已拦截审核请求。请指向原生 agy.exe 或使用 Antigravity 原生 swarm。",
                "fallback_recommended": True,
                "fallback_hint": "设置 TRIPLUS_AGY_BIN 指向 agy.exe，或改用 Antigravity 原生 swarm 备用通道。",
            }
        prefix = direct

    eff_timeout = int(timeout if timeout is not None else rcfg.get("timeout_seconds", 180))
    max_chars = int(rcfg.get("max_prompt_chars", 64000))
    full_prompt, was_truncated = build_prompt(stage, prompt, context_text, max_chars=max_chars)

    started = time.monotonic()
    schema_file: Path | None = None
    try:
        fd, tmp_name = tempfile.mkstemp(prefix="triplus_schema_", suffix=".json")
        schema_file = Path(tmp_name)
        try:
            os.chmod(schema_file, 0o600)
        except OSError:
            pass
        with os.fdopen(fd, "w", encoding="utf-8") as tf:
            json.dump(REVIEW_SCHEMA, tf, ensure_ascii=False)

        cmd = [
            *prefix,
            "--model",
            model_id,
            "--mode",
            "plan",
            "--output-format",
            "json",
            "--json-schema",
            str(schema_file),
            "--print-timeout",
            f"{eff_timeout}s",
        ]
        if conversation_id:
            cmd.extend(["--conversation", conversation_id])
        cmd.append(f"--print={full_prompt}")

        proc = subprocess.run(
            cmd,
            cwd=resolved_workdir,
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
            **windows_subprocess_kwargs(),
            timeout=eff_timeout + 30,
            check=False,
        )
    except OSError as exc:
        if os.name != "nt":
            raise
        return 1, {
            "ok": False, "fallback_recommended": True, "error": f"无法启动审核：{exc}",
            "fallback_hint": "请检查 agy 路径或缩短输入，或改用 Antigravity 原生 swarm。",
        }
    except subprocess.TimeoutExpired:
        duration = round(time.monotonic() - started, 2)
        return 1, {
            "ok": False,
            "model": model_id,
            "effort": chosen_effort,
            "stage": stage,
            "duration_seconds": duration,
            "error": f"Opus 审核调用超时（>{eff_timeout}s）",
            "fallback_recommended": True,
            "fallback_hint": f"可提高 --timeout 重试，或改用原生 swarm（model='{model_id}'）。",
        }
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

    ok = (
        proc.returncode == 0
        and isinstance(parsed_outer, dict)
        and parsed_outer.get("status") == "SUCCESS"
        and isinstance(review_obj, dict)
    )

    warnings: list[str] = []
    if was_truncated:
        warnings.append(f"输入上下文超过 {max_chars} 字符上限已自动截断，请检查关键证据是否完整。")

    result: dict[str, Any] = {
        "ok": ok,
        "exit_code": proc.returncode,
        "model": model_id,
        "effort": chosen_effort,
        "stage": stage,
        "conversation_id": (parsed_outer or {}).get("conversation_id"),
        "duration_seconds": round(float((parsed_outer or {}).get("duration_seconds") or duration), 2),
        "usage": (parsed_outer or {}).get("usage"),
        "review": review_obj,
        "warnings": warnings,
        "stderr_tail": stderr_lines[-10:],
        "fallback_recommended": not ok,
    }
    if not ok:
        result["error"] = (
            (parsed_outer or {}).get("error")
            or (stderr_lines[-1] if stderr_lines else None)
            or f"agy 返回状态异常（rc={proc.returncode}）"
        )
        result["fallback_hint"] = f"可使用 Antigravity 原生 swarm 工具（model='{model_id}'）执行只读审阅。"

    t_path = resolve_telemetry_path(loaded, telemetry_override)
    if t_path is not None:
        max_entries = int((loaded.get("telemetry") or {}).get("max_entries", 500))
        append_jsonl_locked(
            t_path,
            {
                "ts": dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
                "role": "opus-reviewer",
                "model": model_id,
                "effort": chosen_effort,
                "stage": stage,
                "ok": ok,
                "verdict": (review_obj or {}).get("verdict"),
                "duration_seconds": result["duration_seconds"],
                "conversation_id": result["conversation_id"],
            },
            max_entries=max_entries,
        )

    return (0 if ok else 1), result
