"""Offline contracts for the universal catalog, credential stores and Studio."""
import copy
import datetime as dt
import http.client
import io
import json
import os
from pathlib import Path
from contextlib import closing
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
from http.server import ThreadingHTTPServer
from unittest.mock import MagicMock, patch

from triplus import catalog, cli, codex, config, opus, providers, quota, routing, secrets, web
from triplus.security import redact_sensitive
from triplus.stats import load_runs, normalize_usage

KEY = "test-credential-9235"


class Isolated(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.state = self.root / "state"
        self.work = self.root / "work"
        self.state.mkdir()
        self.work.mkdir()
        self.cfg = copy.deepcopy(config.DEFAULT_CONFIG)
        self.log = self.state / "runs.jsonl"
        self.cache = self.state / "models-cache.json"
        self.store = self.state / "credentials.json"
        self.path = self.state / "config.json"
        env = patch.dict(os.environ, TRIPLUS_STATE_DIR=str(self.state), TRIPLUS_CONFIG=str(self.path),
                         TRIPLUS_MODELS_CACHE_FILE=str(self.cache), TRIPLUS_QUOTA_CACHE_FILE="",
                         TRIPLUS_WIDGET_CACHE_FILE="", TRIPLUS_SECRETS_FILE=str(self.store))
        env.start()
        self.addCleanup(env.stop)
        for var in secrets.PROVIDER_ENV_VARS.values():
            os.environ.pop(var, None)

    def private(self, path):
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)


class Credentials(Isolated):
    def test_file_precedence_and_isolation(self):
        secrets.set_api_key("gemini", KEY)
        self.private(self.store)
        self.assertEqual(secrets.get_api_key("gemini"), (KEY, "file"))
        os.environ["GEMINI_API_KEY"] = "  override "
        self.assertEqual(secrets.get_api_key("gemini"), ("override", "env"))
        os.environ["GEMINI_API_KEY"] = " "
        self.assertNotIn(KEY, json.dumps(secrets.list_provider_statuses()))
        secrets.delete_api_key("gemini")
        self.assertEqual(secrets.get_api_key("gemini"), (None, "none"))
        with patch.dict(os.environ, TRIPLUS_SECRETS_FILE=""), patch("subprocess.run") as run:
            self.assertEqual(secrets.get_api_key("gemini"), (None, "none"))
            run.assert_not_called()
        with self.assertRaises(ValueError):
            secrets.get_api_key("bogus")

    def test_never_use_config_or_telemetry_as_storage(self):
        for path in (self.path, self.log):
            with patch.dict(os.environ, TRIPLUS_SECRETS_FILE=str(path)), self.assertRaises(ValueError):
                secrets.set_api_key("openai", KEY)
            self.assertFalse(path.exists())

    def test_mask(self):
        self.assertIsNone(secrets.mask_secret(""))
        self.assertEqual(secrets.mask_secret("12345678"), "••••••••")
        self.assertEqual(secrets.mask_secret(KEY), "test••••9235")

    def test_keychain_hex_stdin(self):
        os.environ.pop("TRIPLUS_SECRETS_FILE")
        with patch.object(sys, "platform", "darwin"), patch("subprocess.run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, KEY+"\n", "")
            secrets.set_api_key("anthropic", KEY)
            self.assertEqual(run.call_args.args[0], ["/usr/bin/security", "-i"])
            self.assertIn("-X "+KEY.encode().hex()+"\n", run.call_args.kwargs["input"])
            self.assertEqual(secrets.get_api_key("anthropic"), (KEY, "keychain"))
            secrets.delete_api_key("anthropic")
            self.assertIn("delete-generic-password", run.call_args.args[0])

    def test_dpapi_stdin(self):
        os.environ.pop("TRIPLUS_SECRETS_FILE")
        with patch.object(sys, "platform", "win32"), patch("subprocess.run") as run:
            run.side_effect = [subprocess.CompletedProcess([], 0, value, "") for value in ("cipher", KEY)]
            secrets.set_api_key("openai", KEY)
            self.assertNotIn(KEY, (self.state / "credentials.dpapi.json").read_text(encoding="utf-8"))
            self.assertEqual(secrets.get_api_key("openai"), (KEY, "dpapi"))
            self.assertEqual([c.kwargs["input"] for c in run.call_args_list], [KEY, "cipher"])
            for c in run.call_args_list:
                self.assertNotIn(KEY, str(c.args))
            self.assertIn("ZeroFreeBSTR", run.call_args.args[0][-1])

    def test_auth_cli_stdin(self):
        with patch("sys.stdin", io.StringIO(KEY+"\n")), patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(cli.main(["auth", "set", "openai", "--stdin"]), 0)
            self.assertEqual(cli.main(["auth", "status"]), 0)
            self.assertNotIn(KEY, out.getvalue())
            self.assertEqual(cli.main(["auth", "delete", "openai"]), 0)


class Discovery(Isolated):
    def test_ansi_enterprise_and_byok(self):
        rows = catalog.parse_agy_models("\x1b[?25lLoading\r\x1b[2Kgemini-4-argon-high  Argon\x1b[0m\n"
                                        "claude-opus-extra  Opus\ngemini-api://foo  BYOK")
        self.assertEqual([m["family_group"] for m in rows], ["gemini", "claude", "gemini"])
        self.assertEqual(rows[0]["label"], "Argon")
        for short in ("argon", "3.8-flash", "3.7-flash", "3.6-flash", "3.1-pro"):
            family, effort, mid = opus.resolve_gemini_model(model=short, effort="high", task_type="code", cfg=self.cfg)
            self.assertEqual(mid, family+"-high")

    def test_offline_baseline(self):
        data = catalog.discover_catalog(probe_cli=False, probe_api=False)
        self.assertEqual(len(data["codex"]), 11)
        self.assertEqual({r["id"] for r in data["codex"] if r["hidden"]}, catalog.HIDDEN)
        self.assertIn("gemini-3-8-flash-low", catalog.format_catalog(data))
        self.assertNotIn("gpt-reserve", catalog.format_catalog(data, include_hidden=False))

    def test_live_codex_stdio_pages(self):
        script = self.root / "rpc.py"
        script.write_text('''import json, sys
sys.stderr.write("x"*98000+"\\n")
for line in sys.stdin:
    msg = json.loads(line)
    if "id" not in msg: continue
    result = {}
    if msg["method"] != "initialize":
        assert msg["method"] == "model/list" and msg["params"]["includeHidden"] is True
        more = "cursor" not in msg["params"]
        result = dict(data=[dict(id="gpt-reserve" if more else "codex-auto-review", hidden=True,
             displayName="Live", inputModalities=["text","image"],
             supportedReasoningEfforts=[dict(reasoningEffort="high")])], nextCursor="second" if more else None)
    print(json.dumps(dict(id=msg["id"],result=result)),flush=True)
''', encoding="utf-8")
        popen = subprocess.Popen
        with patch("subprocess.Popen", lambda args, **kw: popen([sys.executable, str(script)], **kw)):
            rows = catalog._probe_codex("fake")
        self.assertEqual({r["id"] for r in rows}, catalog.HIDDEN)
        self.assertTrue(all(r["hidden"] and r["label"] == "Live" and r["efforts"] == ["high"]
                            and r["modalities"] == ["text", "image"] for r in rows))

    def test_filtered_cli_uses_only_selected_source_and_cache(self):
        with patch.object(catalog, "find_agy_binary") as agy, patch.object(catalog, "get_api_key") as key, \
                patch.object(catalog, "find_codex_binary", return_value="codex"), \
                patch.object(catalog, "_probe_codex", return_value=[]) as live:
            for cached in (False, True):
                with patch("sys.stdout", new_callable=io.StringIO) as out:
                    cli.main(["models", "--source", "codex", "--json"])
                    data = json.loads(out.getvalue())
                    self.assertNotIn("agy", data)
                    self.assertEqual(data["from_cache"], cached)
            agy.assert_not_called()
            key.assert_not_called()
            live.assert_called_once()

    def test_new_agy_models_resolve_from_cache(self):
        config.write_private_json(self.cache, {"agy": [{"id": "claude-future"}, {"id": "gemini-future"}]})
        self.assertEqual(opus.resolve_claude_model(model="claude-future", effort=None,
            rcfg=self.cfg["reviewer"])[2], "claude-future")
        self.assertEqual(opus.resolve_gemini_model(model="gemini-future", effort="high",
            task_type="general", cfg=self.cfg)[2], "gemini-future")

    def test_api_merge_cache_ttl(self):
        os.environ["OPENAI_API_KEY"] = KEY
        with patch.object(catalog, "list_provider_models", return_value=(True, [{"id": "gpt-new"}], "")) as probe:
            def discover():
                return catalog.discover_catalog(cfg=self.cfg, probe_cli=False)
            self.assertIn("gpt-new", catalog.format_catalog(discover()))
            self.assertTrue(discover()["from_cache"])
            self.assertEqual(probe.call_count, 1)
            self.assertNotIn(KEY, self.cache.read_text(encoding="utf-8"))
            self.private(self.cache)
            self.cfg["models_cache_ttl_seconds"] = 0
            discover()
            self.assertEqual(probe.call_count, 2)
            self.assertIn("gpt-new", catalog.format_catalog(catalog.discover_catalog(probe_cli=False, probe_api=False)))
        os.environ.pop("OPENAI_API_KEY")
        self.assertFalse(catalog.discover_catalog(probe_cli=False)["api"])


class Clients(Isolated):
    def setUp(self):
        super().setUp()
        opener = patch("urllib.request.OpenerDirector.open")
        self.http = opener.start()
        self.addCleanup(opener.stop)

    def request(self, n=0):
        req = self.http.call_args_list[n].args[0]
        self.assertNotIn(KEY, req.full_url)
        return req.full_url, {k.lower(): v for k, v in req.header_items()}, json.loads(req.data or b"{}")

    def test_https_and_loopback(self):
        for url in ("http://evil.com", "http://localhost.evil.com", "https://user@server",
                    "https://host/?key=test", "https://", "file:///tmp/file", "http://localhost:99999"):
            with self.assertRaises(ValueError):
                providers.validate_api_base_url(url)
        for host in ("127.0.0.1", "localhost", "[::1]"):
            url = "http://"+host+":11434/v1"
            self.assertEqual(providers.validate_api_base_url(url+"/"), url)

    def test_gemini_schema_and_image(self):
        image = self.root / "image.png"
        image.write_bytes(b"png")
        self.http.return_value = io.BytesIO(b'{"candidates":[{"content":{"parts":[{"text":"{}"}]}}],"usageMetadata":{"promptTokenCount":9}}')
        schema = {"items": [{"additionalProperties": False}]}
        rc, out = providers.call_gemini_api(prompt="p", api_key=KEY, model="models/gemini-2.5-flash",
                                           system_instruction="s", json_schema=schema, images=[image])
        self.assertEqual(rc, 0, out)
        url, headers, body = self.request()
        self.assertTrue(url.endswith("/v1beta/models/gemini-2.5-flash:generateContent"))
        self.assertEqual(headers["x-goog-api-key"], KEY)
        self.assertNotIn("additionalProperties", str(body))
        self.assertIn("additionalProperties", str(schema))
        self.assertIn("inlineData", str(body))
        self.assertEqual(out["usage"]["input_tokens"], 9)
        self.assertEqual(out["structured_output"], {})

    def test_anthropic_fenced_response_and_cache(self):
        data = dict(content=[dict(type="text", text='```json\n{"verdict":"approved"}\n```')],
                    usage=dict(input_tokens=6, cache_read_input_tokens=3))
        self.http.return_value = io.BytesIO(json.dumps(data).encode())
        rc, out = providers.call_anthropic_api(prompt="a", model="claude", api_key=KEY, json_schema=opus.REVIEW_SCHEMA)
        self.assertEqual(rc, 0, out)
        self.assertEqual(out["structured_output"]["verdict"], "approved")
        url, headers, body = self.request()
        self.assertTrue(url.endswith("/v1/messages"))
        self.assertEqual(headers["x-api-key"], KEY)
        self.assertIn("verdict", body["system"])
        self.assertEqual(out["usage"]["cached_tokens"], 3)
        self.assertEqual(normalize_usage(redact_sensitive(data)["usage"])["cached_tokens"], 3)

    def test_openai_reasoning_retry(self):
        self.http.side_effect = [urllib.error.HTTPError("https://api.openai.com", 400, "bad", {},
                                                       io.BytesIO(b"unsupported reasoning_effort")),
                                 io.BytesIO(b'{"choices":[{"message":{"content":"ok"}}]}')]
        rc, out = providers.call_openai_api(prompt="x", model="gpt-5", api_key=KEY, effort="high",
                                           base_url="https://api.openai.com")
        self.assertEqual(rc, 0, out)
        url, headers, body = self.request()
        self.assertEqual(headers["authorization"], "Bearer "+KEY)
        self.assertEqual(url, "https://api.openai.com/v1/chat/completions")
        self.assertIn("reasoning_effort", body)
        self.assertNotIn("reasoning_effort", self.request(1)[2])

    def test_error_never_echoes_key(self):
        self.http.side_effect = urllib.error.HTTPError("https://host", 401, "bad", {}, io.BytesIO(KEY.encode()))
        rc, out = providers.call_openai_api(prompt="x", model="gpt-5", api_key=KEY)
        self.assertEqual(rc, 1)
        self.assertNotIn(KEY, str(out))
        self.assertEqual(self.http.call_count, 1)

    def test_no_auth_redirects(self):
        self.assertIsNone(providers._NoRedirect().redirect_request(None, None, 302, "", {}, "http://elsewhere"))

    def test_multimodal_and_schema(self):
        image = self.root / "in.png"
        image.write_bytes(b"123")
        self.http.return_value = io.BytesIO(b'{"choices":[{"message":{"content":"{}"}}]}')
        rc, out = providers.call_openai_api(prompt="p", model="compatible", api_key=KEY, images=[image],
                                           json_schema={"type": "object"})
        self.assertEqual(rc, 0, out)
        body = self.request()[2]
        self.assertEqual(body["response_format"]["type"], "json_object")
        self.assertEqual(body["messages"][-1]["content"][1]["image_url"]["url"], "data:image/png;base64,MTIz")

    def test_unauthenticated_local_listing(self):
        self.http.return_value = io.BytesIO(b'{"data":[{"id":"llama:latest"}]}')
        result = providers.test_provider_connection("custom_openai", base_url_override="http://localhost:11434/v1")
        self.assertEqual(result["sample_models"], ["llama:latest"])
        self.assertNotIn("authorization", self.request()[1])


class Execution(Isolated):
    def test_gemini_auto_lock(self):
        os.environ["GEMINI_API_KEY"] = KEY
        def respond(**kw):
            self.assertNotIn("print(1)", kw["prompt"])
            return 0, dict(ok=True, response="{{TRIPLUS_LOCKED_BLOCK_001}}\n", usage={"totalTokenCount": 42})
        with patch.object(opus, "call_gemini_api", side_effect=respond):
            block = "```py\nprint(1)\n```"
            rc, out = opus.run_gemini_task(prompt=block, lock_blocks=True, agy_bin="", gemini_bin="")
            self.assertEqual(rc, 0, out)
            self.assertEqual(out["response"], block)
            self.assertTrue(out["locked_blocks"]["integrity_ok"])
            self.assertEqual(load_runs(self.log)[0]["usage"]["total_tokens"], 42)

    def test_agy_child_environment_and_key_guard(self):
        secrets.set_api_key("gemini", KEY)
        proc = subprocess.CompletedProcess([], 0, '{"status":"SUCCESS","response":"ok"}', "")
        with patch("subprocess.run", return_value=proc) as run:
            self.assertEqual(opus.run_gemini_task(prompt="hello", backend="agy", agy_bin="agy")[0], 0)
            self.assertEqual(run.call_args.kwargs["env"]["GEMINI_API_KEY"], KEY)
            self.assertNotIn(KEY, str(run.call_args.args))
            self.assertEqual(opus.run_gemini_task(prompt=KEY, backend="agy", agy_bin="agy")[0], 2)
            self.assertEqual(run.call_count, 1)

    def test_gemini_exhausted_fallback_and_explicit_cli_preference(self):
        os.environ["GEMINI_API_KEY"] = KEY
        raw = dict(exit_code=1, parsed_outer={"error": "429"}, stderr_tail=[], duration_seconds=0, warnings=[])
        with patch.object(opus, "invoke_agy", return_value=(0, raw)), patch.object(opus, "call_gemini_api",
                return_value=(0, dict(ok=True, response="ok"))) as call:
            for mode, expected in (("auto", 0), ("cli", 1)):
                self.cfg["api"]["prefer_mode"] = mode
                rc, out = opus.run_gemini_task(prompt="p", agy_bin="agy", gemini_bin="", cfg=self.cfg)
                self.assertEqual(rc, expected, out)
            call.assert_called_once()

    def test_review_schema_and_verdict(self):
        os.environ["ANTHROPIC_API_KEY"] = KEY
        with patch.object(opus, "call_anthropic_api") as call:
            for verdict, expected in (("revise", 0), ("invalid", 1)):
                call.return_value = 0, dict(ok=True, structured_output=dict(verdict=verdict))
                rc, out = opus.run_opus_review(prompt="x", agy_bin="")
                self.assertEqual(rc, expected, out)
                self.assertEqual(call.call_args.kwargs["json_schema"], opus.REVIEW_SCHEMA)
                self.assertEqual(out["backend"], "api")
        self.assertNotIn(KEY, self.log.read_text(encoding="utf-8"))

    def test_review_auth_failure_fallback(self):
        os.environ["ANTHROPIC_API_KEY"] = KEY
        raw = dict(exit_code=1, parsed_outer={"error": "401 unauthorized"}, stderr_tail=[])
        with patch.object(opus, "invoke_agy", return_value=(0, raw)), patch.object(opus, "call_anthropic_api",
                return_value=(0, dict(ok=True, structured_output={"verdict": "approved"}))):
            rc, out = opus.run_opus_review(prompt="p", agy_bin="agy")
        self.assertEqual((rc, out["backend"]), (0, "api"))

    def test_codex_cli_allowlist_and_oss(self):
        kwargs = dict(prompt="x", workdir=self.work, cfg=self.cfg, codex_bin="codex", backend="cli")
        secrets.set_api_key("openai", KEY)
        config.write_private_json(self.cache, dict(codex=[dict(id="gpt-discovered")]))
        with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, "", "")) as run, \
                patch.object(codex, "git_summary", return_value=None):
            for mid in (*catalog.HIDDEN, "gpt-discovered"):
                rc, out = codex.run_codex_task(model=mid, **kwargs)
                self.assertEqual(rc, 0, out)
                self.assertNotIn(KEY, str(run.call_args.args))
                self.assertEqual(run.call_args.kwargs["env"]["OPENAI_API_KEY"], KEY)
            self.assertEqual(codex.run_codex_task(model="gpt-9.9-unknown", **kwargs)[0], 2)
            self.assertEqual(codex.run_codex_task(model="llama:8b", oss_provider="ollama", **kwargs)[0], 0)
            self.assertIn("--oss", run.call_args.args[0])
            self.cfg["executor"]["allowed_models"] = {"restricted": ["medium"]}
            self.assertEqual(codex.run_codex_task(model="gpt-discovered", **kwargs)[0], 2)
            self.assertEqual(codex.run_codex_task(model="llama:8b", oss_provider="ollama", **kwargs)[0], 2)

    def test_codex_api_fallback(self):
        os.environ["OPENAI_API_KEY"] = KEY
        with patch.object(codex, "call_openai_api", return_value=(0, dict(ok=True, response="ok"))) as call:
            rc, out = codex.run_codex_task(prompt="x", model="gpt-6.1-sol", workdir=self.work, codex_bin="")
            self.assertEqual(rc, 0, out)
            self.assertEqual(call.call_args.kwargs["model"], self.cfg["api"]["openai"]["default_model"])
            self.assertEqual(out["file_changes"], dict(added=[], modified=[], deleted=[]))
            self.assertEqual(load_runs(self.log)[0]["mode"], "api")
            self.assertNotIn(KEY, self.log.read_text(encoding="utf-8"))

    def test_custom_loopback_without_key(self):
        self.cfg["api"]["custom_openai"].update(base_url="http://127.0.0.1:11434/v1", default_model="llama:8b")
        with patch.object(codex, "call_openai_api", return_value=(0, dict(ok=True, response="ok"))) as call:
            rc, out = codex.run_codex_task(prompt="x", model="llama:8b", workdir=self.work,
                                           cfg=self.cfg, backend="api")
            self.assertEqual(rc, 0, out)
            self.assertEqual(call.call_args.kwargs["provider_name"], "custom_openai")
            self.assertEqual(call.call_args.kwargs["api_key"], "")

    def test_api_preferred_and_budget_exhaustion(self):
        os.environ["OPENAI_API_KEY"] = KEY
        self.cfg["api"]["prefer_mode"] = "api"
        self.cfg["api"]["openai"]["five_hour_token_budget"] = 10
        self.log.write_text(json.dumps(dict(ts=dt.datetime.now(dt.timezone.utc).isoformat(),
            backend="api", role="codex-executor", usage={"total_tokens": 11})), encoding="utf-8")
        with patch.object(quota, "fetch_codex_quota", return_value={"ok": True, "codex": {"plan_type": "plus"}}):
            snap = quota.collect_snapshot(cfg=self.cfg, agy_bin="", codex_bin="codex")
        self.assertFalse(snap["codex"]["codex"]["ordinary_usage_allowed"])
        self.assertEqual(snap["codex"]["codex"]["plan_type"], "api")
        rec = routing.evaluate_route(quota_snapshot=snap, cfg=self.cfg)["recommendations"]["codex"]
        self.assertEqual(rec["status"], "paused")
        self.assertIsNone(rec["model"])

    def test_rolling_budget_and_routes(self):
        now = dt.datetime.now(dt.timezone.utc)
        for p in ("openai", "gemini", "anthropic"):
            secrets.set_api_key(p, KEY)
            self.cfg["api"][p].update(five_hour_token_budget=100, weekly_token_budget=200)
        with self.log.open("w", encoding="utf-8") as stream:
            for role in ("gemini-worker", "opus-reviewer", "codex-executor"):
                for age, backend in ((2, "api"), (6, "api"), (170, "api"), (1, "cli")):
                    print(json.dumps(dict(ts=(now-dt.timedelta(hours=age)).isoformat(), role=role,
                                          backend=backend, usage=dict(total_tokens=30))), file=stream)
        snap = quota.collect_snapshot(cfg=self.cfg, agy_bin="", codex_bin="", gemini_bin="")
        self.assertNotIn(KEY, str(snap))
        for group, family in (("antigravity", "gemini"), ("antigravity", "claude"), ("codex", "codex")):
            bucket = snap[group][family]
            self.assertEqual(snap[group]["source"], "api_budget")
            self.assertEqual(bucket["five_hour"]["used_tokens"], 30)
            self.assertEqual(bucket["weekly"]["used_tokens"], 60)
            self.assertEqual(bucket["weekly"]["remaining_pct"], 70)
            self.assertTrue(bucket["five_hour"]["reset_iso"])
        recs = routing.evaluate_route(quota_snapshot=snap, cfg=self.cfg)["recommendations"]
        self.assertTrue(all(r["backend"] == "api" for r in recs.values()))
        self.assertEqual(recs["codex"]["model"], self.cfg["api"]["openai"]["default_model"])


class Studio(Isolated):
    def setUp(self):
        super().setUp()
        def unbound(address, handler):
            self.assertEqual(address, ("127.0.0.1", 0))
            return ThreadingHTTPServer(address, handler, bind_and_activate=False)
        with patch.object(web, "ThreadingHTTPServer", unbound):
            self.server = web.create_dashboard_server(port=0, snapshot_fn=lambda: {"stats_summary": {}})
        self.addCleanup(self.server.server_close)
        self.headers = {"Origin": "http://127.0.0.1:8765", "X-Triplus-Token": self.server.triplus_token}

    def request(self, route, data=None, headers=None):
        with self.connection() as conn:
            conn.request("POST" if data is not None else "GET", route,
                         json.dumps(data) if data is not None else None,
                         self.headers if headers is None else headers)
            resp = conn.getresponse()
            raw = resp.read().decode()
            self.csp = resp.getheader("Content-Security-Policy")
            return resp.status, raw if resp.getheader("Content-Type").startswith("text") else json.loads(raw)

    def connection(self):
        conn = http.client.HTTPConnection("127.0.0.1", 8765, timeout=3)
        client, server = socket.socketpair()
        client.settimeout(3)
        self.server.process_request(server, ("127.0.0.1", 8765))
        conn.sock = client
        return closing(conn)

    def test_app_csp_and_bootstrap(self):
        status, html = self.request("/app", headers={})
        self.assertEqual(status, 200)
        self.assertIn(self.server.triplus_token, html)
        self.assertIn("Triplus Studio", html)
        self.assertIn("connect-src 'self'", self.csp)
        self.assertNotIn("https:", self.csp)
        self.assertNotIn("<script src", html)
        self.assertEqual(self.request("/app", headers={"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertEqual(self.request("/api/app/bootstrap", headers={})[0], 403)
        with patch.object(web, "discover_catalog", return_value={}) as probe:
            status, data = self.request("/api/app/bootstrap")
            self.assertEqual(status, 200)
            self.assertIn("recent_runs", data)
            self.assertFalse(probe.call_args.kwargs["probe_api"])
            self.assertEqual(data["config"]["api"]["gemini"]["five_hour_token_budget"], 100000)

    def test_same_origin_dashboard_has_no_external_script(self):
        status, html = self.request("/", headers={})
        self.assertEqual(status, 200)
        self.assertNotIn("<script src", html)
        self.assertNotIn("https:", self.csp)
        self.assertNotIn(self.server.triplus_token, html)

    def test_test_and_refresh(self):
        with patch.object(web, "test_provider_connection", return_value={"ok": True}) as test:
            status, result = self.request("/api/app/secrets", dict(action="test", provider="openai", api_key=KEY))
            self.assertEqual(status, 200)
            self.assertEqual(test.call_args.kwargs["api_key_override"], KEY)
            self.assertFalse(self.store.exists())
        with patch.object(web, "discover_catalog", return_value={"api": []}) as discover:
            self.assertEqual(self.request("/api/app/models/refresh", {})[0], 200)
            self.assertTrue(all(discover.call_args.kwargs[k] for k in
                                ("refresh", "include_hidden", "probe_cli", "probe_api")))

    def test_post_guards(self):
        for bad in ({"Origin": "https://localhost.evil"}, {"Origin": "null"}, {"Host": "evil.com"},
                    {"Origin": "http://127.0.0.1:foo"}, {"X-Triplus-Token": "wrong"}):
            self.assertEqual(self.request("/api/app/config", {}, self.headers | bad)[0], 403)
        for name in self.headers:
            headers = self.headers.copy()
            headers.pop(name)
            self.assertEqual(self.request("/api/app/run", {"kind": "route"}, headers)[0], 403)
        self.assertFalse(self.path.exists())

    def test_secret_and_config(self):
        route = "/api/app/secrets"
        status, result = self.request(route, dict(action="set", provider="gemini", api_key=KEY,
                                                   base_url="https://example.org", default_model="gemini-demo"))
        self.assertEqual(status, 200)
        self.assertNotIn(KEY, json.dumps(result))
        self.private(self.path)
        self.assertNotIn(KEY, self.path.read_text(encoding="utf-8"))
        self.assertEqual(secrets.get_api_key("gemini")[0], KEY)
        self.assertEqual(self.request("/api/app/config", {"api": {"prefer_mode": "api"},
            "gemini": {"cli_fallback": {"enabled": False}}})[0], 200)
        self.assertEqual(config.load_config()["api"]["gemini"]["default_model"], "gemini-demo")
        self.assertEqual(self.request(route, dict(action="delete", provider="gemini"))[0], 200)
        self.assertIsNone(secrets.get_api_key("gemini")[0])

    def test_reject_policy_and_secret_in_config(self):
        for patch_data in ({"binaries": {"agy": "evil"}}, {"executor": {"forbidden_paths": []}},
                           {"api": {"openai": {"api_key": KEY}}}, {"quota": {"token": KEY}},
                           {"api": {"custom_openai": {"base_url": "http://evil.com"}}}):
            self.assertEqual(self.request("/api/app/config", patch_data)[0], 400)
        self.assertFalse(self.path.exists())

    def test_async_run(self):
        self.assertEqual(self.request("/api/app/run", dict(kind="codex", prompt="x", sandbox="danger-full-access"))[0], 400)
        gate = threading.Event()
        def wait(**kwargs):
            gate.wait(timeout=2)
            return 0, dict(ok=True, thread_id="id-123", last_message="done")
        with patch.object(web, "run_codex_task", side_effect=wait):
            status, data = self.request("/api/app/run", dict(kind="codex", prompt="x", workdir=str(self.work)))
            self.assertEqual(status, 200)
            route = "/api/app/jobs/"+data["job_id"]
            self.assertEqual(self.request(route, headers={})[0], 403)
            self.assertEqual(self.request(route)[1]["status"], "running")
            gate.set()
            for _ in range(80):
                job = self.request(route)[1]
                if job["status"] != "running":
                    break
                time.sleep(.01)
            self.assertEqual(job["status"], "done")
            self.assertEqual(job["result"]["thread_id"], "id-123")

    def test_print_url(self):
        server = MagicMock(server_address=("127.0.0.1", 41323))
        with patch.object(web, "create_dashboard_server", return_value=server), \
                patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(cli.main(["app", "--headless", "--port", "0", "--print-url"]), 0)
            self.assertEqual(json.loads(out.getvalue()), dict(ok=True, port=41323, url="http://127.0.0.1:41323/app"))
            server.server_close.assert_called_once()

    def test_native_app_handoff_and_windows_tray_launcher(self):
        root = Path(__file__).resolve().parents[1]
        with patch.object(cli.sys, "platform", "darwin"), \
                patch.dict(os.environ, {"TRIPLUS_HUD_APP": str(root)}), \
                patch.object(cli.subprocess, "run") as run, \
                patch("sys.stdout", new_callable=io.StringIO):
            self.assertEqual(cli.main(["app"]), 0)
            run.assert_called_once_with(["open", "-n", str(root), "--args", "--open-app"], check=False)
        ps1 = (root / "windows/TriplusHUD/TriplusHUD.ps1").read_text(encoding="utf-8-sig")
        self.assertIn("function Open-Studio", ps1)
        self.assertIn("打开 Triplus 工作台…", ps1)
        self.assertIn("app --browser", ps1)
        swift = (root / "macos/TriplusHUD/TriplusHUD.swift").read_text(encoding="utf-8")
        self.assertIn("class StudioWindowController", swift)
        self.assertIn("--open-app", swift)
        self.assertIn("打开 Triplus 工作台…", swift)
        self.assertIn("slider.horizontal.3", swift)

    def test_ui_palettes_standalone_css_and_config_clear(self):
        from triplus.app_ui import render_app_html
        app_html = render_app_html(session_token="tok-ui")
        for palette_key in ("slate", "sage", "graphite", "plum", "triband"):
            self.assertIn(f"{palette_key}:", app_html)
        for control_id in ('id="uncertainty"', 'id="customModel"', 'id="images"', 'id="liveOnly"'):
            self.assertIn(control_id, app_html)
        self.assertIn("2*Math.PI*item.r", app_html)
        self.assertIn("ag.ok&&ag.claude", app_html)

        sample_snap = {
            "collected_at_local": "2026-12-30 17:00:00",
            "antigravity": {"ok": True},
            "codex": {"ok": True},
            "routing": {"warn_threshold_pct": 20, "critical_threshold_pct": 10},
        }
        for live_url in (None, "/api/quota"):
            dash_html = quota.render_html(sample_snap, mode="standalone", live_api_url=live_url)
            self.assertNotIn("tailwindcss.min.js", dash_html)
            self.assertIn("--background: #0f1115;", dash_html)
            self.assertIn(".sm\\:flex-row", dash_html)
            self.assertIn(".w-36", dash_html)

        self.assertEqual(
            self.request("/api/app/config", {"api": {"custom_openai": {
                "base_url": "http://127.0.0.1:11434/v1", "default_model": "llama3.2"}}})[0],
            200,
        )
        self.assertEqual(config.load_config()["api"]["custom_openai"]["base_url"], "http://127.0.0.1:11434/v1")
        self.assertEqual(
            self.request("/api/app/config", {"api": {"custom_openai": {
                "base_url": "", "default_model": ""}}})[0],
            200,
        )
        self.assertIsNone(config.load_config()["api"]["custom_openai"]["base_url"])
        self.assertIsNone(config.load_config()["api"]["custom_openai"]["default_model"])


if __name__ == "__main__":
    unittest.main()
