#!/usr/bin/env python3
"""Render an Antigravity skill by applying a declarative overlay onto a base SKILL.md."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def extract_frontmatter_name(content: str) -> str | None:
    lines = content.splitlines()
    if not lines or lines[0] != "---":
        return None
    for line in lines[1:]:
        if line == "---":
            break
        if line.startswith("name:"):
            return line[len("name:") :].strip()
    return None


def apply_overlay(base_text: str, overlay_data: dict, overlay_label: str = "overlay") -> str:
    ops = overlay_data.get("operations")
    if not isinstance(ops, list) or not ops:
        raise ValueError(f"{overlay_label}: 'operations' must be a non-empty list")

    text = base_text
    for idx, op in enumerate(ops):
        if not isinstance(op, dict):
            raise ValueError(f"{overlay_label}: operation #{idx} must be an object")
        kind = op.get("op")
        if kind != "replace":
            raise ValueError(f"{overlay_label}: operation #{idx} has unsupported op '{kind}'")
        old = op.get("old")
        new = op.get("new")
        if not isinstance(old, str) or not old:
            raise ValueError(f"{overlay_label}: operation #{idx} requires non-empty string 'old'")
        if not isinstance(new, str):
            raise ValueError(f"{overlay_label}: operation #{idx} requires string 'new'")
        count = text.count(old)
        if count != 1:
            preview = old.splitlines()[0][:80]
            raise ValueError(
                f"{overlay_label}: operation #{idx} expected 1 match for {preview!r}, found {count}"
            )
        text = text.replace(old, new, 1)
    return text


def render_skill_file(base_path: Path, overlay_path: Path) -> str:
    base_text = base_path.read_text(encoding="utf-8")
    overlay_data = json.loads(overlay_path.read_text(encoding="utf-8"))
    if not isinstance(overlay_data, dict):
        raise ValueError(f"{overlay_path}: root JSON value must be an object")
    return apply_overlay(base_text, overlay_data, overlay_label=str(overlay_path))


def main() -> int:
    parser = argparse.ArgumentParser(description="Apply a SKILL.overlay.json onto a base SKILL.md.")
    parser.add_argument("base_skill", help="Path to base SKILL.md")
    parser.add_argument("overlay_json", help="Path to SKILL.overlay.json")
    parser.add_argument("-o", "--output", default=None, help="Output file path (optional)")
    parser.add_argument("--check-name", default=None, help="Verify rendered frontmatter name matches")
    args = parser.parse_args()

    try:
        rendered = render_skill_file(Path(args.base_skill), Path(args.overlay_json))
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return 1

    if args.check_name is not None:
        declared = extract_frontmatter_name(rendered)
        if declared != args.check_name:
            sys.stderr.write(
                f"Error: rendered frontmatter name {declared!r} does not match expected {args.check_name!r}\n"
            )
            return 1

    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
