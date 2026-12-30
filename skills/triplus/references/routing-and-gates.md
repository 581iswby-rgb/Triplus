# Triplus v2 三族全模型目录、路由细则与备用通道参考

## 1. 三族全量可用模型目录与默认偏好权重

### 1.1 Gemini 族（Antigravity Gemini 桶）

| 模型族 | 可用思考强度（模型 ID） | 默认权重 | 定位与偏好 |
|---|---|---|---|
| **Gemini 4 Neon** | `low` / `medium` / `high` / `xhigh` (`gemini-4-neon-*`) | `100` | **默认首选**：通用主控、代码监工、独立验收、架构协调 |
| **Gemini 4 Carbon** | `low` / `medium` / `high` (`gemini-4-carbon-*`) | `95` | **文字任务首选**：报告、文档、文案、润色与中文表达精修 |
| **Gemini Orchestrator** | `neon` (`gemini-pro-orchestrator-neon`) / `carbon` (`gemini-pro-orchestrator`) | `75` | 复杂多步编排备选 |
| **Gemini Helium** | `low` / `medium` / `high` / `xhigh` (`gemini-helium-*`) | `70` | 均衡快反 / Gemini 桶预警降级备选 |
| **Gemini 4 Hydrogen** | `low` / `medium` / `high` / `xhigh` (`gemini-4-hydrogen-*`) | `60` | 轻量批处理 / 低额度节能备选 |
| **Gemini CLI（溢出后端）** | 本机 `gemini` CLI（默认不传 `-m` 走 Auto；可在 `cli_fallback.models_by_effort` 按档位固定） | 备用 | **Neon 溢出替代**：`agy` Gemini 桶 `<= 10%` 或 `agy` 不可用/限流时替代 Neon；`writing` 仅在 `0%` 或报错时兜底 |

### 1.2 Claude 族（Antigravity Claude/GPT 桶）

| 模型族 | 可用思考强度（模型 ID） | 默认权重 | 定位与偏好 |
|---|---|---|---|
| **Claude Opus 5.5** | `low` / `medium` / `high` (`claude-opus-5-5-*`) | `100` | **高难与终审首选**：T3 架构、高风险红线、关键方向与交付终审 |
| **Claude Sonnet 5.5** | `low` / `medium` / `high` (`claude-sonnet-5-5-*`) | `80` | **中轻审与降级备选**：T2 常规评审、代码/文案快审、Claude 桶低额度降级 |

### 1.3 Codex 族（Codex Plus 共享池）

| 模型 Slug | 支持思考强度 | 默认权重 | 定位与偏好 |
|---|---|---|---|
| **`gpt-6.3-astra`** | `low` / `medium` / `high` / `xhigh` / `max` / `ultra` / `persistent` | `100` | **旗舰主力**：T2/T3 复杂工程、重构与架构落地 |
| **`gpt-6.1-sol`** | `low` / `medium` / `high` / `xhigh` / `max` / `ultra` | `88` | **常规与降级首选**：T1 常规编码、T2 低额度降级 |
| **`gpt-6.1-terra`** | `low` / `medium` / `high` / `xhigh` / `max` / `ultra` | `84` | **视觉 / GUI 专长**：截图理解、桌面 UI / Computer Use 任务 |
| **`gpt-6-luna`** | `low` / `medium` / `high` / `xhigh` / `max` | `76` | **轻量低耗备选**：极简任务与低额度 T1 保底 |
| `gpt-6.2-astra` | `low`–`ultra` | **`45`（降权）** | **6.2 系列权重调低**：保留可用，但不作为自动首选 |
| `gpt-6.2-sol` | `low`–`ultra` | **`40`（降权）** | **6.2 系列权重调低**：保留可用，但不作为自动首选 |
| `gpt-6-astra` / `gpt-6-sol` / `gpt-5.6-luna` | 各自支持档位 | `30` / `25` / `20` | 历史代际兼容模型，仅显式指定或兜底使用 |

> 隐藏模型（`visibility == "hide"`，如 `gpt-reserve`、`codex-auto-review`、`gpt-5.6-sol/terra`）默认不放进自动路由池；如需使用可在 `~/.config/triplus/config.json` 的 `executor.allowed_models` 中手动加入。

---

## 2. 思考强度评估与 Ponytail 工程纪律

思考强度由主控显式评估任务类型、等级、复杂度并结合实时额度计算（`triplus route --task-type <type> --tier <T1|T2|T3> [--complexity <lvl>]`；不使用易误判的关键词正则猜测）：

1. **任务等级与复杂度**：
   - `T1 / low`：优先 `low`（常规编码或中等篇幅可到 `medium`）；
   - `T2 / medium`：优先 `medium`，涉及多文件耦合、边界条件或安全策略时升 `high`；
   - `T3 / high`：优先 `high`；极端深度推理/算法证明/大型重构（`complexity=extreme`）且额度健康时升 `xhigh`。
2. **安全上限**：Codex 自动路由默认设 `auto_max_effort = "xhigh"`；`max` 仅极难场景手动显式传入，**绝不自动触发 `ultra` / `persistent`** 防止隐式委派耗尽配额。
3. **实时额度自适应降档**：当对应额度桶 `< warn_threshold_pct`（默认 `20%`）时自动下调一档思考强度或切换高性价比模型；低于 `critical_threshold_pct`（默认 `10%`）时暂停高耗自动派发并提示用户确认（Triplus **绝不**自动消耗 Codex 重置券）。
4. **Ponytail 工程纪律（仅适用于工程/代码任务，文字报告任务豁免）**：
   - **范围先行**：改代码前先清点所有调用方、测试、配置与可能破坏的用户契约；
   - **最小完整阶梯**：YAGNI → 复用现有代码 → 标准库/原生平台 → 已有依赖 → 清晰一行 → 最小完整实现；改 Bug 必须修在共享根因处；
   - **评审优先级**：`Correct → Safe → Scale → Tested → Fast → Lean`，无具体复现案例不提问题，优先删除冗余与合并重复拷贝；
   - **不可削减项**：信任边界校验、防丢数据错误处理、安全防护、硬件/平台真实校准、非平凡逻辑的 1 个失败即报错检查；有已知上限的刻意简化标 `shortcut: <上限>, <何时升级>`。

### 强制升格条件
满足任一项不得降为 T1：
- 用户要求审阅方向、基调或方案；
- 需求存在错误前提、逻辑跳跃或口径冲突；
- 涉及权限、安全边界、全局配置或正式对外交付。

---

## 3. 声明式配置（`~/.config/triplus/config.json`）

运行 `triplus config init` 生成默认配置文件（`schema_version: "2.0"`，权限 `0600`），可自定义：
- `binaries.agy` / `binaries.codex` / `binaries.gemini`：覆盖自动探测的 CLI 路径（也支持 `TRIPLUS_AGY_BIN`、`TRIPLUS_CODEX_BIN`、`TRIPLUS_GEMINI_BIN` 环境变量）；
- `gemini.default_family` / `writing_family` / `lightweight_families` / `families` / `cli_fallback`（`enabled`、`replaces_families`、`writing_fallback_on_exhausted`、`auto_check_quota`、`models_by_effort`、`sandbox`、`timeout_seconds`）；
- `reviewer.default_family` / `fallback_family` / `families` / `models_by_effort` / `default_effort`；
- `executor.high_difficulty_model` / `low_difficulty_model` / `vision_model` / `lightweight_model` / `allowed_models` / `model_weights` / `downweighted_prefixes` / `auto_max_effort` / `default_sandbox` / `forbidden_paths`；
- `quota.warn_threshold_pct` / `critical_threshold_pct` / `timeout_seconds`；
- `telemetry.enabled` / `max_entries` / `path`（默认 `~/.local/state/triplus/runs.jsonl`，自动脱敏、加文件锁并轮转保留最近 500 条）。

---

## 4. Claude 备用审核通道（Antigravity 原生 `swarm`）

首选通道是 `triplus claude`（兼容别名 `triplus opus`，同步 JSON Schema + `--mode plan`）。**仅当返回 `fallback_recommended: true`** 且当前会话支持 `swarm` 工具时，本 Skill 授权启用原生 `swarm` 备用通道：

1. 调用 `swarm{action:"models"}` 确认目标审核模型（`claude-opus-5-5-<effort>` 或 `claude-sonnet-5-5-<effort>`）可用；
2. 调用 `swarm{action:"title", title:"Triplus Claude Review"}` 与：
   ```text
   swarm{
     action: "add",
     name: "claude-reviewer",
     model: "claude-opus-5-5-<effort>",
     workspace: "inherit",
     brief: "你是 Triplus 只读审核员。禁止修改任何文件或执行写命令。请针对以下任务输出方向总结、输出基调、硬性红线、潜在风险与独立验收清单，并以 [done] 开头回复 @coordinator：<任务简报>"
   }
   ```
3. 审核完成后按同等 `approved / revise / block` 门禁推进，任务结束后 `swarm{action:"kill", name:"claude-reviewer"}`。

---

## 5. 安全护栏与返工上限

- **目录防护**：`--workdir` 与 `--add-dir` 经符号链接解析后，强制拒绝文件系统根目录、用户主目录、系统目录（`/etc`、`/System`、`/usr`、`/Applications` 等）及凭证/配置目录（`~/.ssh`、`~/.gnupg`、`~/.aws`、`~/.kube`、`~/.codex`、`~/.gemini`、`~/.config/triplus` 等）。
- **参数防注入**：`--conversation` 与 `--resume` 强制正则校验且以 `--` 分隔，防止 `-flag` 注入。
- **沙箱边界**：默认强制 `workspace-write`，禁止无显式审批使用 `danger-full-access`。
- **返工上限**：同一子任务最多自动 `resume` 返工 2 轮，超过则升级 `drift` 复核或回报用户。

---

## 6. CLI 速查

| 场景 | 命令 |
|---|---|
| 环境体检 | `triplus doctor` |
| 动态路由与思考强度计算 | `triplus route --task-type code\|writing\|vision\|review\|general --tier T1\|T2\|T3 [--complexity low\|medium\|high\|extreme]` |
| 额度摘要 / JSON / HTML | `triplus quota --summary` / `--json` / `--html -` |
| Gemini 调用（默认 `auto`；低额/限流替代 Neon 切 Gemini CLI） | `triplus gemini --task-type code --check-quota --prompt <text>` / `--backend gemini-cli` |
| Gemini 文字委派（优先 4 Carbon，耗尽兜底 Gemini CLI） | `triplus gemini --task-type writing --effort medium --prompt <text>` |
| 注册 Gemini CLI 主控 Skill | `triplus install --with-gemini-cli` |
| Claude 审核（Opus / Sonnet） | `triplus claude --stage kickoff\|drift\|final --model opus\|sonnet --effort low\|medium\|high --workdir <dir> --prompt <text>` |
| Codex 执行（全可见模型） | `triplus codex --model gpt-6.3-astra\|gpt-6.1-sol\|gpt-6.1-terra\|gpt-6-luna --effort <lvl> --workdir <dir> --prompt <text>` |
| Codex 返工 | `triplus codex --model <m> --effort <lvl> --workdir <dir> --resume <thread_id> --prompt <feedback>` |
| 跨平台实时网页看板 | `triplus dashboard` |
| 原生 / 本地全功能工作台 App | `triplus app`（macOS 唤起 `TriplusHUD.app` 原生窗口，`--browser` 强制浏览器） |
| 全量模型发现（CLI + API） | `triplus models [--refresh] [--source all\|agy\|codex\|api] [--no-hidden] [--json]` |
| 系统凭据与 API 连通性 | `triplus auth status` / `triplus auth set <gemini\|anthropic\|openai\|custom_openai>` / `triplus auth test <provider>` |
| macOS 桌面小组件 / 浮窗 | `triplus hud` / `triplus hud --mode desktop\|floating\|normal` / `triplus hud --build` |
| Windows WPF 浮窗与托盘 | `triplus hud`，环境检查用 `triplus doctor` |
| 初始化/查看配置 | `triplus config init` / `triplus config show` |
| 用量与返工统计 | `triplus stats [--days 7] [--limit 100] [--runs-file <path>] [--json]` |

主要目标 Windows 11，兼容 Windows 10（主流支持已于 2025-10 结束，未实测）。浮窗使用 `triplus quota --json` 的额度桶和路由建议。刷新失败时先查摘要，勿将上次数据显示为最新额度。受限环境改用网页看板。Offline previews use synthetic data and cannot establish live routing or desktop behavior.

## 7. 不确定性路由、紧凑上下文与长文锁块

- **不确定性分层**：`triplus route --task-type <t> --tier <T1|T2|T3> --uncertainty low|medium|high`（默认 T1 `low` / T2 `medium` / T3 `high`）。常规 T2 评审优先 `claude-sonnet-5-5`，高不确定性/红线/T3 升级 `claude-opus-5-5`；规范已锁定的 T2 编码优先 `gpt-6.1-sol`，极简 T1 优先 `gpt-6-luna`。
- **紧凑 Context Pack**：`triplus claude` / `opus` / `codex` 支持 `--files relpath:start-end`（可重复）、`--diff`、`--staged` 与 `--context-budget`（默认 `24000` 字符）；严格校验路径位于 `--workdir` 之内，截断或空 diff 时输出 stderr 提示。
- **长文锁块**：`triplus gemini --lock-blocks` 自动锁定 Markdown 围栏代码块与管道表格为稳定占位符，调用 `agy` 或 `gemini-cli` 返回后逐字节还原并输出 `locked_blocks` 完整性报告（缺块或重复占位符时附告警）。
- **用量与返工观测**：新运行会在 `runs.jsonl` 记录规范化 `usage`（含 `agy` `cache_read_tokens` 归并）、Codex `mode`/`turns` 与 `resumed`；通过 `triplus stats` 或 `triplus dashboard` 网页看板汇总 token、缓存命中率、模型占比、Codex 返工率与 Claude verdict 分布（兼容旧日志）。
- **60 秒额度快照缓存**：`triplus route` 与 `triplus gemini --check-quota` 默认复用 60 秒内的本地 `0600` 快照（`route --fresh` 强制刷新；`quota --max-age 60` 按需读缓存；`TRIPLUS_QUOTA_CACHE_FILE=""` 禁用缓存）。
- **视觉传图与原生 Codex 控制**：`triplus codex` 支持 `-i/--image <file>`（可重复，配合 `gpt-6.1-terra`）、原生 `--effort`、`--verbosity low|medium|high`、`--reasoning-summary auto|concise|detailed|none` 以及 `--oss ollama|lmstudio`。
- **全量模型目录、直连 API 与工作台 App**：支持 `--backend auto|cli|api`（`gemini` 另支持 `gemini-cli`）；密钥存入 macOS Keychain / Windows DPAPI（绝不落盘至 `config.json` 或 `runs.jsonl`），无 CLI 订阅的纯 API 用户可配置 5h/每周 Token 预算驱动同心圆环并通过 `triplus app` 图形化管理密钥、模型与任务。
