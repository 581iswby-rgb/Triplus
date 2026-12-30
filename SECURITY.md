# Security Policy

## Security Architecture & Guarantees

Triplus orchestrates local AI CLIs that can read and modify project workspaces. The following controls are enforced by default:

1. **Workspace Sandbox Enforcement**:
   - `triplus codex` explicitly passes `-s workspace-write` (and `-c sandbox_mode="workspace-write"` on `resume`), overriding any permissive global `danger-full-access` setting in `~/.codex/config.toml`.
   - Using `danger-full-access` is blocked unless the caller explicitly passes `--allow-danger-full-access`.
2. **Sensitive Directory Blocklist (Symlink-Resolved)**:
   - Both `--workdir` and `--add-dir` resolve symlinks via `Path.resolve()` and reject filesystem roots (`/`), `$HOME`, OS directories (`/etc`, `/System`, `/usr`, `/bin`, `/sbin`, `/Applications`, `/Library`, `/dev`, `/proc`, `/sys`), and credential/config directories (`~/.ssh`, `~/.gnupg`, `~/.aws`, `~/.kube`, `~/.codex`, `~/.gemini`, `~/.config/triplus`, `~/.config/gcloud`, `~/.docker`, `~/Library/Keychains`).
   - Additional forbidden paths can be appended in `~/.config/triplus/config.json` (`executor.forbidden_paths`).
3. **Model Allowlist & CLI Injection Defense**:
   - Windows work directories must be on a local drive. Device paths, UNC paths, short-name aliases, junctions, other reparse points, system folders and sensitive profile locations are rejected.
   - Triplus resolves recognized npm shims to local Node and JavaScript files. Codex receives prompts only on stdin. If an agy batch wrapper cannot be resolved, review stops before launch. Set `TRIPLUS_AGY_BIN` to a trusted native executable or use Antigravity swarm.
   - Codex CLI accepts the default 11 models and models discovered by the local app server. With the default list, `--oss` also accepts local model IDs. Set `executor.allow_discovered_models` to false or supply a restricted `executor.allowed_models` map to disable expansion. Direct API calls validate the model ID and have no local tool access.
   - Session identifiers (`--conversation`, `--resume`) are validated against `^[A-Za-z0-9][A-Za-z0-9._:-]{1,127}$` and separated with `--` where supported to prevent option/flag injection.
4. **Read-Only Reviewer Gate**:
   - `triplus opus` runs `agy` in `--mode plan` with strict JSON Schema output and temporary schema files created at mode `0600`.
   - `triplus gemini` fallback to standalone Gemini CLI (`--backend gemini-cli` or `auto` on `agy` quota exhaustion) sends prompts strictly over `stdin` (never argv), maps `--mode plan` to `--approval-mode plan` and `--mode auto` to `--approval-mode auto_edit` (blocking `yolo` without explicit `--allow-yolo`), resolves Windows npm `.cmd` shims to `[node.exe, entry.js]`, rejects cross-backend session resumption, and terminates timed-out process trees.
5. **Quota Privacy & XSS Defense**:
   - The subscription quota probes use `agy usage --json` and `codex app-server --stdio`. Triplus does not read `~/.codex/auth.json`. API budgets use local usage telemetry.
   - Account identifiers, emails, tokens, and secrets keys are recursively stripped before JSON, HTML, or telemetry output.
   - All dynamic fields rendered in HTML cards are escaped to prevent DOM XSS.
6. **Loopback Web Dashboard Isolation**:
   - `triplus dashboard` binds strictly to `127.0.0.1`, validates HTTP `Host` headers against loopback hosts (`127.0.0.1`, `localhost`, `[::1]`) to mitigate DNS rebinding, and emits `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, and a restrictive Content-Security-Policy.
   - Studio shares this loopback server. Its local document contains a random per-server token. Bootstrap, job reads and all POST requests require the token. POST also requires a loopback Origin. Keep the page and local account private. Local processes with access to the port can retrieve the document. Studio accepts only read-only and workspace-write Codex jobs.
7. **Subprocess Reliability**:
   - Triplus drains `codex app-server` stderr asynchronously. Cleanup targets the process group on POSIX and uses `taskkill /T /F` on Windows, with a direct kill fallback.
   - `TriplusHUD.app` enforces a 25-second hard timeout with forced termination and cleans up in-flight child processes on app exit.

## Provider credentials and data flow

- Store credentials using Studio or `triplus auth set`. Environment variables take precedence. On macOS the security utility receives a hex-encoded value on stdin. On Windows the user-scoped DPAPI ciphertext is stored in `credentials.dpapi.json`. Other POSIX systems use `credentials.json` with mode 0600 under the Triplus state directory.
- Setting `TRIPLUS_SECRETS_FILE` to a path selects a plaintext JSON file on every platform. An empty value disables stored credential access. Environment variables still apply. Keep credential files outside project trees and source control.
- Connection tests and catalog refreshes send keys to the configured endpoints in HTTP headers. Use only trusted endpoints. Remote URLs require HTTPS. HTTP is limited to `localhost`, `127.0.0.1` and `::1`. Direct requests do not follow redirects.
- Auto mode may transmit task prompts, attached images and selected files or diffs to an API. An explicit CLI backend prevents automatic direct API calls. The agy and Codex children can receive Gemini and OpenAI keys in their environment. Use trusted CLI binaries and review the context before running tasks.

## Windows 浮窗 / Windows HUD

主要目标 Windows 11，兼容 Windows 10（主流支持已于 2025-10 结束，未实测）。参见 [Windows 验证范围](README.md#windows-验证范围--windows-verification-scope)。受限语言模式下浮窗退出，返回码为 2。请保留系统安全策略，改用 `triplus quota --summary` 或 `triplus dashboard`。

The HUD uses Windows PowerShell in STA mode and starts one background `triplus quota --json` query at a time. A 25-second timeout or normal exit requests tree termination via the system copy of `taskkill.exe`. Offline preview reads the supplied snapshot only. Review screenshots and JSON for sensitive information before sharing.

Only point `TRIPLUS_WIN_HUD_SCRIPT` at a trusted script. The installer does not remove Mark of the Web or adjust Defender or execution policies. Review the source, signature and local policy before using [Unblock-File](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.utility/unblock-file) on an individual file.

## Known Boundaries (Explicitly Disclosed)

- **`agy --print` CLI argument visibility**: Because current `agy --print` receives prompt text via command-line flag rather than stdin, short review prompts passed to `triplus opus` may briefly appear in local process listings (`ps`) on multi-user systems. Do not include raw secrets, passwords, or private keys in review prompts; Triplus also enforces a `max_prompt_chars` limit (default 64,000 chars).
- **Local Codex hooks & MCP inheritance**: By default, `codex exec` inherits user-configured hooks and MCP servers from `~/.codex/config.toml`. Audit any third-party Codex hooks/plugins in your local environment.
- **No automated credit spending**: Triplus only reads available Codex rate-limit reset credits and never calls any credit-consumption RPC.

## Reporting a Vulnerability

If you discover a security issue in Triplus, please open a private security advisory in the repository (or contact the maintainer privately) with reproduction steps instead of filing a public issue containing exploit details.
