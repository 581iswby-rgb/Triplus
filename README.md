# Triplus

> **Three-tier AI orchestration & real-time concentric-ring quota observability for Antigravity + Codex.**

Triplus bridges **Antigravity** (Claude Opus 5.5 + Gemini 4 Neon) and local **Codex Plus CLI** (`gpt-6.3-astra` / `gpt-6.1-sol`) into one disciplined, quota-aware engineering workflow — packaged simultaneously as an **Antigravity Plugin/Skill**, a **zero-dependency Python CLI**, a **cross-platform loopback web dashboard**, and a **self-contained native macOS floating HUD**.

---

## Architecture

```mermaid
flowchart LR
    U["User Request"] --> N["Gemini 4 Neon\nSupervisor & Verifier"]
    N -->|"1. Check real-time quota"| Q["Quota Engine\n(agy usage + codex app-server)"]
    N -->|"2. T2 Kickoff / T3 Kickoff+Final\n(Read-only --mode plan)"| O["Claude Opus 5.5\nDirection & Tone Reviewer"]
    O -->|"Structured JSON Verdict"| N
    N -->|"3. High: gpt-6.3-astra\nLow/Fallback: gpt-6.1-sol\n(workspace-write)"| C["Codex Plus CLI\nDirect Executor"]
    C -->|"Files + thread_id"| N
    N -->|"4. Independent Diff & Tests\n(--resume if fixes needed)"| C
    Q --> HUD["Concentric-Ring Dashboards\n(In-Chat / Web / macOS HUD)"]
```

### Adaptive 3-Tier Routing

| Tier | Typical Tasks | Opus 5.5 Gate | Codex Execution Model | Sandbox |
|---|---|---|---|---|
| **T1 Routine** | Small single-file edits, minor fixes, quick scripts | Skipped | `gpt-6.1-sol` (`low` / `medium`) | `workspace-write` |
| **T2 Engineering** | Multi-file features, refactors, data pipelines, technical docs | Kickoff gate (`medium`) | `gpt-6.3-astra` (`medium` / `high`), auto-suggests `gpt-6.1-sol` when Codex quota `< 20%` | `workspace-write` |
| **T3 Architecture / High-Risk** | Architecture design, research reproduction, major/external deliverables | Kickoff + Final sign-off (`high`) | `gpt-6.3-astra` (`high` / `xhigh`) | `workspace-write` |

---

## Key Features

- **Zero external Python dependencies**: pure Python 3.10+ standard library.
- **Strict security guardrails**:
  - Configurable Codex model allowlist (defaults locked to `gpt-6.3-astra` & `gpt-6.1-sol`);
  - Forced `workspace-write` sandbox override (blocks `danger-full-access` without explicit opt-in);
  - Symlink-resolved sensitive directory blocklist (`/`, `$HOME`, `~/.ssh`, `~/.aws`, `~/.codex`, `~/.gemini`, `/etc`, `/Applications`, etc.) on both `--workdir` and `--add-dir`;
  - Strict regex validation on `--conversation` and `--resume` IDs to prevent CLI flag injection;
  - Full HTML escaping & PII redaction on quota snapshots, HTML cards, and file-locked rotated telemetry.
- **Concentric-ring quota dashboards** (outer **Neon**, middle **Opus**, inner **Codex**, with `5h` / `Weekly` toggle):
  - **In-chat Generative UI card**: `triplus quota --html -`
  - **Cross-platform local web dashboard** (`127.0.0.1` loopback-only with `Host` header validation & strict CSP): `triplus dashboard`
  - **Native macOS floating HUD + menu bar badge** (SwiftUI + AppKit, self-contained bundle with 25s subprocess timeout & clean shutdown): `triplus hud --build`
- **Antigravity Plugin + Skill ready**: includes valid `plugin.json`, SVG icon, and portable `skills/triplus/SKILL.md`.

---

## Quick Start

### Prerequisites

- Python `>= 3.10`
- [Antigravity](https://antigravity.google) (`agy` CLI logged in)
- Local Codex CLI (`codex` logged in via ChatGPT / Codex Plus)
- *(Optional, macOS HUD only)* Xcode Command Line Tools (`xcode-select --install`)

### Install

```bash
git clone https://github.com/581iswby-rgb/Triplus.git triplus
cd triplus

# Install CLI + register Antigravity Skill + initialize default config
./scripts/install.sh

# Alternatively, on macOS, install and compile the self-contained floating HUD into ./dist/TriplusHUD.app
./scripts/install.sh --with-hud
```

> Or install directly as an Antigravity Plugin by pointing `~/.gemini/config/plugins.json` (or `skills.json`) to this repository.

### Verify Your Environment

```bash
triplus doctor
```

### Usage Examples

```bash
# 1. Inspect real-time remaining quotas (zero inference tokens spent)
triplus quota --summary
triplus quota --json

# 2. Launch the cross-platform loopback concentric-ring web dashboard
triplus dashboard

# 3. Launch the native macOS floating concentric-ring HUD
triplus hud

# 4. Run a read-only Opus 5.5 kickoff review gate
triplus opus --stage kickoff --effort medium --workdir ./my-project --prompt "Review architecture..."

# 5. Dispatch a supervised Codex Plus task in workspace-write sandbox
triplus codex --model gpt-6.3-astra --effort high --workdir ./my-project --prompt "Implement module..."

# 6. Set THREAD_ID to the ID from step 5, then send feedback to the same thread
triplus codex --model gpt-6.3-astra --effort high --workdir ./my-project --resume "$THREAD_ID" --prompt "Fix failing edge case..."
```

---

## Configuration

Generate your user config file (`0600` permissions) at `~/.config/triplus/config.json`:

```bash
triplus config init
triplus config show
```

You can customize binary paths (`TRIPLUS_AGY_BIN` / `TRIPLUS_CODEX_BIN`), reviewer effort-to-model mappings, executor model allowlist, quota warning/critical thresholds, extra forbidden directories, and telemetry settings (`enabled`, `max_entries`, `path`).

---

## Quota Attribution Disclosure

Both upstream CLI interfaces report **bucket-level** remaining percentages rather than per-model absolute token balances:

- **Antigravity Gemini bucket**: shared across Gemini models (including Gemini 4 Neon).
- **Antigravity Claude/GPT bucket**: shared across Claude/3P models (including Claude Opus 5.5).
- **Codex Plus pool**: shared across `gpt-6.3-astra` and `gpt-6.1-sol` (different models consume pool capacity at different rates; per-model sub-buckets are automatically surfaced if returned by the backend).

Triplus **never** automatically consumes Codex free rate-limit reset credits.

---

## Uninstall

```bash
./scripts/uninstall.sh
```

---

## Development & Tests

All unit, security, XSS, timeout, and loopback-server tests run completely offline using mocks (zero API/quota usage):

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

---

## Security

See [SECURITY.md](./SECURITY.md) for the threat model, known boundaries, and vulnerability reporting guidance.

## License

[MIT](./LICENSE)
