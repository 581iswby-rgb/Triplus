# 变更记录 / Changelog

## 2026-12-22 · 额度缓存、视觉传图与跨平台稳健性升级

- `triplus route` 与 `triplus gemini --check-quota` 默认复用 60 秒本地 `0600` 额度快照缓存（支持 `route --fresh` 强制刷新、`quota --max-age` 按需读缓存）。
- `triplus codex` 新增 `-i/--image` 多图输入（路径与符号链接越界校验，打通 `gpt-6.1-terra` 视觉链路）、`--verbosity` 与 `--reasoning-summary`，执行与续跑统一切换至原生 `--effort`。
- Windows 下 `agy --print` 按转义后实际命令行长度（`<=32000`）自动收紧输入防止 `WinError 206`；`stats` 新增采集 `agy` `cache_read_tokens`。
- `triplus doctor` 对未启用的可选组件显示 `[SKIP]`；`triplus dashboard` 网页看板新增最近 100 次运行与效率统计卡片；GitHub Actions macOS 构建与 Python 3.10/3.13 测试合并为单 runner 作业。

## 未发布（Windows Preview）/ Unreleased (Windows Preview)

当前状态：**macOS 已验证 / Windows CI 已配置、待首次运行 / Windows 11 & 10 实体桌面未实测**。主要目标 Windows 11，兼容 Windows 10（主流支持已于 2025-10 结束，未实测）。

Status: **macOS verified / Windows CI configured (pending first run) / physical Windows 11 & 10 desktop unverified**. Windows 11 is the primary target; Windows 10 compatibility is untested.

- **P0（Core & Installer）** — Windows 动态环境变量路径黑名单、BatBadBut `.cmd`/`.bat` 防护、`taskkill /T /F` 进程树清理、用户级 `install.ps1` / `uninstall.ps1` 及显式主目录/卷根边界修正。
- **P1（Windows WPF HUD Preview）** — 新增原生 WPF 低饱和度三阶蓝同心圆环浮窗、系统托盘（`NotifyIcon`）、深浅主题跟随、25 秒超时强杀、`cli.py` 透传绝对路径 Python 与受限语言模式早期退出提示，以及 `quota --json` 契约校验。
- **验证 / Verification** — 本机 macOS 38 项离线单测（`-W error::ResourceWarning`）零警告通过；Windows Server CI 工作流已配置双版本 PowerShell 解析、`PYTHONUTF8=0` 中文编码与四张离屏 PNG 检查，**待首次 push 运行后核验**。详见 [Windows 验证范围 / Windows Verification Scope](README.md#windows-验证范围--windows-verification-scope)。
