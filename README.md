# Triplus

> **Three-tier AI orchestration & real-time concentric-ring quota observability for Antigravity + Codex.**

Triplus runs Gemini writing tasks, Claude reviews and Codex execution through local CLIs or direct HTTPS APIs. The Python CLI and local Studio use only the standard library. The existing macOS and Windows HUDs remain available for quota monitoring.

---

## Local Studio and API access

Run `triplus app` to open **Triplus Studio** — in a native macOS `WKWebView` desktop window when `TriplusHUD.app` is built/installed (also accessible via the 1-click header button on `TriplusHUD`, the macOS menu bar / right-click menu **打开 Triplus 工作台…**, and the Windows tray menu, or pass `triplus app --browser` to open in your default browser). Use `triplus app --headless --port 0 --print-url` to print a single JSON line containing the assigned port and URL. Studio shares the 5 dual-calibrated HUD color themes and includes the quota dashboard, connection settings, model catalog and task workbench.

1. Open **连接与 API**. Choose Auto, CLI or API and configure each provider you want to use. For a local OpenAI-compatible server, enter its full API root, for example `http://127.0.0.1:11434/v1`, and its model ID. Leave the key blank if the server needs no authentication.
2. Use **测试连接** to list models without running a completion. Save the settings, then open **全量模型库** and select **刷新实时目录** (live-discovered models are shown by default; uncheck **仅显示本机已发现模型** to browse offline and Enterprise baselines, or toggle **包含隐藏模型**).
3. Use **送入工作台** to select a model. Review the working directory and context files before submitting. Direct APIs receive the prompt and selected context. Codex API mode returns text and cannot execute local tools, modify files, or resume a CLI thread.

```bash
triplus auth set gemini
triplus auth status
triplus auth test gemini
triplus models --refresh --json
triplus models --source codex --no-hidden
triplus gemini --backend api --lock-blocks --prompt-file draft.md
triplus claude --backend api --stage final --prompt-file brief.md
triplus codex --backend api --model gpt-5-mini --workdir . --prompt "Explain this design"
triplus codex --backend cli --oss ollama --model llama3.2 --workdir . --prompt "Review this project"
```

`auth set` uses a hidden prompt or reads from `--stdin`. The providers `gemini`, `anthropic`, `openai`, and `custom_openai` first check `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, and `TRIPLUS_CUSTOM_API_KEY` respectively. Removing a saved credential leaves environment variables untouched. The default stores are macOS Keychain, Windows DPAPI and a private plaintext file on other POSIX systems. See [Security](SECURITY.md) for details.

In Auto mode, missing CLIs can trigger API calls. Claude and Gemini can also switch after authentication or quota failures. Gemini uses its configured standalone CLI fallback first when eligible. Select CLI to disable automatic API fallback, or specify a backend per invocation. Direct API requests may incur provider charges.

The API rings count locally recorded tokens over rolling five-hour and seven-day windows. Initial budgets are 100,000 and 1,000,000 tokens per provider, adjustable in Studio. The countdown shows the next usage entry to leave the window. These are local estimates, independent of the provider's actual balance. Missing usage data, disabled logging and log rotation can reduce the totals. Default telemetry retains 500 entries. The catalog refresh interval defaults to 300 seconds. Set `TRIPLUS_MODELS_CACHE_FILE` to an empty string to disable disk caching.

## Architecture

```mermaid
flowchart LR
    U["User Request"] --> N["Gemini 4 Neon\nSupervisor & Verifier"]
    N -->|"1. Check real-time quota"| Q["Quota Engine\n(agy usage + codex app-server)"]
    N -->|"2. T2 Kickoff / T3 Kickoff+Final\n(Read-only --mode plan)"| O["Claude Sonnet / Opus 5.5\nDirection & Tone Reviewer"]
    O -->|"Structured JSON Verdict"| N
    N -->|"3. High: gpt-6.3-astra\nLow/Fallback: gpt-6.1-sol\n(workspace-write)"| C["Codex Plus CLI\nDirect Executor"]
    C -->|"Files + thread_id"| N
    N -->|"4. Independent Diff & Tests\n(--resume if fixes needed)"| C
    Q --> HUD["Concentric-Ring Dashboards\n(In-Chat / Web / macOS & Windows HUD)"]
```

### Adaptive 3-Family Routing & Dynamic Effort Assessment

All visible models across **Gemini**, **Claude**, and **Codex** are evaluated together with real-time quotas and task complexity (`triplus route`):

| Family | Included Visible Models | Preference & Weighting | Effort Assessment |
|---|---|---|---|
| **Gemini** *(Antigravity Gemini bucket)* | `4 Neon`, `4 Carbon`, `Helium`, `4 Hydrogen`, `Orchestrator (Neon/Carbon)` | Default preference: **`4 Neon`**; writing/reports/prose preference: **`4 Carbon`**; lightweight/low-quota fallback: `Helium` / `4 Hydrogen` | Dynamically evaluated (`low`–`xhigh`) |
| **Claude** *(Antigravity Claude/GPT bucket)* | `Opus 5.5`, `Sonnet 5.5` | Healthy T2 low/medium uncertainty uses **`Sonnet 5.5`**; T3 / high uncertainty prefers **`Opus 5.5`**; lighter reviews & `<20%` quota fallback use **`Sonnet 5.5`** | Dynamically evaluated (`low`–`high`) |
| **Codex** *(Codex Plus pool)* | `gpt-6.3-astra`, `gpt-6.1-sol`, `gpt-6.1-terra`, `gpt-6-luna`, `gpt-6.2-astra`, `gpt-6.2-sol`, `gpt-6-astra`, `gpt-6-sol`, `gpt-5.6-luna` | Prefer `gpt-6.3-astra` (high), `gpt-6.1-sol` (routine/fallback), `gpt-6.1-terra` (vision/GUI), `gpt-6-luna` (lightweight); **`gpt-6.2-*` series is explicitly downweighted** | Dynamically evaluated (`low`–`xhigh` auto-cap; `max` manual only) |

---

## Key Features

- **Zero external Python dependencies**: pure Python 3.10+ standard library.
- **Strict security guardrails**:
  - Configurable 3-family model catalog & weighted Codex preferences (11 baseline Codex models plus discovered models, `gpt-6.2-*` series downweighted by default, auto-routing effort capped at `xhigh`);
  - Forced `workspace-write` sandbox override (blocks `danger-full-access` without explicit opt-in);
  - Symlink-resolved sensitive directory blocklist (`/`, `$HOME`, `~/.ssh`, `~/.aws`, `~/.codex`, `~/.gemini`, `/etc`, `/Applications`, etc.) on both `--workdir` and `--add-dir`;
  - Strict regex validation on `--conversation` and `--resume` IDs to prevent CLI flag injection;
  - Full HTML escaping & PII redaction on quota snapshots, HTML cards, and file-locked rotated telemetry.
- **Concentric-ring quota dashboards** (outer **Neon**, middle **Opus**, inner **Codex**, with `5h` / `Weekly` toggle):
  - **In-chat Generative UI card**: `triplus quota --html -`
  - **Cross-platform local web dashboard** (`127.0.0.1` loopback-only with `Host` header validation & strict CSP): `triplus dashboard`
  - **Native macOS desktop widget / floating HUD + menu bar badge** (SwiftUI + AppKit, self-contained bundle with Desktop Widget layer pinned to wallpaper below app windows, `.stationary` across Mission Control/Show Desktop, position lock, right-click context menu, opt-in LaunchAgent login start, and 25s subprocess timeout): `triplus hud --build` / `triplus hud --mode desktop`
  - **Windows native WPF floating HUD + system tray (`NotifyIcon`, Preview)**: zero-SDK PowerShell 5.1/7 + built-in `.NET Framework` WPF, five adaptive ring palettes, 25s `taskkill /T /F` timeout (`triplus hud`)
- **Antigravity Plugin + Skill ready**: includes valid `plugin.json`, SVG icon, and portable `skills/triplus/SKILL.md`.

---

## Quick Start

### Prerequisites

- Python `>= 3.10`
- For CLI execution, install and sign in to [Antigravity](https://antigravity.google) (`agy`) or Codex (`codex`).
- For direct API execution, configure a provider in Studio or with `triplus auth`. No CLI login is required.
- *(Optional, Neon overflow fallback & supervisor takeover)* [Gemini CLI](https://github.com/google-gemini/gemini-cli) (`gemini` logged in, `@google/gemini-cli`)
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
> To also let standalone **Gemini CLI** take over as the Triplus supervisor when Antigravity Gemini quota is depleted, run `triplus install --with-gemini-cli` (registers `~/.gemini/skills/triplus`, or use `gemini skills link ./skills/triplus`).

### macOS WidgetKit (macOS 14+)

`bash macos/TriplusHUD/build_hud.sh` bundles the small and medium quota widgets in `dist/TriplusHUD.app` (linking `TriplusWidgetExtension` with `-e _NSExtensionMain`). The existing `--mode desktop` controls the separate AppKit panel. Install the whole app into `~/Applications` or `/Applications`, launch it once, and look for **Triplus** in Edit Widgets. The default ad-hoc build works locally on macOS without Xcode; set `TRIPLUS_CODESIGN_IDENTITY` to an Apple signing identity when signing for distribution or stricter macOS policies.

In **Edit Widgets**, mix small and medium cards in five colors — 雾蓝 (slate, default), 松青 (sage), 石墨 (graphite), 暮紫 (plum), and 三色 (triband). The original **Triplus 额度** card keeps its slate colors. To change the HUD independently, right-click the panel or menu bar item and choose **配色主题**, or run `triplus hud --palette sage`. The HUD remembers your choice.

Set `TRIPLUS_APP_GROUP` to a shared [macOS App Group](https://developer.apple.com/documentation/xcode/accessing-app-group-containers) authorized for both targets. The script sets the entitlements and does not provision profiles. Without a group, the HUD and CLI rely on access to the extension cache, which macOS can deny. The widget reads only cached five-hour quotas, requests updates every 15 minutes and marks data stale after 20 minutes. Keep the HUD running for automatic collection.

```bash
hud=dist/TriplusHUD.app/Contents/MacOS/TriplusHUD
"$hud" --dump-widget-preview dist/small.png --widget-family small --palette sage
"$hud" --dump-widget-preview dist/medium.png --widget-family medium
```

Previews use sample data by default. Adding `--snapshot-json FILE` loads a quota snapshot and publishes its widget fields. Set `TRIPLUS_WIDGET_CACHE_FILE` to a temporary file to redirect writes or an empty string to disable them.

### Windows 浮窗（Preview）/ Windows HUD (Preview)

**Windows 11 ARM64 单屏桌面验证已通过。** Windows 11 is the primary target; Windows 10 compatibility is untested ([Windows 10 lifecycle](https://learn.microsoft.com/en-us/lifecycle/products/windows-10-home-and-pro) ended October 2025).

From the checkout in Windows PowerShell 5.1 or PowerShell 7, run `.\scripts\install.ps1`.
The installer attempts a user-level editable install, registers the skill and initializes
missing configuration. With `-SkipPip` or if pip fails, run from the checkout with
`$env:PYTHONPATH = "$PWD\src"` and `python -m triplus doctor`.

Configuration defaults to `%APPDATA%\triplus` and state to `%LOCALAPPDATA%\triplus`.
Explicit Triplus directory settings take priority over XDG settings, which take priority
over these defaults. The installer always stores its manifest under `%LOCALAPPDATA%\triplus`.

Run `python -m triplus hud` from the source installation. The launcher uses Windows PowerShell 5.1 in STA mode. Only `-AutoStart` creates a current-user Startup shortcut for `pythonw -m triplus hud`.
Run `.\scripts\uninstall.ps1` to unregister the skill and remove the recorded shortcut.
User configuration, run history and the Python package are preserved.

运行 `triplus hud` 打开三阶蓝同心圆环。外、中、内环依次为 Neon、Opus、Codex。可切换 5 小时或周限、完整或紧凑、置顶及刷新频率。关闭按钮收起到托盘，左键托盘图标切换显隐，右键可退出。偏好保存在 `%LOCALAPPDATA%\triplus\hud-prefs.json`。

The HUD follows the Windows app theme. Choose **配色主题** from the HUD’s `...` menu or the tray menu for 雾蓝 (slate, default), 松青 (sage), 石墨 (graphite), 暮紫 (plum), or 三色 (triband). You can also launch with `triplus hud --palette sage`. The HUD remembers your choice. Drag the panel to move it. The tray menu offers manual refresh and 1, 5 or 15 minute intervals. If scripts are restricted, use `triplus quota --summary` or `triplus dashboard`.

#### Windows 验证范围 / Windows Verification Scope

| 本机与 CI / Local and CI checks | 未实测 / Desktop gaps | 实机确认 / On-device checklist |
|---|---|---|
| Windows 11 ARM64 单屏实测通过。Live single-screen checks passed at 100% and 125% scaling, including tray controls, dragging, pinning and position restoration. | Windows x64、多屏混合 DPI 和在线 CLI 采集尚未验证。Windows x64, mixed-DPI multi-monitor setups and live online CLI collection remain unverified. | 在 Windows 上复测新增的配色菜单和重启恢复。Verify the new palette menu and persistence after restart. |
| Windows Server CI 配置了双版本脚本解析、安装卸载、中文编码和四张离屏 PNG 检查。Check the workflow run for actual results. | 离屏图由测试快照生成，不是桌面实拍。Offscreen previews use fixture data. No desktop capture or live quota is involved. | 确认 Defender、SmartScreen 与下载来源标记 (MotW)。Review source and policy before considering [Unblock-File](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.utility/unblock-file) for a trusted file. |

离线预览示例 / Offline preview from the repository root

```powershell
powershell.exe -NoProfile -STA -File windows/TriplusHUD/TriplusHUD.ps1 -SnapshotJson tests/fixtures/hud-snapshot.json -DumpPreview build/hud.png -Expanded -FiveHour -Theme dark
```

Use `-Compact -Weekly -Theme light` for the alternate view or `-CheckOnly` to load the view without opening a window.

### Verify Your Environment

```bash
triplus doctor
```

### Usage Examples

```bash
# 1. Inspect real-time remaining quotas & compute recommended 3-family route (zero inference tokens spent)
triplus quota --summary
triplus route --task-type code --tier T2
triplus route --task-type writing --tier T2 --no-quota

# 2. Launch the cross-platform loopback concentric-ring web dashboard
triplus dashboard

# 3. Launch the native concentric-ring HUD (macOS defaults to Desktop Widget layer; supports --mode desktop|floating|normal)
triplus hud
triplus hud --mode desktop

# 4. Run a read-only Claude kickoff review gate (Opus 5.5 default; --model sonnet for lighter / low-quota review)
triplus claude --stage kickoff --model opus --effort medium --workdir ./my-project --prompt "Review architecture..."

# 5. Delegate writing/prose polish to Gemini 4 Carbon, or replace Neon with local Gemini CLI when agy quota <= 10%
triplus gemini --task-type writing --effort medium --workdir ./my-project --prompt "Polish technical report..."
triplus gemini --check-quota --task-type code --effort medium --workdir ./my-project --prompt "Audit module..."
triplus gemini --backend gemini-cli --mode plan --workdir ./my-project --prompt "Direct Gemini CLI run..."

# 6. Dispatch a supervised Codex Plus task in workspace-write sandbox
triplus codex --model gpt-6.3-astra --effort high --workdir ./my-project --prompt "Implement module..."

# 7. Set THREAD_ID to the ID from step 6, then send feedback to the same thread
triplus codex --model gpt-6.3-astra --effort high --workdir ./my-project --resume "$THREAD_ID" --prompt "Fix failing edge case..."
```

---

## Configuration

Generate your user config file (`0600` permissions) at `~/.config/triplus/config.json`:

```bash
triplus config init
triplus config show
```

You can customize binary paths (`TRIPLUS_AGY_BIN` / `TRIPLUS_CODEX_BIN` / `TRIPLUS_GEMINI_BIN`), Gemini CLI fallback settings (`gemini.cli_fallback`), reviewer effort-to-model mappings, executor model allowlist, quota warning/critical thresholds, extra forbidden directories, and telemetry settings (`enabled`, `max_entries`, `path`).

---

## Quota Attribution Disclosure

Both upstream CLI interfaces report **bucket-level** remaining percentages rather than per-model absolute token balances:

- **Antigravity Gemini bucket**: shared across all Gemini models (`4 Neon`, `4 Carbon`, `Helium`, `4 Hydrogen`, `Orchestrator`).
- **Antigravity Claude/GPT bucket**: shared across Claude models (`Opus 5.5`, `Sonnet 5.5`).
- **Codex Plus pool**: shared across all Codex models (`gpt-6.3-astra`, `gpt-6.1-sol`, `gpt-6.1-terra`, `gpt-6-luna`, downweighted `gpt-6.2-*`, etc.; per-model sub-buckets are automatically surfaced if returned by the backend).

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

## Efficiency & Context Controls

- **Uncertainty-driven routing**: pass `--uncertainty low|medium|high` to `triplus route` (defaults: T1 `low`, T2 `medium`, T3 `high`). Healthy T2 `low`/`medium` reviews default to `Sonnet 5.5` (reserving `Opus 5.5` for T3 and high-uncertainty gates); locked-spec T2 code uses `gpt-6.1-sol` and trivial T1 uses `gpt-6-luna`.
- **Compact Context Pack**: `triplus claude` / `opus` / `codex` support `--files path:start-end` (repeatable), `--diff`, `--staged`, and `--context-budget 24000` (enforcing workdir containment and symlink safety) so sub-invocations jump straight to target hunks instead of rescanning the repo.
- **Lossless Markdown block locking**: `triplus gemini --lock-blocks` replaces fenced code blocks and pipe tables with stable placeholders before calling Gemini and restores them byte-for-byte with integrity checks (`missing` / `duplicates`).
- **Short-TTL quota snapshot cache**: `triplus route` and `triplus gemini --check-quota` reuse a `0600` local snapshot (`~/.local/state/triplus/quota-cache.json`, default 60s TTL) to cut repeated handshake latency from ~5s to `<10ms` (`triplus route --fresh` forces a live pull; `triplus quota --max-age 60` opts into cached reads; `TRIPLUS_QUOTA_CACHE_FILE=""` disables caching).
- **Vision attachments & native Codex controls**: `triplus codex` supports `-i / --image FILE` (repeatable, path-validated for `gpt-6.1-terra` vision tasks), native `--effort`, `--verbosity low|medium|high`, and `--reasoning-summary auto|concise|detailed|none`.
- **Usage & rework observability**: `triplus stats [--days 7] [--limit 100] [--runs-file PATH] [--json]` and the standalone `triplus dashboard` web view summarize local `runs.jsonl` token consumption (including `agy` `cache_read_tokens`), prompt cache hit rate, model share, Codex resume/rework rate, and Claude verdict distribution.

## License

[MIT](./LICENSE)
