from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
MCP_DIR = REPO_ROOT / "special" / "shared" / "mcp"
MCP_SCRIPT = MCP_DIR / "opencode_mcp.py"
WAIT_SCRIPT = MCP_DIR / "wait_job.py"

sys.path.insert(0, str(MCP_DIR))
import opencode_mcp  # noqa: E402
import wait_job  # noqa: E402


FAKE_OPENCODE_SCRIPT = """#!/usr/bin/env python3
import json
import sys
import time
from pathlib import Path

args = sys.argv[1:]
prompt = args[-1] if args else ""

def emit(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\\n")
    sys.stdout.flush()

if prompt.startswith("SLEEP:"):
    secs = float(prompt.split(":", 1)[1])
    emit({"type": "text", "sessionID": "sess-sleep", "part": {"id": "p1", "type": "text", "text": "working"}})
    time.sleep(secs)
    emit({"type": "text", "sessionID": "sess-sleep", "part": {"id": "p1", "type": "text", "text": "STATUS: DONE"}})
    sys.exit(0)

if prompt.startswith("MODIFY:"):
    target = Path(prompt.split(":", 1)[1])
    target.write_text("tampered-during-review\\n", encoding="utf-8")
    emit({"type": "text", "sessionID": "sess-mod", "part": {"id": "p1", "type": "text", "text": "VERDICT: APPROVED"}})
    sys.exit(0)

if prompt == "CLEAN_REVIEW":
    emit({"type": "text", "sessionID": "sess-clean", "part": {"id": "p1", "type": "text", "text": "VERDICT: APPROVED"}})
    sys.exit(0)

emit({"type": "text", "sessionID": "sess-default", "part": {"id": "p1", "type": "text", "text": "STATUS: DONE"}})
"""


def write_fake_opencode(directory: Path) -> Path:
    script = directory / "fake_opencode"
    script.write_text(FAKE_OPENCODE_SCRIPT, encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script


def init_git_repo(repo_dir: Path) -> Path:
    subprocess.run(["git", "init", "-q"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=repo_dir, check=True)
    tracked = repo_dir / "app.py"
    tracked.write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=repo_dir, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo_dir, check=True)
    return tracked


class MCPClient:
    def __init__(self, fake_bin: Path, runtime_dir: Path) -> None:
        env = os.environ.copy()
        env["XZ_OPENCODE_MCP_RUNTIME_DIR"] = str(runtime_dir)
        self.proc = subprocess.Popen(
            [sys.executable, str(MCP_SCRIPT), "--opencode-bin", str(fake_bin)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            env=env,
        )
        self._lock = threading.Lock()
        self._responses: dict[int, dict] = {}
        self._notifications: list[dict] = []
        self._cond = threading.Condition(self._lock)
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

    def _read_loop(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            line = line.strip()
            if not line:
                continue
            msg = json.loads(line)
            with self._cond:
                req_id = msg.get("id")
                if req_id is not None:
                    self._responses[req_id] = msg
                else:
                    self._notifications.append(msg)
                self._cond.notify_all()

    def send(self, req_id: int, method: str, params: dict | None = None) -> None:
        assert self.proc.stdin is not None
        payload: dict = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            payload["params"] = params
        self.proc.stdin.write(json.dumps(payload) + "\n")
        self.proc.stdin.flush()

    def wait_response(self, req_id: int, timeout: float = 10.0) -> dict:
        deadline = time.monotonic() + timeout
        with self._cond:
            while req_id not in self._responses:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"Timed out waiting for response id={req_id}")
                self._cond.wait(timeout=remaining)
            return self._responses.pop(req_id)

    def wait_notification(self, predicate, timeout: float = 10.0) -> dict:
        deadline = time.monotonic() + timeout
        with self._cond:
            while True:
                for idx, item in enumerate(self._notifications):
                    if predicate(item):
                        return self._notifications.pop(idx)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Timed out waiting for MCP notification")
                self._cond.wait(timeout=remaining)

    def call_tool(self, req_id: int, name: str, arguments: dict, timeout: float = 10.0) -> dict:
        self.send(req_id, "tools/call", {"name": name, "arguments": arguments})
        resp = self.wait_response(req_id, timeout=timeout)
        text = resp["result"]["content"][0]["text"]
        return json.loads(text)

    def run_and_collect(self, base_id: int, arguments: dict) -> dict:
        started = self.call_tool(base_id, "opencode_run", arguments)
        if "error" in started:
            return started
        job_id = started["job_id"]
        if started["status"] == "running":
            self.wait_notification(
                lambda m: m.get("method") == "notifications/message"
                and m.get("params", {}).get("data", {}).get("job_id") == job_id,
                timeout=10.0,
            )
        return self.call_tool(base_id + 100, "opencode_status", {"job_id": job_id})

    def close(self) -> None:
        if self.proc.stdin and not self.proc.stdin.closed:
            self.proc.stdin.close()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=3)
        finally:
            if self.proc.stdout and not self.proc.stdout.closed:
                self.proc.stdout.close()
            if self.proc.stderr and not self.proc.stderr.closed:
                self.proc.stderr.close()


class TestOpencodeMCP(unittest.TestCase):
    def test_no_duration_assumptions_or_polling_in_mcp_sources(self) -> None:
        mcp_src = MCP_SCRIPT.read_text(encoding="utf-8")
        wait_src = WAIT_SCRIPT.read_text(encoding="utf-8")
        self.assertNotIn("wait_seconds", mcp_src)
        self.assertNotIn("MAX_WAIT_SECONDS", mcp_src)
        self.assertNotIn("time.sleep", wait_src)

    def test_parse_events_and_outcome(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            events = tmp_path / "events.jsonl"
            stderr = tmp_path / "stderr.log"
            events.write_text(
                "\n".join(
                    [
                        json.dumps(
                            {
                                "type": "text",
                                "sessionID": "s-123",
                                "providerID": "prov",
                                "modelID": "m1",
                                "part": {"id": "p1", "type": "text", "text": "step 1"},
                            }
                        ),
                        json.dumps(
                            {
                                "type": "text",
                                "part": {"id": "p1", "type": "text", "text": "step 1 final\nSTATUS: DONE"},
                            }
                        ),
                        json.dumps({"type": "error", "message": "minor warning"}),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            stderr.write_text("stderr line\n", encoding="utf-8")

            parsed = opencode_mcp._parse_events(events, stderr)
            self.assertEqual(parsed["session_id"], "s-123")
            self.assertEqual(parsed["model_reported"], "prov/m1")
            self.assertEqual(parsed["assistant_text"], "step 1 final\nSTATUS: DONE")
            self.assertEqual(parsed["errors"], ["minor warning"])
            self.assertEqual(parsed["stderr_tail"], "stderr line")
            self.assertEqual(opencode_mcp._detect_outcome(parsed["assistant_text"]), "DONE")

    def test_async_launch_nonblocking_control_and_stop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_bin = write_fake_opencode(tmp_path)
            runtime_dir = tmp_path / "runtime"
            workdir = tmp_path / "proj"
            workdir.mkdir()

            client = MCPClient(fake_bin, runtime_dir)
            try:
                client.send(1, "initialize", {"protocolVersion": "2025-03-26"})
                init_resp = client.wait_response(1)
                self.assertIn("logging", init_resp["result"]["capabilities"])

                t0 = time.monotonic()
                started = client.call_tool(
                    2,
                    "opencode_run",
                    {
                        "role": "worker",
                        "workdir": str(workdir),
                        "model": "test/model",
                        "prompt": "SLEEP:3",
                    },
                )
                self.assertLess(time.monotonic() - t0, 1.0)
                self.assertEqual(started["status"], "running")
                job_id = started["job_id"]

                client.send(3, "ping")
                self.assertEqual(client.wait_response(3, timeout=1.5)["result"], {})

                jobs_res = client.call_tool(4, "opencode_list_jobs", {}, timeout=1.5)
                self.assertEqual(len(jobs_res["jobs"]), 1)
                self.assertEqual(jobs_res["jobs"][0]["status"], "running")

                stop_res = client.call_tool(5, "opencode_stop", {"job_id": job_id}, timeout=5.0)
                self.assertEqual(stop_res["status"], "stopped")
            finally:
                client.close()

    def test_wait_job_discover_sockets_skips_dead_pids(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runtime_dir = Path(tmp)
            live_sock = runtime_dir / f"notify-{os.getpid()}.sock"
            dead_sock = runtime_dir / "notify-99999999.sock"
            fallback_sock = runtime_dir / "notify.sock"
            fallback_sock.write_text("", encoding="utf-8")
            dead_sock.write_text("", encoding="utf-8")
            live_sock.write_text("", encoding="utf-8")
            os.utime(fallback_sock, (1000, 1000))
            os.utime(live_sock, (2000, 2000))

            found = wait_job._discover_sockets(runtime_dir)
            self.assertEqual(found, [live_sock, fallback_sock])

    def test_wait_job_auto_discovers_pid_socket(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_bin = write_fake_opencode(tmp_path)
            runtime_dir = tmp_path / "runtime"
            workdir = tmp_path / "proj"
            workdir.mkdir()

            client = MCPClient(fake_bin, runtime_dir)
            try:
                run_payload = client.call_tool(
                    1,
                    "opencode_run",
                    {
                        "role": "worker",
                        "workdir": str(workdir),
                        "model": "test/model",
                        "prompt": "SLEEP:0.35",
                    },
                )
                if run_payload["notify_socket"] is None:
                    self.skipTest("AF_UNIX socket bind is restricted in this environment")
                job_id = run_payload["job_id"]

                env = os.environ.copy()
                env["XZ_OPENCODE_MCP_RUNTIME_DIR"] = str(runtime_dir)
                wait_res = subprocess.run(
                    [sys.executable, str(WAIT_SCRIPT), job_id],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    env=env,
                    check=False,
                )
                self.assertEqual(wait_res.returncode, 0, wait_res.stderr)
                self.assertEqual(wait_res.stdout.strip(), f"{job_id} completed 0")
            finally:
                client.close()

    def test_async_event_notification_and_kernel_done_file_wait(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_bin = write_fake_opencode(tmp_path)
            runtime_dir = tmp_path / "runtime"
            workdir = tmp_path / "proj"
            workdir.mkdir()

            client = MCPClient(fake_bin, runtime_dir)
            try:
                run_payload = client.call_tool(
                    1,
                    "opencode_run",
                    {
                        "role": "worker",
                        "workdir": str(workdir),
                        "model": "test/model",
                        "prompt": "SLEEP:0.3",
                    },
                )
                self.assertEqual(run_payload["status"], "running")
                job_id = run_payload["job_id"]
                done_path = run_payload["done_path"]
                self.assertIn("--done-file", run_payload["wait_command"])

                wait_res = subprocess.run(
                    [sys.executable, str(WAIT_SCRIPT), job_id, "--done-file", done_path],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
                self.assertEqual(wait_res.returncode, 0, wait_res.stderr)
                self.assertEqual(wait_res.stdout.strip(), f"{job_id} completed 0")

                notif = client.wait_notification(
                    lambda m: m.get("method") == "notifications/message"
                    and m.get("params", {}).get("data", {}).get("job_id") == job_id,
                    timeout=5.0,
                )
                data = notif["params"]["data"]
                self.assertEqual(data["event"], "job_finished")
                self.assertEqual(data["status"], "completed")
                self.assertEqual(data["exit_code"], 0)
            finally:
                client.close()

    def test_reviewer_detects_tampering_on_already_dirty_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_bin = write_fake_opencode(tmp_path)
            runtime_dir = tmp_path / "runtime"
            repo = tmp_path / "repo"
            repo.mkdir()
            tracked = init_git_repo(repo)
            tracked.write_text("x = 2\n", encoding="utf-8")

            client = MCPClient(fake_bin, runtime_dir)
            try:
                clean = client.run_and_collect(
                    1,
                    {
                        "role": "reviewer",
                        "workdir": str(repo),
                        "model": "test/model",
                        "prompt": "CLEAN_REVIEW",
                    },
                )
                self.assertTrue(clean["review_write_check_available"])
                self.assertEqual(clean["workdir_changes_during_review"], [])
                self.assertNotIn("reviewer_modified_workdir", clean["attention_reasons"])

                tampered = client.run_and_collect(
                    2,
                    {
                        "role": "reviewer",
                        "workdir": str(repo),
                        "model": "test/model",
                        "prompt": f"MODIFY:{tracked}",
                    },
                )
                self.assertTrue(tampered["review_write_check_available"])
                self.assertTrue(
                    any("app.py" in item for item in tampered["workdir_changes_during_review"]),
                    tampered["workdir_changes_during_review"],
                )
                self.assertIn("reviewer_modified_workdir", tampered["attention_reasons"])
                self.assertTrue(tampered["needs_attention"])
            finally:
                client.close()

    def test_reviewer_reports_unavailable_check_in_non_git_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_bin = write_fake_opencode(tmp_path)
            runtime_dir = tmp_path / "runtime"
            non_git = tmp_path / "plain"
            non_git.mkdir()

            client = MCPClient(fake_bin, runtime_dir)
            try:
                res = client.run_and_collect(
                    1,
                    {
                        "role": "reviewer",
                        "workdir": str(non_git),
                        "model": "test/model",
                        "prompt": "CLEAN_REVIEW",
                    },
                )
                self.assertFalse(res["review_write_check_available"])
            finally:
                client.close()

    def test_project_models_config_resolution_and_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_bin = write_fake_opencode(tmp_path)
            runtime_dir = tmp_path / "runtime"
            repo = tmp_path / "repo"
            repo.mkdir()
            init_git_repo(repo)
            subdir = repo / "nested" / "pkg"
            subdir.mkdir(parents=True)

            client = MCPClient(fake_bin, runtime_dir)
            try:
                missing = client.run_and_collect(
                    1,
                    {
                        "role": "worker",
                        "workdir": str(subdir),
                        "prompt": "PING",
                    },
                )
                self.assertIn("error", missing)
                self.assertIn("xz-agent-skills-models.json", missing["error"])

                cfg_path = repo / ".agents" / "xz-agent-skills-models.json"
                cfg_path.parent.mkdir(parents=True, exist_ok=True)
                cfg_path.write_text(
                    json.dumps(
                        {
                            "worker": {"model": "proj/cheap#low"},
                            "reviewer": {"model": "proj/mid#high", "agent": "readonly-rev"},
                        }
                    ),
                    encoding="utf-8",
                )

                from_subdir = client.run_and_collect(
                    2,
                    {
                        "role": "reviewer",
                        "workdir": str(subdir),
                        "prompt": "CLEAN_REVIEW",
                    },
                )
                self.assertEqual(from_subdir["model_requested"], "proj/mid#high")
                self.assertEqual(from_subdir["agent"], "readonly-rev")
                self.assertEqual(from_subdir["model_source"], "project_config")
                self.assertEqual(from_subdir["models_config_path"], str(cfg_path.resolve()))

                override = client.run_and_collect(
                    3,
                    {
                        "role": "worker",
                        "workdir": str(subdir),
                        "model": "explicit/fast#x",
                        "prompt": "PING",
                    },
                )
                self.assertEqual(override["model_requested"], "explicit/fast#x")
                self.assertEqual(override["model_source"], "arg")
                self.assertIsNone(override["models_config_path"])
            finally:
                client.close()


if __name__ == "__main__":
    unittest.main()
