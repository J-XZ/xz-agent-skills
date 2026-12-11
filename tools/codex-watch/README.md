# codex-watch

独立命令行工具（不随 skill 自动安装），以 `tail -f` 方式实时流式读取并解析无头 Codex CLI 的 `events.jsonl` 为人类易读终端输出。纯 Rust 标准库实现，零外部 crate 依赖。

## 编译与安装

```bash
./build.sh              # 仅编译到 target/release/codex-watch
./install.sh            # 编译并安装到 ~/.local/bin/codex-watch
./install.sh --dir /usr/local/bin
```

## 用法

仅接受 **1 个参数**（本地）或 **3 个参数**（SSH 远程）：

```bash
# 1 个参数：本地作业目录（自动读取其中的 events.jsonl）
codex-watch /tmp/xz-codex-mcp-501/f86c2bf856bf/

# 3 个参数：SSH 远程作业目录 + user + host
codex-watch /tmp/xz-codex-mcp-0/f86c2bf856bf/ root 10.0.0.1
```

设置 `NO_COLOR=1` 或重定向到管道时自动关闭 ANSI 颜色。
