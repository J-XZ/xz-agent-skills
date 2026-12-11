---
name: check
description: 按需只读自检 Antigravity 特殊版环境：默认检查插件技能、Codex 订阅与官方模型可用性、Codex MCP 连通性及执行者真实响应并给修复建议；仅开启“认真模式”或明确要求时额外检查 OpenCode reviewer。仅用户主动要求检查或调用 check 时使用。
compatibility: 需要启用本插件附带的 xz-agent-skills-codex（无头 Codex CLI，使用已订阅的官方 Codex 账号）MCP 服务；开启认真模式时还需 xz-agent-skills-opencode（OpenCode v2 CLI）MCP 服务。
---

# 环境与技能可用性自检（Antigravity 特殊版）

仅在用户主动要求时执行。全过程只读，不改代码或配置；探针全部走 MCP（Codex 设 `sandbox: "read-only"` 与 `ephemeral: true`；认真模式下 OpenCode 设 `archived: true`），不通过终端直接调 `codex` 或 `opencode`，也无需阅读 `codex_mcp.py`、`opencode_mcp.py` 或 `wait_job.py` 源码。

**默认仅检查 `worker`（Codex MCP），不检查 `reviewer`（OpenCode MCP）**；仅当用户明确开启“认真模式”或主动要求检查 `reviewer` 时，才额外检查 OpenCode MCP 与审核者探针。

## 检查项

按顺序执行并记结果（`PASS` / `WARN` / `FAIL`）与证据：

1. **插件技能与项目模型配置**：核对 `main-worker`、`work-rules`、`perf-evidence` 及 `perf-evidence/references/experiment.md` 可读；读取 `<project>/.agents/xz-agent-skills-models.json`（若存在），核对：
   - `worker`：默认使用官方 Codex 模型 `gpt-6.2-sol`（`reasoning_effort: "high"`）；若项目配置覆写了 `worker.model`，核对其与 Codex 官方模型名匹配。
   - `reviewer`（仅认真模式或指定检查时）：核对 `reviewer.model` 为有效的 OpenCode 模型格式（`provider/model` 或 `provider/model#variant`），若配置了自定义 `agent` 则核对对应定义。
2. **MCP 服务连通性**：核对 `codex_run` / `codex_status` / `codex_stop` / `codex_list_jobs` 就绪，并调用 `codex_list_jobs` 验证响应及排查异常残留 `running` 作业。（仅认真模式或指定检查 `reviewer` 时额外核对 `opencode_run` / `opencode_status` / `opencode_stop` / `opencode_list_jobs` 并调用 `opencode_list_jobs`。）
3. **Codex 订阅可用性与真实探针**：
   - 执行者探针（默认必检，验证 Codex 订阅登录状态与官方模型可用性）：用 `codex_run`（`workdir` 为当前项目、`sandbox: "read-only"`、`ephemeral: true`、`prompt: "只回复 PONG，不要读取或修改任何文件，不要执行任何命令。"`，默认不传 `model`）异步启动；通过返回的 `wait_command` 等待结束，再调用一次 `codex_status` 获取结果（绝不用 `sleep` 或定时轮询）。要求满足 `status == "completed"`、`exit_code == 0`、`assistant_text == "PONG"`、`errors` 为空。
   - 审核者探针（仅认真模式或指定检查 `reviewer` 时）：并发启动 `opencode_run`（`role: "reviewer"`、`workdir` 为当前项目、`archived: true`、`prompt: "只回复 PONG，不要读取或修改任何文件，不要执行任何命令。"`，默认不传 `model`），用单条 `python3 <wait_job.py> --all --done-file <codex_done_path> --done-file <opencode_done_path>` 汇合后调用 `opencode_status`，要求额外满足 `stderr_tail` 与 `workdir_changes_during_review` 为空。

## 输出格式

- **总体结论**：`可用` / `部分可用` / `不可用`
- **逐项结果**：3 项状态及关键事实（Codex MCP 状态、Codex 订阅与官方模型可用性、模型配置路径与解析出的模型/推理强度、探针回复、耗时、错误摘要；未开启认真模式时注明 `reviewer` 默认跳过）
- **修改建议**：针对 `FAIL`/`WARN` 给可执行修复步骤（登录或刷新 Codex 订阅鉴权、核对 `worker.model` 是否与 Codex 官方模型匹配、核对 `<project>/.agents/plugins/xz-agent-skills` 并重跑 `./scripts/install.sh --special-antigravity`、重载 MCP 服务或启用插件、认真模式下检查 OpenCode 鉴权）；全通过写“无”。
