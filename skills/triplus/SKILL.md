---
name: triplus
description: >-
  Three-family AI orchestration skill (Triplus) spanning all available Gemini,
  Claude, and Codex models with dynamic reasoning-effort assessment and real-time
  quota routing: Gemini prefers 4 Neon by default and 4 Carbon for writing/prose
  tasks (with Helium, 4 Hydrogen, and Orchestrator as options); Claude covers
  Opus 5.5 (high-risk/final gates) and Sonnet 5.5 (lighter reviews and low-quota
  fallback); local Codex CLI executes in workspace-write sandbox across all
  visible models (preferring gpt-6.3-astra, gpt-6.1-sol, gpt-6.1-terra, gpt-6-luna,
  with the gpt-6.2-* series explicitly downweighted). Also provides real-time
  concentric-ring quota dashboards (in-chat Generative UI card, cross-platform
  loopback web dashboard, and native macOS desktop widget/HUD and Windows HUD).
  Use when the user invokes Triplus, asks to route across Gemini/Claude/Codex
  models, requests Claude direction/tone gating with Codex execution, delegates
  writing tasks to Gemini 4 Carbon, or inspects quotas / opens the Triplus HUD.
---

# Triplus：三族全模型协同、动态思考评估与实时额度监管工作流

## 角色定位与三族偏好

- **监管与编排层（Antigravity · Gemini 全系列）**：
  - **默认主力偏好**：**Gemini 4 Neon**（`low` / `medium` / `high` / `xhigh`），负责任务拆解、动态路由评估、工程监工与独立验收。
  - **文字/文档/报告/润色偏好**：**Gemini 4 Carbon**（`low` / `medium` / `high`），负责长文起草、技术报告、说明文档与中文质感精修（可通过 `triplus gemini --task-type writing` 调用）。
  - **轻量/节能/多步编排备选**：**Gemini Helium**、**Gemini 4 Hydrogen**（简单任务或 Gemini 桶在 10%–20% 预警区间时节能降级）及 **Orchestrator (Neon / Carbon)**。
  - **独立 Gemini CLI 溢出替代后端（`@google/gemini-cli`）**：当 Antigravity Gemini 桶剩余 `<= 10%`（`critical_threshold_pct`）或 `agy` 不可用/报限额错时，自动由本机 `gemini` CLI 替代 **Neon** 运行（默认省略 `-m` 交给 Gemini CLI Auto 路由）；文字任务在 `agy` 仍有余量（`> 0%`）时继续保留 **4 Carbon**，仅在彻底耗尽（`0%`）或 `agy` 失败时兜底切换 `gemini` CLI。
- **审核与把关层（Antigravity · Claude 全系列）**：
  - **高难/架构/高风险首尾门禁**：首选 **Claude Opus 5.5**（`low` / `medium` / `high`）。
  - **中轻度评审与低额度降级**：纳入 **Claude Sonnet 5.5**（`low` / `medium` / `high`）；严格只读（`--mode plan`），不直接修改项目文件。
- **执行层（本机 Codex CLI 全可见模型）**：
  - 默认强制 `workspace-write` 沙箱，纳入全部可见 Codex 模型并按偏好权重排序：
    - **高权重主力**：`gpt-6.3-astra`（高难旗舰）、`gpt-6.1-sol`（常规与降级主力）、`gpt-6.1-terra`（视觉 / GUI / Computer Use 专长）、`gpt-6-luna`（极简与低额度轻量兜底）。
    - **调低权重（`6.2` 系列）**：`gpt-6.2-astra`、`gpt-6.2-sol` 保留可用但权重显式压低，常规路由不主动优先选用。
    - **低权重历史兼容**：`gpt-6-astra`、`gpt-6-sol`、`gpt-5.6-luna`（仅显式指定或兜底使用）。
- **思考强度（Reasoning Effort）原则**：不再固定写死，统一由主控评估任务类型、等级、复杂度与三端实时额度后通过 `triplus route --task-type <type> --tier <T1|T2|T3> [--complexity <lvl>]` 计算决定（Codex 自动路由默认封顶 `xhigh`，不自动触发 `ultra`/`persistent`）。
- **工程最小完整改动纪律（吸收 Ponytail，仅作用于工程/代码任务；纯文字/报告任务豁免，仍由 Gemini 4 Carbon 保持自然文风）**：
  1. **先读透再求简**：动手前先列出受影响的调用方、测试、配置与可能破坏的契约；绝不用“小 diff”掩盖“没读完上下文”。
  2. **6 级最小完整改动阶梯**（停在第一级站得住的解）：① 是否需要存在（YAGNI：砍掉无人要求的开关/抽象/预留壳子）→ ② 复用本仓现有代码 → ③ 标准库/平台原生特性 → ④ 已有依赖 → ⑤ 一行清晰代码 → ⑥ 最小完整实现。改 Bug 必须 `grep` 全部调用方并在共享根因处修一次。
  3. **绝不削减的底线**：信任边界输入校验、防丢数据错误处理、安全防护、硬件/平台校准、用户明确要求项，以及非平凡新逻辑的 1 个失败即报错的精准检查；有已知上限的刻意简化标一行 `shortcut: <上限>, <何时升级>`。

> 详细全模型目录、权重配置、降级阈值与原生 `swarm` 备用通道见 [routing-and-gates.md](./references/routing-and-gates.md)。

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

## 一、快速入口：查看额度、动态评估路由与可视化看板

### 1. 读取双端实时额度与评估本次模型组合（零推理消耗）

```bash
triplus quota --json
triplus route --task-type code --tier T2                      # 结合实时额度计算三族模型与思考强度
triplus route --task-type writing --tier T2 --no-quota
```

- 文本摘要：`triplus quota --summary`；状态栏简报：`triplus quota --compact-bar`。
- **口径说明**：两端接口均按官方 3 个额度桶计量（Antigravity Gemini 桶覆盖 4 Neon / 4 Carbon / Helium / 4 Hydrogen / Orchestrator；Claude/GPT 桶覆盖 Opus 5.5 / Sonnet 5.5；Codex 共享池覆盖全部 Codex 模型），向用户汇报时须如实区分。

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

## 二、任务分级与三族自适应路由矩阵

派发任何任务前，先由主控判断任务类型与等级，再运行 `triplus route --task-type <type> --tier <T1|T2|T3>`（内部联动 `triplus quota --json`）按实时额度定模定档（细则见 [routing-and-gates.md](./references/routing-and-gates.md)）：

| 维度 | Gemini 主控/文字层 | Claude 审核层 | Codex 执行层（`6.2` 系列降权） |
|---|---|---|---|
| **T1 简单/常规** | 通用 `4 Neon (low)`；文字 `4 Carbon (low)`；低额节能可选 `Helium / 4 Hydrogen` | 默认**跳过**（轻查可选 `Sonnet 5.5 (low)`） | 首选 `gpt-6.1-sol (low/medium)`；极简/低额可选 `gpt-6-luna (low)` |
| **T2 中等/工程实现** | 通用 `4 Neon (medium/high)`；文字 `4 Carbon (medium)` | 开局单门禁：默认 `Opus 5.5 (medium)`；Claude 桶 `<20%` 或轻审降级 `Sonnet 5.5 (medium)` | 工程首选 `gpt-6.3-astra (medium/high)`；视觉/GUI 选 `gpt-6.1-terra`；Codex `<20%` 降级 `gpt-6.1-sol (high)` |
| **T3 高难/架构/高风险** | 通用 `4 Neon (high/xhigh)`；长篇报告/终稿 `4 Carbon (high)`；复杂编排备选 `Orchestrator` | 首尾双门禁：`Opus 5.5 (high)`；预警线收紧为开局单门禁（`medium`）或改用 `Sonnet 5.5` | 旗舰首选 `gpt-6.3-astra (high/xhigh)`；自动评估封顶 `xhigh` |

> 凡涉及前提存疑、需求歧义、重大基调取舍或不可逆风险，无论改动规模大小，至少按 **T2** 执行开局审核。

---

## 三、标准执行流程（Gemini 主控）

### 步骤 1：前置核查、YAGNI 划界与路由计算
1. 确认目标项目工作目录（禁止传入根目录、主目录或 `~/.ssh`、`~/.codex`、`~/.gemini` 等敏感路径，脚本内置强制拦截）。
2. 工程任务先通读受影响文件与调用方，排除 YAGNI 冗余范围；再运行 `triplus route --task-type <general|code|writing|vision|review> --tier <T1|T2|T3> [--complexity <low|medium|high|extreme>] --json` 确定本次三族模型与思考强度。

### 步骤 2：Claude 开局审核（T2 / T3 必做）

```bash
triplus claude \
  --stage kickoff \
  --model opus \
  --effort medium \
  --workdir "<目标项目目录>" \
  --prompt "<任务目标、约束、拟定方向与上下文>"
```

- `triplus opus` 保留为完全兼容别名；低额度或轻审可传 `--model sonnet`（即 `claude-sonnet-5-5`）。
- 检查 `review.verdict`：
  - `approved`：记录 `conversation_id`（T3 终审复用）、`direction_summary`、`tone_and_style`、`guardrails`、`required_checks` 及工程任务可删减项 `yagni_cuts`；
  - `revise`：按 `revision_requests` 修订方案后复审；
  - `block`：**立即停止派发执行层**，向用户汇报风险并请示确认。
- 若 `fallback_recommended: true`，按 [routing-and-gates.md](./references/routing-and-gates.md) 启用原生 `swarm` 备用审核通道。

### 步骤 3A：文字/文档/润色委派（优先 Gemini 4 Carbon）与 Neon 溢出替代

涉及长篇报告、技术方案正文、文档润色或中文质感精修时，优先委派 `gemini-4-carbon`（思考强度按篇幅与复杂度评估选 `low` / `medium` / `high`；文字任务豁免 Ponytail 代码压缩风）：

```bash
triplus gemini \
  --task-type writing \
  --effort medium \
  --workdir "<目标项目目录>" \
  --prompt "<写作目标、受众、语气约束与结构要求>"

# 当 agy Gemini 桶 <= 10% 或报错时，自动/主动以本机 Gemini CLI 替代 Neon：
triplus gemini --check-quota --task-type code --effort medium --workdir "<目标项目目录>" --prompt "<任务要求>"
triplus gemini --backend gemini-cli --mode plan --workdir "<目标项目目录>" --prompt "<任务要求>"
```

- `triplus gemini` 默认 `--backend auto`：先走 `agy`，若遇配额/429 错误或 `agy` 缺失，则自动回退本机 `gemini` CLI（`--mode plan` 映射 `--approval-mode plan`，`--mode auto` 安全降级为 `auto_edit`，需显式 `--allow-yolo` 才放行 `yolo`）。
- 跨后端会话不互通：`agy` 的 `--conversation` 不会透传给 `gemini --resume`，切换后端须新开会话。

### 步骤 3B：工程/代码/视觉任务派发 Codex 执行

将审定的方向、红线、验收项与 Ponytail 工程约束（先查调用方、走最小完整改动阶梯、修共享根因、零多余抽象、非平凡逻辑留 1 个精准测试、刻意取舍写 `shortcut:` 注释）写入派发指令（默认按高权重选 `gpt-6.3-astra` / `gpt-6.1-sol` / `gpt-6.1-terra` / `gpt-6-luna`，`gpt-6.2-*` 系列权重调低）：

```bash
triplus codex \
  --model gpt-6.3-astra \
  --effort high \
  --sandbox workspace-write \
  --workdir "<目标项目目录>" \
  --prompt "<任务范围、审定基调与红线、最小完整改动要求与自测要求>"
```

- 严禁未经人工确认传入 `--sandbox danger-full-access --allow-danger-full-access`。

### 步骤 4：主控监工审查与独立验收（核心职责）
**严禁直接轻信执行层的完成声明。** 主控必须独立执行：
1. 检查 `triplus codex` 输出的 `file_changes` 与 `git` 摘要，核查是否引入多余抽象、重复拷贝或越界残留。
2. 按 **`Correct → Safe → Scale → Tested → Fast → Lean`** 顺序对照 `guardrails` 与 `required_checks` 审查改动。
3. **亲自运行独立测试、构建或视觉/数据复算验证**。
4. 若未通过：用返回的 `thread_id` 定向返工（同一子任务最多自动返工 2 轮；超过 2 轮或发现前提冲突，升级至 `triplus claude --stage drift` 或回报用户）：
   ```bash
   triplus codex \
     --model gpt-6.3-astra \
     --effort high \
     --workdir "<目标项目目录>" \
     --resume "<上次返回的 thread_id>" \
     --prompt "<缺陷复现证据、失败检查项与修复要求>"
   ```

### 步骤 5：Claude 交付终审（T3 必做）

```bash
triplus claude \
  --stage final \
  --model opus \
  --effort high \
  --conversation "<kickoff_conversation_id>" \
  --workdir "<目标项目目录>" \
  --context-file "<改动与独立验证证据文件>" \
  --prompt "请对照开局方向、基调与红线，结合独立验证证据给出最终交付审核结论。"
```

终审按 `Correct → Safe → Scale → Tested → Fast → Lean` 且“无具体复现案例不报虚警”输出结论；仅当返回 `verdict: "approved"` 后再正式交付。

### 步骤 6：透明汇报
最终向用户说明：任务类型与分级（T1/T2/T3）、实际参与的三族模型与思考强度、Claude 审阅结论、实际改动清单与独立验证结果；结尾用 1–2 行明确交代**跳过/未做项**以及**未验证边界与需知风险**。

---

## 四、Antigravity 额度耗尽时的 Gemini CLI 主控接管

当 Antigravity Gemini 桶额度不足，不仅子任务可通过 `triplus gemini --backend gemini-cli` 溢出运行，还可以直接在终端由独立 **Gemini CLI** 接管 **Neon 顶层主控/监工** 角色，继续沿用 Triplus 流程调度 `triplus claude`（Claude 审核门禁）与 `triplus codex`（Codex 执行层）：

1. **注册 Gemini CLI Agent Skill**（二选一）：
   ```bash
   triplus install --with-gemini-cli
   # 或使用 Gemini CLI 原生命令链接本仓库技能目录：
   gemini skills link "<TRIPLUS_REPO>/skills/triplus"
   ```
2. **确认环境就绪**：运行 `triplus doctor`，确认 `gemini_cli` 与 `gemini_cli_skill` 均为 `PASS`。
3. **启动接管**：在目标项目目录执行 `gemini`，使用 `/skills list` 确认 `triplus` 已加载后，直接按本 Skill 流程调用 `triplus route`、`triplus claude` 与 `triplus codex` 完成审核、执行与独立验收。

## 效率与省 Token 协作纪律

1. **按不确定性而非代码量定思考强度**：使用 `triplus route --uncertainty low|medium|high`（默认 T1 `low` / T2 `medium` / T3 `high`）。额度健康时，常规 T2 评审默认用 `Sonnet 5.5`（把 `Opus 5.5` 留给 T3 与高不确定性架构/红线），规范已锁定的 T2 实现用 `gpt-6.1-sol`，极简 T1 用 `gpt-6-luna`。
2. **先探针，后铺开（Probe-First）**：涉及 OS 机制、外部 CLI 或未验证接口时，先用一条最小只读命令钉死事实，再派发完整实现，避免整轮返工。
3. **派发自带紧凑 Context Pack**：调用 `triplus claude` / `triplus codex` 时优先传 `--files path:start-end`、`--diff` / `--staged` 与 `--context-budget 24000`（自动限制在 `--workdir` 内，防符号链接越界），让下游直奔目标行段，避免重复全仓搜索。
4. **复用缓存 + 长文锁块**：同一子任务优先 `--resume <thread_id>` 复用 prompt cache；独立只读查询合并在同一轮并发执行；调用 `triplus gemini --task-type writing` 精修含数据表或代码块的长文档时加 `--lock-blocks`，自动以占位符锁定表/代码块并在返回后逐字节还原与校验完整性。
5. **用实测数据持续调优**：定期执行 `triplus stats [--days 7] [--limit 100] [--json]` 或打开 `triplus app` / `triplus dashboard` 查看 `runs.jsonl` 的 token 消耗（含 `cache_read_tokens` / `cache_read_input_tokens`）、缓存命中率、高阶模型占比与 Codex 返工率。
6. **短效额度缓存与视觉/输出控制**：`triplus route` 与 `triplus gemini --check-quota` 默认复用 60 秒本地额度快照（需强刷时传 `triplus route --fresh`）；视觉任务调用 `gpt-6.1-terra` 时通过 `triplus codex --image <path>`（可重复）附图，无头执行可配合 `--verbosity low --reasoning-summary concise` 压减多余输出 token。
7. **全量模型与 API / 原生工作台协同**：`triplus models --refresh` 动态纳管 `agy`（含企业版 `Argon` / `3.x Flash` / `3.1 Pro` 及自定义模型）、`codex`（含 `gpt-reserve` / `codex-auto-review` 及 `--oss` 本地模型）与已连接直连 API（Gemini / Anthropic / OpenAI / 自定义兼容接口）全部模型；API 密钥通过 `triplus auth set <provider>` 或原生工作台 `triplus app`（macOS `TriplusHUD.app` 原生 `WKWebView` 主窗口 / Windows 托盘与浏览器）存入系统钥匙串或 DPAPI，未安装 CLI 的纯 API 用户亦可使用三族协同与 API Token 预算同心圆环。
