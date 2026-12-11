---
name: check
description: 按需只读自检通用运行环境（支持 OpenCode、Pi 及其他兼容宿主）：默认检查技能完整性、当前宿主与 worker 子代理定义、模型有效性及真实探针响应并给修复建议；仅开启“认真模式”或明确要求时额外检查 reviewer。仅用户主动要求检查或调用 check 时使用。
---

# 环境与技能可用性自检

仅在用户主动要求时执行。全过程只读，不改代码或配置，探针后清理临时状态。**默认仅检查 `worker`，不检查 `reviewer`**；仅当用户明确开启“认真模式”或主动要求检查 `reviewer` 时，才额外检查 `reviewer`。

## 检查项

按顺序执行并记结果（`PASS` / `WARN` / `FAIL`）与证据：

1. **技能完整性**：核对 `main-worker`、`work-rules`、`perf-evidence` 及 `perf-evidence/references/experiment.md` 存在且可读。
2. **宿主与子代理定义**：识别当前宿主并核对 `worker` 定义（仅认真模式或指定检查时额外核对 `reviewer` 定义及其只读限制）：
   - **OpenCode**：确认 `opencode --version` 可调用；读 `~/.config/opencode/opencode.jsonc`（或项目生效配置）检查 `agents.worker`（认真模式加查 `agents.reviewer` 及只读编辑拒绝规则）。
   - **Pi**：确认 `pi --version` 可调用且已启用子代理扩展；读 `.pi/agents/` 或 `~/.pi/agent/agents/`（遵循 `PI_CODING_AGENT_DIR`）检查 `worker` 定义（认真模式加查 `reviewer` 及其只读工具限制）。
   - **其他兼容宿主**：检查宿主实际提供的子代理能力及 `worker`（认真模式加查 `reviewer`）角色配置。
3. **模型可用性**：按当前宿主支持的方式核对 `worker` 模型是否在可用列表中（如 OpenCode 可用 `opencode models`，Pi 可核对已配置提供商与模型）；认真模式同步核对 `reviewer` 模型。无法静态列出时标 `WARN` 并以实测为准。
4. **真实响应探针**：通过当前宿主的子代理机制向 `worker`（仅认真模式或指定检查时加派 `reviewer`）派发一次最小只读探针（要求仅回 `PONG`，不读写文件、不跑命令），记录 `PONG` 回复、耗时、退出状态、报错及实际模型核对。

## 输出格式

- **总体结论**：`可用` / `部分可用` / `不可用`
- **逐项结果**：4 项状态及关键事实（识别到的宿主、版本、配置路径、模型名、探针结果或报错摘要；未开启认真模式时注明 `reviewer` 默认跳过）
- **修改建议**：针对 `FAIL`/`WARN` 按当前宿主给可执行修复步骤（装/升宿主或启用 Pi 子代理扩展、补齐 `worker` 配置、修正模型或鉴权、重跑 `scripts/install.sh`）；全通过写“无”。
