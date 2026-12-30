"""Universal model directory. Cache live evidence separately from offline defaults."""
from __future__ import annotations

import json
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from .config import (DEFAULT_CONFIG, find_agy_binary, find_codex_binary, load_config,
                     resolve_models_cache_path, write_private_json)
from .providers import MODEL_SLUG, list_provider_models, local_endpoint, provider_config
from .quota import _codex_rpc
from .secrets import KNOWN_PROVIDERS, get_api_key
from .security import windows_subprocess_kwargs

HIDDEN = {"gpt-reserve", "codex-auto-review"}
SOURCES = ("agy", "codex", "api")
ANSI = re.compile(r"\x1b\[[0-9;?=]*[A-Za-z]")
EFFORTS = ("low", "medium", "high", "xhigh", "max", "ultra", "persistent")


def _row(mid, source, group, *, label=None, efforts=None, modalities=None, hidden=False, **extra):
    return dict(id=mid, label=label or mid, source=source, family_group=group, hidden=hidden,
                efforts=efforts or [], modalities=modalities or ["text"], **extra)


def parse_agy_models(text: str) -> list[dict]:
    rows = []
    for line in ANSI.sub("", text).splitlines():
        fields = line.strip().split(None, 1)
        if not fields or not MODEL_SLUG.fullmatch(fields[0]):
            continue
        mid = fields[0]
        if not mid.startswith(("claude-", "gemini-", "orchestrator", "gpt-")):
            continue
        suffix = mid.rsplit("-", 1)[-1]
        group = "claude" if mid.startswith(("claude-", "gpt-")) else "gemini"
        rows.append(_row(mid, "agy", group, label=fields[-1], live=True,
                         efforts=[suffix] if suffix in EFFORTS else []))
    return rows


def _probe_agy(binary):
    proc = subprocess.run([binary, "models"], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=10, check=False, **windows_subprocess_kwargs())
    if proc.returncode:
        raise ValueError("agy models 失败")
    return parse_agy_models(proc.stdout)


def _probe_codex(binary):
    rows = []
    for item in _codex_rpc(binary, "model/list", 10)["data"]:
        mid = item.get("model") or item.get("id")
        if not mid or not MODEL_SLUG.fullmatch(mid):
            continue
        efforts = [e.get("reasoningEffort") if isinstance(e, dict) else e
                   for e in item.get("supportedReasoningEfforts") or []]
        rows.append(_row(mid, "codex", "codex", label=item.get("displayName"), live=True,
                         hidden=bool(item.get("hidden") or mid in HIDDEN),
                         modalities=item.get("inputModalities"),
                         efforts=[e for e in efforts if isinstance(e, str) and e.isalnum()]))
    return rows


def _api_row(provider, mid, **kwargs):
    group = {"gemini": "gemini", "anthropic": "claude"}.get(provider, "codex")
    return _row(mid, "api", group, provider=provider, efforts=["low", "medium", "high"], **kwargs)


def _probe_api(provider, key, url):
    ok, models, error = list_provider_models(provider, api_key=key, base_url=url)
    if not ok:
        raise ValueError(error)
    return [_api_row(provider, m["id"], label=m.get("label"), live=True) for m in models]


def read_models_cache(cfg=None):
    path = resolve_models_cache_path(cfg)
    if path:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if (isinstance(data, dict) and all(isinstance(data.get(k, []), list) for k in SOURCES)
                    and isinstance(data.get("endpoints", {}), dict) and isinstance(data.get("timestamps", {}), dict)
                    and all(isinstance(t, (float, int)) for t in data.get("timestamps", {}).values())):
                return data
        except (ValueError, OSError):
            pass
    return {}


def cached_model(mid, sources, cfg=None):
    cache = read_models_cache(cfg)
    for source in sources:
        for entry in cache.get(source) or []:
            if isinstance(entry, str):
                entry = {"id": entry}
            if isinstance(entry, dict) and (entry.get("id") or entry.get("model")) == mid:
                return entry
    return None


_FAMILY_LABELS = {
    "gemini-4-neon": "Gemini Neon",
    "gemini-4-carbon": "Gemini Carbon",
    "gemini-helium": "Gemini Helium",
    "gemini-4-hydrogen": "Gemini Hydrogen",
    "gemini-4-argon": "Gemini Argon (Enterprise)",
    "gemini-3-8-flash": "Gemini 3.8 Flash (Enterprise)",
    "gemini-3-7-flash": "Gemini 3.7 Flash (Enterprise)",
    "gemini-3-6-flash": "Gemini 3.6 Flash (Enterprise)",
    "gemini-3-1-pro": "Gemini 3.1 Pro (Enterprise)",
    "gemini-orchestrator": "Orchestrator",
    "claude-opus-5-5": "Claude Opus 5.5",
    "claude-sonnet-5-5": "Claude Sonnet 5.5",
}


def _baseline(cfg, providers):
    for section, group in (("gemini", "gemini"), ("reviewer", "claude")):
        families = {**DEFAULT_CONFIG[section]["families"], **cfg.get(section, {}).get("families", {})}
        for family, info in families.items():
            base_label = _FAMILY_LABELS.get(family, family)
            for effort, mid in info["models_by_effort"].items():
                eff_tag = "XHigh" if effort == "xhigh" else effort.capitalize()
                yield _row(mid, "agy", group, label=f"{base_label} ({eff_tag})",
                           family=family, efforts=[effort], live=False)
    allowed = {**DEFAULT_CONFIG["executor"]["allowed_models"], **cfg.get("executor", {}).get("allowed_models", {})}
    for mid, efforts in allowed.items():
        yield _row(mid, "codex", "codex", efforts=efforts, hidden=mid in HIDDEN, live=False)
    for p in providers:
        info = provider_config(cfg, p)
        for field in ("default_model", "light_model", "writing_model"):
            if info.get(field):
                yield _api_row(p, info[field], live=False)


def discover_catalog(*, cfg=None, refresh=False, include_hidden=True, probe_cli=True,
                     probe_api=True, source_filter="all") -> dict[str, Any]:
    cfg = load_config() if cfg is None else cfg
    include_api = source_filter in ("all", "api")
    keys = {p: get_api_key(p)[0] for p in KNOWN_PROVIDERS} if include_api else {}
    urls = {p: provider_config(cfg, p)["base_url"] for p in keys}
    providers = [p for p in keys if urls[p] and (keys[p] or (p == "custom_openai" and local_endpoint(urls[p])))]
    cache = read_models_cache(cfg)
    path = resolve_models_cache_path(cfg)
    now = time.time()
    ttl = cfg.get("models_cache_ttl_seconds", 300)
    stamps = cache.setdefault("timestamps", {})
    errors, probes = {}, {}
    if probe_cli:
        for name, fn, find in (("agy", _probe_agy, find_agy_binary),
                               ("codex", _probe_codex, find_codex_binary)):
            if source_filter in ("all", name) and (binary := find(cfg)):
                probes[name] = (fn, binary)
    if probe_api:
        for p in providers:
            probes[p] = (_probe_api, p, keys[p], urls[p])
    endpoints = cache.setdefault("endpoints", {})
    api_rows = [m for m in cache.get("api", []) if isinstance(m, dict)
                and m.get("provider") in providers and endpoints.get(m["provider"]) == urls[m["provider"]]]
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {name: pool.submit(fn, *args) for name, (fn, *args) in probes.items()
                   if refresh or not 0 <= now - stamps.get(name, 0) < ttl
                   or (name in providers and endpoints.get(name) != urls[name])}
        for name, future in futures.items():
            try:
                rows = future.result()
                if name in providers:
                    endpoints[name] = urls[name]
                    api_rows = [m for m in api_rows if m["provider"] != name] + rows
                else:
                    cache[name] = rows
                stamps[name] = now
            except (OSError, ValueError, subprocess.SubprocessError, KeyError, TypeError, AttributeError) as exc:
                errors[name] = str(exc) if name in providers else f"{name} 模型探测失败"
    if include_api:
        for name in set(KNOWN_PROVIDERS) - set(providers):
            stamps.pop(name, None)
            endpoints.pop(name, None)
        cache["api"] = api_rows
    if futures and path:
        try:
            write_private_json(path, cache)
        except OSError:
            errors["cache"] = "无法保存本地模型缓存"
    index = {}
    for row in _baseline(cfg, providers):
        index[row["source"], row.get("provider"), row["id"]] = row
    for source in SOURCES:
        for row in cache.get(source, []):
            if not isinstance(row, dict) or not row.get("id"):
                continue
            key = source, row.get("provider"), row["id"]
            base = index.get(key, {})
            index[key] = {**base, **row, "efforts": row.get("efforts") or base.get("efforts", [])}
    result = {s: [r for (src, _, _), r in index.items() if src == s and (include_hidden or not r.get("hidden"))]
              for s in SOURCES if source_filter in ("all", s)}
    return {**result, "from_cache": bool(not futures and any(
        name in stamps for name in (*result, *providers))), "errors": errors}


def format_catalog(catalog, *, source_filter="all", include_hidden=True) -> str:
    lines = []
    for src in SOURCES:
        if source_filter not in ("all", src):
            continue
        for row in catalog.get(src, []):
            if not include_hidden and row.get("hidden"):
                continue
            label = row.get("label", "")
            flags = " [hidden]" if row.get("hidden") else ""
            lines.append(f"{row.get('provider', src):14} {row['id']:<36} {label if label != row['id'] else ''}"
                         f"{flags}  {', '.join(row['efforts'])}  {', '.join(row['modalities'])}")
    return "\n".join(lines)
