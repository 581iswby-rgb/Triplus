"""Deterministic 3-family model routing & effort calculator for Triplus.

Routing principles:
- All visible Gemini, Claude, and Codex models are considered.
- Gemini prefers `gemini-4-neon` by default and `gemini-4-carbon` for writing tasks;
  `gemini-helium` / `gemini-4-hydrogen` serve as lightweight or low-quota options.
- Standalone Gemini CLI (`gemini`) serves as a fallback backend replacing `gemini-4-neon`
  when Antigravity Gemini bucket drops to <= critical_threshold_pct (or Antigravity is unavailable);
  writing tasks keep `gemini-4-carbon` while Antigravity quota > 0% and only fall back to
  Gemini CLI when exhausted (0%) or unavailable.
- Claude covers `claude-opus-5-5` (high-risk/final) and `claude-sonnet-5-5` (lighter/low-quota).
- Codex ranks visible models by configured weight, explicitly downweighting `gpt-6.2-*`.
- Callers supply explicit task_type/tier/complexity (no fragile keyword-regex guessing).
"""

from __future__ import annotations

from typing import Any

from .config import DEFAULT_CONFIG, find_agy_binary, find_codex_binary, load_config
from .providers import available_provider, provider_config
from .secrets import list_provider_statuses

CANONICAL_TASK_TYPES = ("general", "code", "writing", "vision", "review")
CANONICAL_UNCERTAINTIES = ("low", "medium", "high")
TIER_DEFAULT_UNCERTAINTY = {"T1": "low", "T2": "medium", "T3": "high"}
EFFORT_LADDER = ("low", "medium", "high", "xhigh", "max", "ultra", "persistent")
TIER_DEFAULT_COMPLEXITY = {"T1": "low", "T2": "medium", "T3": "high"}


def normalize_task_type(raw: str | None) -> str:
    if not raw:
        return "general"
    key = raw.strip().lower()
    if key in CANONICAL_TASK_TYPES:
        return key
    raise ValueError(f"无效的 task_type '{raw}'，允许值: {', '.join(CANONICAL_TASK_TYPES)}")


def _clamp_effort(desired: str, supported: list[str], *, cap: str | None = None) -> str:
    if not supported:
        return desired
    cap_idx = EFFORT_LADDER.index(cap) if cap in EFFORT_LADDER else len(EFFORT_LADDER) - 1
    pool = [e for e in supported if e in EFFORT_LADDER and EFFORT_LADDER.index(e) <= cap_idx] or supported
    if desired in pool:
        return desired
    if desired in EFFORT_LADDER:
        target = EFFORT_LADDER.index(desired)
        below = [e for e in pool if e in EFFORT_LADDER and EFFORT_LADDER.index(e) <= target]
        if below:
            return max(below, key=EFFORT_LADDER.index)
        above = [e for e in pool if e in EFFORT_LADDER and EFFORT_LADDER.index(e) > target]
        if above:
            return min(above, key=EFFORT_LADDER.index)
    return pool[0]


def _step_down_effort(effort: str, supported: list[str]) -> str:
    if effort not in EFFORT_LADDER:
        return effort
    idx = EFFORT_LADDER.index(effort)
    lower = [e for e in supported if e in EFFORT_LADDER and EFFORT_LADDER.index(e) < idx]
    return max(lower, key=EFFORT_LADDER.index) if lower else effort


def is_codex_downweighted(model: str, cfg: dict[str, Any] | None = None) -> tuple[bool, int]:
    loaded = cfg if cfg is not None else DEFAULT_CONFIG
    ecfg = loaded.get("executor") or {}
    weights = ecfg.get("model_weights") or DEFAULT_CONFIG["executor"]["model_weights"]
    prefixes = ecfg.get("downweighted_prefixes") or DEFAULT_CONFIG["executor"]["downweighted_prefixes"]
    weight = int(weights.get(model, 50))
    return (any(model.startswith(str(p)) for p in prefixes) or weight < 50), weight


def rank_codex_models(cfg: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    loaded = cfg if cfg is not None else DEFAULT_CONFIG
    ecfg = loaded.get("executor") or {}
    allowed = ecfg.get("allowed_models") or DEFAULT_CONFIG["executor"]["allowed_models"]
    weights = ecfg.get("model_weights") or DEFAULT_CONFIG["executor"]["model_weights"]
    prefixes = ecfg.get("downweighted_prefixes") or DEFAULT_CONFIG["executor"]["downweighted_prefixes"]
    rows = [
        {
            "model": slug,
            "weight": int(weights.get(slug, 50)),
            "downweighted": any(slug.startswith(str(p)) for p in prefixes),
            "efforts": list(efforts),
        }
        for slug, efforts in allowed.items()
    ]
    rows.sort(key=lambda r: (-r["weight"], r["downweighted"], r["model"]))
    return rows


def _bucket_pct(quota_snapshot: dict[str, Any] | None, agent_key: str) -> tuple[float | None, str, bool]:
    if not isinstance(quota_snapshot, dict):
        return None, "unknown", True
    info = ((quota_snapshot.get("routing") or {}).get("agents") or {}).get(agent_key) or {}
    pct = info.get("min_remaining_pct")
    health = str(info.get("health") or "unknown")
    allowed = True
    if agent_key == "codex":
        cx = (quota_snapshot.get("codex") or {}).get("codex") or {}
        if cx.get("ordinary_usage_allowed") is False:
            allowed = False
    return (float(pct) if isinstance(pct, (int, float)) else None), health, allowed


def _antigravity_ok(quota_snapshot: dict[str, Any] | None) -> bool | None:
    if not isinstance(quota_snapshot, dict):
        return None
    ag = quota_snapshot.get("antigravity")
    if isinstance(ag, dict) and "ok" in ag:
        return bool(ag["ok"])
    return True


def _resolve_cli_available(quota_snapshot: dict[str, Any] | None, explicit: bool | None) -> bool:
    if explicit is not None:
        return bool(explicit)
    if isinstance(quota_snapshot, dict):
        neon_info = ((quota_snapshot.get("routing") or {}).get("agents") or {}).get("neon") or {}
        if isinstance(neon_info.get("fallback_cli_available"), bool):
            return bool(neon_info["fallback_cli_available"])
    return False


def _pick_gemini(
    *,
    task_type: str,
    tier: str,
    complexity: str,
    uncertainty: str,
    quota_pct: float | None,
    ag_ok: bool | None,
    warn_pct: float,
    crit_pct: float,
    cli_available: bool,
    cfg: dict[str, Any],
) -> dict[str, Any]:
    gcfg = cfg.get("gemini") or DEFAULT_CONFIG["gemini"]
    families = gcfg.get("families") or DEFAULT_CONFIG["gemini"]["families"]
    default_fam = str(gcfg.get("default_family", "gemini-4-neon"))
    writing_fam = str(gcfg.get("writing_family", "gemini-4-carbon"))
    light_fams = list(gcfg.get("lightweight_families") or ["gemini-helium", "gemini-4-hydrogen"])
    fcfg = gcfg.get("cli_fallback") or DEFAULT_CONFIG["gemini"]["cli_fallback"]

    if task_type == "writing":
        chosen = writing_fam if writing_fam in families else default_fam
        reason = "文字/文档任务偏好 Gemini 4 Carbon"
    else:
        chosen = default_fam if default_fam in families else next(iter(families))
        reason = "默认偏好 Gemini 4 Neon"

    desired = {"low": "low", "medium": "medium", "high": "high", "extreme": "xhigh"}[complexity]

    if ag_ok is not False and (quota_pct is None or quota_pct >= warn_pct):
        if uncertainty == "low" and complexity != "extreme":
            desired = "low"
        elif uncertainty == "high" and complexity == "medium":
            desired = "high"

    # 1A + 2A + 3A: standalone Gemini CLI fallback policy
    replaces = set(fcfg.get("replaces_families", ["gemini-4-neon"]))
    writing_on_exhausted = bool(fcfg.get("writing_fallback_on_exhausted", True))

    can_fallback = bool(fcfg.get("enabled", True)) and cli_available and (
        chosen in replaces or (task_type == "writing" and writing_on_exhausted)
    )
    use_cli = False
    fb_reason = ""
    if can_fallback:
        if chosen in replaces:
            if ag_ok is False:
                use_cli = True
                fb_reason = f"Antigravity 不可用，改由本机 Gemini CLI 替代 {chosen} 运行"
            elif quota_pct is not None and quota_pct <= crit_pct:
                use_cli = True
                fb_reason = (
                    f"Antigravity Gemini 桶剩余 {quota_pct:.1f}%（<={crit_pct:.0f}% 警戒线），"
                    f"改由本机 Gemini CLI 替代 {chosen} 运行"
                )
        elif task_type == "writing" and writing_on_exhausted:
            if ag_ok is False:
                use_cli = True
                fb_reason = "Antigravity 不可用，文字任务兜底改由本机 Gemini CLI 运行"
            elif quota_pct is not None and quota_pct <= 0:
                use_cli = True
                fb_reason = "Antigravity Gemini 桶已耗尽（0.0%），文字任务兜底改由本机 Gemini CLI 运行"

    if use_cli:
        models_map = (families.get(chosen) or {}).get("models_by_effort") or {}
        supported = [e for e in EFFORT_LADDER if e in models_map] or list(models_map)
        agy_effort = _clamp_effort(desired, supported)
        agy_model = str(models_map.get(agy_effort) or f"{chosen}-{agy_effort}")
        cli_map = fcfg.get("models_by_effort") or {}
        raw_cli_model = cli_map.get(desired)
        cli_model = str(raw_cli_model).strip() if raw_cli_model else None
        if cli_model and cli_model.lower() in ("auto", "default"):
            cli_model = None
        display_model = cli_model or "gemini-cli (auto)"
        alts = [chosen, *[f for f in [default_fam, writing_fam, *light_fams] if f != chosen and f in families]]
        return {
            "backend": "gemini-cli",
            "family": "gemini-cli",
            "model": display_model,
            "cli_model": cli_model,
            "effort": desired,
            "replaces_agy_family": chosen,
            "replaces_agy_model": agy_model,
            "reason": fb_reason,
            "alternatives": list(dict.fromkeys(alts)),
        }

    quota_note = "额度充足"
    if quota_pct is not None and quota_pct <= crit_pct:
        if task_type == "writing" and quota_pct > 0 and can_fallback:
            quota_note = (
                f"Gemini 桶剩余 {quota_pct:.1f}%（>0%，文字任务保留 4 Carbon 降档节能；"
                "耗尽后自动兜底 Gemini CLI）"
            )
        else:
            quota_note = f"Gemini 桶剩余 {quota_pct:.1f}%（<={crit_pct:.0f}% 警戒线），降档节能"
        if task_type != "writing" and tier == "T1":
            chosen = next((f for f in reversed(light_fams) if f in families), chosen)
        desired = "low"
    elif quota_pct is not None and quota_pct < warn_pct:
        quota_note = f"Gemini 桶剩余 {quota_pct:.1f}%（<{warn_pct:.0f}% 预警线），适度降档"
        if task_type != "writing" and tier == "T1":
            chosen = next((f for f in light_fams if f in families), chosen)
        desired = _step_down_effort(desired, ["low", "medium", "high", "xhigh"])

    models_map = (families.get(chosen) or {}).get("models_by_effort") or {}
    supported = [e for e in EFFORT_LADDER if e in models_map] or list(models_map)
    effort = _clamp_effort(desired, supported)
    alts = [f for f in [default_fam, writing_fam, *light_fams] if f != chosen and f in families]
    if tier == "T3":
        orch = (gcfg.get("orchestrator_models") or {}).get("carbon" if task_type == "writing" else "neon")
        if orch:
            alts.append(str(orch))
    if can_fallback:
        alts.append("gemini-cli")
    return {
        "backend": "agy",
        "family": chosen,
        "model": str(models_map.get(effort) or f"{chosen}-{effort}"),
        "effort": effort,
        "reason": f"{reason}；{quota_note}",
        "alternatives": list(dict.fromkeys(alts)),
    }


def _pick_claude(
    *, task_type: str, tier: str, complexity: str, uncertainty: str, quota_pct: float | None, warn_pct: float, crit_pct: float, cfg: dict[str, Any]
) -> dict[str, Any]:
    rcfg = cfg.get("reviewer") or DEFAULT_CONFIG["reviewer"]
    families = rcfg.get("families") or DEFAULT_CONFIG["reviewer"]["families"]
    primary = str(rcfg.get("default_family", "claude-opus-5-5"))
    fallback = str(rcfg.get("fallback_family", "claude-sonnet-5-5"))

    if tier == "T1" and task_type != "review":
        opt = str(((families.get(fallback) or {}).get("models_by_effort") or {}).get("low") or "claude-sonnet-5-5-low")
        return {
            "gate": "skip",
            "family": fallback,
            "model": opt,
            "effort": "low",
            "reason": "T1 默认跳过门禁（轻审可选 Sonnet 5.5 low）",
            "alternatives": [primary],
        }

    gate = "kickoff+final" if tier == "T3" else "kickoff"
    if quota_pct is not None and quota_pct <= crit_pct:
        chosen = fallback if fallback in families else primary
        desired = "low"
        gate = "pause-confirm" if quota_pct <= 0 else "minimal-or-confirm"
        reason = f"Claude 桶剩余 {quota_pct:.1f}%（<={crit_pct:.0f}% 警戒线），暂停重审或降级 {chosen}"
    elif quota_pct is not None and quota_pct < warn_pct:
        if tier == "T3":
            chosen, desired, gate = (primary if primary in families else fallback), "medium", "kickoff-only"
            reason = f"Claude 桶剩余 {quota_pct:.1f}%（<{warn_pct:.0f}% 预警线），T3 收紧为开局单门禁"
        else:
            chosen = fallback if fallback in families else primary
            desired = "medium" if complexity != "low" else "low"
            reason = f"Claude 桶剩余 {quota_pct:.1f}%（<{warn_pct:.0f}% 预警线），T2 降级使用 {chosen}"
    else:
        chosen = fallback if tier == "T2" and uncertainty != "high" else primary
        desired = "high" if tier == "T3" else ("low" if uncertainty == "low" and complexity == "low" else "medium")
        if chosen == fallback:
            reason = f"{tier} 常规/低不确定性优先 {chosen}（{desired}）；高不确定性或架构红线可升级 {primary}"
        else:
            reason = f"{tier} 优先 {chosen}（{desired}）；轻量评审可选 {fallback}"

    fam_map = (families.get(chosen) or {}).get("models_by_effort") or (rcfg.get("models_by_effort") or {})
    effort = _clamp_effort(desired, [e for e in EFFORT_LADDER if e in fam_map] or list(fam_map))
    return {
        "gate": gate,
        "family": chosen,
        "model": str(fam_map.get(effort) or f"{chosen}-{effort}"),
        "effort": effort,
        "reason": reason,
        "alternatives": [f for f in families if f != chosen],
    }


def _pick_codex(
    *, task_type: str, tier: str, complexity: str, uncertainty: str, quota_pct: float | None, allowed_usage: bool, warn_pct: float, crit_pct: float, cfg: dict[str, Any]
) -> dict[str, Any]:
    ecfg = cfg.get("executor") or DEFAULT_CONFIG["executor"]
    allowed = ecfg.get("allowed_models") or DEFAULT_CONFIG["executor"]["allowed_models"]
    high_m = str(ecfg.get("high_difficulty_model", "gpt-6.3-astra"))
    low_m = str(ecfg.get("low_difficulty_model", "gpt-6.1-sol"))
    vision_m = str(ecfg.get("vision_model", "gpt-6.1-terra"))
    light_m = str(ecfg.get("lightweight_model", "gpt-6-luna"))
    auto_cap = str(ecfg.get("auto_max_effort", "xhigh"))

    ranked = rank_codex_models(cfg)
    non_down = [r["model"] for r in ranked if not r["downweighted"]]

    def _first(prefs: list[str]) -> str:
        return next((m for m in prefs if m in allowed), non_down[0] if non_down else ranked[0]["model"])

    if not allowed_usage or (quota_pct is not None and quota_pct <= 0):
        return {
            "status": "paused",
            "model": None,
            "effort": None,
            "reason": "Codex 普通限额已耗尽，暂停自动派发（绝不自动动用重置券）",
            "alternatives": non_down[:3],
            "ranked_candidates": ranked,
        }

    low_q = quota_pct is not None and quota_pct < warn_pct
    crit_q = quota_pct is not None and quota_pct <= crit_pct
    if task_type == "vision" and vision_m in allowed:
        chosen = _first([light_m, low_m, vision_m]) if (low_q and tier == "T1") else vision_m
        reason = f"视觉/GUI 任务优先选用 {chosen}"
    elif tier == "T1":
        chosen = _first([light_m, low_m, high_m]) if (uncertainty == "low" and complexity == "low") else _first([low_m, light_m, high_m])
        reason = f"T1 优先 {chosen}（6.2 系列已降权）"
    elif tier == "T2":
        chosen = _first([low_m, light_m, high_m]) if (uncertainty == "low" or low_q or task_type == "writing") else _first([high_m, low_m])
        if uncertainty == "low" and not low_q and task_type != "writing":
            suffix = "（低不确定性/规范已锁定，优先高性价比）"
        elif low_q or task_type == "writing":
            suffix = "（低额度/文字辅任务降级）"
        else:
            suffix = "（6.2 系列已降权）"
        reason = f"T2 选用 {chosen}{suffix}"
    else:
        chosen = _first([low_m, light_m, high_m]) if crit_q else _first([high_m, low_m])
        reason = f"T3 选用 {chosen}" + ("（警戒线保守降级）" if crit_q else "（旗舰优先，6.2 系列已降权）")

    if tier == "T2":
        desired = ("low" if complexity == "low" else "medium") if chosen == low_m else ("high" if uncertainty == "high" or complexity in ("high", "extreme") else "medium")
    else:
        desired = {"T1": "low" if complexity == "low" else "medium", "T3": "xhigh" if complexity == "extreme" else "high"}[tier]
    if low_q and chosen == high_m:
        desired = _step_down_effort(desired, list(allowed.get(chosen) or EFFORT_LADDER))
        reason += f"；额度偏低，思考降为 {desired}"

    effort = _clamp_effort(desired, list(allowed.get(chosen) or ["low", "medium", "high"]), cap=auto_cap)
    downweighted, weight = is_codex_downweighted(chosen, cfg)
    return {
        "status": "caution-low-quota" if crit_q else "ready",
        "model": chosen,
        "weight": weight,
        "downweighted": downweighted,
        "effort": effort,
        "reason": reason,
        "alternatives": [m for m in non_down if m != chosen][:3],
        "ranked_candidates": ranked,
    }


def evaluate_route(
    *,
    task_type: str | None = None,
    tier: str | None = None,
    complexity: str | None = None,
    uncertainty: str | None = None,
    quota_snapshot: dict[str, Any] | None = None,
    cfg: dict[str, Any] | None = None,
    gemini_cli_available: bool | None = None,
) -> dict[str, Any]:
    """Deterministically evaluate models & reasoning effort from explicit task parameters + quotas."""
    loaded = cfg if cfg is not None else load_config()
    qcfg = loaded.get("quota") or {}
    warn_pct = float(qcfg.get("warn_threshold_pct", 20.0))
    crit_pct = float(qcfg.get("critical_threshold_pct", 10.0))

    norm_task = normalize_task_type(task_type)
    norm_tier = (tier or "T2").strip().upper()
    if norm_tier not in TIER_DEFAULT_COMPLEXITY:
        raise ValueError(f"无效的 tier '{tier}'，允许值: T1, T2, T3")
    norm_comp = (complexity or TIER_DEFAULT_COMPLEXITY[norm_tier]).strip().lower()
    if norm_comp not in ("low", "medium", "high", "extreme"):
        raise ValueError(f"无效的 complexity '{complexity}'，允许值: low, medium, high, extreme")

    norm_uncertainty = TIER_DEFAULT_UNCERTAINTY[norm_tier] if uncertainty is None else uncertainty.strip().lower()
    if norm_uncertainty not in CANONICAL_UNCERTAINTIES:
        raise ValueError(f"无效的 uncertainty '{uncertainty}'，允许值: low, medium, high")

    gem_pct, gem_health, _ = _bucket_pct(quota_snapshot, "neon")
    cl_pct, cl_health, _ = _bucket_pct(quota_snapshot, "opus")
    cx_pct, cx_health, cx_allowed = _bucket_pct(quota_snapshot, "codex")
    ag_ok = _antigravity_ok(quota_snapshot)
    cli_avail = _resolve_cli_available(quota_snapshot, gemini_cli_available)

    plan = {
        "task_type": norm_task,
        "tier": norm_tier,
        "complexity": norm_comp,
        "uncertainty": norm_uncertainty,
        "lead_role": "gemini" if norm_task == "writing" else ("claude" if norm_task == "review" else "gemini+codex"),
        "engineering_discipline": "ponytail" if norm_task in ("code", "vision", "general") else "standard",
        "quota_context": {
            "included": quota_snapshot is not None,
            "gemini_min_pct": gem_pct,
            "gemini_health": gem_health,
            "gemini_cli_available": cli_avail,
            "claude_min_pct": cl_pct,
            "claude_health": cl_health,
            "codex_min_pct": cx_pct,
            "codex_health": cx_health,
        },
        "recommendations": {
            "gemini": _pick_gemini(
                task_type=norm_task,
                tier=norm_tier,
                complexity=norm_comp, uncertainty=norm_uncertainty,
                quota_pct=gem_pct,
                ag_ok=ag_ok,
                warn_pct=warn_pct,
                crit_pct=crit_pct,
                cli_available=cli_avail,
                cfg=loaded,
            ),
            "claude": _pick_claude(task_type=norm_task, tier=norm_tier, complexity=norm_comp, uncertainty=norm_uncertainty, quota_pct=cl_pct, warn_pct=warn_pct, crit_pct=crit_pct, cfg=loaded),
            "codex": _pick_codex(task_type=norm_task, tier=norm_tier, complexity=norm_comp, uncertainty=norm_uncertainty, quota_pct=cx_pct, allowed_usage=cx_allowed, warn_pct=warn_pct, crit_pct=crit_pct, cfg=loaded),
        },
    }

    prefer = loaded.get("api", {}).get("prefer_mode", "auto")
    snap = quota_snapshot or {}
    statuses = snap.get("api_providers")
    if statuses is None:
        statuses = list_provider_statuses(loaded)
    for family, rec in plan["recommendations"].items():
        provider = available_provider(family, loaded, statuses)
        if not provider or prefer == "cli":
            continue
        parent = snap.get("codex" if family == "codex" else "antigravity") or {}
        bucket = parent.get(family) or {}
        binary = find_codex_binary if family == "codex" else find_agy_binary
        if prefer != "api" and bucket.get("source") != "api_budget":
            if parent.get("ok") is True or (not parent and binary(loaded)):
                continue
            if family == "gemini" and cli_avail and rec.get("backend") == "gemini-cli":
                continue
        info = provider_config(loaded, provider)
        field = "writing_model" if family == "gemini" and norm_task == "writing" else "default_model"
        mid = info.get(field) or info["default_model"]
        if not mid:
            continue
        rec.update(backend="api", provider=provider, family=family, alternatives=[],
                   model=mid, reason=f"使用 {provider} API 的 {mid}")
        if rec.get("status") == "paused":
            rec.update(model=None, reason="API 预算耗尽，暂停派发")
        for key in ("ranked_candidates", "weight", "downweighted", "replaces_agy_model",
                    "replaces_agy_family", "cli_model"):
            rec.pop(key, None)
    return plan


def format_route(plan: dict[str, Any]) -> str:
    rec = plan["recommendations"]
    g, c, x = rec["gemini"], rec["claude"], rec["codex"]
    g_backend = g.get("backend", "agy")
    c_meta = "backend=api, " if c.get("backend") == "api" else ""
    x_meta = "backend=api, " if x.get("backend") == "api" else ""
    g_meta = f"backend={g_backend}, effort={g['effort']}" if g_backend != "agy" else f"effort={g['effort']}"
    return "\n".join(
        [
            f"Triplus 动态路由建议  |  类型: {plan['task_type']}  |  级别: {plan['tier']}  |  复杂度: {plan['complexity']}  | 不确定性: {plan['uncertainty']}  |  纪律: {plan['engineering_discipline']}",
            "-" * 76,
            f"[Gemini]  {g['model']:<28} ({g_meta})  |  {g['reason']}",
            f"[Claude]  {c['model']:<28} ({c_meta}gate={c['gate']}, effort={c['effort']})  |  {c['reason']}",
            f"[Codex ]  {(x['model'] or 'paused'):<28} ({x_meta}effort={x['effort'] or '-'}, status={x['status']})  |  {x['reason']}",
            "-" * 76,
            f"备选  Gemini: {', '.join(g['alternatives']) or '-'}  |  Claude: {', '.join(c['alternatives']) or '-'}  |  Codex: {', '.join(x['alternatives']) or '-'} (6.2 降权)",
        ]
    )
