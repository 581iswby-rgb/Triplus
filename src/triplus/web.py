"""Loopback dashboard and token-authenticated local Studio."""
from __future__ import annotations

import datetime as dt
import json
import math
import re
import secrets
import subprocess
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

from .app_ui import render_app_html
from .catalog import discover_catalog
from .codex import ALLOWED_REASONING_SUMMARIES, ALLOWED_VERBOSITIES, run_codex_task
from .config import (DEFAULT_CONFIG, _deep_merge, default_config_path, find_agy_binary, find_codex_binary,
                     load_config, resolve_telemetry_path, write_private_json)
from .context import build_compact_context, parse_file_spec
from .opus import run_gemini_task, run_opus_review
from .providers import MODEL_SLUG, test_provider_connection, validate_api_base_url
from .quota import collect_snapshot, render_html
from .routing import evaluate_route
from .secrets import KNOWN_PROVIDERS, delete_api_key, list_provider_statuses, set_api_key, storage_backend
from .security import redact_sensitive, validate_workdir_path
from .stats import load_runs


def _is_loopback_host(host_header: str | None) -> bool:
    match = re.fullmatch(r"(?:localhost|127\.0\.0\.1|\[::1\])(?::([0-9]{1,5}))?", host_header or "", re.I)
    return bool(match and (not match[1] or 0 < int(match[1]) <= 65535))


def _is_origin(origin):
    return bool(origin and origin.startswith(("http://", "https://")) and _is_loopback_host(origin.split("//", 1)[1]))


def _settings(patch: dict) -> dict:
    """Validate the entire patch before any file or credential is modified."""
    def require(ok):
        if not ok:
            raise ValueError("不允许的配置字段或取值")

    def slug(value):
        return isinstance(value, str) and MODEL_SLUG.fullmatch(value)

    require(isinstance(patch, dict))
    for section, values in patch.items():
        require(isinstance(values, dict) and section in ("api", "quota", "executor", "reviewer", "gemini"))
        for key, value in values.items():
            if section == "api":
                if key == "prefer_mode":
                    require(value in ("auto", "cli", "api"))
                    continue
                require(key in KNOWN_PROVIDERS and isinstance(value, dict))
                for field, item in value.items():
                    if field == "base_url":
                        value[field] = None if (key == "custom_openai" and item in (None, "")) else validate_api_base_url(item)
                    elif field in ("default_model", "writing_model", "light_model"):
                        require((key == "custom_openai" and item in (None, "")) or slug(item))
                        if item == "":
                            value[field] = None
                    else:
                        require(field in ("five_hour_token_budget", "weekly_token_budget")
                                and type(item) is int and 0 < item <= 10**15)
            elif section == "quota":
                require(key in DEFAULT_CONFIG["quota"] and type(value) in (int, float)
                        and math.isfinite(value) and 0 <= value <= (100 if key.endswith("_pct") else 86400))
            elif section == "executor":
                if key == "model_weights":
                    require(isinstance(value, dict) and all(slug(k) and type(v) is int for k, v in value.items()))
                elif key == "default_verbosity":
                    require(value is None or value in ALLOWED_VERBOSITIES)
                elif key == "default_reasoning_summary":
                    require(value is None or value in ALLOWED_REASONING_SUMMARIES)
                else:
                    require(key in ("high_difficulty_model", "low_difficulty_model", "vision_model",
                                    "lightweight_model") and slug(value))
            elif section == "gemini" and key == "cli_fallback":
                require(isinstance(value, dict) and set(value) == {"enabled"} and type(value["enabled"]) is bool)
            else:
                require((key == "default_family" or (key == "writing_family" and section == "gemini")) and slug(value))
    return patch


def _run_job(data, cfg, snapshot):
    kind = data["kind"]
    if kind == "route":
        options = {k: data[k] for k in ("task_type", "tier", "complexity", "uncertainty") if data.get(k)}
        return 0, evaluate_route(cfg=cfg, quota_snapshot=snapshot(), **options)
    forbidden = cfg["executor"]["forbidden_paths"]
    root = validate_workdir_path(data.get("workdir") or Path.cwd(), extra_forbidden=forbidden)
    files = data.get("files") or []
    if isinstance(files, str):
        files = files.splitlines()
    context = data.get("context_text") or ""
    if files or data.get("diff"):
        for spec in files:
            path = (root / parse_file_spec(spec)[0]).resolve()
            validate_workdir_path(path.parent, extra_forbidden=forbidden)
            if not path.is_file() or not path.is_relative_to(root):
                raise ValueError("上下文仅支持工作目录内的普通文件")
        text, _ = build_compact_context(workdir=root, files=files, include_diff=bool(data.get("diff")))
        context = "\n\n".join(filter(None, (context, text)))
    backend = data.get("backend", "auto")
    args = dict(prompt=data["prompt"], model=data.get("model") or None, effort=data.get("effort") or None,
                workdir=root, cfg=cfg, backend=backend)
    if kind == "codex":
        args["model"] = args["model"] or cfg["executor"]["high_difficulty_model"]
        if context:
            args["prompt"] += "\n\n" + context
        imgs = data.get("images") or []
        if isinstance(imgs, str):
            imgs = [ln.strip() for ln in imgs.splitlines() if ln.strip()]
        return run_codex_task(**args, api_provider=data.get("provider"), sandbox=data.get("sandbox", "workspace-write"),
                              resume_thread_id=data.get("thread_id"), oss_provider=data.get("oss_provider"),
                              images=imgs or None)
    args.update(context_text=context or None, conversation_id=data.get("conversation_id"),
                backend="agy" if backend == "cli" else backend)
    if kind == "claude":
        return run_opus_review(**args, stage=data.get("stage", "kickoff"), api_provider=data.get("provider"))
    return run_gemini_task(**args, task_type=data.get("task_type"), lock_blocks=bool(data.get("lock_blocks")))


def create_dashboard_server(*, port: int = 8765, snapshot_fn: Callable[[], dict[str, Any]] | None = None,
                            config_path: str | Path | None = None) -> ThreadingHTTPServer:
    path = Path(config_path).expanduser() if config_path else default_config_path()
    session_token = secrets.token_urlsafe(32)
    lock = threading.Lock()
    jobs = {}
    last_snap = None

    def get_snapshot():
        nonlocal last_snap
        snap = snapshot_fn() if snapshot_fn else collect_snapshot(cfg=load_config(path))
        last_snap = snap
        return snap

    def start(data, cfg):
        kind = data.get("kind")
        if kind not in ("route", "claude", "codex", "gemini"):
            raise ValueError("未知任务类型")
        if kind == "codex" and data.get("sandbox", "workspace-write") not in ("read-only", "workspace-write"):
            raise ValueError("不允许的 sandbox")
        if kind != "route" and not (isinstance(data.get("prompt"), str) and data["prompt"].strip()):
            raise ValueError("请填写任务要求")
        jid = secrets.token_urlsafe(18)
        started = time.monotonic()
        job = dict(job_id=jid, status="running", started_at=dt.datetime.now(dt.timezone.utc).isoformat(),
                   elapsed_seconds=0, result=None)
        with lock:
            if len(jobs) >= 50:
                old = next((k for k, (j, _) in jobs.items() if j["status"] != "running"), None)
                if not old:
                    raise ValueError("运行队列已满")
                del jobs[old]
            jobs[jid] = job, started

        def worker():
            try:
                code, result = _run_job(data, cfg, get_snapshot)
                result = redact_sensitive(result)
            except Exception as exc:
                code, result = 1, dict(ok=False, error=str(exc) if isinstance(exc, ValueError) else "任务运行失败")
            with lock:
                job.update(status="error" if code else "done", elapsed_seconds=round(time.monotonic()-started, 3),
                           result=result)
        threading.Thread(target=worker, daemon=True).start()
        return dict(ok=True, job_id=jid)

    def save(patch):
        raw = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        write_private_json(path, _deep_merge(raw, _settings(patch)))

    def post(route, data):
        cfg = load_config(path)
        if route == "/api/app/run":
            return start(data, cfg)
        if route == "/api/app/models/refresh":
            return discover_catalog(cfg=cfg, refresh=True, include_hidden=True, probe_cli=True, probe_api=True)
        if route == "/api/app/config":
            with lock:
                save(data["config"] if set(data) == {"config"} else data)
            return dict(ok=True, config=redact_sensitive(load_config(path)))
        if route == "/api/app/secrets":
            action, provider = data.get("action"), data.get("provider")
            if provider not in KNOWN_PROVIDERS:
                raise ValueError("未知提供商")
            if action == "test":
                if data.get("api_key") is not None and not isinstance(data["api_key"], str):
                    raise ValueError("无效凭据")
                return test_provider_connection(provider, cfg=cfg, api_key_override=data.get("api_key"),
                                                base_url_override=data.get("base_url"))
            with lock:
                if action == "delete":
                    delete_api_key(provider)
                elif action == "set":
                    options = {k: data[k] for k in ("base_url", "default_model") if data.get(k)}
                    secret = data.get("api_key")
                    if not isinstance(secret, str) or any(secret.strip() in str(v) for v in options.values()):
                        raise ValueError("凭据不得出现在连接参数中")
                    patch = _settings({"api": {provider: options}})
                    set_api_key(provider, secret)
                    if options:
                        save(patch)
                else:
                    raise ValueError("未知凭据操作")
            return dict(ok=True, providers=list_provider_statuses(load_config(path)))
        return None

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def send(self, value, code=200, *, html=False):
            body = (value if html else json.dumps(value, ensure_ascii=False)).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ("text/html" if html else "application/json") + "; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'"
                             "; style-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none';")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def permitted(self, token=False):
            if len(self.headers.get_all("Host", [])) != 1 or not _is_loopback_host(self.headers.get("Host")):
                return False
            if self.headers.get("Sec-Fetch-Site", "").lower() == "cross-site":
                return False
            if token:
                supplied = self.headers.get("X-Triplus-Token", "")
                return supplied.isascii() and secrets.compare_digest(supplied, session_token)
            return True

        def do_GET(self):
            route = self.path.split("?", 1)[0]
            if not self.permitted(route.startswith("/api/app/")):
                return self.send({"error": "Forbidden"}, 403)
            if route == "/api/quota":
                return self.send(get_snapshot())
            if route in ("/", "/index.html"):
                return self.send(render_html(last_snap or get_snapshot(), mode="standalone",
                                             live_api_url="/api/quota"), html=True)
            if route == "/app":
                return self.send(render_app_html(session_token=session_token), html=True)
            if route == "/api/app/bootstrap":
                cfg = load_config(path)
                snap = get_snapshot()
                log = resolve_telemetry_path(cfg)
                return self.send(dict(quota=snap, providers=snap.get("api_providers") or list_provider_statuses(cfg), storage=storage_backend(),
                    cli=dict(agy=bool(find_agy_binary(cfg)), codex=bool(find_codex_binary(cfg))),
                    catalog=discover_catalog(cfg=cfg, refresh=False, probe_api=False),
                    config=redact_sensitive(cfg), stats=snap.get("stats_summary"),
                    recent_runs=redact_sensitive(load_runs(log, limit=30)) if log else []))
            if route.startswith("/api/app/jobs/"):
                with lock:
                    job, started = jobs.get(route.removeprefix("/api/app/jobs/"), (None, None))
                    if job:
                        job = job.copy()
                        if job["status"] == "running":
                            job["elapsed_seconds"] = round(time.monotonic()-started, 3)
                if job:
                    return self.send(job)
            self.send({"error": "Not Found"}, 404)

        def do_POST(self):
            if (not self.permitted(True) or len(self.headers.get_all("Origin", [])) != 1
                    or not _is_origin(self.headers.get("Origin"))):
                return self.send({"error": "Forbidden"}, 403)
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 <= size <= 2**20:
                    return self.send({"error": "请求过大"}, 413)
                data = json.loads(self.rfile.read(size) or b"{}")
                if not isinstance(data, dict):
                    raise ValueError("请求必须是 JSON 对象")
                value = post(self.path.split("?", 1)[0], data)
            except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
                return self.send(dict(ok=False, error="请求无效，请检查字段、地址、模型和沙箱设置"), 400)
            except (OSError, subprocess.SubprocessError):
                return self.send(dict(ok=False, error="本地存储或命令调用失败"), 500)
            if value is None:
                return self.send(dict(error="Not Found"), 404)
            self.send(value)

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.triplus_token = session_token
    return server


def _serve(server, suffix, open_browser, print_url):
    port = server.server_address[1]
    url = f"http://127.0.0.1:{port}/{suffix}"
    if print_url:
        print(json.dumps(dict(ok=True, url=url, port=port)), flush=True)
    else:
        print(f"Triplus 已启动（仅本机回环访问） {url}\n按 Ctrl+C 停止。", flush=True)
    if open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def serve_dashboard(*, port: int = 8765, open_browser: bool = True) -> int:
    return _serve(create_dashboard_server(port=port), "", open_browser, False)


def serve_app(*, port: int = 8765, open_browser: bool = True, print_url: bool = False, config_path=None) -> int:
    return _serve(create_dashboard_server(port=port, config_path=config_path), "app", open_browser, print_url)
