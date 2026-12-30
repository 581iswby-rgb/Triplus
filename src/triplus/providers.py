"""Direct JSON APIs with header-only authentication and no redirect forwarding."""
from __future__ import annotations

import base64
import json
import mimetypes
import re
import time
import urllib.error
import urllib.request
from http.client import HTTPException
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlparse

from .config import DEFAULT_CONFIG, load_config
from .secrets import KNOWN_PROVIDERS, get_api_key
from .security import redact_sensitive
from .stats import normalize_usage

LOOPBACK = ("localhost", "127.0.0.1", "::1")
MODEL_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{1,120}")


def validate_api_base_url(url: str) -> str:
    if not isinstance(url, str) or re.search(r"[\s\x00-\x1f\\?#]", url):
        raise ValueError("API 地址不能包含空白、查询参数或片段")
    parsed = urlparse(url)
    if (not parsed.hostname or parsed.username is not None or parsed.password is not None
            or parsed.port == 0 or "%" in parsed.netloc or parsed.params
            or not re.fullmatch(r"(?:\[[0-9a-fA-F:.]+\]|[A-Za-z0-9._-]+)(?::[0-9]+)?", parsed.netloc)
            or (parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname in LOOPBACK))):
        raise ValueError("API 地址必须为 HTTPS，只有本机回环地址允许 HTTP，禁止内嵌凭据")
    return url.rstrip("/")


def provider_config(cfg, provider):
    return {**DEFAULT_CONFIG["api"][provider], **cfg.get("api", {}).get(provider, {})}


def local_endpoint(url: str) -> bool:
    try:
        return urlparse(validate_api_base_url(url)).hostname in LOOPBACK
    except ValueError:
        return False


def available_provider(family: str, cfg: dict, statuses: dict | None = None,
                       preferred: str | None = None) -> str | None:
    primary = {"gemini": "gemini", "claude": "anthropic", "codex": "openai"}[family]
    candidates = (primary,) if family == "gemini" else (primary, "custom_openai")
    for p in candidates:
        if preferred and preferred != p:
            continue
        url = provider_config(cfg, p)["base_url"]
        if url and ((statuses.get(p, {}).get("configured") if statuses is not None else get_api_key(p)[0])
                    or (p == "custom_openai" and local_endpoint(url))):
            return p
    return None


def _base(provider, url):
    if provider not in KNOWN_PROVIDERS:
        raise ValueError("未知提供商")
    url = validate_api_base_url(url)
    if urlparse(url).hostname == "api.openai.com" and not url.endswith("/v1"):
        url += "/v1"
    return url


def _headers(provider, key):
    if key and (not key.isascii() or any(ord(c) < 32 or ord(c) == 127 for c in key)):
        raise ValueError("密钥含无效字符")
    if provider == "gemini":
        return {"x-goog-api-key": key or ""}
    if provider == "anthropic":
        return {"x-api-key": key or "", "anthropic-version": "2023-06-01"}
    return {"Authorization": f"Bearer {key}"} if key else {}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _request(url, headers, timeout, body=None):
    payload = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json", **headers})
    handlers = [_NoRedirect()]
    if urlparse(url).hostname in LOOPBACK:
        handlers.append(urllib.request.ProxyHandler({}))
    opener = urllib.request.build_opener(*handlers)
    try:
        with opener.open(req, timeout=timeout) as response:
            data = json.loads(response.read())
    except urllib.error.HTTPError as exc:
        with exc:
            detail = exc.read(8192).decode("utf-8", "replace")
        if exc.code == 400 and "reasoning_effort" in detail and body and "reasoning_effort" in body:
            return _request(url, headers, timeout, {k: v for k, v in body.items() if k != "reasoning_effort"})
        raise ValueError(f"HTTP {exc.code} {detail}") from None
    if not isinstance(data, dict) or data.get("error"):
        raise ValueError(str(redact_sensitive(data)))
    return data


def _error(exc, key):
    message = str(exc)
    return (message.replace(key, "[redacted]") if key else message)[:600]


def _image(path):
    mime = mimetypes.guess_type(str(path))[0] or "image/png"
    return mime, base64.b64encode(path.read_bytes()).decode("ascii")


def _gemini_schema(value):
    if isinstance(value, dict):
        return {k: _gemini_schema(v) for k, v in value.items() if k != "additionalProperties"}
    if isinstance(value, list):
        return [_gemini_schema(v) for v in value]
    return value


def _result(provider, model, started, text, usage, schema):
    if not isinstance(text, str) or not text.strip():
        raise ValueError("模型未返回文本")
    structured = None
    if schema is not None:
        structured = json.loads(re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", text, flags=re.I))
        if not isinstance(structured, dict):
            raise ValueError("期望 JSON 对象")
    return 0, dict(ok=True, response=text, structured_output=structured, usage=normalize_usage(usage),
                   model=model, provider=provider, backend="api", duration_seconds=round(time.monotonic()-started, 3))


_API_ERRORS = (ValueError, TypeError, KeyError, IndexError, AttributeError, OSError, HTTPException)


def call_gemini_api(*, prompt: str, model: str, api_key: str,
                    base_url: str = "https://generativelanguage.googleapis.com",
                    system_instruction: str | None = None, effort: str | None = None,
                    json_schema: dict[str, Any] | None = None, images: list[Path] | None = None,
                    timeout: int = 180) -> tuple[int, dict[str, Any]]:
    started = time.monotonic()
    try:
        model = model.removeprefix("models/")
        if not MODEL_SLUG.fullmatch(model) or ".." in model.split("/"):
            raise ValueError("无效 Gemini 模型")
        url = f"{validate_api_base_url(base_url)}/v1beta/models/{model}:generateContent"
        parts = [{"text": prompt}]
        for path in images or []:
            mime, data = _image(path)
            parts.append({"inlineData": {"mimeType": mime, "data": data}})
        body = {"contents": [{"role": "user", "parts": parts}]}
        if system_instruction:
            body["systemInstruction"] = {"parts": [{"text": system_instruction}]}
        gen = {}
        if json_schema is not None:
            gen.update(responseMimeType="application/json", responseSchema=_gemini_schema(json_schema))
        if effort and model.startswith("gemini-2.5"):
            gen["thinkingConfig"] = {"thinkingBudget": {"low": 1024, "medium": 4096}.get(effort, 8192)}
        elif effort and model.startswith(("gemini-3", "gemini-4")):
            gen["thinkingConfig"] = {"thinkingLevel": "LOW" if effort == "low" else "HIGH"}
        if gen:
            body["generationConfig"] = gen
        out = _request(url, _headers("gemini", api_key), timeout, body)
        text = "".join(p.get("text", "") for p in out["candidates"][0]["content"]["parts"] if not p.get("thought"))
        return _result("gemini", model, started, text, out.get("usageMetadata"), json_schema)
    except _API_ERRORS as exc:
        return 1, dict(ok=False, error=_error(exc, api_key))


def call_anthropic_api(*, prompt: str, model: str, api_key: str, base_url: str = "https://api.anthropic.com",
                       system_instruction: str | None = None, effort: str | None = None,
                       json_schema: dict[str, Any] | None = None, max_tokens: int = 8192,
                       timeout: int = 180) -> tuple[int, dict[str, Any]]:
    started = time.monotonic()
    try:
        body = dict(model=model, max_tokens=max_tokens, messages=[dict(role="user", content=prompt)])
        if json_schema is not None:
            system_instruction = (system_instruction or "") + "\nReturn only JSON matching " + json.dumps(json_schema)
        if system_instruction:
            body["system"] = system_instruction
        if effort and model.startswith(("claude-sonnet-4-6", "claude-opus-4-6")):
            body.update(thinking={"type": "adaptive"}, output_config={"effort": effort if effort in ("low", "medium") else "high"})
        out = _request(validate_api_base_url(base_url)+"/v1/messages", _headers("anthropic", api_key), timeout, body)
        text = "".join(p["text"] for p in out["content"] if p.get("type", "text") == "text")
        usage = out.get("usage") or {}
        # Anthropic reports cache reads and writes separately from uncached input.
        if usage and "total_tokens" not in usage:
            usage["total_tokens"] = sum(usage.get(field, 0) for field in (
                "input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens"))
        return _result("anthropic", model, started, text, usage or None, json_schema)
    except _API_ERRORS as exc:
        return 1, dict(ok=False, error=_error(exc, api_key))


def call_openai_api(*, prompt: str, model: str, api_key: str, base_url: str = "https://api.openai.com/v1",
                    system_instruction: str | None = None, effort: str | None = None,
                    json_schema: dict[str, Any] | None = None, images: list[Path] | None = None,
                    timeout: int = 180, provider_name: str = "openai") -> tuple[int, dict[str, Any]]:
    started = time.monotonic()
    try:
        url = _base(provider_name, base_url) + "/chat/completions"
        messages = []
        body = dict(model=model, messages=messages)
        if json_schema is not None:
            body["response_format"] = {"type": "json_object"}
            system_instruction = (system_instruction or "") + "\nReturn only JSON matching " + json.dumps(json_schema)
        if system_instruction:
            messages.append(dict(role="system", content=system_instruction))
        content = prompt
        if images:
            content = [dict(type="text", text=prompt)]
            for path in images:
                mime, data = _image(path)
                content.append(dict(type="image_url", image_url={"url": f"data:{mime};base64,{data}"}))
        messages.append(dict(role="user", content=content))
        if effort in ("low", "medium", "high") and re.search(r"gpt-[56]|\bo\d|reason", model, re.I):
            body["reasoning_effort"] = effort
        out = _request(url, _headers(provider_name, api_key), timeout, body)
        usage = out.get("usage") or {}
        if usage.get("prompt_tokens_details"):
            usage["cached_tokens"] = usage["prompt_tokens_details"].get("cached_tokens")
        if usage.get("completion_tokens_details"):
            usage["thinking_tokens"] = usage["completion_tokens_details"].get("reasoning_tokens")
        return _result(provider_name, model, started, out["choices"][0]["message"]["content"], usage, json_schema)
    except _API_ERRORS as exc:
        return 1, dict(ok=False, error=_error(exc, api_key))


def list_provider_models(provider: str, *, api_key: str | None, base_url: str,
                         timeout: int = 6) -> tuple[bool, list[dict[str, Any]], str]:
    try:
        url = _base(provider, base_url) + {"gemini": "/v1beta", "anthropic": "/v1"}.get(provider, "") + "/models"
        rows, seen, query = [], set(), ""
        while query not in seen:
            if len(seen) >= 1000 or (api_key and api_key in query):
                raise ValueError("无效的模型分页参数")
            seen.add(query)
            page = _request(url + query, _headers(provider, api_key), timeout)
            for item in page["models" if provider == "gemini" else "data"]:
                mid = (item.get("id") or item.get("name") or "").removeprefix("models/")
                if MODEL_SLUG.fullmatch(mid) and not (api_key and api_key in mid):
                    label = item.get("displayName") or item.get("display_name") or mid
                    rows.append(dict(id=mid, label=mid if api_key and api_key in label else label, provider=provider))
            if provider == "gemini" and page.get("nextPageToken"):
                query = "?" + urlencode({"pageToken": page["nextPageToken"]})
            elif provider == "anthropic" and page.get("has_more") and page.get("last_id"):
                query = "?" + urlencode({"after_id": page["last_id"]})
            else:
                break
        return True, rows, ""
    except _API_ERRORS as exc:
        return False, [], _error(exc, api_key)


def test_provider_connection(provider: str, *, cfg: dict[str, Any] | None = None,
                             api_key_override: str | None = None, base_url_override: str | None = None) -> dict[str, Any]:
    started = time.monotonic()
    key = api_key_override or get_api_key(provider)[0]
    url = base_url_override or provider_config(cfg if cfg is not None else load_config(), provider)["base_url"]
    ok, models, error = list_provider_models(provider, api_key=key, base_url=url)
    return dict(ok=ok, provider=provider, models_discovered=len(models), sample_models=[m["id"] for m in models[:8]],
                latency_ms=round((time.monotonic()-started)*1000, 1), error=error or None)
