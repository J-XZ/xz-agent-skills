#!/usr/bin/env python3
"""Idempotently upsert or remove the managed OpenCode MCP server block in a project .codex/config.toml."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BEGIN_MARKER = "# BEGIN xz-agent-skills-opencode (managed by install.sh)"
END_MARKER = "# END xz-agent-skills-opencode"


def render_mcp_block(python_bin: str, script_path: str, opencode_bin: str) -> str:
    args = [script_path] + (["--opencode-bin", opencode_bin] if opencode_bin else [])
    lines = [
        BEGIN_MARKER,
        "[mcp_servers.xz-agent-skills-opencode]",
        f"command = {json.dumps(python_bin, ensure_ascii=False)}",
        f"args = {json.dumps(args, ensure_ascii=False)}",
        END_MARKER,
    ]
    return "\n".join(lines) + "\n"


def strip_managed_block(content: str) -> tuple[str, bool]:
    lines = content.splitlines(keepends=True)
    out: list[str] = []
    inside = False
    removed = False
    for line in lines:
        stripped = line.strip()
        if not inside and stripped == BEGIN_MARKER:
            inside = True
            removed = True
            continue
        if inside:
            if stripped == END_MARKER:
                inside = False
            continue
        out.append(line)
    if inside:
        raise ValueError(f"Unclosed managed block in config (missing {END_MARKER})")
    cleaned = "".join(out)
    while "\n\n\n" in cleaned:
        cleaned = cleaned.replace("\n\n\n", "\n\n")
    return cleaned, removed


def upsert_config(config_path: Path, python_bin: str, script_path: str, opencode_bin: str) -> str:
    block = render_mcp_block(python_bin, script_path, opencode_bin)
    existing = config_path.read_text(encoding="utf-8") if config_path.is_file() else ""
    stripped, _ = strip_managed_block(existing)
    base = stripped.rstrip("\n")
    new_content = f"{base}\n\n{block}" if base else block
    if new_content == existing:
        return "unchanged"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(new_content, encoding="utf-8")
    return "updated" if existing else "created"


def remove_config(config_path: Path) -> str:
    if not config_path.is_file():
        return "absent"
    existing = config_path.read_text(encoding="utf-8")
    cleaned, removed = strip_managed_block(existing)
    if not removed:
        return "unchanged"
    if not cleaned.strip():
        config_path.unlink()
        return "removed_file"
    config_path.write_text(cleaned.rstrip("\n") + "\n", encoding="utf-8")
    return "removed_block"


def main() -> int:
    parser = argparse.ArgumentParser(description="Manage xz-agent-skills-opencode block in .codex/config.toml")
    sub = parser.add_subparsers(dest="action", required=True)

    p_upsert = sub.add_parser("upsert")
    p_upsert.add_argument("config_path")
    p_upsert.add_argument("--python-bin", required=True)
    p_upsert.add_argument("--script-path", required=True)
    p_upsert.add_argument("--opencode-bin", default="")

    p_remove = sub.add_parser("remove")
    p_remove.add_argument("config_path")

    args = parser.parse_args()
    try:
        if args.action == "upsert":
            status = upsert_config(Path(args.config_path), args.python_bin, args.script_path, args.opencode_bin)
        else:
            status = remove_config(Path(args.config_path))
    except (OSError, ValueError) as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return 1
    print(status)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
