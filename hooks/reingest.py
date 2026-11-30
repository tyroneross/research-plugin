# SPDX-License-Identifier: Apache-2.0
#!/usr/bin/env python3
"""Host-owned async reingest: durable enqueue, one writer, one rebuild per batch."""
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time
import uuid

# One initial attempt plus two retries for transient child-process failures.
MAX_ATTEMPTS = 3


def edited_paths(payload):
    if not isinstance(payload, dict):
        return []
    data = payload.get("tool_input") or {}
    tool = payload.get("tool_name", payload.get("tool"))
    is_patch = isinstance(tool, str) and tool.rsplit(".", 1)[-1] == "apply_patch"
    if isinstance(data, str) and is_patch:
        data = {"input": data}
    if not isinstance(data, dict):
        return []
    paths = [data.get("file_path"), data.get("path")]
    if is_patch:
        command = data.get("command") or data.get("input") or data.get("patch")
        if isinstance(command, str):
            paths.extend(re.findall(r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$", command, re.M))
    return list(dict.fromkeys(p for p in paths if isinstance(p, str) and p and "\n" not in p and "\r" not in p))


def reingest(payload, *, runner=subprocess.run, flush=False):
    if not isinstance(payload, dict):
        return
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
    attempts_left = 32
    needs_attention = any(queue.glob('*.invalid')) or any(queue.glob('*.missing')) or any(queue.glob('*.failed'))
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
            batch = queue.glob("*.json")
            valid = []
            queued_paths = {}
            by_path = {}
            for item in batch:
                if time.monotonic() >= deadline:
                    status('deadline')
                    return
                try:
                    descriptor = os.open(item, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
                    with os.fdopen(descriptor) as queued:
                        info = os.fstat(queued.fileno())
                        if not stat.S_ISREG(info.st_mode) or info.st_size > 8192:
                            raise ValueError('invalid queue file')
                        text = queued.read(8193)
                    if len(text) > 8192:
                        raise ValueError('oversized queue record')
                    record = json.loads(text)
                    value = record.get("path") if isinstance(record, dict) else None
                    if not isinstance(value, str) or not value or "\n" in value or "\r" in value:
                        raise ValueError("invalid queued path")
                    attempts = record.get('attempts', 0)
                    if isinstance(attempts, bool) or not isinstance(attempts, int) or attempts < 0:
                        raise ValueError('invalid retry count')
                    path = Path(value).resolve()
                    if not Path(value).is_absolute() or path.suffix != ".md" or not path.is_relative_to(root / "topics"):
                        raise ValueError("queued path outside topic tree")
                except (ValueError, OSError, RuntimeError):
                    item.replace(item.with_suffix('.invalid'))
                    needs_attention = True
                    continue
                if attempts >= MAX_ATTEMPTS:
                    item.replace(item.with_suffix('.failed'))
                    needs_attention = True
                    continue
                if not path.is_file():
                    item.replace(item.with_suffix('.missing'))
                    needs_attention = True
                    continue
                queued_paths[item] = str(path)
                by_path.setdefault(str(path), []).append((item, record))
                valid.append(item)
            batch = valid
            if not batch:
                status('needs_attention' if needs_attention else 'complete')
                return
            # One map avoids rescanning every queued record for every path.
            priorities = {p: min(r.get('attempts', 0) for _, r in items) for p, items in by_path.items()}
            paths = sorted(by_path, key=lambda p: (priorities[p], p))[:attempts_left]
            if time.monotonic() >= deadline:
                status('deadline')
                return
            commands = [[sys.executable, str(script), "reindex-entry", "--file", p] for p in paths]
            saved = set()
            try:
                for path, command in zip(paths, commands):
                    attempts_left -= 1
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        status('deadline')
                        return
                    for item, prior_record in by_path[path]:
                        if time.monotonic() >= deadline:
                            status('deadline')
                            return
                        record = {**prior_record, 'attempts': prior_record.get('attempts', 0) + 1}
                        temporary = item.with_suffix('.tmp')
                        temporary.write_text(json.dumps(record))
                        temporary.replace(item)
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        status('deadline')
                        return
                    try:
                        result = runner(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL, timeout=min(3, remaining))
                    except (OSError, subprocess.TimeoutExpired):
                        continue
                    if result.returncode:
                        continue  # Retain this record, but do not starve other entries.
                    saved.add(path)
                if saved:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        status('deadline')
                        return
                    result = runner([sys.executable, str(script), 'index'], stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=remaining)
                    if result.returncode:
                        status('command_failed')
                        return
            except (OSError, subprocess.TimeoutExpired):
                status('unavailable')
                return
            for item in batch:
                if queued_paths[item] in saved:
                    item.unlink(missing_ok=True)
            for path in set(paths) - saved:
                for item, record in by_path[path]:
                    if record.get("attempts", 0) + 1 >= MAX_ATTEMPTS:
                        item.replace(item.with_suffix(".failed"))
                        needs_attention = True
            if len(saved) != len(paths):
                status('needs_attention' if needs_attention else 'command_failed')
                return
            if attempts_left == 0:
                status('batch_pending' if any(queue.glob('*.json')) else ('needs_attention' if needs_attention else 'complete'))
                return
        status('deadline')


if __name__ == "__main__":
    try:
        reingest({} if "--flush" in sys.argv else json.load(sys.stdin), flush="--flush" in sys.argv)
    except (ValueError, TypeError, OSError):
        pass
    finally:
        print("{}")
