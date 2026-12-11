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
CODEX_MCP_DIR = REPO_ROOT / "special" / "antigravity" / "mcp"
CODEX_MCP_SCRIPT = CODEX_MCP_DIR / "codex_mcp.py"
WAIT_SCRIPT = REPO_ROOT / "special" / "shared" / "mcp" / "wait_job.py"

sys.path.insert(0, str(CODEX_MCP_DIR))
import codex_mcp  # noqa: E402


FAKE_CODEX_SCRIPT = """#!/usr/bin/env python3
import json
import sys
import time
from pathlib import Path

args = sys.argv[1:]
last_msg_path = None
for idx, tok in enumerate(args):
    if tok in ("-o", "--output-last-message") and idx + 1 < len(args):
        last_msg_path = Path(args[idx + 1])

prompt = args[-1] if args else ""
is_resume = len(args) >= 2 and args[0] == "exec" and args[1] == "resume"

def emit(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\\n")
    sys.stdout.flush()

def finish(thread_id, text):
    emit({"type": "thread.started", "thread_id": thread_id})
    emit({"type": "item.completed", "item": {"id": "msg-1", "type": "agent_message", "text": text}})
    emit({"type": "turn.completed"})
    if last_msg_path is not None:
        last_msg_path.write_text(text + "\\n", encoding="utf-8")

if prompt.startswith("SLEEP:"):
    parts = prompt.split(":")
    secs = float(parts[1])
    tag = parts[2] if len(parts) > 2 else "job"
    emit({"type": "thread.started", "thread_id": f"thr-{tag}"})
    time.sleep(secs)
    finish(f"thr-{tag}", f"finished {tag}\\nSTATUS: DONE")
    sys.exit(0)

if "ECHO_ARGS" in prompt:
    summary = json.dumps({"resume": is_resume, "args": args}, ensure_ascii=False)
    finish("thr-args", f"{summary}\\nSTATUS: DONE")
    sys.exit(0)

if prompt == "FAIL":
    emit({"type": "thread.started", "thread_id": "thr-fail"})
    emit({"type": "turn.failed", "error": {"message": "synthetic failure"}})
    sys.exit(1)

finish("thr-default", "PONG\\nSTATUS: DONE")
"""


def write_fake_codex(directory: Path) -> Path:
    script = directory / "fake_codex"
    script.write_text(FAKE_CODEX_SCRIPT, encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script


def init_git_repo(repo_dir: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=repo_dir, check=True)


class CodexMCPClient:
    def __init__(self, fake_bin: Path, runtime_dir: Path) -> None:
        env = os.environ.copy()
        env["XZ_CODEX_MCP_RUNTIME_DIR"] = str(runtime_dir)
        self.proc = subprocess.Popen(
            [sys.executable, str(CODEX_MCP_SCRIPT), "--codex-bin", str(fake_bin)],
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
        started = self.call_tool(base_id, "codex_run", arguments)
        if "error" in started:
            return started
        job_id = started["job_id"]
        if started["status"] == "running":
            self.wait_notification(
                lambda m: m.get("method") == "notifications/message"
                and m.get("params", {}).get("data", {}).get("job_id") == job_id,
                timeout=10.0,
            )
        return self.call_tool(base_id + 100, "codex_status", {"job_id": job_id})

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


class TestCodexMCP(unittest.TestCase):
    def test_no_duration_assumptions_or_polling_in_codex_mcp(self) -> None:
        src = CODEX_MCP_SCRIPT.read_text(encoding="utf-8")
        self.assertNotIn("wait_seconds", src)
        self.assertNotIn("MAX_WAIT_SECONDS", src)
        self.assertNotIn("time.sleep", src)

    def test_parse_codex_jsonl_and_last_message_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            events = tmp_path / "events.jsonl"
            stderr = tmp_path / "stderr.log"
            last_msg = tmp_path / "last_message.txt"
            events.write_text(
                "\n".join(
                    [
                        json.dumps({"type": "thread.started", "thread_id": "thr-xyz"}),
                        json.dumps(
                            {
                                "type": "item.completed",
                                "item": {"id": "i1", "type": "agent_message", "text": "done\nSTATUS: DONE"},
                            }
                        ),
                        json.dumps({"type": "error", "message": "warn msg"}),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            stderr.write_text("Reading additional input from stdin...\nerr line\n", encoding="utf-8")

            parsed = codex_mcp._parse_events(events, stderr, last_msg)
            self.assertEqual(parsed["session_id"], "thr-xyz")
            self.assertEqual(parsed["assistant_text"], "done\nSTATUS: DONE")
            self.assertEqual(parsed["errors"], ["warn msg"])
            self.assertEqual(parsed["stderr_tail"], "err line")
            self.assertEqual(codex_mcp._detect_outcome(parsed["assistant_text"]), "DONE")

            last_msg.write_text("from last message\nSTATUS: BLOCKED\n", encoding="utf-8")
            parsed2 = codex_mcp._parse_events(events, stderr, last_msg)
            self.assertEqual(parsed2["assistant_text"], "from last message\nSTATUS: BLOCKED")
            self.assertEqual(codex_mcp._detect_outcome(parsed2["assistant_text"]), "BLOCKED")

    def test_concurrent_jobs_event_notifications_and_stop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_bin = write_fake_codex(tmp_path)
            runtime_dir = tmp_path / "runtime"
            workdir = tmp_path / "proj"
            workdir.mkdir()

            client = CodexMCPClient(fake_bin, runtime_dir)
            try:
                client.send(1, "initialize", {"protocolVersion": "2025-03-26"})
                init_resp = client.wait_response(1)
                self.assertIn("logging", init_resp["result"]["capabilities"])
                self.assertEqual(init_resp["result"]["serverInfo"]["name"], "xz-agent-skills-codex")

                t0 = time.monotonic()
                job_a = client.call_tool(
                    2,
                    "codex_run",
                    {"workdir": str(workdir), "model": "gpt-6-luna#max", "prompt": "SLEEP:0.3:a"},
                )
                job_b = client.call_tool(
                    3,
                    "codex_run",
                    {"workdir": str(workdir), "model": "gpt-6-luna", "reasoning_effort": "high", "prompt": "SLEEP:0.45:b"},
                )
                job_c = client.call_tool(
                    4,
                    "codex_run",
                    {"workdir": str(workdir), "model": "gpt-6-luna", "prompt": "SLEEP:5:c"},
                )
                self.assertLess(time.monotonic() - t0, 1.0)
                self.assertEqual(job_a["status"], "running")
                self.assertEqual(job_b["status"], "running")
                self.assertEqual(job_c["status"], "running")

                listed = client.call_tool(5, "codex_list_jobs", {})
                self.assertEqual(len(listed["jobs"]), 3)

                stop_c = client.call_tool(6, "codex_stop", {"job_id": job_c["job_id"]})
                self.assertEqual(stop_c["status"], "stopped")

                wait_a = subprocess.run(
                    [sys.executable, str(WAIT_SCRIPT), job_a["job_id"], "--done-file", job_a["done_path"]],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
                self.assertEqual(wait_a.returncode, 0, wait_a.stderr)
                self.assertEqual(wait_a.stdout.strip(), f"{job_a['job_id']} completed 0")

                notif_a = client.wait_notification(
                    lambda m: m.get("method") == "notifications/message"
                    and m.get("params", {}).get("data", {}).get("job_id") == job_a["job_id"],
                    timeout=5.0,
                )
                notif_b = client.wait_notification(
                    lambda m: m.get("method") == "notifications/message"
                    and m.get("params", {}).get("data", {}).get("job_id") == job_b["job_id"],
                    timeout=5.0,
                )
                self.assertEqual(notif_a["params"]["logger"], "xz-agent-skills-codex")
                self.assertEqual(notif_a["params"]["data"]["status"], "completed")
                self.assertEqual(notif_b["params"]["data"]["status"], "completed")

                st_a = client.call_tool(7, "codex_status", {"job_id": job_a["job_id"]})
                st_b = client.call_tool(8, "codex_status", {"job_id": job_b["job_id"]})
                self.assertEqual(st_a["session_id"], "thr-a")
                self.assertEqual(st_b["session_id"], "thr-b")
                self.assertEqual(st_a["reasoning_effort"], "max")
                self.assertEqual(st_b["reasoning_effort"], "high")
            finally:
                client.close()

    def test_project_config_handoff_and_resume_flags(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_bin = write_fake_codex(tmp_path)
            runtime_dir = tmp_path / "runtime"
            repo = tmp_path / "repo"
            repo.mkdir()
            init_git_repo(repo)
            subdir = repo / "src" / "pkg"
            subdir.mkdir(parents=True)
            handoff = repo / "handoff.md"
            handoff.write_text("TASK: test\n", encoding="utf-8")

            client = CodexMCPClient(fake_bin, runtime_dir)
            try:
                default_run = client.run_and_collect(1, {"workdir": str(subdir), "prompt": "ECHO_ARGS"})
                self.assertEqual(default_run["status"], "completed")
                self.assertEqual(default_run["model_requested"], "gpt-6.2-sol")
                self.assertEqual(default_run["reasoning_effort"], "high")
                self.assertEqual(default_run["model_source"], "default")
                self.assertIsNone(default_run["models_config_path"])

                cfg_path = repo / ".agents" / "xz-agent-skills-models.json"
                cfg_path.parent.mkdir(parents=True, exist_ok=True)
                cfg_path.write_text(
                    json.dumps(
                        {
                            "worker": {"model": "gpt-6-luna", "reasoning_effort": "max"},
                            "reviewer": {"model": "xzxz/group/flash#high"},
                        }
                    ),
                    encoding="utf-8",
                )

                fresh = client.run_and_collect(
                    2,
                    {
                        "workdir": str(subdir),
                        "handoff_file": str(handoff),
                        "prompt": "ECHO_ARGS",
                        "sandbox": "read-only",
                        "ephemeral": True,
                    },
                )
                self.assertEqual(fresh["status"], "completed")
                self.assertEqual(fresh["model_requested"], "gpt-6-luna")
                self.assertEqual(fresh["reasoning_effort"], "max")
                self.assertEqual(fresh["model_source"], "project_config")
                self.assertEqual(fresh["models_config_path"], str(cfg_path.resolve()))
                first_line = fresh["assistant_text"].splitlines()[0]
                echoed = json.loads(first_line)
                self.assertFalse(echoed["resume"])
                self.assertIn("--json", echoed["args"])
                self.assertIn("--ephemeral", echoed["args"])
                self.assertIn("read-only", echoed["args"])
                self.assertIn('model_reasoning_effort="max"', echoed["args"])
                self.assertIn(str(handoff.resolve()), echoed["args"][-1])

                resumed = client.run_and_collect(
                    3,
                    {
                        "workdir": str(subdir),
                        "session_id": "thr-prev",
                        "prompt": "ECHO_ARGS",
                    },
                )
                self.assertEqual(resumed["status"], "completed")
                echoed_resume = json.loads(resumed["assistant_text"].splitlines()[0])
                self.assertTrue(echoed_resume["resume"])
                self.assertIn("thr-prev", echoed_resume["args"])
                self.assertIn('sandbox_mode="workspace-write"', echoed_resume["args"])
            finally:
                client.close()

    def test_lean_receipt_and_multi_done_file_any_and_all_wait(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_bin = write_fake_codex(tmp_path)
            runtime_dir = tmp_path / "runtime"
            workdir = tmp_path / "proj"
            workdir.mkdir()

            client = CodexMCPClient(fake_bin, runtime_dir)
            try:
                client.send(
                    1,
                    "tools/call",
                    {
                        "name": "codex_run",
                        "arguments": {"workdir": str(workdir), "model": "gpt-6-luna", "prompt": "SLEEP:0.25:fast"},
                    },
                )
                raw_resp = client.wait_response(1)
                raw_text = raw_resp["result"]["content"][0]["text"]
                self.assertNotIn("\n  ", raw_text)
                fast = json.loads(raw_text)
                self.assertEqual(fast["status"], "running")
                self.assertNotIn("assistant_text", fast)
                self.assertNotIn("stderr_tail", fast)

                slow = client.call_tool(
                    2,
                    "codex_run",
                    {"workdir": str(workdir), "model": "gpt-6-luna", "prompt": "SLEEP:0.55:slow"},
                )
                self.assertEqual(slow["status"], "running")

                wait_any = subprocess.run(
                    [
                        sys.executable,
                        str(WAIT_SCRIPT),
                        "--done-file",
                        fast["done_path"],
                        "--done-file",
                        slow["done_path"],
                    ],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
                self.assertEqual(wait_any.returncode, 0, wait_any.stderr)
                self.assertEqual(wait_any.stdout.strip(), f"{fast['job_id']} completed 0")

                wait_all = subprocess.run(
                    [
                        sys.executable,
                        str(WAIT_SCRIPT),
                        "--all",
                        "--done-file",
                        fast["done_path"],
                        "--done-file",
                        slow["done_path"],
                    ],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
                self.assertEqual(wait_all.returncode, 0, wait_all.stderr)
                lines = set(wait_all.stdout.strip().splitlines())
                self.assertEqual(
                    lines,
                    {f"{fast['job_id']} completed 0", f"{slow['job_id']} completed 0"},
                )
            finally:
                client.close()


if __name__ == "__main__":
    unittest.main()
