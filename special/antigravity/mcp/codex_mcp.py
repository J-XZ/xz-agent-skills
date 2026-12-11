#!/usr/bin/env python3
"""Async-first, event-driven Stdio MCP server wrapping headless Codex CLI for Antigravity."""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PROTOCOL_VERSION = "2025-03-26"
DEFAULT_MODEL = "gpt-6.2-sol"
DEFAULT_REASONING_EFFORT = "high"
MAX_TEXT_CHARS = 4000
MAX_STDERR_CHARS = 1500
LOG_RETENTION_SECONDS = 72 * 3600
MAX_LOG_DIRS = 100
VALID_SANDBOXES = ("read-only", "workspace-write", "danger-full-access")
OUTCOME_RE = re.compile(
    r"^\s*(?:STATUS|VERDICT)\s*:\s*(DONE|BLOCKED|NO_CHANGE|APPROVED|CHANGES_REQUIRED)\b",
    re.IGNORECASE | re.MULTILINE,
)
PROJECT_MODELS_RELPATH = Path(".agents") / "xz-agent-skills-models.json"
BENIGN_STDERR_LINES = frozenset(
    {
        "Reading additional input from stdin...",
        "Reading prompt from stdin...",
    }
)


def _resolve_runtime_root() -> Path:
    override = os.environ.get("XZ_CODEX_MCP_RUNTIME_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    uid = os.getuid() if hasattr(os, "getuid") else "user"
    base = Path("/tmp") if Path("/tmp").is_dir() else Path(tempfile.gettempdir())
    return base / f"xz-codex-mcp-{uid}"


LOG_ROOT = _resolve_runtime_root()
NOTIFY_SOCK = LOG_ROOT / f"notify-{os.getpid()}.sock"
WAIT_SCRIPT = Path(__file__).resolve().parent / "wait_job.py"


@dataclass
class WaiterHandle:
    conn: socket.socket
    notified: bool = False


@dataclass
class Job:
    job_id: str
    workdir: str
    model: str
    reasoning_effort: str | None
    sandbox: str
    ephemeral: bool
    requested_session_id: str | None
    events_path: Path
    stderr_path: Path
    last_message_path: Path
    done_path: Path
    stdout_fh: Any
    stderr_fh: Any
    process: subprocess.Popen[bytes]
    started_at: float
    model_source: str = "arg"
    models_config_path: str | None = None
    finished_at: float | None = None
    exit_code: int | None = None
    status: str = "running"
    stopped_by_user: bool = False
    waiters: list[WaiterHandle] = field(default_factory=list)


JOBS: dict[str, Job] = {}
JOBS_LOCK = threading.RLock()
STDOUT_LOCK = threading.Lock()
NOTIFY_SERVER_SOCK: socket.socket | None = None
SERVER_STOPPING = threading.Event()


def _tail_text(text: str, limit: int) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    return text[-limit:], True


def _format_error(err_val: Any) -> str:
    return json.dumps(err_val, ensure_ascii=False) if isinstance(err_val, dict) else str(err_val)


def _split_model_and_effort(raw_model: str, explicit_effort: str | None) -> tuple[str, str | None]:
    model = raw_model.strip()
    effort = explicit_effort
    if "#" in model:
        base, suffix = model.rsplit("#", 1)
        if base.strip() and suffix.strip():
            model = base.strip()
            if effort is None:
                effort = suffix.strip()
    return model, effort


def _parse_events(events_path: Path, stderr_path: Path, last_message_path: Path) -> dict[str, Any]:
    session_id: str | None = None
    messages_by_id: dict[str, str] = {}
    message_order: list[str] = []
    anonymous_messages: list[str] = []
    errors: list[str] = []
    raw_lines: list[str] = []
    event_count = 0

    if events_path.is_file():
        with events_path.open("r", encoding="utf-8", errors="replace") as fh:
            for raw_line in fh:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    raw_lines.append(line)
                    continue

                event_count += 1
                if not isinstance(event, dict):
                    continue

                ev_type = event.get("type")
                if not session_id:
                    for key in ("thread_id", "session_id", "sessionID"):
                        val = event.get(key)
                        if isinstance(val, str) and val.strip():
                            session_id = val.strip()
                            break

                item = event.get("item")
                if isinstance(item, dict):
                    item_type = item.get("type")
                    item_id = item.get("id")
                    item_text = item.get("text")
                    if item_type == "agent_message" and isinstance(item_text, str):
                        if isinstance(item_id, str) and item_id:
                            if item_id not in messages_by_id:
                                message_order.append(item_id)
                            messages_by_id[item_id] = item_text
                        else:
                            anonymous_messages.append(item_text)
                    elif item_type == "error":
                        err_val = item.get("message") or item.get("error") or item.get("text")
                        if err_val:
                            errors.append(_format_error(err_val))

                if ev_type in ("error", "turn.failed"):
                    err_val = event.get("error") or event.get("message")
                    if err_val:
                        errors.append(_format_error(err_val))
                elif isinstance(event.get("error"), (str, dict)):
                    errors.append(_format_error(event["error"]))

    last_message_text = ""
    if last_message_path.is_file():
        try:
            last_message_text = last_message_path.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            last_message_text = ""

    if last_message_text:
        assistant_text = last_message_text
    elif messages_by_id:
        assistant_text = "\n".join(messages_by_id[mid] for mid in message_order if messages_by_id.get(mid))
    elif anonymous_messages:
        assistant_text = "\n".join(anonymous_messages)
    else:
        assistant_text = "\n".join(raw_lines)

    raw_stderr = stderr_path.read_text(encoding="utf-8", errors="replace") if stderr_path.is_file() else ""
    stderr_lines = [ln for ln in raw_stderr.splitlines() if ln.strip() not in BENIGN_STDERR_LINES]
    stderr_text = "\n".join(stderr_lines).strip()
    assistant_text, text_truncated = _tail_text(assistant_text.strip(), MAX_TEXT_CHARS)
    stderr_tail, stderr_truncated = _tail_text(stderr_text, MAX_STDERR_CHARS)

    return {
        "session_id": session_id,
        "event_count": event_count,
        "assistant_text": assistant_text,
        "assistant_text_truncated": text_truncated,
        "errors": errors,
        "stderr_tail": stderr_tail,
        "stderr_truncated": stderr_truncated,
    }


def _close_job_files(job: Job) -> None:
    for fh in (job.stdout_fh, job.stderr_fh):
        if fh is not None:
            try:
                fh.close()
            except OSError:
                pass
    job.stdout_fh = None
    job.stderr_fh = None


def _write_json_atomic(path: Path, data: dict[str, Any]) -> None:
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    try:
        tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp_path, path)
    except OSError:
        try:
            tmp_path.unlink()
        except OSError:
            pass


def _send_and_close_waiter(conn: socket.socket, message: str) -> None:
    try:
        conn.sendall((message + "\n").encode("utf-8"))
    except OSError:
        pass
    try:
        conn.close()
    except OSError:
        pass


def _notify_job_waiters(job: Job, message: str | None = None) -> None:
    to_send: list[socket.socket] = []
    with JOBS_LOCK:
        waiters = list(job.waiters)
        job.waiters.clear()
        if message:
            payload = message
        elif SERVER_STOPPING.is_set():
            payload = "SERVER_SHUTDOWN"
        else:
            payload = f"{job.job_id} {job.status} {job.exit_code if job.exit_code is not None else -1}"
        for handle in waiters:
            if not handle.notified:
                handle.notified = True
                to_send.append(handle.conn)
    for conn in to_send:
        _send_and_close_waiter(conn, payload)


def _emit_job_finished_notification(job: Job) -> None:
    if SERVER_STOPPING.is_set():
        return
    summary = _refresh_job(job)
    level = "error" if summary["status"] == "failed" or summary["needs_attention"] else "info"
    notification = {
        "jsonrpc": "2.0",
        "method": "notifications/message",
        "params": {
            "level": level,
            "logger": "xz-agent-skills-codex",
            "data": {
                "event": "job_finished",
                "job_id": summary["job_id"],
                "role": "worker",
                "status": summary["status"],
                "exit_code": summary["exit_code"],
                "detected_outcome": summary["detected_outcome"],
                "needs_attention": summary["needs_attention"],
                "attention_reasons": summary["attention_reasons"],
                "session_id": summary["session_id"],
                "workdir": summary["workdir"],
                "elapsed_seconds": summary["elapsed_seconds"],
            },
        },
    }
    try:
        _write_message(notification)
    except OSError:
        pass


def _finalize_job_if_exited(job: Job, rc: int | None = None) -> None:
    should_notify = False
    done_payload: dict[str, Any] | None = None
    with JOBS_LOCK:
        if job.status == "running":
            polled = job.process.poll() if rc is None else rc
            if polled is not None:
                job.exit_code = polled
                job.finished_at = time.time()
                _close_job_files(job)
                job.status = "stopped" if job.stopped_by_user else ("completed" if polled == 0 else "failed")
                done_payload = {
                    "job_id": job.job_id,
                    "role": "worker",
                    "status": job.status,
                    "exit_code": job.exit_code,
                    "finished_at": job.finished_at,
                }
                should_notify = True
    if done_payload is not None:
        _write_json_atomic(job.done_path, done_payload)
    if should_notify:
        _notify_job_waiters(job)
        _emit_job_finished_notification(job)


def _watch_job(job: Job) -> None:
    try:
        rc = job.process.wait()
    except OSError:
        rc = -1
    _finalize_job_if_exited(job, rc=rc)


def _handle_waiter_conn(conn: socket.socket) -> None:
    try:
        conn.settimeout(5.0)
        chunks: list[bytes] = []
        while True:
            data = conn.recv(512)
            if not data:
                break
            chunks.append(data)
            if b"\n" in data or sum(len(c) for c in chunks) > 1024:
                break
        raw_ids = b"".join(chunks).decode("utf-8", errors="replace").strip()
        conn.settimeout(None)
    except OSError:
        try:
            conn.close()
        except OSError:
            pass
        return

    job_ids = [tok for tok in raw_ids.split() if tok]
    if not job_ids:
        _send_and_close_waiter(conn, "UNKNOWN")
        return

    with JOBS_LOCK:
        matched_jobs: list[Job] = []
        for jid in job_ids:
            job = JOBS.get(jid)
            if job is None:
                continue
            _finalize_job_if_exited(job)
            if job.status != "running":
                _send_and_close_waiter(
                    conn, f"{job.job_id} {job.status} {job.exit_code if job.exit_code is not None else -1}"
                )
                return
            matched_jobs.append(job)

        if not matched_jobs:
            _send_and_close_waiter(conn, f"UNKNOWN {job_ids[0]}")
            return

        handle = WaiterHandle(conn=conn)
        for job in matched_jobs:
            job.waiters.append(handle)


def _notify_accept_loop(srv: socket.socket) -> None:
    while not SERVER_STOPPING.is_set():
        try:
            conn, _ = srv.accept()
        except OSError:
            break
        threading.Thread(target=_handle_waiter_conn, args=(conn,), daemon=True).start()


def _start_notify_server() -> None:
    global NOTIFY_SERVER_SOCK
    LOG_ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        if NOTIFY_SOCK.exists() or NOTIFY_SOCK.is_symlink():
            NOTIFY_SOCK.unlink()
    except OSError:
        pass
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        srv.bind(str(NOTIFY_SOCK))
        os.chmod(NOTIFY_SOCK, 0o600)
        srv.listen(32)
    except OSError:
        srv.close()
        return
    NOTIFY_SERVER_SOCK = srv
    threading.Thread(target=_notify_accept_loop, args=(srv,), daemon=True).start()


def _stop_notify_server() -> None:
    global NOTIFY_SERVER_SOCK
    SERVER_STOPPING.set()
    srv, NOTIFY_SERVER_SOCK = NOTIFY_SERVER_SOCK, None
    if srv is not None:
        try:
            srv.close()
        except OSError:
            pass
    try:
        if NOTIFY_SOCK.exists() or NOTIFY_SOCK.is_symlink():
            NOTIFY_SOCK.unlink()
    except OSError:
        pass


def _detect_outcome(assistant_text: str) -> str | None:
    matches = OUTCOME_RE.findall(assistant_text)
    return matches[-1].upper() if matches else None


def _wait_command_for(job: Job) -> str | None:
    if not WAIT_SCRIPT.is_file():
        return None
    parts = [shlex.quote(sys.executable), shlex.quote(str(WAIT_SCRIPT)), shlex.quote(job.job_id)]
    if NOTIFY_SERVER_SOCK is not None:
        parts.extend(["--socket", shlex.quote(str(NOTIFY_SOCK))])
    parts.extend(["--done-file", shlex.quote(str(job.done_path))])
    return " ".join(parts)


def _refresh_job(job: Job) -> dict[str, Any]:
    _finalize_job_if_exited(job)

    with JOBS_LOCK:
        status = job.status
        exit_code = job.exit_code
        finished_at = job.finished_at
        started_at = job.started_at

    parsed = _parse_events(job.events_path, job.stderr_path, job.last_message_path)
    now_or_end = finished_at or time.time()
    last_output_age: float | None = None
    try:
        mtimes = [
            p.stat().st_mtime
            for p in (job.events_path, job.stderr_path, job.last_message_path)
            if p.is_file() and p.stat().st_size > 0
        ]
        if mtimes:
            last_output_age = round(max(0.0, now_or_end - max(mtimes)), 2)
    except OSError:
        pass

    detected_outcome = _detect_outcome(parsed["assistant_text"])
    attention_reasons: list[str] = []
    if status == "running":
        attention_reasons.append("job_running")
    if status == "failed" or (exit_code is not None and exit_code != 0):
        attention_reasons.append("process_failed")
    if parsed["errors"]:
        attention_reasons.append("runtime_errors")
    if detected_outcome == "BLOCKED":
        attention_reasons.append("reported_blocked")
    elif status == "completed":
        if not parsed["assistant_text"]:
            attention_reasons.append("empty_assistant_reply")
        elif detected_outcome is None:
            attention_reasons.append("missing_status_or_verdict")

    payload: dict[str, Any] = {
        "job_id": job.job_id,
        "status": status,
        "role": "worker",
        "workdir": job.workdir,
        "model_requested": job.model,
        "sandbox": job.sandbox,
        "model_source": job.model_source,
        "models_config_path": job.models_config_path,
        "session_id": parsed["session_id"] or job.requested_session_id,
        "elapsed_seconds": round(now_or_end - started_at, 2),
        "event_count": parsed["event_count"],
        "needs_attention": bool(attention_reasons),
        "attention_reasons": attention_reasons,
    }
    if job.reasoning_effort:
        payload["reasoning_effort"] = job.reasoning_effort
    if job.ephemeral:
        payload["ephemeral"] = True
    if last_output_age is not None:
        payload["last_output_age_seconds"] = last_output_age

    if status == "running":
        payload["notify_socket"] = str(NOTIFY_SOCK) if NOTIFY_SERVER_SOCK is not None else None
        payload["done_path"] = str(job.done_path)
        payload["wait_command"] = _wait_command_for(job)
    else:
        payload["exit_code"] = exit_code
        payload["detected_outcome"] = detected_outcome
        payload["assistant_text"] = parsed["assistant_text"]
        if parsed["assistant_text_truncated"]:
            payload["assistant_text_truncated"] = True
        if parsed["errors"]:
            payload["errors"] = parsed["errors"]
        if parsed["stderr_tail"]:
            payload["stderr_tail"] = parsed["stderr_tail"]
        if parsed["stderr_truncated"]:
            payload["stderr_truncated"] = True
        payload["events_path"] = str(job.events_path)
        payload["stderr_path"] = str(job.stderr_path)
        payload["last_message_path"] = str(job.last_message_path)
    return payload


def _optional_nonempty_str(args: dict[str, Any], key: str) -> tuple[str | None, str | None]:
    val = args.get(key)
    if val is None:
        return None, None
    if not isinstance(val, str) or not val.strip():
        return None, f"{key} must be a non-empty string when provided"
    return val.strip(), None


def _find_project_models_config(workdir: Path) -> Path | None:
    for current in (workdir, *workdir.parents):
        candidate = current / PROJECT_MODELS_RELPATH
        if candidate.is_file():
            return candidate
        if (current / ".git").exists():
            break
    return None


def _load_worker_defaults(workdir: Path) -> tuple[str, str | None, Path | None, str, str | None]:
    config_path = _find_project_models_config(workdir)
    if config_path is None:
        return DEFAULT_MODEL, DEFAULT_REASONING_EFFORT, None, "default", None
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return DEFAULT_MODEL, DEFAULT_REASONING_EFFORT, config_path, "project_config", f"failed to read project models config ({config_path}): {exc}"
    if not isinstance(data, dict):
        return DEFAULT_MODEL, DEFAULT_REASONING_EFFORT, config_path, "project_config", f"project models config must be a JSON object: {config_path}"
    role_cfg = data.get("worker")
    if role_cfg is None:
        return DEFAULT_MODEL, DEFAULT_REASONING_EFFORT, None, "default", None
    if not isinstance(role_cfg, dict):
        return DEFAULT_MODEL, DEFAULT_REASONING_EFFORT, config_path, "project_config", f"invalid 'worker' object in project models config: {config_path}"
    raw_model = role_cfg.get("model")
    if raw_model is None:
        raw_model = DEFAULT_MODEL
    elif not isinstance(raw_model, str) or not raw_model.strip():
        return DEFAULT_MODEL, DEFAULT_REASONING_EFFORT, config_path, "project_config", f"invalid 'worker.model' in {config_path} (expected non-empty string)"
    raw_effort, err = _optional_nonempty_str(role_cfg, "reasoning_effort")
    if err:
        return DEFAULT_MODEL, DEFAULT_REASONING_EFFORT, config_path, "project_config", f"invalid 'worker.reasoning_effort' in {config_path} (expected non-empty string)"
    model, effort = _split_model_and_effort(raw_model, raw_effort)
    return model, effort, config_path, "project_config", None


def _resolve_codex_bin(configured: str) -> str:
    resolved = shutil.which(configured)
    if resolved:
        return resolved
    candidate = Path(configured)
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return str(candidate)
    raise FileNotFoundError(f"Codex binary not found or not executable: {configured}")


def _build_effective_prompt(handoff_resolved: str | None, prompt: str | None) -> str:
    user_prompt = (prompt or "").strip()
    if handoff_resolved and user_prompt:
        return f"请先读取交接单文件 {handoff_resolved}，严格按交接单执行并回报。\n\n{user_prompt}"
    if handoff_resolved:
        return f"请先读取交接单文件 {handoff_resolved}，严格按交接单执行并回报。"
    return user_prompt


def _handle_codex_run(args: dict[str, Any], codex_bin: str) -> tuple[dict[str, Any], bool]:
    workdir = args.get("workdir")
    if not isinstance(workdir, str) or not workdir.strip():
        return {"error": "workdir is required"}, True
    workdir_path = Path(workdir).expanduser().resolve()
    if not workdir_path.is_dir():
        return {"error": f"workdir does not exist or is not a directory: {workdir}"}, True

    handoff_file, err = _optional_nonempty_str(args, "handoff_file")
    if err:
        return {"error": err}, True
    handoff_resolved: str | None = None
    if handoff_file is not None:
        hp = Path(handoff_file).expanduser().resolve()
        if not hp.is_file():
            return {"error": f"handoff_file does not exist: {handoff_file}"}, True
        handoff_resolved = str(hp)

    raw_prompt = args.get("prompt")
    if raw_prompt is not None and not isinstance(raw_prompt, str):
        return {"error": "prompt must be a string when provided"}, True
    effective_prompt = _build_effective_prompt(handoff_resolved, raw_prompt)
    if not effective_prompt:
        return {"error": "either handoff_file or a non-empty prompt is required"}, True

    session_id, err = _optional_nonempty_str(args, "session_id")
    if err:
        return {"error": err}, True

    sandbox = args.get("sandbox", "workspace-write")
    if sandbox not in VALID_SANDBOXES:
        return {"error": f"sandbox must be one of {', '.join(VALID_SANDBOXES)}"}, True

    ephemeral = bool(args.get("ephemeral", False))

    explicit_effort, err = _optional_nonempty_str(args, "reasoning_effort")
    if err:
        return {"error": err}, True

    raw_model, err = _optional_nonempty_str(args, "model")
    if err:
        return {"error": err}, True

    model_source = "arg"
    models_config_path: str | None = None
    if raw_model is not None:
        model, reasoning_effort = _split_model_and_effort(raw_model, explicit_effort)
    else:
        cfg_model, cfg_effort, cfg_path, cfg_source, cfg_err = _load_worker_defaults(workdir_path)
        if cfg_err is not None:
            return {"error": cfg_err}, True
        model = cfg_model
        reasoning_effort = explicit_effort if explicit_effort is not None else cfg_effort
        model_source = cfg_source
        models_config_path = str(cfg_path) if cfg_path is not None else None

    try:
        bin_path = _resolve_codex_bin(codex_bin)
    except FileNotFoundError as exc:
        return {"error": str(exc)}, True

    job_id = uuid.uuid4().hex[:12]
    LOG_ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
    job_dir = LOG_ROOT / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    events_path = job_dir / "events.jsonl"
    stderr_path = job_dir / "stderr.log"
    last_message_path = job_dir / "last_message.txt"
    done_path = job_dir / "done.json"

    if session_id:
        cmd = [
            bin_path,
            "exec",
            "resume",
            "--json",
            "--skip-git-repo-check",
            "-c",
            f'sandbox_mode="{sandbox}"',
            "-c",
            'approval_policy="never"',
            "-o",
            str(last_message_path),
            "-m",
            model,
        ]
        if reasoning_effort:
            cmd.extend(["-c", f'model_reasoning_effort="{reasoning_effort}"'])
        if ephemeral:
            cmd.append("--ephemeral")
        cmd.extend([session_id, effective_prompt])
    else:
        cmd = [
            bin_path,
            "exec",
            "--json",
            "--skip-git-repo-check",
            "-C",
            str(workdir_path),
            "-s",
            sandbox,
            "-c",
            'approval_policy="never"',
            "-o",
            str(last_message_path),
            "-m",
            model,
        ]
        if reasoning_effort:
            cmd.extend(["-c", f'model_reasoning_effort="{reasoning_effort}"'])
        if ephemeral:
            cmd.append("--ephemeral")
        cmd.append(effective_prompt)

    stdout_fh = events_path.open("wb")
    stderr_fh = stderr_path.open("wb")
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(workdir_path),
            stdin=subprocess.DEVNULL,
            stdout=stdout_fh,
            stderr=stderr_fh,
            start_new_session=True,
        )
    except OSError as exc:
        stdout_fh.close()
        stderr_fh.close()
        return {"error": f"Failed to launch codex: {exc}"}, True

    started_at = time.time()
    _write_json_atomic(
        job_dir / "meta.json",
        {
            "job_id": job_id,
            "pid": proc.pid,
            "role": "worker",
            "workdir": str(workdir_path),
            "model": model,
            "reasoning_effort": reasoning_effort,
            "sandbox": sandbox,
            "started_at": started_at,
        },
    )

    job = Job(
        job_id=job_id,
        workdir=str(workdir_path),
        model=model,
        reasoning_effort=reasoning_effort,
        sandbox=sandbox,
        ephemeral=ephemeral,
        requested_session_id=session_id,
        events_path=events_path,
        stderr_path=stderr_path,
        last_message_path=last_message_path,
        done_path=done_path,
        stdout_fh=stdout_fh,
        stderr_fh=stderr_fh,
        process=proc,
        started_at=started_at,
        model_source=model_source,
        models_config_path=models_config_path,
    )
    with JOBS_LOCK:
        JOBS[job_id] = job
    threading.Thread(target=_watch_job, args=(job,), daemon=True).start()

    _finalize_job_if_exited(job)
    if job.status != "running":
        result = _refresh_job(job)
        return result, result["status"] == "failed"
    receipt: dict[str, Any] = {
        "job_id": job.job_id,
        "status": "running",
        "role": "worker",
        "model_requested": job.model,
        "sandbox": job.sandbox,
        "model_source": job.model_source,
        "notify_socket": str(NOTIFY_SOCK) if NOTIFY_SERVER_SOCK is not None else None,
        "done_path": str(job.done_path),
        "wait_command": _wait_command_for(job),
    }
    if job.reasoning_effort:
        receipt["reasoning_effort"] = job.reasoning_effort
    if job.models_config_path:
        receipt["models_config_path"] = job.models_config_path
    return receipt, False


def _get_job(args: dict[str, Any]) -> tuple[Job | None, dict[str, Any] | None]:
    job_id = args.get("job_id")
    with JOBS_LOCK:
        job = JOBS.get(job_id) if isinstance(job_id, str) else None
    if job is None:
        return None, {"error": f"Unknown job_id: {job_id}"}
    return job, None


def _handle_codex_status(args: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    job, err = _get_job(args)
    if err or job is None:
        return err or {"error": "Unknown job_id"}, True
    result = _refresh_job(job)
    return result, result["status"] == "failed"


def _prune_old_logs() -> None:
    if not LOG_ROOT.is_dir():
        return
    now = time.time()
    entries: list[tuple[float, Path]] = []
    for child in LOG_ROOT.iterdir():
        if child.name.startswith("notify-") and child.name.endswith(".sock"):
            pid_str = child.name[len("notify-") : -len(".sock")]
            if pid_str.isdigit() and int(pid_str) != os.getpid():
                try:
                    os.kill(int(pid_str), 0)
                except ProcessLookupError:
                    try:
                        child.unlink()
                    except OSError:
                        pass
                except PermissionError:
                    pass
            continue
        if not child.is_dir():
            continue
        try:
            entries.append((child.stat().st_mtime, child))
        except OSError:
            continue
    entries.sort(key=lambda item: item[0], reverse=True)
    for idx, (mtime, child) in enumerate(entries):
        if idx >= MAX_LOG_DIRS or (now - mtime) > LOG_RETENTION_SECONDS:
            shutil.rmtree(child, ignore_errors=True)


def _signal_process_group(proc: subprocess.Popen[bytes], sig: int) -> None:
    try:
        os.killpg(os.getpgid(proc.pid), sig)
    except OSError:
        proc.kill() if sig == signal.SIGKILL else proc.terminate()


def _terminate_job_process(job: Job, notify_message: str | None = None) -> None:
    with JOBS_LOCK:
        job.stopped_by_user = True
    if job.process.poll() is None:
        _signal_process_group(job.process, signal.SIGTERM)
        try:
            job.process.wait(timeout=3.0)
        except subprocess.TimeoutExpired:
            _signal_process_group(job.process, signal.SIGKILL)
            try:
                job.process.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                pass
    _finalize_job_if_exited(job)
    _notify_job_waiters(job, message=notify_message)


def _cleanup_all_jobs() -> None:
    with JOBS_LOCK:
        jobs = list(JOBS.values())
    for job in jobs:
        _terminate_job_process(job, notify_message="SERVER_SHUTDOWN")


def _handle_codex_stop(args: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    job, err = _get_job(args)
    if err or job is None:
        return err or {"error": "Unknown job_id"}, True
    _refresh_job(job)
    if job.status == "running":
        _terminate_job_process(job)
    return _refresh_job(job), False


def _handle_codex_list_jobs() -> tuple[dict[str, Any], bool]:
    with JOBS_LOCK:
        jobs = list(JOBS.values())
    summary_keys = (
        "job_id",
        "role",
        "status",
        "session_id",
        "model_requested",
        "reasoning_effort",
        "exit_code",
        "elapsed_seconds",
        "done_path",
        "wait_command",
    )
    items = [
        {k: refreshed[k] for k in summary_keys if k in refreshed and refreshed[k] is not None}
        for refreshed in (_refresh_job(j) for j in jobs)
    ]
    return {"jobs": items}, False


TOOLS = [
    {
        "name": "codex_run",
        "description": (
            "Launch an asynchronous headless Codex CLI worker job ('codex exec --json') outside the terminal sandbox. "
            "Supports concurrent jobs, always returns immediately with job_id, done_path, and wait_command for zero-polling "
            "event-driven wakeup, and pushes an MCP notifications/message event upon completion. Makes no assumptions about job duration."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "workdir": {
                    "type": "string",
                    "description": "Absolute path to the target project working directory.",
                },
                "handoff_file": {
                    "type": "string",
                    "description": "Optional absolute path to the handoff file for the worker to read and execute.",
                },
                "prompt": {
                    "type": "string",
                    "description": "Instruction message sent to Codex. Optional when handoff_file is provided.",
                },
                "model": {
                    "type": "string",
                    "description": "Optional Codex model override (e.g. 'gpt-6.2-sol' or 'gpt-6.2-sol#high'). When omitted, resolved from <project>/.agents/xz-agent-skills-models.json (defaults to gpt-6.2-sol / high).",
                },
                "reasoning_effort": {
                    "type": "string",
                    "description": "Optional reasoning effort override (e.g. 'low', 'medium', 'high', 'max'). When omitted, resolved from project config or '#effort' suffix.",
                },
                "sandbox": {
                    "type": "string",
                    "enum": list(VALID_SANDBOXES),
                    "description": "Codex sandbox policy. Defaults to 'workspace-write'.",
                },
                "session_id": {
                    "type": "string",
                    "description": "Optional Codex thread/session ID to resume via 'codex exec resume'.",
                },
                "ephemeral": {
                    "type": "boolean",
                    "description": "Whether to pass --ephemeral so session files are not persisted to disk.",
                },
            },
            "required": ["workdir"],
        },
    },
    {
        "name": "codex_status",
        "description": "Return an immediate non-blocking snapshot of a Codex worker job's status, progress, summary, and logs.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "Job ID returned by codex_run."},
            },
            "required": ["job_id"],
        },
    },
    {
        "name": "codex_stop",
        "description": "Terminate a running Codex worker job and its child process group.",
        "inputSchema": {
            "type": "object",
            "properties": {"job_id": {"type": "string", "description": "Job ID returned by codex_run."}},
            "required": ["job_id"],
        },
    },
    {
        "name": "codex_list_jobs",
        "description": "List all Codex worker jobs started in this MCP server session with their status and session_id.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def _write_message(payload: dict[str, Any]) -> None:
    encoded = json.dumps(payload, ensure_ascii=False) + "\n"
    with STDOUT_LOCK:
        sys.stdout.write(encoded)
        sys.stdout.flush()


def _error_response(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _handle_request(msg: dict[str, Any], codex_bin: str) -> dict[str, Any] | None:
    req_id = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") or {}

    if method in ("notifications/initialized", "notifications/cancelled") or req_id is None:
        return None

    if method == "initialize":
        client_version = params.get("protocolVersion")
        negotiated = client_version if isinstance(client_version, str) and client_version else PROTOCOL_VERSION
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": negotiated,
                "capabilities": {"tools": {"listChanged": False}, "logging": {}},
                "serverInfo": {"name": "xz-agent-skills-codex", "version": "0.1.0"},
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}

    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            return _error_response(req_id, -32602, "Tool arguments must be an object")

        if name == "codex_run":
            result, is_error = _handle_codex_run(arguments, codex_bin)
        elif name == "codex_status":
            result, is_error = _handle_codex_status(arguments)
        elif name == "codex_stop":
            result, is_error = _handle_codex_stop(arguments)
        elif name == "codex_list_jobs":
            result, is_error = _handle_codex_list_jobs()
        else:
            return _error_response(req_id, -32601, f"Unknown tool: {name}")

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False, separators=(",", ":"))}],
                "isError": is_error,
            },
        }

    return _error_response(req_id, -32601, f"Method not found: {method}")


def _ensure_standard_paths() -> None:
    parts = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    home = Path.home()
    for extra in (
        str(home / ".local" / "bin"),
        str(home / ".npm-global" / "bin"),
        str(home / ".bun" / "bin"),
        str(home / ".cargo" / "bin"),
        "/opt/homebrew/bin",
        "/usr/local/bin",
        "/Applications/Codex.app/Contents/Resources",
    ):
        if os.path.isdir(extra) and extra not in parts:
            parts.append(extra)
    os.environ["PATH"] = os.pathsep.join(parts)


def main() -> int:
    _ensure_standard_paths()
    _prune_old_logs()
    _start_notify_server()
    parser = argparse.ArgumentParser(description="Codex Headless Stdio MCP Server for Antigravity")
    parser.add_argument("--codex-bin", default=os.environ.get("CODEX_BIN", "codex"))
    parsed = parser.parse_args()

    def _on_signal(_signum: int, _frame: Any) -> None:
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)

    in_flight_lock = threading.Lock()
    in_flight: set[threading.Thread] = set()

    def _run_async_request(request_msg: dict[str, Any]) -> None:
        try:
            resp = _handle_request(request_msg, parsed.codex_bin)
            if resp is not None:
                _write_message(resp)
        finally:
            with in_flight_lock:
                in_flight.discard(threading.current_thread())

    try:
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError as exc:
                _write_message(_error_response(None, -32700, f"Parse error: {exc}"))
                continue
            if not isinstance(msg, dict):
                _write_message(_error_response(None, -32600, "Invalid Request"))
                continue
            if msg.get("method") == "tools/call":
                worker = threading.Thread(target=_run_async_request, args=(msg,), daemon=True)
                with in_flight_lock:
                    in_flight.add(worker)
                worker.start()
            else:
                response = _handle_request(msg, parsed.codex_bin)
                if response is not None:
                    _write_message(response)

        with in_flight_lock:
            pending = list(in_flight)
        for worker in pending:
            worker.join()
    finally:
        SERVER_STOPPING.set()
        _cleanup_all_jobs()
        _stop_notify_server()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
