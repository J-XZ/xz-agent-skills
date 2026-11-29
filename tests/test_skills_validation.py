from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "special" / "antigravity"))
import render_skill  # noqa: E402

SKILL_NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")


def parse_frontmatter(content: str) -> dict[str, str]:
    lines = content.splitlines()
    if not lines or lines[0] != "---":
        return {}
    fields: dict[str, str] = {}
    for line in lines[1:]:
        if line == "---":
            return fields
        if ":" in line:
            key, val = line.split(":", 1)
            fields[key.strip()] = val.strip()
    return {}


class TestSkillsValidation(unittest.TestCase):
    def test_base_skills_frontmatter(self) -> None:
        skills_dir = REPO_ROOT / "agents" / "skills"
        skill_dirs = sorted(p for p in skills_dir.iterdir() if p.is_dir())
        self.assertGreater(len(skill_dirs), 0)

        for skill_dir in skill_dirs:
            name = skill_dir.name
            self.assertRegex(name, SKILL_NAME_RE)
            self.assertLessEqual(len(name), 64)
            skill_md = skill_dir / "SKILL.md"
            self.assertTrue(skill_md.is_file(), f"Missing SKILL.md in {skill_dir}")
            fm = parse_frontmatter(skill_md.read_text(encoding="utf-8"))
            self.assertEqual(fm.get("name"), name, f"Frontmatter name mismatch in {skill_md}")
            self.assertTrue(fm.get("description"), f"Missing description in {skill_md}")

    def test_antigravity_overrides_and_overlays(self) -> None:
        base_dir = REPO_ROOT / "agents" / "skills"
        special_dir = REPO_ROOT / "special" / "antigravity" / "agents" / "skills"
        override_dirs = sorted(p for p in special_dir.iterdir() if p.is_dir())
        self.assertGreater(len(override_dirs), 0)

        for override_dir in override_dirs:
            name = override_dir.name
            base_md = base_dir / name / "SKILL.md"
            self.assertTrue(base_md.is_file(), f"Override {name} has no matching base skill")

            full_md = override_dir / "SKILL.md"
            overlay_json = override_dir / "SKILL.overlay.json"
            self.assertNotEqual(
                full_md.is_file(),
                overlay_json.is_file(),
                f"{override_dir} must contain either SKILL.md or SKILL.overlay.json, not both or neither",
            )

            if overlay_json.is_file():
                rendered = render_skill.render_skill_file(base_md, overlay_json)
            else:
                rendered = full_md.read_text(encoding="utf-8")

            fm = parse_frontmatter(rendered)
            self.assertEqual(fm.get("name"), name)
            self.assertTrue(fm.get("description"))

    def test_overlay_fails_fast_on_drift(self) -> None:
        with self.assertRaises(ValueError):
            render_skill.apply_overlay(
                "hello world",
                {"operations": [{"op": "replace", "old": "nonexistent", "new": "x"}]},
            )
        with self.assertRaises(ValueError):
            render_skill.apply_overlay(
                "dup dup",
                {"operations": [{"op": "replace", "old": "dup", "new": "x"}]},
            )

    def test_plugin_manifest_valid(self) -> None:
        manifest = json.loads(
            (REPO_ROOT / "special" / "antigravity" / "plugin.json").read_text(encoding="utf-8")
        )
        for key in ("name", "displayName", "description", "version"):
            self.assertTrue(manifest.get(key), f"plugin.json missing {key}")


if __name__ == "__main__":
    unittest.main()
