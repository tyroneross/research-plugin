"""Opt-in discovery in immediate local checkouts. No network, writes or code execution."""
import os
from pathlib import Path
import re

_ALIAS = re.compile(r"\b(alias(?:es)?|nickname[s]?|formerly|renamed|ships as|also known as|aka|provisional name)\b", re.I)
_REUSE = re.compile(r"\b(reuse\w*|reusable|transfer\w*|port|incorporate|borrow|adapt)\b", re.I)
_SKIP = {"worktrees", "build", "target", "vendor", "dist", "node_modules", "archive",
         "fixtures", "examples", "tests", "test", "generated", "coverage", "__pycache__"}
_PRIVATE = re.compile(r"secret|password|credential|bearer|api.?key|private.?key|token|https?://|@|[A-Za-z0-9_+=/-]{48}", re.I)
_SOURCE = {".py", ".ts", ".tsx", ".js", ".jsx", ".rs", ".swift", ".go", ".kt", ".java", ".rb"}
_STOP = set("app and apps the from with what when different for repos repo all that use can new into across have how this code like are did them about could some that aliases alias nickname nicknames".split())
# Bridge requirements and source filenames without indexing source bodies.
_GROUPS = ("shared sharing share permissions invitations invite permission",
           "calendar schedule scheduling appointment conflict overlap events",
           "duplicate dedup dedupe deduplication merge",
           "reminders notifications alerts notification",
           "search index retrieval ranking",
           "login auth authentication oauth")


def _terms(text):
    words = re.sub(r"([a-z])([A-Z])", r"\1 \2", text).lower()
    return {w for w in re.findall(r"[a-z0-9]+", words) if len(w) > 2} - _STOP


def _near(word, name):
    """One differing character or adjacent transposition in a project or alias."""
    if len(word) < 4 or abs(len(word) - len(name)) > 1:
        return False
    a, b = sorted((word, name), key=len)
    i = next((j for j in range(len(a)) if a[j] != b[j]), len(a))
    if len(a) != len(b):
        return a[i:] == b[i + 1:]
    return a[i + 1:] == b[i + 1:] or a[i:i+2][::-1] + a[i+2:] == b[i:]


def named_project(query, label):
    """Avoid treating generic words in project names as a project request."""
    names = _terms(label)
    query_terms = _terms(query)
    generic = set("ai agent agents app assistant project tools plugin code server local memory search development skills research build claude codex github model".split())
    return bool(names and (names <= query_terms or (names & query_terms) - generic))


def _projects(root):
    if (root / ".git").exists():
        yield root
        return
    for path in sorted(root.iterdir())[:512]:
        if path.is_symlink() or path.name.startswith(".") or not path.is_dir():
            continue
        nested = path / "repo"
        if (path / ".git").exists():
            yield path
        elif not nested.is_symlink() and (nested / ".git").exists():
            yield nested


def _lines(path):
    try:
        if path.is_symlink() or not path.is_file():
            return []
        with path.open("rb") as f:
            text = f.read(24576).decode(errors="replace")
    except OSError:
        return []
    return [(i, line.strip()[:210]) for i, line in enumerate(text.splitlines(), 1)
            if len(line.strip()) >= 8 and not _PRIVATE.search(line) and "\x00" not in line]


def _files(repo):
    count = 0
    for directory, dirs, files in os.walk(repo, followlinks=False):
        base = Path(directory)
        depth = len(base.relative_to(repo).parts)
        dirs[:] = sorted(d for d in dirs if depth < 5 and not d.startswith(".")
                         and d.lower() not in _SKIP and not _PRIVATE.search(d))[:48]
        count += len(files) + 1
        for name in sorted(files)[:512]:
            path = base / name
            if (path.suffix in _SOURCE and not name.startswith(".") and not _PRIVATE.search(name)
                    and not path.is_symlink() and path.is_file()):
                yield path
        if count >= 5000:
            return


def _row(root, path, kind, snippet, line=None):
    slug = str(path.relative_to(root))
    section = f"line {line}" if line else "filename"
    return dict(kind="repository", slug=slug, title=f"{kind} · {path.name}",
                path=str(path), section=section, snippet=snippet, evidence_type=kind)


def discover(query: str, root: Path, limit: int, *, strict=False) -> list[dict]:
    """Return local evidence leads. Approximate aliases and filename matches need verification."""
    root = root.expanduser().resolve()
    if limit <= 0 or not root.is_dir():
        return []
    words = _terms(query)
    aliases = bool(_ALIAS.search(query))
    reuse = bool(_REUSE.search(query))
    projects, matches = [], []
    for repo in _projects(root):
        label = repo.parent.name if repo.name == "repo" else repo.name
        names = _terms(label)
        shared = names & words
        near = any(_near(w, n) for w in words for n in names) if not shared else False
        if (shared and (not strict or named_project(query, label))) or (near and (not strict or len(names) == 1)) or root == repo:
            position = min((query.lower().find(n) for n in shared), default=len(query))
            projects.append((position, -len(shared), repo, near))
        if aliases:
            for filename in ("AGENTS.md", "README.md", "CLAUDE.md"):
                path = repo / filename
                for i, line in _lines(path):
                    if not _ALIAS.search(line):
                        continue
                    terms = _terms(line) - {"alias", "aliases", "nickname", "nicknames"}
                    exact = bool(terms & words)
                    fuzzy = near or any(_near(w, n) for w in words for n in terms)
                    score = 3 if exact else 2 if fuzzy else 1 if shared else 0
                    if score or not words:
                        kind = "possible alias" if fuzzy and not exact else "alias mention"
                        matches.append((score, _row(root, path, kind, line, i)))
                        break
    if aliases:
        return [row for _, row in sorted(matches, key=lambda x: -x[0])[:limit]]

    selected = sorted(projects)[:4]
    guidance = []
    needs = set(words)
    features = set()
    vocabulary = set(" ".join(_GROUPS).split())
    for _, _, repo, near in selected:
        path = repo / "README.md"
        lines = _lines(path)
        if lines:
            i, text = max(lines, key=lambda item: (len(_terms(item[1]) & words),
                                                    len(_terms(item[1]) & vocabulary) if reuse else 0))
            guidance.append(_row(root, path, "possible project" if near else "project description", text, i))
            if reuse:
                terms = features if repo == selected[0][2] else needs
                for _, line in lines[:8]:
                    terms.update(_terms(line) & vocabulary)
    if reuse:
        for group in _GROUPS:
            terms = set(group.split())
            if terms & needs:
                needs.update(terms)
        if len(selected) == 1:
            needs.update(features)
    for _, _, repo, near in selected[:1] if reuse else selected:
        for path in _files(repo):
            hits = _terms(path.stem) & needs
            if not hits:
                continue
            score = 2 * len(hits) - len(_terms(path.stem)) + 3 * int(path.parent.name in {"services", "lib"})
            score += 2 * len(hits & features)
            kind = "reuse candidate" if reuse else "source candidate"
            matches.append((score, _row(root, path, kind, "Filename matches " + ", ".join(sorted(hits)))))
    ranked = [row for _, row in sorted(matches, key=lambda x: -x[0])]
    if reuse:
        # Cover distinct capabilities before duplicate implementation variants.
        covered, unique, others = set(), [], []
        for row in ranked:
            hits = _terms(Path(row["path"]).stem) & needs
            (unique if hits - covered else others).append(row)
            covered.update(hits)
        ranked = unique + others
    if reuse and len(guidance) > 1:
        ranked.insert(1, guidance.pop())
    return (ranked + guidance)[:limit]
