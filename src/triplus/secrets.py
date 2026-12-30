"""Local provider credentials. Only masked metadata leaves the store."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

from .config import (DEFAULT_CONFIG, default_config_path, load_config, resolve_models_cache_path,
                     resolve_quota_cache_path, resolve_telemetry_path, state_dir,
                     windows_powershell_path, write_private_json)
from .security import windows_subprocess_kwargs

KNOWN_PROVIDERS = ("gemini", "anthropic", "openai", "custom_openai")
PROVIDER_ENV_VARS = {
    "gemini": "GEMINI_API_KEY", "anthropic": "ANTHROPIC_API_KEY",
    "openai": "OPENAI_API_KEY", "custom_openai": "TRIPLUS_CUSTOM_API_KEY",
}
_lock = threading.Lock()
_ENCRYPT = '''$s=[Console]::In.ReadToEnd(); if($s.EndsWith("`n")){$s=$s.TrimEnd("`r","`n")};
ConvertTo-SecureString $s -AsPlainText -Force | ConvertFrom-SecureString'''
_DECRYPT = '''$c=[Console]::In.ReadToEnd().Trim(); $ss=ConvertTo-SecureString $c;
$b=[Runtime.InteropServices.Marshal]::SecureStringToBSTR($ss);
try{[Runtime.InteropServices.Marshal]::PtrToStringBSTR($b)}finally{[Runtime.InteropServices.Marshal]::ZeroFreeBSTR($b)}'''


def _service(provider: str) -> str:
    if provider not in KNOWN_PROVIDERS:
        raise ValueError("未知 API 提供商")
    return f"io.github.triplus.apikey.{provider}"


def storage_backend() -> str:
    override = os.environ.get("TRIPLUS_SECRETS_FILE")
    if override is not None:
        return "file" if override.strip() else "none"
    return {"darwin": "keychain", "win32": "dpapi"}.get(sys.platform, "file")


def _path() -> Path:
    override = os.environ.get("TRIPLUS_SECRETS_FILE")
    if override:
        return Path(override).expanduser()
    return state_dir() / ("credentials.dpapi.json" if sys.platform == "win32" else "credentials.json")


def _read(path: Path) -> dict[str, str]:
    data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    if not isinstance(data, dict) or not all(isinstance(v, str) for v in data.values()):
        raise ValueError("凭据文件格式错误")
    return data


def _dpapi(value: str, script: str) -> str:
    cmd = ["-NoProfile", "-NonInteractive", "-Command",
           "$ErrorActionPreference='Stop'; [Console]::InputEncoding=[Console]::OutputEncoding="
           "[Text.UTF8Encoding]::new($false); " + script]
    proc = subprocess.run([str(windows_powershell_path()), *cmd], input=value,
                          capture_output=True, text=True, encoding="utf-8", timeout=10,
                          check=False, **windows_subprocess_kwargs())
    if proc.returncode or not proc.stdout.strip():
        raise OSError("Windows DPAPI 操作失败")
    return proc.stdout.strip()


def get_api_key(provider: str) -> tuple[str | None, str]:
    service = _service(provider)
    value = os.environ.get(PROVIDER_ENV_VARS[provider], "").strip()
    if value:
        return value, "env"
    source = storage_backend()
    try:
        if source == "keychain":
            proc = subprocess.run(["/usr/bin/security", "find-generic-password", "-a", "triplus",
                                   "-s", service, "-w"], capture_output=True, text=True,
                                  timeout=5, check=False)
            if not proc.returncode:
                value = proc.stdout.strip()
        elif source != "none":
            value = _read(_path()).get(provider, "").strip()
            if value and source == "dpapi":
                value = _dpapi(value, _DECRYPT)
    except (OSError, ValueError, NotImplementedError, subprocess.TimeoutExpired):
        return None, "none"
    return (value, source) if value else (None, "none")


def _invalidate_caches() -> None:
    for resolver in (resolve_quota_cache_path, resolve_models_cache_path):
        try:
            cpath = resolver()
            if cpath is not None:
                cpath.unlink(missing_ok=True)
        except (OSError, ValueError, NotImplementedError):
            pass


def _update(provider: str, secret: str | None) -> None:
    service = _service(provider)
    source = storage_backend()
    if source == "none":
        raise ValueError("TRIPLUS_SECRETS_FILE 为空，凭据存储已关闭")
    if source == "keychain":
        if secret is None:
            cmd = ["/usr/bin/security", "delete-generic-password", "-a", "triplus", "-s", service]
            stdin = None
        else:
            cmd = ["/usr/bin/security", "-i"]
            stdin = f"add-generic-password -U -a triplus -s {service} -X {secret.encode('utf-8').hex()}\n"
        proc = subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=5, check=False)
        if proc.returncode and not (secret is None and proc.returncode == 44):
            raise OSError("Keychain 操作失败")
        _invalidate_caches()
        return
    with _lock:
        path = _path()
        if source == "file":
            reserved = (default_config_path(), resolve_telemetry_path(load_config()))
            if path.name.lower() in ("config.json", "runs.jsonl") or any(
                    other and path.resolve() == other.resolve() for other in reserved):
                raise ValueError("凭据文件不能与配置或运行日志共用路径")
        data = _read(path)
        if secret is None:
            data.pop(provider, None)
        else:
            data[provider] = _dpapi(secret, _ENCRYPT) if source == "dpapi" else secret
        write_private_json(path, data)
    _invalidate_caches()


def set_api_key(provider: str, secret: str) -> None:
    if not isinstance(secret, str) or not secret.strip() or any(c in secret.strip() for c in "\r\n\0"):
        raise ValueError("密钥必须是非空单行文本")
    _update(provider, secret.strip())


def delete_api_key(provider: str) -> None:
    _update(provider, None)


def mask_secret(secret: str | None) -> str | None:
    s = (secret or "").strip()
    return None if not s else "••••••••" if len(s) <= 8 else f"{s[:4]}••••{s[-4:]}"


def list_provider_statuses(cfg: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    api = (cfg if cfg is not None else load_config()).get("api", {})
    statuses = {}
    for p in KNOWN_PROVIDERS:
        key, source = get_api_key(p)
        statuses[p] = dict(provider=p, env_var=PROVIDER_ENV_VARS[p], configured=bool(key),
                           source=source, masked=mask_secret(key),
                           base_url=api.get(p, {}).get("base_url", DEFAULT_CONFIG["api"][p]["base_url"]))
    return statuses
