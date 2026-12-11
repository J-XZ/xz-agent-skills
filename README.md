# Agent Skills

遵循 [Agent Skills 规范](https://agentskills.io/specification) 的个人编程技能库：

- **标准版**：通用技能，不绑定特定宿主，原生支持 **OpenCode**、**Pi** 及其他遵循 Agent Skills 规范的客户端。
- **Antigravity 特殊版（`--special-antigravity`）**：适用于 **Google Antigravity**，通过插件附带的双本地 Stdio MCP 搭配 **Codex CLI 无头执行者 + OpenCode 审核者**使用。
- **Codex 特殊版（`--special-codex`）**：适用于 **OpenAI Codex（CLI & Desktop App）**，全项目级配置，执行者使用 Codex 原生 `worker` 子代理，审核者复用本地 OpenCode Stdio MCP。

## 技能

| Skill | 用途 |
| --- | --- |
| [blast-radius](agents/skills/blast-radius/SKILL.md) | 核查改动或删除接口的全部直接与隐式影响面，并用实测证明安全 |
| [bro](agents/skills/bro/SKILL.md) | 将回复改写为简短自然的表达 |
| [check](agents/skills/check/SKILL.md) | 按需自检当前宿主、子代理、MCP 与模型是否可用并给出修复建议 |
| [clean-gpt](agents/skills/clean-gpt/SKILL.md) | 清理 AI 生成的过度防御、过度测试与无需求旧兼容代码，并验证正确性与性能 |
| [code-walkthrough](agents/skills/code-walkthrough/SKILL.md) | 面向新手的功能模块代码导读：梳理上下文、完整函数调用链与无行号代码片段 |
| [debug](agents/skills/debug/SKILL.md) | 复现、取证、最小修复及回归验证 |
| [how](agents/skills/how/SKILL.md) | 只读解释代码、调用链和数据流 |
| [why](agents/skills/why/SKILL.md) | 调查设计缘由和历史约束 |
| [labsafe](agents/skills/labsafe/SKILL.md) | 学校实验平台的强制操作规则 |
| [main-worker](agents/skills/main-worker/SKILL.md) | 主代理核心规则、成本分层调度、独立审核及验收 |
| [perf-evidence](agents/skills/perf-evidence/SKILL.md) | 性能假设、实测及优化收益验证 |
| [prune-dead-code](agents/skills/prune-dead-code/SKILL.md) | 检查并删除死代码、旧版本兼容分支与陈旧接口，验证基本功能后汇报清理清单 |
| [review-guide](agents/skills/review-guide/SKILL.md) | 只读梳理全部未提交变更，生成自顶向下的代码 Review 清单与阅读顺序 |
| [safety-refusal-fallback](agents/skills/safety-refusal-fallback/SKILL.md) | 子代理因安全风控误判拒答时，主代理核实安全性、重申范围重试，连续 3 轮拒答且确认安全时直接接替 |
| [show-me-your-work](agents/skills/show-me-your-work/SKILL.md) | 记录关键决策及证据 |
| [work-rules](agents/skills/work-rules/SKILL.md) | 范围、代码与文档风格、验证及用户工作保护 |

## 安装

适用于 Linux、macOS 与 WSL，需要 Bash 与常见 Unix 文件工具；`--special-antigravity` 与 `--special-codex` 额外需要 Python 3。所有安装方式均**直接复制真实目录**（不创建符号链接），均支持 `--dry-run` 预演。

```bash
# 1. 标准版（适用于 OpenCode、Pi 及其他兼容宿主）
./scripts/install.sh --path /path/to/project/.agents/skills

# 2. Antigravity 特殊版（复制插件到 <project>/.agents/plugins/xz-agent-skills）
./scripts/install.sh --special-antigravity --path /path/to/project/.agents/skills

# 3. Codex 特殊版（纯项目级安装：skills + 项目内 MCP + .codex/config.toml + .codex/agents/worker.toml）
./scripts/install.sh --special-codex --path /path/to/project/.agents/skills

# 4. 远程安装：在命令末尾附加 USER HOST，通过 SSH 在远程执行全部安装与复制
./scripts/install.sh --special-codex --path /remote/project/.agents/skills user host
```

说明：

- **`--path` 规则**：可重复传入，始终指向已存在项目下的 `<project>/.agents/skills`。标准版直接复制到该目录；Antigravity 特殊版将插件安装到同级 `<project>/.agents/plugins/xz-agent-skills`；Codex 特殊版仅做项目级安装（不写入全局目录），将渲染后的技能装入 `<project>/.agents/skills`，将共享 MCP 装入 `<project>/.agents/mcp/xz-agent-skills-opencode`，并在 `<project>/.codex/config.toml` 中幂等注册 `[mcp_servers.xz-agent-skills-opencode]`。
- **更新与切换**：重复执行自动覆盖旧托管产物与项目配置；在同一项目切换标准版、Antigravity 与 Codex 时，自动清理另一版本遗留的受管目录或受管配置区块（保留用户自定义技能）；完整参数见 `./scripts/install.sh --help`。

## 配置子代理模型

所有版本均通过配置文件管理模型，不硬编码在技能文本中（OpenCode 模型格式均为 `provider/model#variant`）：

### 1. 标准版：按当前宿主配置 `worker` 与 `reviewer` 子代理

- **OpenCode**：在 `~/.config/opencode/opencode.jsonc`（或项目配置）中定义 `worker`（廉价执行者）和 `reviewer`（中档只读审核者）：

```jsonc
"agents": {
  "worker": {
    "description": "执行者：按 main-worker 交接单完成单个步骤",
    "mode": "subagent",
    "model": "<cheap-model>"
  },
  "reviewer": {
    "description": "审核者：只读核查改动、证据和结论",
    "mode": "subagent",
    "model": "<mid-model>",
    "permissions": [
      { "action": "edit", "resource": "*", "effect": "deny" }
    ]
  }
}
```

- **Pi**：启用子代理扩展（如 `pi-subagents`）后，在项目 `.pi/agents/`（或 `~/.pi/agent/agents/`）中分别创建 `worker.md` 与只读 `reviewer.md` 定义对应模型与工具权限；Pi 原生扫描 `<project>/.agents/skills/`。

### 2. Antigravity 特殊版：在目标项目内配置文件中设置

执行者默认直接使用本地已订阅的 Codex 官方模型（`gpt-6.2-sol`、`reasoning_effort: "high"`），也可在 `<project>/.agents/xz-agent-skills-models.json` 中配置 `worker` 与 `reviewer`（结构见模板 [special/shared/models.example.json](special/shared/models.example.json)）。本机维护 `.gitignore` 忽略的 `special/shared/models.local.json` 后，运行安装脚本会直接写入并覆盖目标项目的 `.agents/xz-agent-skills-models.json`。

### 3. Codex 特殊版：双项目级配置（兼容 CLI & Desktop App）

确保项目在 Codex 中处于受信任状态（trusted project），安装脚本会直接写入两份项目级配置：

- **执行者（Codex 原生子代理）**：`<project>/.codex/agents/worker.toml`（默认模板见 [special/codex/agents/worker.toml](special/codex/agents/worker.toml)，默认 `model = "gpt-6-luna"`、`model_reasoning_effort = "max"`；本机可通过 `.gitignore` 忽略的 `special/codex/agents/worker.local.toml` 自定义初始模板）。
- **审核者（OpenCode MCP）**：`<project>/.agents/xz-agent-skills-models.json` 中的 `reviewer` 字段（与 Antigravity 共用同一配置结构与 `special/shared/models.local.json` 初始化机制）。

## 结构与校验

```text
agents/skills/<skill-name>/SKILL.md            # 标准版技能（单一事实来源）
special/shared/                                # 共享底座（opencode_mcp.py、wait_job.py、render_skill.py、codex_config.py、models.example.json）
special/antigravity/                           # Antigravity 差异层（plugin.json、codex_mcp.py、增量覆盖与特化技能）
special/codex/                                 # Codex 差异层（worker.toml 默认模板、增量覆盖与特化技能）
tools/codex-watch/                             # 独立 Rust CLI 工具：本地/SSH 实时解析 Codex events.jsonl（不随 skill 安装）
scripts/install.sh                             # 本地 / SSH 远程安装脚本（支持 --dry-run）
tests/                                         # 自动化测试与技能校验门禁
```

运行全量测试与技能校验：

```bash
python3 -m unittest discover -s tests -v
```
