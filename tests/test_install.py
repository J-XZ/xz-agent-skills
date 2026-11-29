from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
INSTALL_SCRIPT = REPO_ROOT / "scripts" / "install.sh"


class TestInstallScript(unittest.TestCase):
    def _run_install(self, xdg_home: Path, *args: str) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env["XDG_DATA_HOME"] = str(xdg_home)
        return subprocess.run(
            ["bash", str(INSTALL_SCRIPT), *args],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )

    def test_standard_antigravity_roundtrip_and_custom_skill_preservation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            xdg_home = tmp_path / "xdg"
            proj = tmp_path / "myproj"
            skills_dir = proj / ".agents" / "skills"
            custom_skill = skills_dir / "my-custom"
            custom_skill.mkdir(parents=True)
            (custom_skill / "SKILL.md").write_text("custom\n", encoding="utf-8")

            res = self._run_install(xdg_home, "--path", str(skills_dir))
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertTrue((skills_dir / "main-worker" / "SKILL.md").is_file())
            self.assertTrue((skills_dir / "clean-gpt" / "SKILL.md").is_file())
            self.assertTrue((custom_skill / "SKILL.md").is_file())

            res_ag = self._run_install(xdg_home, "--special-antigravity", "--path", str(skills_dir))
            self.assertEqual(res_ag.returncode, 0, res_ag.stderr)

            plugin_dir = proj / ".agents" / "plugins" / "xz-agent-skills"
            self.assertTrue((plugin_dir / "plugin.json").is_file())
            self.assertTrue((plugin_dir / "mcp" / "opencode_mcp.py").is_file())
            self.assertTrue((plugin_dir / "mcp" / "wait_job.py").is_file())

            mw_rendered = (plugin_dir / "skills" / "main-worker" / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("OpenCode MCP 委派", mw_rendered)
            self.assertFalse((plugin_dir / "skills" / "main-worker" / "SKILL.overlay.json").exists())

            pe_rendered = (plugin_dir / "skills" / "perf-evidence" / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("OpenCode MCP", pe_rendered)
            self.assertFalse((plugin_dir / "skills" / "perf-evidence" / "SKILL.overlay.json").exists())

            mcp_cfg = json.loads((plugin_dir / "mcp_config.json").read_text(encoding="utf-8"))
            self.assertIn("xz-agent-skills-opencode", mcp_cfg["mcpServers"])

            proj_models = proj / ".agents" / "xz-agent-skills-models.json"
            if (REPO_ROOT / "special" / "antigravity" / "models.local.json").is_file():
                self.assertTrue(proj_models.is_file())
            custom_models_content = json.dumps({"worker": {"model": "custom/w"}, "reviewer": {"model": "custom/r"}})
            proj_models.write_text(custom_models_content, encoding="utf-8")

            res_ag_again = self._run_install(xdg_home, "--special-antigravity", "--path", str(skills_dir))
            self.assertEqual(res_ag_again.returncode, 0, res_ag_again.stderr)
            self.assertEqual(proj_models.read_text(encoding="utf-8"), custom_models_content)

            self.assertFalse((skills_dir / "main-worker").exists())
            self.assertTrue((custom_skill / "SKILL.md").is_file())

            res_back = self._run_install(xdg_home, "--path", str(skills_dir))
            self.assertEqual(res_back.returncode, 0, res_back.stderr)
            self.assertFalse(plugin_dir.exists())
            self.assertEqual(proj_models.read_text(encoding="utf-8"), custom_models_content)
            self.assertTrue((skills_dir / "main-worker" / "SKILL.md").is_file())
            self.assertTrue((custom_skill / "SKILL.md").is_file())

    def test_refuses_to_overwrite_unmanaged_skill_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            xdg_home = tmp_path / "xdg"
            proj = tmp_path / "myproj"
            unmanaged = proj / ".agents" / "skills" / "bro"
            unmanaged.mkdir(parents=True)
            (unmanaged / "SKILL.md").write_text("user owned\n", encoding="utf-8")

            res = self._run_install(xdg_home, "--path", str(proj / ".agents" / "skills"))
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("Unmanaged destination", res.stderr)
            self.assertEqual((unmanaged / "SKILL.md").read_text(encoding="utf-8"), "user owned\n")

    def test_dry_run_makes_no_filesystem_changes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            xdg_home = tmp_path / "xdg"
            proj = tmp_path / "myproj"
            proj.mkdir()
            skills_dir = proj / ".agents" / "skills"

            res_std = self._run_install(xdg_home, "--dry-run", "--path", str(skills_dir))
            self.assertEqual(res_std.returncode, 0, res_std.stderr)
            self.assertIn("[dry-run]", res_std.stdout)
            self.assertFalse(xdg_home.exists())
            self.assertFalse((proj / ".agents").exists())

            res_ag = self._run_install(xdg_home, "--special-antigravity", "--dry-run", "--path", str(skills_dir))
            self.assertEqual(res_ag.returncode, 0, res_ag.stderr)
            self.assertIn("[dry-run]", res_ag.stdout)
            self.assertFalse(xdg_home.exists())
            self.assertFalse((proj / ".agents").exists())


if __name__ == "__main__":
    unittest.main()
