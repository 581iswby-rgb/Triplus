---
name: triplus
description: >-
  Three-tier AI orchestration skill (Triplus): Claude Opus 5.5 on Antigravity
  audits direction, tone, and high-risk deliverables; Gemini 4 Neon supervises,
  routes by difficulty and real-time quota, and independently verifies outputs;
  local Codex Plus executes directly in workspace-write sandbox using
  gpt-6.3-astra (high difficulty) or gpt-6.1-sol (low difficulty / low-quota
  fallback). Also provides real-time concentric-ring quota dashboards (in-chat
  Generative UI card, cross-platform loopback web dashboard, and native macOS
  and Windows HUDs). Use when the user invokes Triplus, asks Neon to supervise Codex
  Plus execution, requests Opus 5.5 direction/tone gating with Codex execution,
  or asks to inspect agent remaining quotas / open the Triplus HUD or dashboard.
---

# Triplus：三方分层协同与实时额度监管工作流

## 角色定位

- **审核层（Antigravity · Claude Opus 5.5）**：负责审核方向、基调、边界红线与重大交付终审；严格只读（`--mode plan`），不直接修改项目文件。
- **监管与验收层（Antigravity · Gemini 4 Neon，即当前主控）**：负责任务分级、采集实时额度、选择执行模型与推理档位、下发带红线的执行单、核查独立文件改动快照与 diff 并亲自执行验收。
- **执行层（本机 Codex CLI）**：在目标项目目录内直接动手实现与运行本地测试；默认强制 `workspace-write` 沙箱，模型白名单默认锁定为 **`gpt-6.3-astra`**（高难）与 **`gpt-6.1-sol`**（低难及低额度降级兜底），可通过 `~/.config/triplus/config.json` 自定义。

> 详细分级细则、额度降级阈值、配置项与原生 `swarm` 备用通道见 [routing-and-gates.md](./references/routing-and-gates.md)。

---

## CLI 调用方式（免路径硬编码）

优先直接调用已安装的 `triplus` 命令；若当前 shell 尚未将 `triplus` 加入 `PATH`，可通过技能目录上两级的 `src` 直接以标准库运行（零外部依赖）：

```bash
# 已安装时：
triplus <subcommand> ...

# 未安装时的免安装回退（<TRIPLUS_REPO> 为包含本 SKILL.md 的仓库根目录）：
PYTHONPATH="<TRIPLUS_REPO>/src" python3 -m triplus <subcommand> ...
```

首次使用或排查环境异常时，运行体检命令：

```bash
triplus doctor
```

---

## 一、快速入口：查看剩余额度与可视化同心圆环看板

### 1. 读取双端实时额度（零推理消耗）

```bash
triplus quota --json
```

- 文本摘要：`triplus quota --summary`；状态栏简报：`triplus quota --compact-bar`。
- **口径说明**：两端接口均按官方额度桶计量（Neon 对应 Antigravity Gemini 桶，Opus 对应 Claude/GPT 桶，Codex 多个模型共享 Codex 限额池），向用户汇报时须如实区分。

### 2. 展示可视化同心圆环看板

- **对话内即时卡片（Antigravity Generative UI）**：
  1. 运行 `triplus quota --html - --html-mode inline` 获取自包含同心圆环 HTML；
  2. 使用原生 `write_file` 写入当前会话 `<Artifact Directory Path>/triplus_quota_dashboard.html`（设置 `UserFacing: true, RequestFeedback: false`）；
  3. 在回复中用 `<agent-embed src="file:///<Artifact Directory Path>/triplus_quota_dashboard.html"></agent-embed>` 内嵌展示。
- **Windows WPF 浮窗与托盘 / Windows HUD and tray**：执行 `triplus hud`。主要目标 Windows 11，兼容 Windows 10（主流支持已于 2025-10 结束，未实测）。语言模式受限时使用 `triplus quota --summary` 或 `triplus dashboard`。离屏预览仅验证渲染，不代表桌面交互已验收。
- **macOS 原生桌面小组件 / 浮窗 + 菜单栏小卡片**（默认贴壁纸桌面小组件层，支持右键/菜单切换「桌面小组件 / 置顶浮窗 / 普通窗口」、锁定位置与可选登录自启）：
  ```bash
  triplus hud                 # 启动已构建的 TriplusHUD.app
  triplus hud --mode desktop  # 启动或热切至桌面小组件层（可选 floating / normal）
  triplus hud --build         # 首次一键编译并启动
  ```
- **跨平台（macOS / Linux / Windows）本机实时刷新网页看板**（仅监听 `127.0.0.1`）：
  ```bash
  triplus dashboard
  ```

---

## 二、任务分级与自适应路由矩阵

Neon 派发任何任务前，先运行 `triplus quota --json`，再按以下矩阵定级（细则见 [routing-and-gates.md](./references/routing-and-gates.md)）：

| 级别 | 典型场景 | Opus 5.5 审核门禁 | Codex 执行模型与思考深度 | 沙箱默认 |
|---|---|---|---|---|
| **T1 简单/常规** | 单文件小改、文案润色、简单脚本、明确小 bug 修复 | **跳过** | `gpt-6.1-sol`（`low` / `medium`） | `workspace-write` |
| **T2 中等/工程实现** | 多文件功能开发、模块重构、数据处理/分析、技术方案 | **开局单门禁**（`effort=medium`） | 默认 `gpt-6.3-astra`（`medium` / `high`）；若 Codex 剩余 `< 20%`，提示用户并酌情降级 `gpt-6.1-sol`（`high`） | `workspace-write` |
| **T3 高难/架构/高风险** | 架构选型、复杂算法/科研复现、跨模块大改、高风险/正式交付 | **首尾双门禁**（`effort=high`，开局定调 + 交付终审） | `gpt-6.3-astra`（`high` / `xhigh`） | `workspace-write` |

> 凡涉及前提存疑、需求歧义、重大基调取舍或不可逆风险，无论改动规模大小，至少按 **T2** 执行开局审核。

---

## 三、标准执行流程（Neon 主控）

### 步骤 1：前置核查与额度快照
1. 确认目标项目工作目录（禁止传入根目录、主目录或 `~/.ssh`、`~/.codex`、`~/.gemini` 等敏感路径，脚本内置强制拦截）。
2. 运行 `triplus quota --json`，确认两端状态并判定 T1 / T2 / T3。

### 步骤 2：Claude Opus 5.5 开局审核（T2 / T3 必做）

```bash
triplus opus \
  --stage kickoff \
  --effort medium \
  --workdir "<目标项目目录>" \
  --prompt "<任务目标、约束、拟定方向与上下文>"
```

- 检查 `review.verdict`：
  - `approved`：记录 `conversation_id`（T3 终审复用）、`direction_summary`、`tone_and_style`、`guardrails`、`required_checks`；
  - `revise`：按 `revision_requests` 修订方案后复审；
  - `block`：**立即停止派发 Codex**，向用户汇报风险并请示确认。
- 若 `fallback_recommended: true`，按 [routing-and-gates.md](./references/routing-and-gates.md) 启用原生 `swarm` 备用审核通道。

### 步骤 3：Neon 派发 Codex 执行（直接动手）

将 Opus 审定的方向、基调、红线与验收项显式写入派发指令：

```bash
triplus codex \
  --model gpt-6.3-astra \
  --effort high \
  --sandbox workspace-write \
  --workdir "<目标项目目录>" \
  --prompt "<任务范围、Opus 审定基调与红线、预期交付与自测要求>"
```

- 严禁绕过白名单或未经人工确认传入 `--sandbox danger-full-access --allow-danger-full-access`。

### 步骤 4：Neon 监工审查与独立验收（核心职责）
**严禁直接轻信 Codex 的完成声明。** Neon 必须独立执行：
1. 检查 `triplus codex` 输出的 `file_changes` 与 `git` 摘要，确认无越界修改、无垃圾残留。
2. 对照 Opus 的 `guardrails` 与 `required_checks` 审查关键改动。
3. **亲自运行独立测试、构建或视觉/数据复算验证**。
4. 若未通过：用返回的 `thread_id` 定向返工（同一子任务最多自动返工 2 轮；超过 2 轮或发现前提冲突，升级至 `triplus opus --stage drift` 或回报用户）：
   ```bash
   triplus codex \
     --model gpt-6.3-astra \
     --effort high \
     --workdir "<目标项目目录>" \
     --resume "<上次返回的 thread_id>" \
     --prompt "<缺陷复现证据、失败检查项与修复要求>"
   ```

### 步骤 5：Claude Opus 5.5 交付终审（T3 必做）

```bash
triplus opus \
  --stage final \
  --effort high \
  --conversation "<kickoff_conversation_id>" \
  --workdir "<目标项目目录>" \
  --context-file "<改动与独立验证证据文件>" \
  --prompt "请对照开局方向、基调与红线，结合独立验证证据给出最终交付审核结论。"
```

仅当终审返回 `verdict: "approved"` 后再正式交付；否则返工或向用户透明报告剩余风险。

### 步骤 6：透明汇报
最终向用户说明：任务分级（T1/T2/T3）、实际参与模型与档位、Opus 审阅结论、Codex 实际改动清单、Neon 独立验证命令与结果，以及任何低额度降级或未验证边界。
