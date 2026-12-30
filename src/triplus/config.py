"""Declarative configuration loader & portable binary discovery for Triplus."""

from __future__ import annotations

import copy
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

DEFAULT_CONFIG: dict[str, Any] = {
    "schema_version": "2.0",
    "binaries": {
        "agy": None,
        "codex": None,
        "gemini": None,
    },
    "gemini": {
        "default_family": "gemini-4-neon",
        "writing_family": "gemini-4-carbon",
        "lightweight_families": ["gemini-helium", "gemini-4-hydrogen"],
        "orchestrator_models": {
            "neon": "gemini-pro-orchestrator-neon",
            "carbon": "gemini-pro-orchestrator",
        },
        "families": {
            "gemini-4-neon": {
                "models_by_effort": {
                    "low": "gemini-4-neon-low",
                    "medium": "gemini-4-neon-medium",
                    "high": "gemini-4-neon-high",
                    "xhigh": "gemini-4-neon-xhigh",
                },
                "weight": 100,
            },
            "gemini-4-carbon": {
                "models_by_effort": {
                    "low": "gemini-4-carbon-low",
                    "medium": "gemini-4-carbon-medium",
                    "high": "gemini-4-carbon-high",
                },
                "weight": 95,
            },
            "gemini-helium": {
                "models_by_effort": {
                    "low": "gemini-helium-low",
                    "medium": "gemini-helium-medium",
                    "high": "gemini-helium-high",
                    "xhigh": "gemini-helium-xhigh",
                },
                "weight": 70,
            },
            "gemini-4-hydrogen": {
                "models_by_effort": {
                    "low": "gemini-4-hydrogen-low",
                    "medium": "gemini-4-hydrogen-medium",
                    "high": "gemini-4-hydrogen-high",
                    "xhigh": "gemini-4-hydrogen-xhigh",
                },
                "weight": 60,
            },
            **{
                family: {
                    "models_by_effort": {e: f"{family}-{e}" for e in ("low", "medium", "high")},
                    "weight": 80,
                }
                for family in ("gemini-4-argon", "gemini-3-8-flash", "gemini-3-7-flash",
                               "gemini-3-6-flash", "gemini-3-1-pro")
            },
            "gemini-orchestrator": {
                "models_by_effort": {
                    "neon": "gemini-pro-orchestrator-neon",
                    "carbon": "gemini-pro-orchestrator",
                },
                "weight": 75,
            },
        },
        "default_effort": "medium",
        "timeout_seconds": 180,
        "max_prompt_chars": 64000,
        "cli_fallback": {
            "enabled": True,
            "replaces_families": ["gemini-4-neon"],
            "writing_fallback_on_exhausted": True,
            "auto_check_quota": False,
            "models_by_effort": {
                "low": None,
                "medium": None,
                "high": None,
                "xhigh": None,
            },
            "sandbox": False,
            "timeout_seconds": 180,
        },
    },
    "reviewer": {
        "default_family": "claude-opus-5-5",
        "fallback_family": "claude-sonnet-5-5",
        "models_by_effort": {
            "low": "claude-opus-5-5-low",
            "medium": "claude-opus-5-5-medium",
            "high": "claude-opus-5-5-high",
        },
        "families": {
            "claude-opus-5-5": {
                "models_by_effort": {
                    "low": "claude-opus-5-5-low",
                    "medium": "claude-opus-5-5-medium",
                    "high": "claude-opus-5-5-high",
                },
                "weight": 100,
            },
            "claude-sonnet-5-5": {
                "models_by_effort": {
                    "low": "claude-sonnet-5-5-low",
                    "medium": "claude-sonnet-5-5-medium",
                    "high": "claude-sonnet-5-5-high",
                },
                "weight": 80,
            },
        },
        "default_effort": "medium",
        "timeout_seconds": 180,
        "max_prompt_chars": 64000,
    },
    "executor": {
        "high_difficulty_model": "gpt-6.3-astra",
        "low_difficulty_model": "gpt-6.1-sol",
        "vision_model": "gpt-6.1-terra",
        "lightweight_model": "gpt-6-luna",
        "allow_discovered_models": True,
        "include_hidden_models": True,
        "allowed_models": {
            "gpt-reserve": ["low", "medium", "high", "xhigh", "max"],
            "codex-auto-review": ["low", "medium", "high", "xhigh", "max"],
            "gpt-6.3-astra": ["low", "medium", "high", "xhigh", "max", "ultra", "persistent"],
            "gpt-6.1-sol": ["low", "medium", "high", "xhigh", "max", "ultra"],
            "gpt-6.1-terra": ["low", "medium", "high", "xhigh", "max", "ultra"],
            "gpt-6-luna": ["low", "medium", "high", "xhigh", "max"],
            "gpt-6.2-astra": ["low", "medium", "high", "xhigh", "max", "ultra"],
            "gpt-6.2-sol": ["low", "medium", "high", "xhigh", "max", "ultra"],
            "gpt-6-astra": ["low", "medium", "high", "xhigh", "max", "ultra"],
            "gpt-6-sol": ["low", "medium", "high", "xhigh", "max", "ultra"],
            "gpt-5.6-luna": ["low", "medium", "high", "xhigh", "max"],
        },
        "model_weights": {
            "gpt-reserve": 65,
            "codex-auto-review": 72,
            "gpt-6.3-astra": 100,
            "gpt-6.1-sol": 88,
            "gpt-6.1-terra": 84,
            "gpt-6-luna": 76,
            "gpt-6.2-astra": 45,
            "gpt-6.2-sol": 40,
            "gpt-6-astra": 30,
            "gpt-6-sol": 25,
            "gpt-5.6-luna": 20,
        },
        "downweighted_prefixes": ["gpt-6.2-"],
        "auto_max_effort": "xhigh",
        "default_effort_by_model": {
            "gpt-reserve": "medium",
            "codex-auto-review": "medium",
            "gpt-6.3-astra": "high",
            "gpt-6.1-sol": "medium",
            "gpt-6.1-terra": "medium",
            "gpt-6-luna": "low",
            "gpt-6.2-astra": "medium",
            "gpt-6.2-sol": "low",
            "gpt-6-astra": "medium",
            "gpt-6-sol": "low",
            "gpt-5.6-luna": "low",
        },
        "default_verbosity": None,
        "default_reasoning_summary": None,
        "default_sandbox": "workspace-write",
        "timeout_seconds": 600,
        "forbidden_paths": [],
    },
    "models_cache_ttl_seconds": 300,
    "api": {
        "prefer_mode": "auto",
        "gemini": {
            "base_url": "https://generativelanguage.googleapis.com",
            "default_model": "gemini-2.5-flash", "writing_model": "gemini-2.5-pro",
            "five_hour_token_budget": 100000, "weekly_token_budget": 1000000,
        },
        "anthropic": {
            "base_url": "https://api.anthropic.com",
            "default_model": "claude-sonnet-4-6", "light_model": "claude-haiku-4-5",
            "five_hour_token_budget": 100000, "weekly_token_budget": 1000000,
        },
        "openai": {
            "base_url": "https://api.openai.com/v1",
            "default_model": "gpt-5-mini", "light_model": "gpt-4.1-mini",
            "five_hour_token_budget": 100000, "weekly_token_budget": 1000000,
        },
        "custom_openai": {
            "base_url": "", "default_model": "", "light_model": "",
            "five_hour_token_budget": 100000, "weekly_token_budget": 1000000,
        },
    },
    "quota": {
        "cache_ttl_seconds": 60,
        "warn_threshold_pct": 20.0,
        "critical_threshold_pct": 10.0,
        "timeout_seconds": 20,
    },
    "telemetry": {
        "enabled": True,
        "max_entries": 500,
        "path": None,
    },
}


def config_dir() -> Path:
    if os.environ.get("TRIPLUS_CONFIG_DIR"):
        return Path(os.environ["TRIPLUS_CONFIG_DIR"]).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        return Path(xdg).expanduser() / "triplus"
    if sys.platform == "win32" and os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]).expanduser() / "triplus"
    return Path.home() / ".config" / "triplus"


def state_dir() -> Path:
    if os.environ.get("TRIPLUS_STATE_DIR"):
        return Path(os.environ["TRIPLUS_STATE_DIR"]).expanduser()
    xdg = os.environ.get("XDG_STATE_HOME")
    if xdg:
        return Path(xdg).expanduser() / "triplus"
    if sys.platform == "win32" and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]).expanduser() / "triplus"
    return Path.home() / ".local" / "state" / "triplus"


def default_config_path() -> Path:
    if os.environ.get("TRIPLUS_CONFIG"):
        return Path(os.environ["TRIPLUS_CONFIG"]).expanduser()
    return config_dir() / "config.json"


def default_telemetry_path() -> Path:
    return state_dir() / "runs.jsonl"


def default_quota_cache_path() -> Path:
    return state_dir() / "quota-cache.json"


def resolve_quota_cache_path(cfg: dict[str, Any] | None = None, override: Path | None = None) -> Path | None:
    if override is not None:
        return override
    env = os.environ.get("TRIPLUS_QUOTA_CACHE_FILE")
    if env is not None:
        return Path(env).expanduser() if env.strip() else None
    return default_quota_cache_path()


def resolve_models_cache_path(cfg: dict[str, Any] | None = None) -> Path | None:
    override = os.environ.get("TRIPLUS_MODELS_CACHE_FILE")
    if override is not None:
        return Path(override).expanduser() if override.strip() else None
    return state_dir() / "models-cache.json"


def write_private_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".triplus-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            os.chmod(name, 0o600)
            json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            # Replace allowed_models verbatim if user explicitly defines it
            if k == "allowed_models":
                out[k] = copy.deepcopy(v)
            else:
                out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    """Load Triplus configuration merged over safe defaults."""
    cfg_path = Path(path).expanduser() if path else default_config_path()
    merged = copy.deepcopy(DEFAULT_CONFIG)
    if cfg_path.is_file():
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError(f"配置文件必须为 JSON 对象: {cfg_path}")
        merged = _deep_merge(merged, raw)
    return merged


def write_default_config(path: str | Path | None = None, *, overwrite: bool = False) -> Path:
    cfg_path = Path(path).expanduser() if path else default_config_path()
    if cfg_path.exists() and not overwrite:
        return cfg_path
    write_private_json(cfg_path, DEFAULT_CONFIG)
    return cfg_path


def resolve_telemetry_path(cfg: dict[str, Any], cli_override: str | None = None) -> Path | None:
    if cli_override is not None:
        return Path(cli_override).expanduser() if cli_override.strip() else None
    tcfg = cfg.get("telemetry") or {}
    if not tcfg.get("enabled", True):
        return None
    custom = tcfg.get("path")
    if custom:
        return Path(custom).expanduser()
    return default_telemetry_path()


def _first_executable(candidates: list[str | None]) -> str | None:
    for item in candidates:
        if not item:
            continue
        p = Path(item).expanduser()
        if p.is_file() and os.access(str(p), os.X_OK):
            return str(p)
    return None


def windows_powershell_path() -> Path:
    root = Path(os.environ.get("SystemRoot") or r"C:\Windows")
    if not root.is_absolute():
        root = Path(r"C:\Windows")
    return root / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"


def _windows_binary(name: str, configured: str | None) -> str | None:
    candidates = [os.environ.get(f"TRIPLUS_{name.upper()}_BIN"), configured]
    for suffix in ("", ".exe", ".cmd", ".bat"):
        found = shutil.which(name + suffix)
        if found and Path(found).suffix.lower() in {".exe", ".cmd", ".bat"}:
            candidates.append(found)
    folders = []
    if os.environ.get("LOCALAPPDATA"):
        programs = Path(os.environ["LOCALAPPDATA"]) / "Programs"
        apps_map = {
            "agy": ("Antigravity", "Google Antigravity", "agy"),
            "codex": ("Codex", "OpenAI/Codex"),
            "gemini": ("Gemini", "Gemini CLI", "gemini"),
        }
        apps = apps_map.get(name, (name,))
        for app in apps:
            folders.extend((programs / app, programs / app / "bin", programs / app / "resources/app/bin"))
    if os.environ.get("APPDATA"):
        folders.append(Path(os.environ["APPDATA"]) / "npm")
    folders.append(Path(os.environ.get("USERPROFILE") or Path.home()) / ".local/bin")
    candidates.extend(str(folder / (name + ext)) for folder in folders for ext in (".exe", ".cmd", ".bat"))
    for item in candidates:
        if item and Path(item).expanduser().is_file():
            return str(Path(item).expanduser().absolute())
    return None


def find_agy_binary(cfg: dict[str, Any] | None = None) -> str | None:
    cfg_bin = ((cfg or {}).get("binaries") or {}).get("agy")
    if sys.platform == "win32":
        return _windows_binary("agy", cfg_bin)
    candidates: list[str | None] = [
        os.environ.get("TRIPLUS_AGY_BIN"),
        cfg_bin,
        shutil.which("agy"),
    ]
    if sys.platform == "darwin":
        candidates.extend(
            [
                "/Applications/Gemini.app/Contents/Helpers/agy",
                str(Path.home() / "Applications/Gemini.app/Contents/Helpers/agy"),
                "/Applications/Antigravity.app/Contents/Resources/app/bin/agy",
            ]
        )
    else:
        candidates.extend(
            [
                str(Path.home() / ".local/bin/agy"),
                "/usr/local/bin/agy",
            ]
        )
    return _first_executable(candidates)


def find_codex_binary(cfg: dict[str, Any] | None = None) -> str | None:
    cfg_bin = ((cfg or {}).get("binaries") or {}).get("codex")
    if sys.platform == "win32":
        return _windows_binary("codex", cfg_bin)
    candidates: list[str | None] = [
        os.environ.get("TRIPLUS_CODEX_BIN"),
        cfg_bin,
        shutil.which("codex"),
    ]
    if sys.platform == "darwin":
        candidates.extend(
            [
                "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex",
                str(
                    Path.home()
                    / "Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"
                ),
                "/Applications/Codex.app/Contents/Resources/codex",
            ]
        )
    else:
        candidates.extend(
            [
                str(Path.home() / ".local/bin/codex"),
                "/usr/local/bin/codex",
            ]
        )
    return _first_executable(candidates)


def find_gemini_binary(cfg: dict[str, Any] | None = None) -> str | None:
    cfg_bin = ((cfg or {}).get("binaries") or {}).get("gemini")
    if sys.platform == "win32":
        return _windows_binary("gemini", cfg_bin)
    candidates: list[str | None] = [
        os.environ.get("TRIPLUS_GEMINI_BIN"),
        cfg_bin,
        shutil.which("gemini"),
        str(Path.home() / ".local/bin/gemini"),
        str(Path.home() / ".npm-global/bin/gemini"),
        "/opt/homebrew/bin/gemini",
        "/usr/local/bin/gemini",
    ]
    return _first_executable(candidates)
