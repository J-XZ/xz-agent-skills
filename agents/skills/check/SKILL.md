---
name: check
description: 按需只读自检运行环境：检查技能完整性、OpenCode 与 worker/reviewer 定义、模型有效性及真实探针响应并给修复建议。仅用户主动要求检查或调用 check 时使用。
---

# 环境与技能可用性自检

仅在用户主动要求时执行。全过程只读，不改代码或配置，探针后清理临时状态。

## 检查项

按顺序执行并记结果（`PASS` / `WARN` / `FAIL`）与证据：

1. **技能完整性**：核对 `main-worker`、`work-rules`、`perf-evidence` 及 `perf-evidence/references/experiment.md` 存在且可读。
2. **OpenCode 与子代理定义**：确认 `opencode --version` 可调用；读 `~/.config/opencode/opencode.jsonc`（或生效配置）检查 `agents.worker` 与 `agents.reviewer` 是否存在、`mode: "subagent"`、`model` 格式（`provider/model` 或 `provider/model#variant`）及 `reviewer` 只读编辑拒绝规则。
3. **模型存在性**：通过 `opencode models` 核对双方模型是否在可用列表中；不可列出时标 `WARN` 并以实测为准。
4. **真实响应探针**：向 `worker` 与 `reviewer` 各派发一次最小只读探针（要求仅回 `PONG`，不读写文件、不跑命令），记录 `PONG` 回复、耗时、退出状态、报错及实际模型核对。

## 输出格式

- **总体结论**：`可用` / `部分可用` / `不可用`
- **逐项结果**：4 项状态及关键事实（版本、配置路径、模型名、探针结果或报错摘要）
- **修改建议**：针对 `FAIL`/`WARN` 给可执行修复步骤（装/升 OpenCode、补 `opencode.jsonc`、改模型或鉴权、重跑 `scripts/install.sh`）；全通过写“无”。
