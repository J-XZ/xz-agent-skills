# Agent Skills

遵循 [Agent Skills 规范](https://agentskills.io/specification) 的个人编程技能库：

- **标准版**：通用技能，推荐用于 **OpenCode**。
- **特殊版（`--special-antigravity`）**：适用于 **Google Antigravity**，通过插件附带的本地 Stdio MCP 搭配 **Antigravity + OpenCode** 使用。

## 技能

| Skill | 用途 |
| --- | --- |
| [blast-radius](agents/skills/blast-radius/SKILL.md) | 核查改动或删除接口的全部直接与隐式影响面，并用实测证明安全 |
| [bro](agents/skills/bro/SKILL.md) | 将回复改写为简短自然的表达 |
| [check](agents/skills/check/SKILL.md) | 按需自检 OpenCode、子代理与模型是否可用并给出修复建议 |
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
| [show-me-your-work](agents/skills/show-me-your-work/SKILL.md) | 记录关键决策及证据 |
| [work-rules](agents/skills/work-rules/SKILL.md) | 范围、代码与文档风格、验证及用户工作保护 |

## 安装

适用于 Linux、macOS 与 WSL，需要 Bash 与常见 Unix 文件工具；`--special-antigravity` 额外需要 Python 3。所有安装方式均**直接复制真实目录**（不创建符号链接）。

```bash
# 1. 标准版（推荐用于 OpenCode）
./scripts/install.sh --path /path/to/project/.agents/skills

# 2. Antigravity 特殊版（复制插件到 <project>/.agents/plugins/xz-agent-skills）
./scripts/install.sh --special-antigravity --path /path/to/project/.agents/skills

# 3. 远程安装：在命令末尾附加 USER HOST，通过 SSH 在远程执行全部安装与复制
./scripts/install.sh --special-antigravity --path /remote/project/.agents/skills user host
```

说明：

- **全局安装位置**（遵循 `XDG_DATA_HOME`，默认 `~/.local/share`）：
  - 标准版：`~/.local/share/xz-agent-skills/.agents/skills/`
  - 特殊版：`~/.local/share/xz-agent-skills/special/antigravity/.agents/plugins/xz-agent-skills/`
- **`--path` 规则**：可重复传入，必须指向已存在项目下的 `<project>/.agents/skills`。标准版将技能复制到该目录；特殊版将插件复制到同级 `<project>/.agents/plugins/xz-agent-skills`。
- **更新与切换**：重复执行会自动覆盖全局目录及项目中的旧版本；若目标位置存在旧符号链接，会自动删除并替换为真实文件复制；在同一项目切换标准版与特殊版时，自动清理另一版本遗留的受管目录或链接（保留用户自定义技能）；完整参数见 `./scripts/install.sh --help`。

## 配置子代理模型

标准版与特殊版的模型配置位置不同（模型格式均为 `provider/model#variant`，需先在 OpenCode 中配置对应提供商权限）：

### 1. 标准版：在 OpenCode 配置文件中设置

编辑 `~/.config/opencode/opencode.jsonc`，定义 `worker`（廉价执行者）和 `reviewer`（中档只读审核者）：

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

### 2. Antigravity 特殊版：在目标项目内配置文件中设置

每个项目在 `<project>/.agents/xz-agent-skills-models.json` 中配置 `worker` 与 `reviewer` 模型（结构见模板 [special/antigravity/models.example.json](special/antigravity/models.example.json)）：

```json
{
  "worker": {
    "model": "<provider/cheap-model#variant>"
  },
  "reviewer": {
    "model": "<provider/mid-model#variant>"
  }
}
```

- 在本仓库本机维护一份被 `.gitignore` 忽略的 `special/antigravity/models.local.json` 后，运行 `./scripts/install.sh --special-antigravity --path <project>/.agents/skills`（含 SSH 远程模式）时，若目标项目尚未创建该文件会自动复制初始化；已有配置绝不覆盖。
- MCP 在调用 `opencode_run` 且未显式传 `model` 时，从 `workdir` 向上查找 `.agents/xz-agent-skills-models.json`（至 Git 根目录停止）；找不到或配置无效会直接报错。

## 结构与校验

```text
agents/skills/<skill-name>/SKILL.md            # 标准版技能（单一事实来源）
special/antigravity/                           # Antigravity 插件源码（plugin.json、mcp/、render_skill.py、增量覆盖与特化技能）
scripts/install.sh                             # 本地 / SSH 远程安装脚本
tests/                                         # 自动化测试与技能校验门禁
```

运行全量测试与技能校验：

```bash
python3 -m unittest discover -s tests -v
```
