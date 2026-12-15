"""Cross-platform loopback-only live-refresh Web Dashboard (`triplus dashboard`).

Security controls:
- Strictly binds to `127.0.0.1` only (never exposes quota data to LAN).
- Validates HTTP `Host` header against `127.0.0.1` / `localhost` (mitigates DNS rebinding).
- Emits strict CSP, `X-Content-Type-Options: nosniff`, `Cache-Control: no-store`.
"""

from __future__ import annotations

import json
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

from .config import load_config
from .quota import collect_snapshot, render_html


def _is_loopback_host(host_header: str | None) -> bool:
    if not host_header:
        return True
    host_only = host_header.split(":", 1)[0].strip().lower()
    return host_only in ("127.0.0.1", "localhost", "[::1]")


def create_dashboard_server(
    *,
    port: int = 8765,
    snapshot_fn: Callable[[], dict[str, Any]] | None = None,
) -> ThreadingHTTPServer:
    cfg = load_config()
    fetcher = snapshot_fn or (lambda: collect_snapshot(cfg=cfg))
    cache_lock = threading.Lock()
    last_snap: dict[str, Any] | None = None

    def get_snapshot() -> dict[str, Any]:
        nonlocal last_snap
        snap = fetcher()
        with cache_lock:
            last_snap = snap
        return snap

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_security_headers(self, content_type: str) -> None:
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; script-src 'unsafe-inline' https://www.gstatic.com/antigravity/web/dev/tailwindcss.min.js; "
                "style-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:;",
            )

        def do_GET(self) -> None:  # noqa: N802
            if not _is_loopback_host(self.headers.get("Host")):
                self.send_response(HTTPStatus.FORBIDDEN)
                self._send_security_headers("text/plain; charset=utf-8")
                self.end_headers()
                self.wfile.write(b"Forbidden Host")
                return

            path = self.path.split("?", 1)[0]
            if path == "/api/quota":
                snap = get_snapshot()
                body = json.dumps(snap, ensure_ascii=False).encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self._send_security_headers("application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if path in ("/", "/index.html"):
                with cache_lock:
                    snap = last_snap
                if snap is None:
                    snap = get_snapshot()
                body = render_html(snap, mode="standalone", live_api_url="/api/quota").encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self._send_security_headers("text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            self.send_response(HTTPStatus.NOT_FOUND)
            self._send_security_headers("text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"Not Found")

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def serve_dashboard(*, port: int = 8765, open_browser: bool = True) -> int:
    server = create_dashboard_server(port=port)
    actual_port = server.server_address[1]
    url = f"http://127.0.0.1:{actual_port}/"
    print(f"Triplus Live Dashboard 已启动（仅本机回环访问）：{url}")
    print("按 Ctrl+C 停止。")
    if open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
