from scripts.repo_evidence import discover


def project(path, readme):
    path.mkdir(parents=True)
    (path / ".git").mkdir()
    (path / "README.md").write_text(readme)
    return path


def test_approximate_alias_is_a_lead(tmp_path):
    app = project(tmp_path / "terminal", "A terminal program")
    (app / "AGENTS.md").write_text("The daemon ships as ez-ptyd, formerly ptyd.")
    result, = discover("what nicknames do we have across repos like PDYD?", tmp_path, 3)
    assert result["evidence_type"] == "possible alias"
    assert result["slug"] == "terminal/AGENTS.md"
    assert result["section"] == "line 1"
    assert "ptyd" in result["snippet"]


def test_transfer_uses_target_and_distinct_capabilities(tmp_path):
    src = project(tmp_path / "Trips Planner", "Sharing and conflict detection")
    project(tmp_path / "Family" / "repo", "A shared calendar with appointments")
    for name in ["sharing.ts", "sharing-pure.ts", "conflict-detection.ts"]:
        (src / name).write_text("PRIVATE BODY")
    rows = discover("What can I reuse from Trips in Family?", tmp_path, 3)
    assert [r["slug"] for r in rows] == [
        "Trips Planner/sharing.ts", "Family/repo/README.md", "Trips Planner/conflict-detection.ts"]
    assert "PRIVATE BODY" not in str(rows)


def test_no_symlink_or_sensitive_material(tmp_path):
    outside = tmp_path / "other"
    outside.write_text("The daemon ships as hidden")
    app = project(tmp_path / "terminal", "Secret alias hidden")
    (app / "AGENTS.md").symlink_to(outside)
    (app / "hidden.py").symlink_to(outside)
    (app / "hidden_password.py").touch()
    assert not discover("terminal hidden aliases", tmp_path, 2)
    assert not discover("hidden terminal", tmp_path, 2)
    assert not discover("hidden terminal", tmp_path, 0)
