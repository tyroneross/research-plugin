"""Bounded local Git metadata. Never refresh remotes or read tracked file content."""
import os
from pathlib import Path
import re
import subprocess
from time import monotonic

from scripts.repo_evidence import _near, _projects, _terms, named_project

_INVENTORY = re.compile(r"\b(?:local[ -]+onl?y|no remote|without (?:a )?remote|unpublished)\b", re.I)
_STATUS = re.compile(r"\b(?:status|latest|origin|local main|current branch|ahead|behind)\b", re.I)
_GENERIC = set("git branch status local main origin recent latest history previous work change changes commit commits before repository repositories current previously".split())
_PRIVATE = re.compile(r"password|credential|bearer|api.?key|private.?key|https?://|@|[\x00-\x1f]|[A-Za-z0-9_+=/-]{32}", re.I)


def _git(repo, deadline, *args):
    """None means unreadable, distinct from a successful empty listing."""
    remaining = deadline - monotonic()
    if remaining <= 0:
        return None
    env = {"PATH": os.defpath, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "", "GIT_TERMINAL_PROMPT": "0",
           "GIT_OPTIONAL_LOCKS": "0", "GIT_NO_REPLACE_OBJECTS": "1"}
    try:
        result = subprocess.run(
            ["git", "--no-pager", "--git-dir=.git", "-c", "core.hooksPath=/dev/null",
             "-c", "core.fsmonitor=false", *args],
            cwd=repo, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, timeout=min(remaining, 0.75))
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode == 0:
        return result.stdout[:65536].decode(errors="replace").strip()


def _row(repo, name, section, title, snippet):
    return dict(kind="repository", source="git", slug=f"{name}#{section}",
                path=str(repo), title=title, section=section, snippet=snippet,
                evidence_type="local Git")


def _status(repo, name, deadline):
    head = _git(repo, deadline, "rev-parse", "--short", "--verify", "HEAD")
    branch = _git(repo, deadline, "branch", "--show-current")
    if not head or branch is None:
        return None
    label = "unnamed" if _PRIVATE.search(branch) else (branch or "detached")
    comparison = _git(repo, deadline, "rev-list", "--left-right", "--count",
                      "refs/heads/main...refs/remotes/origin/main", "--")
    note = "Cached main comparison unavailable"
    if comparison and re.fullmatch(r"\d+\s+\d+", comparison):
        ahead, behind = comparison.split()
        note = f"Local main vs cached origin/main: {ahead} ahead, {behind} behind"
    return _row(repo, name, "HEAD", f"{label} {head}", note + ". Working tree not checked.")


def discover(query: str, root: Path, limit: int) -> list[dict]:
    """Inspect a checkout or immediate project roots. Only primary .git directories."""
    root = root.expanduser().resolve()
    if limit <= 0 or not root.is_dir():
        return []
    deadline = monotonic() + 3
    inventory = bool(_INVENTORY.search(query))
    status = bool(_STATUS.search(query))
    words = _terms(query) - _GENERIC
    projects = []
    for repo in _projects(root):
        marker = repo / ".git"
        if marker.is_symlink() or not marker.is_dir() or (marker / "commondir").exists():
            continue
        name = repo.parent.name if repo.name == "repo" else repo.name
        if _PRIVATE.search(name):
            continue
        names = _terms(name)
        common = words & names
        phrase = " ".join(re.findall(r"[a-z0-9]+", name.casefold()))
        exact = phrase in " ".join(re.findall(r"[a-z0-9]+", query.casefold()))
        score = 5 * int(exact) + 2 * len(common) + sum(any(_near(t, n) for t in words) for n in names - common)
        if root == repo or inventory or (score and named_project(query, name)):
            projects.append((score, repo, name, names))

    results = []
    for score, repo, name, names in sorted(projects, reverse=True)[:96 if inventory else 4]:
        if monotonic() >= deadline:
            break
        if inventory:
            if _git(repo, deadline, "remote") == "":
                results.append((0, _row(repo, name, "remotes", "No configured remote",
                                        "Local checkout. Publication elsewhere is unknown.")))
                if len(results) >= limit:
                    break
            continue
        if status:
            row = _status(repo, name, deadline)
            if row:
                results.append((100 + score, row))
        history = _git(repo, deadline, "log", "-60", "--no-show-signature", "--no-decorate",
                       "--format=%h%x09%cs%x09%s", "--")
        for line in (history or "").splitlines():
            fields = line.split("\t", 2)
            if len(fields) != 3:
                continue
            sha, date, subject = fields
            if _PRIVATE.search(subject) or not re.fullmatch(r"[0-9a-f]+", sha):
                continue
            overlap = len((words - names) & _terms(subject))
            if overlap or (not status and not words - names):
                results.append((score + overlap, _row(repo, name, sha, subject[:150],
                                                      f"{date} · {sha} · commit subject")))
    results.sort(key=lambda item: -item[0])
    return [r for _, r in results[:limit]]
