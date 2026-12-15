# Triplus 路由细则、配置规范与备用通道参考

## 1. 任务复杂度定级（T1 / T2 / T3）

| 维度 | T1（简单/常规） | T2（中等/工程实现） | T3（高难/架构/高风险） |
|---|---|---|---|
| 影响范围 | 1–2 个局部文件，无公共接口变更 | 多文件功能、脚本或模块级改动 | 架构选型、跨模块重构、协议/数据结构变更 |
| 需求确定性 | 明确、无歧义、无风格/方向取舍 | 需要确认实现路线、基调或验收口径 | 开放设计、科研方法论、正式对外文档/交付 |
| 风险级别 | 易回滚、无外部副作用 | 存在边界条件、兼容性或性能风险 | 不可逆变更、权限安全、高精度复算或高成本任务 |
| Opus 5.5 | 跳过 | `kickoff`（`medium`，极明确可降 `low`） | `kickoff` + `final`（`high`） |
| Codex 模型 | `gpt-6.1-sol`（`low` / `medium`） | `gpt-6.3-astra`（`medium` / `high`） | `gpt-6.3-astra`（`high` / `xhigh`） |

### 强制升格条件
满足任一项不得降为 T1：
- 用户要求审阅方向、基调或方案；
- 需求存在错误前提、逻辑跳跃或口径冲突；
- 涉及权限、安全边界、全局配置或正式对外交付。

---

## 2. 实时额度联动与降级策略

默认阈值可在 `~/.config/triplus/config.json` 中调整（默认 `warn = 20%`、`critical = 10%`）：

1. **Codex 限额池**：
   - `min(5h, weekly) >= 20%` 且 `ordinary_usage_allowed == true`：正常按 T1=`low_difficulty_model`、T2/T3=`high_difficulty_model` 路由。
   - `10% < min(5h, weekly) < 20%`：提示用户剩余比例与重置倒计时；T2 中等任务优先降级 `gpt-6.1-sol`（`high`），仅 T3 核心难点保留 `gpt-6.3-astra`。
   - `min(5h, weekly) <= 10%` 或 `ordinary_usage_allowed == false`：暂停自动派发高消耗任务，由用户决定等待重置或手动动用重置券（Triplus **绝不**自动消耗重置券）。
2. **Antigravity Claude/GPT 桶（Opus）**：
   - `10% < min(5h, weekly) < 20%`：T3 优先收紧为开局单门禁并酌情降档。
   - `min(5h, weekly) <= 10%`：暂停自动调用 Opus，改由 Neon 提示后请用户确认方向。
3. **Antigravity Gemini 桶（Neon）**：
   - 低于 `20%` 时提醒用户，减少冗余探索轮次。

---

## 3. 声明式配置（`~/.config/triplus/config.json`）

运行 `triplus config init` 生成默认配置文件（权限 `0600`），可自定义：
- `binaries.agy` / `binaries.codex`：覆盖自动探测的 CLI 路径（也支持 `TRIPLUS_AGY_BIN`、`TRIPLUS_CODEX_BIN` 环境变量）；
- `reviewer.models_by_effort` / `default_effort` / `timeout_seconds` / `max_prompt_chars`；
- `executor.high_difficulty_model` / `low_difficulty_model` / `allowed_models` / `default_sandbox` / `forbidden_paths`；
- `quota.warn_threshold_pct` / `critical_threshold_pct` / `timeout_seconds`；
- `telemetry.enabled` / `max_entries` / `path`（默认 `~/.local/state/triplus/runs.jsonl`，自动脱敏、加文件锁并轮转保留最近 500 条）。

---

## 4. Claude Opus 5.5 备用审核通道（Antigravity 原生 `swarm`）

首选通道是 `triplus opus`（同步 JSON Schema + `--mode plan`）。**仅当返回 `fallback_recommended: true`** 且当前会话支持 `swarm` 工具时，本 Skill 授权启用原生 `swarm` 备用通道：

1. 调用 `swarm{action:"models"}` 确认目标审核模型可用；
2. 调用 `swarm{action:"title", title:"Triplus Opus Review"}` 与：
   ```text
   swarm{
     action: "add",
     name: "opus-reviewer",
     model: "claude-opus-5-5-<effort>",
     workspace: "inherit",
     brief: "你是 Triplus 只读审核员（Claude Opus 5.5）。禁止修改任何文件或执行写命令。请针对以下任务输出方向总结、输出基调、硬性红线、潜在风险与独立验收清单，并以 [done] 开头回复 @coordinator：<任务简报>"
   }
   ```
3. 审核完成后按同等 `approved / revise / block` 门禁推进，任务结束后 `swarm{action:"kill", name:"opus-reviewer"}`。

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
| 额度摘要 / JSON / HTML | `triplus quota --summary` / `--json` / `--html -` |
| Opus 审核 | `triplus opus --stage kickoff\|drift\|final --effort low\|medium\|high --workdir <dir> --prompt <text>` |
| Codex 执行 | `triplus codex --model gpt-6.3-astra\|gpt-6.1-sol --effort <lvl> --workdir <dir> --prompt <text>` |
| Codex 返工 | `triplus codex --model <m> --effort <lvl> --workdir <dir> --resume <thread_id> --prompt <feedback>` |
| 跨平台实时网页看板 | `triplus dashboard` |
| macOS 原生浮窗 | `triplus hud` / `triplus hud --build` |
| Windows WPF 浮窗与托盘 / Windows HUD and tray | `triplus hud`，环境检查用 `triplus doctor` |
| 初始化/查看配置 | `triplus config init` / `triplus config show` |

主要目标 Windows 11，兼容 Windows 10（主流支持已于 2025-10 结束，未实测）。浮窗使用 `triplus quota --json` 的额度桶和路由建议。刷新失败时先查摘要，勿将上次数据显示为最新额度。受限环境改用网页看板。Offline previews use synthetic data and cannot establish live routing or desktop behavior.
