---
name: check
description: 按需只读自检 Codex 特殊版环境：默认检查技能完整性、项目级 worker.toml 与 Codex 原生 worker 真实探针响应并给修复建议；仅开启“认真模式”或明确要求时额外检查 OpenCode MCP reviewer。仅用户主动要求检查或调用 check 时使用。
compatibility: 需要受信任项目已加载 .codex/agents/worker.toml；开启认真模式时还需 .codex/config.toml 中的 xz-agent-skills-opencode MCP 服务。
---

# 环境与技能可用性自检（Codex 特殊版）

仅在用户主动要求时执行。全过程只读，不改代码或配置。**默认仅检查 Codex 原生 `worker`，不检查 `reviewer`（OpenCode MCP）**；仅当用户明确开启“认真模式”或主动要求检查 `reviewer` 时，才额外检查 OpenCode MCP 与审核者探针（探针走 MCP 并设 `archived: true`，不通过终端直接调 `opencode`）。

## 检查项

按顺序执行并记结果（`PASS` / `WARN` / `FAIL`）与证据：

1. **技能与项目级配置完整性**：核对 `<project>/.agents/skills/` 中的 `main-worker`、`work-rules`、`perf-evidence` 及 `perf-evidence/references/experiment.md` 可读；核对 `<project>/.codex/agents/worker.toml`（含 `name = "worker"`、`model`、`model_reasoning_effort`）。（仅认真模式或指定检查 `reviewer` 时额外核对 `<project>/.codex/config.toml` 中的 `[mcp_servers.xz-agent-skills-opencode]` 与 `<project>/.agents/xz-agent-skills-models.json` 中的 `reviewer.model`。）
2. **Codex 原生 `worker` 真实探针**：向 Codex 原生 `worker` 子代理派发最小只读探针（要求仅回 `PONG`，不读写文件、不跑命令），记录回复、耗时、状态及模型核对。
3. **OpenCode MCP `reviewer` 检查与探针（仅认真模式）**：未开启认真模式时跳过并注明；开启认真模式或指定检查时，核对 `opencode_run` / `opencode_status` / `opencode_stop` / `opencode_list_jobs` 并调用 `opencode_list_jobs`，再用 `opencode_run`（`role: "reviewer"`、`workdir` 为当前项目、`prompt: "只回复 PONG，不要读取或修改任何文件，不要执行任何命令。"`、`archived: true`，默认不传 `model`）异步启动探针，通过 `wait_command` 等待结束后用 `opencode_status` 验收（要求 `status == "completed"`、`exit_code == 0`、`assistant_text == "PONG"`、`errors` / `stderr_tail` / `workdir_changes_during_review` 均为空）。

## 输出格式

- **总体结论**：`可用` / `部分可用` / `不可用`
- **逐项结果**：各项状态及关键事实（配置文件路径与解析出的模型、探针回复、耗时、错误摘要；未开启认真模式时注明 `reviewer` 默认跳过）
- **修改建议**：针对 `FAIL`/`WARN` 给可执行修复步骤（确认项目在 Codex 中处于 trusted 状态、重跑 `./scripts/install.sh --special-codex --path <project>/.agents/skills`、修正 `<project>/.codex/agents/worker.toml`；认真模式下检查 OpenCode v2、`.agents/xz-agent-skills-models.json` 与鉴权）；全通过写“无”。
