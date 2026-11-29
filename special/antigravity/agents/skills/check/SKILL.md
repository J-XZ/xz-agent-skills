---
name: check
description: 按需只读自检 Antigravity 特殊版环境：检查插件技能、OpenCode MCP 连通性、OpenCode 与模型真实响应并给修复建议。仅用户主动要求检查或调用 check 时使用。
compatibility: 需要启用本插件附带的 xz-agent-skills-opencode MCP 服务（宿主在沙箱外运行 OpenCode v2 CLI）。
---

# 环境与技能可用性自检（Antigravity 特殊版）

仅在用户主动要求时执行。全过程只读，不改代码或配置；探针全部走 MCP 并设 `archived: true`，不通过终端直接调 `opencode`。

## 检查项

按顺序执行并记结果（`PASS` / `WARN` / `FAIL`）与证据：

1. **插件技能与项目模型配置**：核对 `main-worker`、`work-rules`、`perf-evidence` 及 `perf-evidence/references/experiment.md` 可读；读取当前项目的 `<project>/.agents/xz-agent-skills-models.json`，确认 `worker.model` 与 `reviewer.model` 格式有效（`provider/model` 或 `provider/model#variant`）。
2. **MCP 服务连通性**：核对 `opencode_run`、`opencode_status`、`opencode_stop`、`opencode_list_jobs` 就绪，并调用 `opencode_list_jobs` 验证响应及排查异常残留 `running` 作业。
3. **自定义 Agent（可选）**：若项目配置或用户指定了 `agent`，核对 OpenCode 中对应定义是否存在；未指定时标 `PASS`（采用模型直传与 `workdir_changes_during_review` 约束）。
4. **OpenCode 与模型真实探针**：用 `opencode_run`（`workdir` 为当前项目、`prompt: "只回复 PONG，不要读取或修改任何文件，不要执行任何命令。"`、`archived: true`、`wait_seconds: 30`，默认不传 `model` 以实测项目配置解析）分别测试执行者（`role: "worker"`）与审核者（`role: "reviewer"`）；若返回 `running` 则用 `opencode_status` 等候，超时无进展则 `opencode_stop` 清理并判 `FAIL`。要求两次均满足 `status == "completed"`、`exit_code == 0`、`assistant_text == "PONG"`、`errors` 与 `stderr_tail` 为空，且审核者 `workdir_changes_during_review` 为空。

## 输出格式

- **总体结论**：`可用` / `部分可用` / `不可用`
- **逐项结果**：4 项状态及关键事实（MCP 状态、模型配置路径与解析出的模型名、探针回复、耗时、错误摘要）
- **修改建议**：针对 `FAIL`/`WARN` 给可执行修复步骤（核对 `<project>/.agents/plugins/xz-agent-skills` 并重跑 `./scripts/install.sh --special-antigravity`、启用插件、安装 OpenCode v2、创建或修正 `<project>/.agents/xz-agent-skills-models.json` 或 `special/antigravity/models.local.json`、检查鉴权或 Remote SSH 运行端）；全通过写“无”。
