from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
INSTALL_SCRIPT = REPO_ROOT / "scripts" / "install.sh"
sys.path.insert(0, str(REPO_ROOT / "special" / "shared"))
import codex_config  # noqa: E402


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
            self.assertTrue((plugin_dir / "mcp" / "codex_mcp.py").is_file())
            self.assertTrue((plugin_dir / "mcp" / "opencode_mcp.py").is_file())
            self.assertTrue((plugin_dir / "mcp" / "wait_job.py").is_file())

            mw_rendered = (plugin_dir / "skills" / "main-worker" / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("Codex + OpenCode 双 MCP 委派", mw_rendered)
            self.assertIn("codex_run", mw_rendered)
            self.assertFalse((plugin_dir / "skills" / "main-worker" / "SKILL.overlay.json").exists())

            pe_rendered = (plugin_dir / "skills" / "perf-evidence" / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("Codex", pe_rendered)
            self.assertIn("OpenCode", pe_rendered)
            self.assertFalse((plugin_dir / "skills" / "perf-evidence" / "SKILL.overlay.json").exists())

            mcp_cfg = json.loads((plugin_dir / "mcp_config.json").read_text(encoding="utf-8"))
            self.assertIn("xz-agent-skills-codex", mcp_cfg["mcpServers"])
            self.assertIn("xz-agent-skills-opencode", mcp_cfg["mcpServers"])

            proj_models = proj / ".agents" / "xz-agent-skills-models.json"
            local_models = REPO_ROOT / "special" / "shared" / "models.local.json"
            if local_models.is_file():
                self.assertTrue(proj_models.is_file())
                proj_models.write_text('{"stale":true}', encoding="utf-8")
                res_ag_again = self._run_install(xdg_home, "--special-antigravity", "--path", str(skills_dir))
                self.assertEqual(res_ag_again.returncode, 0, res_ag_again.stderr)
                self.assertEqual(proj_models.read_text(encoding="utf-8"), local_models.read_text(encoding="utf-8"))

            self.assertFalse((skills_dir / "main-worker").exists())
            self.assertTrue((custom_skill / "SKILL.md").is_file())

            res_back = self._run_install(xdg_home, "--path", str(skills_dir))
            self.assertEqual(res_back.returncode, 0, res_back.stderr)
            self.assertFalse(plugin_dir.exists())
            self.assertTrue((skills_dir / "main-worker" / "SKILL.md").is_file())
            self.assertTrue((custom_skill / "SKILL.md").is_file())

    def test_codex_project_only_install_and_mode_switching(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            xdg_home = tmp_path / "xdg"
            proj = tmp_path / "myproj"
            skills_dir = proj / ".agents" / "skills"
            codex_cfg = proj / ".codex" / "config.toml"
            codex_cfg.parent.mkdir(parents=True)
            codex_cfg.write_text('model = "gpt-6.2-sol"\n', encoding="utf-8")

            res_no_path = self._run_install(xdg_home, "--special-codex")
            self.assertNotEqual(res_no_path.returncode, 0)

            res = self._run_install(xdg_home, "--special-codex", "--path", str(skills_dir))
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertFalse(xdg_home.exists())

            mw_md = (skills_dir / "main-worker" / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("Codex 原生子代理 `worker`", mw_md)
            self.assertFalse((skills_dir / "main-worker" / "SKILL.overlay.json").exists())

            mcp_dir = proj / ".agents" / "mcp" / "xz-agent-skills-opencode"
            self.assertTrue((mcp_dir / "opencode_mcp.py").is_file())
            self.assertTrue((mcp_dir / "wait_job.py").is_file())

            cfg_text = codex_cfg.read_text(encoding="utf-8")
            self.assertIn('model = "gpt-6.2-sol"', cfg_text)
            self.assertIn("[mcp_servers.xz-agent-skills-opencode]", cfg_text)
            self.assertIn(str((mcp_dir / "opencode_mcp.py").resolve()), cfg_text)

            worker_toml = proj / ".codex" / "agents" / "worker.toml"
            self.assertTrue(worker_toml.is_file())
            self.assertIn('model = "gpt-6-luna"', worker_toml.read_text(encoding="utf-8"))
            worker_toml.write_text('name = "worker"\nmodel = "stale-worker"\n', encoding="utf-8")

            res_again = self._run_install(xdg_home, "--special-codex", "--path", str(skills_dir))
            self.assertEqual(res_again.returncode, 0, res_again.stderr)
            self.assertIn('model = "gpt-6-luna"', worker_toml.read_text(encoding="utf-8"))

            res_ag = self._run_install(xdg_home, "--special-antigravity", "--path", str(skills_dir))
            self.assertEqual(res_ag.returncode, 0, res_ag.stderr)
            self.assertFalse(mcp_dir.exists())
            cfg_after = codex_cfg.read_text(encoding="utf-8")
            self.assertIn('model = "gpt-6.2-sol"', cfg_after)
            self.assertNotIn("[mcp_servers.xz-agent-skills-opencode]", cfg_after)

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

            for extra in ([], ["--special-antigravity"], ["--special-codex"]):
                res = self._run_install(xdg_home, *extra, "--dry-run", "--path", str(skills_dir))
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertIn("[dry-run]", res.stdout)
                self.assertFalse(xdg_home.exists())
                self.assertFalse((proj / ".agents").exists())
                self.assertFalse((proj / ".codex").exists())

    def test_codex_config_upsert_and_remove_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / ".codex" / "config.toml"
            self.assertEqual(codex_config.upsert_config(cfg, "/usr/bin/python3", "/p/mcp.py", "/bin/opencode"), "created")
            self.assertEqual(codex_config.upsert_config(cfg, "/usr/bin/python3", "/p/mcp.py", "/bin/opencode"), "unchanged")
            self.assertEqual(codex_config.remove_config(cfg), "removed_file")
            self.assertFalse(cfg.exists())


if __name__ == "__main__":
    unittest.main()
