# Triplus

> **Three-tier AI orchestration & real-time concentric-ring quota observability for Antigravity + Codex.**

Triplus bridges **Antigravity** (Claude Opus 5.5 + Gemini 4 Neon) and local **Codex Plus CLI** (`gpt-6.3-astra` / `gpt-6.1-sol`) into one disciplined, quota-aware engineering workflow — packaged simultaneously as an **Antigravity Plugin/Skill**, a **zero-dependency Python CLI**, a **cross-platform loopback web dashboard**, a **self-contained native macOS floating HUD**, and a **Windows WPF floating HUD + tray icon**.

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
    Q --> HUD["Concentric-Ring Dashboards\n(In-Chat / Web / macOS & Windows HUD)"]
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
  - **Native macOS desktop widget / floating HUD + menu bar badge** (SwiftUI + AppKit, self-contained bundle with Desktop Widget layer pinned to wallpaper below app windows, `.stationary` across Mission Control/Show Desktop, position lock, right-click context menu, opt-in LaunchAgent login start, and 25s subprocess timeout): `triplus hud --build` / `triplus hud --mode desktop`
  - **Windows native WPF floating HUD + system tray (`NotifyIcon`, Preview — CI configured, pending first Windows CI run)**: zero-SDK PowerShell 5.1/7 + built-in `.NET Framework` WPF, low-saturation 3-shade blue concentric rings, 25s `taskkill /T /F` timeout (`triplus hud`)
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

### Windows 浮窗（Preview）/ Windows HUD (Preview)

当前验证状态：**macOS 已验证 / Windows CI 已配置、待首次运行 / Windows 11 & 10 实体桌面未实测**。主要目标 Windows 11，兼容 Windows 10（主流支持已于 2025-10 结束，未实测）。Windows 11 is the primary target; Windows 10 compatibility is untested ([Windows 10 lifecycle](https://learn.microsoft.com/en-us/lifecycle/products/windows-10-home-and-pro) ended October 2025).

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

The HUD follows the Windows app theme. Drag the panel to move it. The tray menu offers manual refresh and 1, 5 or 15 minute intervals. If scripts are restricted, use `triplus quota --summary` or `triplus dashboard`.

#### Windows 验证范围 / Windows Verification Scope

| 本机与 CI / Local and CI checks | 未实测 / Desktop gaps | 实机确认 / On-device checklist |
|---|---|---|
| macOS 本机运行离线单测，检查脚本编码和 XAML 结构。Local tests cover offline behavior, encoding and XML. | Windows 11/10 实体桌面交互未实测。Physical desktop interaction is unverified. | 确认托盘显隐和退出、拖拽、置顶、主题切换、跨屏 DPI 与位置恢复。Check tray, drag, pin, theme and mixed-DPI displays. |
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
# 1. Inspect real-time remaining quotas (zero inference tokens spent)
triplus quota --summary
triplus quota --json

# 2. Launch the cross-platform loopback concentric-ring web dashboard
triplus dashboard

# 3. Launch the native concentric-ring HUD (macOS defaults to Desktop Widget layer; supports --mode desktop|floating|normal)
triplus hud
triplus hud --mode desktop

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
