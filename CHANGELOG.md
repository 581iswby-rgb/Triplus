# 变更记录 / Changelog

## Unreleased

- 新增 `triplus app` 本地工作台（macOS `TriplusHUD.app` 原生 `WKWebView` 主窗口 + 菜单栏/右键「打开 Triplus 工作台…」、Windows 托盘入口与跨平台浏览器模式）、`triplus auth` 系统凭据管理（macOS Keychain / Windows DPAPI）和 `triplus models` 全量模型目录，支持 Enterprise 系列、隐藏模型（`gpt-reserve` / `codex-auto-review`）和本地 OpenAI 兼容接口。
- 接入 Gemini、Anthropic 和 OpenAI 直连 API，支持审核结果校验、Markdown 锁块、图片输入与滚动 Token 预算。Codex API 仅返回文本，本地工具仍由 CLI 执行。
- 工作台与看板共享回环服务。工作台写请求校验 Host、Origin 和会话令牌，配置仅开放指定字段。

## [1.2.0] - 2026-12-24

### 效率、路由与上下文控制 / Efficiency & Context Controls
- **不确定性分层路由（`triplus route --uncertainty low|medium|high`）**：额度健康时常规 T2 评审默认分流至 `Claude Sonnet 5.5`（`Opus 5.5` 保留给 T3 与高不确定性门禁），规范已锁定的 T2 编码优先 `gpt-6.1-sol`，极简 T1 启用 `gpt-6-luna`。
- **紧凑 Context Pack（`--files path:start-end` / `--diff` / `--staged` / `--context-budget`）**：支持为 `triplus claude` / `codex` 预打包目标代码片段与 Git 变更，严格校验 `--workdir` 与符号链接边界。
- **长文无损锁块（`triplus gemini --lock-blocks`）**：调用 Gemini 润色文档前将围栏代码块与管道表格替换为稳定占位符，返回后逐字节还原并输出完整性校验。
- **60 秒额度快照缓存**：`triplus route` 与 `triplus gemini --check-quota` 默认复用本地 `0600` 快照缓存（延迟由 ~5s 降至 `<10ms`；支持 `route --fresh` 强刷、`quota --max-age` 按需读缓存）。
- **视觉传图与 Codex 原生参数**：`triplus codex` 新增 `-i/--image` 多图输入（打通 `gpt-6.1-terra` 视觉任务）、`--verbosity` 与 `--reasoning-summary`，`exec` 与 `resume` 统一切换至原生 `--effort`。

### 可观测性与跨平台稳健性 / Observability & Cross-Platform Reliability
- **本地用量与返工统计（`triplus stats`）**：`runs.jsonl` 规范化采集三端 token 用量（含 `agy` `cache_read_tokens`）、Codex 轮次/续跑模式与 Claude 评审结论；支持 `triplus stats [--days N] [--limit N] [--json]` 与 `triplus dashboard` 网页看板统计卡片。
- **Gemini CLI 备用通道**：支持在 Antigravity Gemini 额度告警或不可用时按策略切换本机 `gemini` CLI，支持 `triplus install --with-gemini-cli`。
- **Windows 32KB 命令行保护与诊断降噪**：Windows 下 `agy --print` 按 `subprocess.list2cmdline` 转义后真实长度自动收紧输入以防 `WinError 206`；`triplus doctor` 对未启用的可选组件显示 `[SKIP]`；GitHub Actions macOS 构建与 Python 3.10/3.13 测试合并为单 runner 作业。

## [1.1.1] - 2026-12-19

- **三族全模型 v2 路由与 Ponytail 精简重构**：纳入 Gemini（偏好 `4 Neon`、写作偏好 `4 Carbon`）、Claude（`Opus 5.5` / `Sonnet 5.5`）与 Codex 全可见模型（显式降权 `gpt-6.2-*`）。
- **原生 macOS WidgetKit 系统桌面小组件与五色主题**：新增 `TriplusWidgetExtension.appex`（`systemSmall` / `systemMedium` 双尺寸）及雾蓝、松青、石墨、暮紫、三色 5 套深浅自适应色板；修复 `344×164 pt` 中号小组件紧凑排版截断。
- **Windows WPF 浮窗五色同步与实机桌面验证**：Windows `TriplusHUD.ps1` 同步支持 5 套配色主题与持久化；已在 Windows 11 ARM64 桌面环境完成安装/卸载、拖拽、置顶、系统托盘、100%/125% DPI、重启位置恢复及无 CLI 降级实测（Windows x64 实机、多屏跨 DPI 迁移及在线 CLI 实采尚未实测）。

## [1.0.0] - 2026-12-15

- 初始公开版本：Antigravity Plugin + Skill、零外部依赖 Python CLI、并行实时额度采集、原生 macOS `TriplusHUD.app` 浮窗、Windows WPF 浮窗（Preview）、本机回环 Web 看板及跨平台安全基线（工作目录黑名单、BatBadBut 批处理防护、XSS 转义与进程树清理）。
