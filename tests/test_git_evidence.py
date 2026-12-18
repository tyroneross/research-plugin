import subprocess

from scripts.git_evidence import discover


def git(path, *args):
    subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
                    "-c", "core.hooksPath=/dev/null", *args], cwd=path, check=True)


def checkout(path):
    path.mkdir(parents=True)
    git(path, "init", "-q", "-b", "main")
    git(path, "commit", "--allow-empty", "-qm", "Add indexing to task search")
    return path


def test_inventory_distinguishes_missing_and_invalid(tmp_path):
    checkout(tmp_path / "one")
    remote = checkout(tmp_path / "two" / "repo")
    git(remote, "remote", "add", "origin", "https://example.org/private")
    (tmp_path / "bad" / ".git").mkdir(parents=True)
    (tmp_path / "external").symlink_to(remote)
    result, = discover("what are the local ony repos", tmp_path, 5)
    assert result["slug"] == "one#remotes"


def test_local_history_and_status(tmp_path):
    repo = checkout(tmp_path / "build-loop")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(repo, "commit", "--allow-empty", "-qm", "task search private key hidden")
    snapshot = (repo / ".git" / "index").read_bytes()
    status, = discover("latest build loop status", tmp_path, 1)
    assert "1 ahead, 0 behind" in status["snippet"]
    event, = discover("previous work on build loop task search", tmp_path, 3)
    assert event["source"] == "git" and event["title"] == "Add indexing to task search"
    assert (repo / ".git" / "index").read_bytes() == snapshot
    assert discover("unknown project", tmp_path, 3) == []
    assert discover("latest build loop status", tmp_path, 0) == []
