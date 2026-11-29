#!/usr/bin/env python3
"""Event-driven waiter for an OpenCode MCP background job over a Unix domain socket."""

from __future__ import annotations

import argparse
import os
import socket
import sys
import tempfile
from pathlib import Path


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


def _query_socket(sock_path: Path, job_id: str) -> tuple[str | None, str | None]:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.connect(str(sock_path))
        sock.sendall((job_id.strip() + "\n").encode("utf-8"))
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


def main() -> int:
    parser = argparse.ArgumentParser(description="Wait for an OpenCode MCP job completion event.")
    parser.add_argument("job_id", help="Job ID returned by opencode_run.")
    parser.add_argument("--socket", default=None, help="Path to MCP notify Unix domain socket.")
    parser.add_argument(
        "--runtime-dir",
        default=None,
        help="Runtime directory containing notify-*.sock files when --socket is omitted.",
    )
    args = parser.parse_args()

    if args.socket:
        message, err = _query_socket(Path(args.socket), args.job_id)
        if err:
            sys.stderr.write(err + "\n")
            return 2
        assert message is not None
        print(message)
        if message.startswith(("UNKNOWN", "SERVER_SHUTDOWN")):
            return 2
        return 0

    runtime_dir = Path(args.runtime_dir) if args.runtime_dir else _default_runtime_dir()
    sockets = _discover_sockets(runtime_dir)
    if not sockets:
        sys.stderr.write(f"no live notify socket found in {runtime_dir}\n")
        return 2

    last_message: str | None = None
    last_error: str | None = None
    for sock_path in sockets:
        message, err = _query_socket(sock_path, args.job_id)
        if err:
            last_error = err
            continue
        assert message is not None
        if message.startswith("UNKNOWN"):
            last_message = message
            continue
        print(message)
        if message.startswith("SERVER_SHUTDOWN"):
            return 2
        return 0

    if last_message:
        print(last_message)
    elif last_error:
        sys.stderr.write(last_error + "\n")
    else:
        sys.stderr.write(f"no matching job {args.job_id} found in {runtime_dir}\n")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
