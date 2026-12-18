"""Exercise retrieval without downloading weights or accessing the user's index."""
import json
import os

import pytest

import research
from scripts import semantic_search as sem
from search_quality_check import run, write_entry, write_linked_project


@pytest.fixture
def library(tmp_path, monkeypatch):
    env = dict(os.environ, RESEARCH_CONTENT_DIR=str(tmp_path / "content"),
               RESEARCH_INDEX_DIR=str(tmp_path), RESEARCH_PROJECTS_DIR=str(tmp_path / "projects"))
    entry = tmp_path / "note.md"
    write_entry(entry)
    write_linked_project(tmp_path / "external")
    for args in [["init"], ["save", "--file", str(entry)],
                 ["link-project", "external", str(tmp_path / "external")]]:
        result = run(args, env)
        assert result.returncode == 0, result.stderr
    monkeypatch.setattr(research, "INDEX_DIR", tmp_path)
    monkeypatch.setattr(research, "DB_PATH", tmp_path / ".db.sqlite3")
    monkeypatch.setattr(research, "ensure_db", lambda: None)


def test_search_scope_and_labels(library, monkeypatch, capsys):
    class Encoder:
        def queries(self, texts):
            return [1]

    class Matrix:
        def __matmul__(self, query):
            return [0.8, 0.82]

    monkeypatch.setattr(sem, "Encoder", Encoder)
    monkeypatch.setattr(sem, "vectors", lambda *args: Matrix())

    def search(*args):
        assert research.main(["search", "lasting impressions", "--semantic", "--json", *args]) == 0
        return json.loads(capsys.readouterr().out)

    assert [r["kind"] for r in search()] == ["linked", "entry"]
    assert search("--project", "missing") == []
    assert search("--project", "external")[0]["kind"] == "linked"
    assert search("--workflow", "collection") == []
    row, = search("--entries-only")
    assert row["match"] == "semantic" and not row["passage_match"]
    assert row["section"] == "tldr" and "_id" not in row
    assert research.main(["search", "lasting impressions", "--semantic", "--compact", "-n", "1"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "semantic\texternal/heath-made-to-stick.md\tHeath and Heath - SUCCESs Framework"]


def test_strict_phrase_and_offline_fallback(library, monkeypatch, capsys):
    def unavailable():
        raise ImportError("missing backend")

    monkeypatch.setattr(sem, "Encoder", unavailable)
    for query, fallback in [('"search quality"', False), ("search quality", True)]:
        assert research.main(["search", query, "--semantic", "--json"]) == 0
        output = capsys.readouterr()
        assert ("missing backend" in output.err) == fallback
        assert json.loads(output.out)[0]["slug"] == "research-plugin.search-quality"


def test_window_and_lexical_tiebreak():
    rows = [("entry", i) for i in range(4)]
    assert sem.rank(rows, [.63, .64, .3, .2], {}, 3) == []
    assert sem.rank(rows, [.81, .8, .7, .4], {rows[1]}, 3) == [(.8, rows[1]), (.81, rows[0])]


def test_incremental_private_cache(tmp_path):
    np = pytest.importorskip("numpy")
    calls = []

    class Encoder:
        path = tmp_path

        def encode(self, texts):
            calls.extend(texts)
            return np.ones((len(texts), 1024))

    for name in ("config.json", "model.safetensors", "tokenizer.json"):
        (tmp_path / name).touch()
    cache = tmp_path / "semantic.npz"
    rows = [("entry", 1, "a", "b"), ("linked", 2, "a", "b")]
    for _ in range(2):
        assert sem.vectors(Encoder(), rows, cache).shape == (2, 1024)
    assert calls == ["a\nb"]
    assert cache.stat().st_mode & 0o077 == 0
    rows[0] = ("entry", 1, "new", "b")
    sem.vectors(Encoder(), rows, cache)
    assert calls == ["a\nb", "new\nb"]
    cache.write_bytes(b"PK\x03\x04broken")
    sem.vectors(Encoder(), rows, cache)
    assert len(calls) == 4


def test_phrase_lookup_preserves_passage_and_scope(library, monkeypatch, capsys):
    monkeypatch.setattr(sem, "Encoder", lambda: pytest.fail("verbatim passage needs no encoder"))
    q = "should handle hyphenated terms like research-plugin without requiring raw FTS5 syntax"
    assert research.main(["search", q, "--semantic", "--project", "research-plugin", "--json"]) == 0
    row, = json.loads(capsys.readouterr().out)
    assert row["passage_match"] and row["section"] == "notes"


def test_anchor_does_not_displace_close_paraphrase():
    rows = [("entry", 1, "Terminal startup time"), ("entry", 2, "Boot latency"),
            ("entry", 3, "Terminal themes"), ("entry", 4, "Terminal startup")]
    result = sem.rank(rows, [.72, .82, .71, -1], {("entry", 1), ("entry", 3)}, 3, "terminal startup")
    assert result == [(.72, ("entry", 1)), (.82, ("entry", 2))]


def test_unique_full_text_evidence_survives_weak_embedding():
    rows = [("linked", 1, "Transcripts"), ("entry", 1, "Interviews")]
    assert sem.rank(rows, [.63, .72], {("linked", 1)}, 3, "conversation recall") == [
        (.63, ("linked", 1)), (.72, ("entry", 1))]


def test_draw_excludes_seen_questions_and_targets():
    from scripts.sample_retrieval import draw
    bank = [{"query": f"Question {i}", "kind": "request", "targets": [str(i)]} for i in range(9)]
    previous = [{"query": "  QUESTION  1", "targets": ["0"]}]
    sample = draw(bank, {"request": 7}, 42, previous)
    assert sample == draw(bank, {"request": 7}, 42, previous)
    assert {x["targets"][0] for x in sample} == set("2345678")
    with pytest.raises(ValueError, match="Insufficient"):
        draw(bank, {"request": 8}, 42, previous)


def test_intent_preserves_question_and_context(library, monkeypatch, capsys):
    from scripts import search_intent
    assert search_intent.facets("Why cache notes? And when did we test this?") == [
        "Why cache notes", "when did we test this"]
    seen = []

    class Encoder:
        def queries(self, texts):
            seen.extend(texts)
            return [1]

    class Matrix:
        def __matmul__(self, query):
            return [.74, .74]

    monkeypatch.setattr(sem, "Encoder", Encoder)
    monkeypatch.setattr(sem, "vectors", lambda *args: Matrix())
    q = "What about the alternatives without cloud storage?"
    assert research.main(["search", q, "--semantic", "--context", "Research Plugin Search",
                          "--entries-only", "--json"]) == 0
    assert len(seen) == 1 and q in seen[0] and "Research Plugin Search" in seen[0]
    row, = json.loads(capsys.readouterr().out)
    assert row["kind"] == "entry"


def test_timeline_keeps_note_date_separate_from_use(library, capsys):
    from scripts import search_intent
    assert search_intent.timeline_requested("When did we use it?")
    assert search_intent.evidence_type("proposed production deployment") == "proposal"
    assert research.main(["search", '"search quality"', "--semantic", "--timeline", "--json"]) == 0
    row, = json.loads(capsys.readouterr().out)
    assert row["note_date"] == "2026-05-27"
    assert "evidence_hint" in row and "deployed_at" not in row


def test_query_features_never_revive_filtered_entries():
    from scripts import search_intent
    docs = [("entry", 1, "Branch indexing", ""), ("linked", 2, "Pilot for indexing", "")]
    assert search_intent.rank(docs, [.75, -1], {}, 3, "history of indexing", timeline=True) == [
        (.75, ("entry", 1))]


def test_repository_cli_is_scoped_and_requires_opt_in(tmp_path, capsys):
    (tmp_path / ".git").mkdir()
    (tmp_path / "AGENTS.md").write_text("The daemon ships as ez-ptyd, formerly ptyd.")
    args = ["search", "aliases like pdyd", "--repos-root", str(tmp_path), "--json"]
    assert research.main(args) == 2
    assert research.main(args + ["--semantic", "--entries-only"]) == 2
    assert research.main(args + ["--semantic"]) == 0
    row, = json.loads(capsys.readouterr().out)
    assert row["evidence_type"] == "possible alias"
