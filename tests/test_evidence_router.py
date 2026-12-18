import json

import pytest

import research
from scripts.evidence_router import plan


@pytest.mark.parametrize("query,source", [
    ("What percentage of model calls used my selection?", "runtime"),
    ("Which local-only repos do I have?", "git"),
    ("What did I ask about durable queues?", "history"),
    ("Which files implement the compiler?", "repository"),
    ("Compare approaches to natural language retrieval", "notes"),
    ("What is the current weather?", "external"),
])
def test_source_priority(query, source):
    assert plan(query)[0] == source


def test_unsupported_runtime_does_not_guess_from_notes(monkeypatch, capsys):
    monkeypatch.setattr(research, "ensure_db", lambda: pytest.fail("read unrelated notes"))
    args = ["search", "how often was my preferred model used?", "--evidence"]
    assert research.main([*args, "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "routes": ["runtime"], "results": [], "missing": ["runtime"]}
    assert research.main(args) == 0
    assert "runtime" in capsys.readouterr().out


def test_explicit_runtime_and_single_budget(tmp_path, capsys):
    path = tmp_path / "usage.jsonl"
    path.write_text(json.dumps({"requested_model": "alpha", "observed_model": "other"}))
    args = ["search", "What percent of selected model alpha matched?", "--runtime-file", str(path)]
    assert research.main(args) == 2
    assert research.main([*args, "--evidence", "-n", "1", "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert not result["missing"]
    row, = result["results"]
    assert row["source"] == "runtime" and "0/1" in row["title"]


def test_scope_disables_other_sources(monkeypatch, capsys):
    from scripts import evidence_router
    monkeypatch.setattr(evidence_router, "collect", lambda *_: pytest.fail("escaped scope"))
    monkeypatch.setattr(research, "ensure_db", lambda: pytest.fail("library only"))
    with pytest.raises(pytest.fail.Exception, match="library only"):
        research.main(["search", "local only repos", "--evidence", "--tag", "guide"])


def test_different_source_and_note_share_one_limit(capsys):
    from argparse import Namespace
    lead = dict(kind="repository", source="git", slug="example#HEAD")
    args = Namespace(evidence=True, n=2, leads=[lead], routes=["git", "notes"], gaps=[], json=True)
    notes = [dict(kind="entry", slug="one"), dict(kind="entry", slug="two")]
    assert research._print_search(args, notes) == 0
    result = json.loads(capsys.readouterr().out)
    assert [x["source"] for x in result["results"]] == ["git", "notes"]


def test_title_and_summary_support_respects_exclusions():
    from scripts.evidence_router import rank_notes
    docs = [("entry", 1, "Storage", "adaptive indexing"),
            ("entry", 2, "Adaptive indexing", "storage"),
            ("entry", 3, "Storage", "batteries")]
    rows = rank_notes(docs, [.73, -1, .70], {}, "adaptive indexing", 3, [])
    assert rows[0][1] == ("entry", 1)
    assert ("entry", 2) not in [k for score, k in rows]
