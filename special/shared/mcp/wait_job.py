#!/usr/bin/env python3
"""Pure event-driven waiter for one or more MCP background jobs (no polling, no duration assumptions)."""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import select
import socket
import sys
import tempfile
from pathlib import Path

IN_CLOSE_WRITE = 0x00000008
IN_MOVED_TO = 0x00000080
IN_CREATE = 0x00000100


def _default_runtime_dir() -> Path:
    override = os.environ.get("XZ_OPENCODE_MCP_RUNTIME_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    uid = os.getuid() if hasattr(os, "getuid") else "user"
    base = Path("/tmp") if Path("/tmp").is_dir() else Path(tempfile.gettempdir())
    return base / f"xz-opencode-mcp-{uid}"


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _discover_sockets(runtime_dir: Path) -> list[Path]:
    if not runtime_dir.is_dir():
        return []
    candidates: list[tuple[float, Path]] = []
    for child in runtime_dir.iterdir():
        if child.name.startswith("notify-") and child.name.endswith(".sock"):
            pid_str = child.name[len("notify-") : -len(".sock")]
            if pid_str.isdigit() and not _pid_alive(int(pid_str)):
                continue
        elif child.name != "notify.sock":
            continue
        try:
            mtime = child.stat().st_mtime
        except OSError:
            continue
        candidates.append((mtime, child))
    candidates.sort(key=lambda item: item[0], reverse=True)
    return [path for _, path in candidates]


def _query_socket(sock_path: Path, job_ids: list[str]) -> tuple[str | None, str | None]:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.connect(str(sock_path))
        payload = " ".join(j.strip() for j in job_ids if j.strip()) + "\n"
        sock.sendall(payload.encode("utf-8"))
        chunks: list[bytes] = []
        while True:
            data = sock.recv(1024)
            if not data:
                break
            chunks.append(data)
            if b"\n" in data:
                break
    except OSError as exc:
        return None, f"notify socket unavailable ({sock_path}): {exc}"
    finally:
        sock.close()

    message = b"".join(chunks).decode("utf-8", errors="replace").strip()
    if not message:
        return None, f"notify connection closed without completion status ({sock_path})"
    return message, None


def _wait_socket(sock_path: Path, job_ids: list[str], wait_all: bool) -> tuple[list[str] | None, str | None]:
    remaining = list(dict.fromkeys(j.strip() for j in job_ids if j.strip()))
    results: list[str] = []
    while remaining:
        message, err = _query_socket(sock_path, remaining)
        if err is not None:
            return None, err
        assert message is not None
        if message.startswith(("UNKNOWN", "SERVER_SHUTDOWN")):
            return [message], None
        results.append(message)
        if not wait_all:
            return results, None
        finished_id = message.split(" ", 1)[0]
        if finished_id in remaining:
            remaining.remove(finished_id)
        else:
            break
    return results, None


def _read_done_file(done_path: Path) -> str | None:
    if not done_path.is_file():
        return None
    try:
        data = json.loads(done_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    job_id = data.get("job_id", "")
    status = data.get("status", "completed")
    exit_code = data.get("exit_code", -1)
    return f"{job_id} {status} {exit_code}".strip()


def _collect_ready_done_files(pending: list[Path], results: list[str]) -> bool:
    progressed = False
    still_pending: list[Path] = []
    for path in pending:
        line = _read_done_file(path)
        if line is not None:
            results.append(line)
            progressed = True
        else:
            still_pending.append(path)
    pending[:] = still_pending
    return progressed


def _wait_done_files_kqueue(done_paths: list[Path], wait_all: bool) -> list[str]:
    pending = list(done_paths)
    results: list[str] = []
    _collect_ready_done_files(pending, results)
    if (results and not wait_all) or not pending:
        return results

    watch_dirs = list(dict.fromkeys(p.parent for p in pending))
    kq = select.kqueue()
    fds: list[int] = []
    try:
        kevs: list[select.kevent] = []
        for watch_dir in watch_dirs:
            fd = os.open(str(watch_dir), os.O_RDONLY)
            fds.append(fd)
            kevs.append(
                select.kevent(
                    fd,
                    filter=select.KQ_FILTER_VNODE,
                    flags=select.KQ_EV_ADD | select.KQ_EV_CLEAR,
                    fflags=select.KQ_NOTE_WRITE | select.KQ_NOTE_RENAME | select.KQ_NOTE_EXTEND,
                )
            )
        kq.control(kevs, 0, 0)
        while pending:
            _collect_ready_done_files(pending, results)
            if (results and not wait_all) or not pending:
                return results
            kq.control(None, max(1, len(kevs)), None)
    finally:
        for fd in fds:
            try:
                os.close(fd)
            except OSError:
                pass
        kq.close()
    return results


def _wait_done_files_inotify(done_paths: list[Path], wait_all: bool) -> list[str]:
    pending = list(done_paths)
    results: list[str] = []
    _collect_ready_done_files(pending, results)
    if (results and not wait_all) or not pending:
        return results

    watch_dirs = list(dict.fromkeys(p.parent for p in pending))
    libc = ctypes.CDLL("libc.so.6", use_errno=True)
    fd = libc.inotify_init1(os.O_CLOEXEC)
    if fd < 0:
        raise OSError(ctypes.get_errno(), "inotify_init1 failed")
    try:
        for watch_dir in watch_dirs:
            wd = libc.inotify_add_watch(
                fd,
                os.fsencode(str(watch_dir)),
                IN_CLOSE_WRITE | IN_MOVED_TO | IN_CREATE,
            )
            if wd < 0:
                raise OSError(ctypes.get_errno(), f"inotify_add_watch failed: {watch_dir}")
        while pending:
            _collect_ready_done_files(pending, results)
            if (results and not wait_all) or not pending:
                return results
            os.read(fd, 4096)
    finally:
        os.close(fd)
    return results


def _wait_done_files(done_paths: list[Path], wait_all: bool = False) -> list[str]:
    unique_paths = list(dict.fromkeys(done_paths))
    for p in unique_paths:
        if not p.parent.is_dir():
            raise OSError(f"job directory does not exist: {p.parent}")
    if hasattr(select, "kqueue"):
        return _wait_done_files_kqueue(unique_paths, wait_all)
    if sys.platform.startswith("linux"):
        return _wait_done_files_inotify(unique_paths, wait_all)
    raise OSError("no kernel file-event notification backend available on this platform")


def _wait_done_file(done_path: Path) -> str:
    return _wait_done_files([done_path], wait_all=False)[0]


def main() -> int:
    parser = argparse.ArgumentParser(description="Wait for one or more MCP background job completion events.")
    parser.add_argument(
        "job_ids",
        nargs="*",
        help="One or more Job IDs returned by opencode_run/codex_run (wakes on ANY completion unless --all is set).",
    )
    parser.add_argument("--socket", default=None, help="Path to MCP notify Unix domain socket.")
    parser.add_argument(
        "--done-file",
        action="append",
        dest="done_files",
        default=[],
        help="Repeatable done.json path for kernel-event waiting (supports concurrent multi-job and cross-MCP waits).",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        dest="wait_all",
        help="Wait until ALL specified jobs finish instead of waking on the first completion.",
    )
    parser.add_argument(
        "--runtime-dir",
        default=None,
        help="Runtime directory containing notify-*.sock files when --socket is omitted.",
    )
    args = parser.parse_args()

    done_paths = [Path(p) for p in args.done_files]
    if not args.job_ids and not done_paths:
        parser.error("provide at least one job_id or --done-file")

    if not args.job_ids or (len(done_paths) > 1 and not args.socket):
        try:
            for line in _wait_done_files(done_paths, wait_all=args.wait_all):
                print(line)
            return 0
        except OSError as exc:
            sys.stderr.write(f"done-file event wait failed: {exc}\n")
            return 2

    if args.socket:
        messages, err = _wait_socket(Path(args.socket), args.job_ids, wait_all=args.wait_all)
        if messages is not None:
            for line in messages:
                print(line)
            return 2 if any(m.startswith(("UNKNOWN", "SERVER_SHUTDOWN")) for m in messages) else 0
        if done_paths:
            try:
                for line in _wait_done_files(done_paths, wait_all=args.wait_all):
                    print(line)
                return 0
            except OSError as exc:
                sys.stderr.write(f"done-file event wait failed: {exc}\n")
                return 2
        sys.stderr.write((err or "notify socket unavailable") + "\n")
        return 2

    runtime_dir = Path(args.runtime_dir) if args.runtime_dir else _default_runtime_dir()
    sockets = _discover_sockets(runtime_dir)
    last_message: str | None = None
    last_error: str | None = None
    for sock_path in sockets:
        messages, err = _wait_socket(sock_path, args.job_ids, wait_all=args.wait_all)
        if err:
            last_error = err
            continue
        assert messages is not None
        if len(messages) == 1 and messages[0].startswith("UNKNOWN"):
            last_message = messages[0]
            continue
        for line in messages:
            print(line)
        return 2 if any(m.startswith("SERVER_SHUTDOWN") for m in messages) else 0

    if done_paths:
        try:
            for line in _wait_done_files(done_paths, wait_all=args.wait_all):
                print(line)
            return 0
        except OSError as exc:
            sys.stderr.write(f"done-file event wait failed: {exc}\n")
            return 2
    if last_message:
        print(last_message)
    elif last_error:
        sys.stderr.write(last_error + "\n")
    else:
        sys.stderr.write(f"no live notify socket found in {runtime_dir}\n")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
