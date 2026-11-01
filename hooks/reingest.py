# SPDX-License-Identifier: Apache-2.0
#!/usr/bin/env python3
"""Host-owned async reingest: durable enqueue, one writer, one rebuild per batch."""
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid


def edited_paths(payload):
    data = payload.get("tool_input") or {}
    if not isinstance(data, dict):
        return []
    paths = [data.get("file_path"), data.get("path")]
    if payload.get("tool_name", payload.get("tool")) == "apply_patch":
        command = data.get("command", "")
        if isinstance(command, str):
            paths.extend(re.findall(r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$", command, re.M))
    return list(dict.fromkeys(p for p in paths if isinstance(p, str) and p and "\n" not in p and "\r" not in p))


def reingest(payload, *, runner=subprocess.run, flush=False):
    root = Path(os.environ.get("RESEARCH_CONTENT_DIR") or os.environ.get("RESEARCH_BASE_DIR") or "~/dev/research").expanduser().resolve()
    index = Path(os.environ.get("RESEARCH_INDEX_DIR") or os.environ.get("RESEARCH_BASE_DIR") or "~/dev/research").expanduser().resolve()
    cwd = Path(payload.get("cwd") or os.getcwd())
    files = []
    for path in edited_paths(payload):
        path = (cwd / path).resolve()
        if path.suffix == ".md" and path.is_relative_to(root / "topics"):
            files.append(str(path))
    if not files and not flush:
        return
    queue = index / ".hook-reingest"
    queue.mkdir(parents=True, exist_ok=True)
    for path in files:
        temporary = queue / (uuid.uuid4().hex + ".tmp")
        with temporary.open("x") as out:
            json.dump({"path": path}, out)
            out.flush()
            os.fsync(out.fileno())
        temporary.rename(temporary.with_suffix(".json"))
    def status(reason):
        temporary = queue / (uuid.uuid4().hex + '.tmp')
        temporary.write_text(json.dumps({'status': reason, 'pending': len(list(queue.glob('*.json')))}))
        temporary.replace(queue / 'status')
    deadline = time.monotonic() + 12
    script = Path(__file__).resolve().parent.parent / "research.py"
    with (queue / "writer.lock").open("a") as lock:
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    status('busy')
                    return  # Pending work remains durable for the next invocation.
                time.sleep(.02)
        while time.monotonic() < deadline:
            batch = sorted(queue.glob("*.json"))
            if not batch:
                status('complete')
                return
            paths = sorted({json.loads(p.read_text())["path"] for p in batch})
            commands = [[sys.executable, str(script), "save", "--file", p, "--skip-symlink", "--no-index",
                         "--actor-type", "host-hook", "--actor-id", "post-write-reingest"] for p in paths]
            commands.append([sys.executable, str(script), "index"])
            try:
                for command in commands:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        status('deadline')
                        return
                    result = runner(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, timeout=remaining)
                    if result.returncode:
                        status('command_failed')
                        return  # Preserve batch on partial failure; saves are idempotent.
            except (OSError, subprocess.TimeoutExpired):
                status('unavailable')
                return
            for item in batch:
                item.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        reingest({} if "--flush" in sys.argv else json.load(sys.stdin), flush="--flush" in sys.argv)
    except (ValueError, TypeError, OSError):
        pass
    finally:
        print("{}")
