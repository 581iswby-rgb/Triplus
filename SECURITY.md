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
   - `triplus codex` enforces a strict allowlist (defaults: `gpt-6.3-astra`, `gpt-6.1-sol`).
   - Session identifiers (`--conversation`, `--resume`) are validated against `^[A-Za-z0-9][A-Za-z0-9._:-]{1,127}$` and separated with `--` where supported to prevent option/flag injection.
4. **Read-Only Reviewer Gate**:
   - `triplus opus` runs `agy` in `--mode plan` with strict JSON Schema output and temporary schema files created at mode `0600`.
5. **Quota Privacy & XSS Defense**:
   - Triplus never reads `~/.codex/auth.json` or any OAuth/API credentials directly; it invokes only documented CLI interfaces (`agy usage --json`, `codex app-server --stdio`).
   - Account identifiers, emails, tokens, and secrets keys are recursively stripped before JSON, HTML, or telemetry output.
   - All dynamic fields rendered in HTML cards are escaped to prevent DOM XSS.
6. **Loopback Web Dashboard Isolation**:
   - `triplus dashboard` binds strictly to `127.0.0.1`, validates HTTP `Host` headers against loopback hosts (`127.0.0.1`, `localhost`, `[::1]`) to mitigate DNS rebinding, and emits `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, and a restrictive Content-Security-Policy.
7. **Subprocess Reliability**:
   - `codex app-server` runs in an isolated process group (`start_new_session=True`), drains `stderr` asynchronously to avoid pipe deadlocks, and terminates the full process tree on completion or timeout.
   - `TriplusHUD.app` enforces a 25-second hard timeout with forced termination and cleans up in-flight child processes on app exit.

## Known Boundaries (Explicitly Disclosed)

- **`agy --print` CLI argument visibility**: Because current `agy --print` receives prompt text via command-line flag rather than stdin, short review prompts passed to `triplus opus` may briefly appear in local process listings (`ps`) on multi-user systems. Do not include raw secrets, passwords, or private keys in review prompts; Triplus also enforces a `max_prompt_chars` limit (default 64,000 chars).
- **Local Codex hooks & MCP inheritance**: By default, `codex exec` inherits user-configured hooks and MCP servers from `~/.codex/config.toml`. Audit any third-party Codex hooks/plugins in your local environment.
- **No automated credit spending**: Triplus only reads available Codex rate-limit reset credits and never calls any credit-consumption RPC.

## Reporting a Vulnerability

If you discover a security issue in Triplus, please open a private security advisory in the repository (or contact the maintainer privately) with reproduction steps instead of filing a public issue containing exploit details.
