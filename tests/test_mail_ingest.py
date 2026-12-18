"""Exercise the public intake path with synthetic message links only."""
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

import research


@pytest.mark.parametrize("phrase", ["Temporal/Research-Arc", "active-ingestion", "active project ingestion"])
def test_arc_is_a_candidate_not_an_automatic_choice(phrase):
    route = research._research_route({"query": f"Run {phrase} on supplied mail"})
    assert route["workflow"] == "synthesis"
    assert route["task_shape"] == "collect"
    assert route["approaches"] == []
    assert [c["approach"] for c in route["approach_candidates"]] == ["longitudinal_update"]
    assert research._research_route({"query": phrase, "approaches": []})["approach_candidates"] == []


def ingest(tmp_path, *flags):
    root = str(tmp_path / "library")
    return subprocess.run(
        [sys.executable, research.__file__, "ingest", str(tmp_path / "inputs"),
         "--json", "--project", "sample", "--topics", "agents", *flags],
        env=dict(os.environ, RESEARCH_CONTENT_DIR=root, RESEARCH_INDEX_DIR=root,
                 RESEARCH_PROJECTS_DIR=str(tmp_path)), text=True, capture_output=True,
    )


def test_distinct_messages_survive_save_and_index(tmp_path):
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    base = "https://mail.google.com/mail/u/?authuser=test%40example.org#all/"
    for key, ext in [("aaa", "md"), ("bbb", "markdown")]:
        (inputs / f"{key}.{ext}").write_text(
            f"---\nslug: agents.{key}\ntitle: Same subject\nprojects: null\ntopics: null\n"
            f"sources:\n  - url: {base}{key}\n---\nBody"
        )
    preview = ingest(tmp_path)
    result = ingest(tmp_path, "--save")
    assert result.returncode == preview.returncode == 0, result.stderr
    drafts = json.loads(preview.stdout)
    receipts = json.loads(result.stdout)
    assert len(receipts) == len(drafts) == 2
    assert len({d["frontmatter"]["research_run_id"] for d in receipts}) == 1
    for d in receipts:
        assert d["frontmatter"] == research.parse_frontmatter(Path(d["canonical_path"]).read_text())[0]
    library = tmp_path / "library"
    with sqlite3.connect(library / ".db.sqlite3") as db:
        assert db.execute("SELECT event_type FROM audit_events ORDER BY seq DESC LIMIT 1").fetchone() == ("run.completed",)
        assert db.execute("SELECT canonical_url FROM sources ORDER BY canonical_url").fetchall() == [
            (base + "aaa",), (base + "bbb",)]
    index = (library / "projects/sample/INDEX.md").read_text()
    assert "agents.aaa" in index and "agents.bbb" in index
    assert research._canonical_source_url("https://example.org/page#all/aaa") == "https://example.org/page"


def test_partial_batch_returns_failure_and_indexes_saved_prefix(tmp_path):
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    (inputs / "a.md").write_text("# First")
    (inputs / "b.md").write_text("---\nslug: invalid/path\n---\nBody")
    result = ingest(tmp_path, "--save")
    assert result.returncode == 2
    assert "after 1 save" in result.stderr
    assert len(json.loads(result.stdout)["saved"]) == 1
    with sqlite3.connect(tmp_path / "library/.db.sqlite3") as db:
        assert not db.execute("SELECT 1 FROM audit_events WHERE event_type='run.completed'").fetchone()
    assert "agents.a" in (tmp_path / "library/projects/sample/INDEX.md").read_text()
    assert "### sample" in (tmp_path / "library/PORTFOLIO.md").read_text()


def test_repeated_subject_slug_cannot_overwrite_an_earlier_message(tmp_path):
    for folder in ("first", "second"):
        directory = tmp_path / "inputs" / folder
        directory.mkdir(parents=True)
        (directory / "reply.md").write_text(folder)
    result = ingest(tmp_path, "--save")
    assert result.returncode == 2
    assert "duplicate slug" in result.stderr
    assert not (tmp_path / "library/topics/agents/agents.reply.md").exists()
    inbox = ingest(tmp_path, "--inbox")
    assert json.loads(inbox.stdout)["copied"] == 2


def test_corpus_freshness_and_snowball():
    query = "Read my unread emails and show how our understanding of agent memory evolved"
    route = research._research_route({"query": query})
    assert route["approach_candidates"][0]["approach"] == "longitudinal_update"
    assert route["persist"]
    route = research._research_route({"query": "current state in the supplied sources",
                                      "source_policy": "supplied", "freshness": "corpus"})
    assert not route["web_required"] and not route["blockers"]
    route = research._research_route({"query": "expand its source search until finding repeatable claims"})
    assert route["approach_candidates"][0]["approach"] == "seeded_snowball"


def test_replay_provenance_and_cross_batch_mail_identity(tmp_path):
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    path = inputs / "message.md"
    fm = dict(slug="agents.reply", workflow="collection", research_run_id="old",
              provenance={"actor_id": "sender"}, sources=[{"url": "https://mail.google.com/mail/u/0/#all/abc"}])
    path.write_text(research.dump_frontmatter(fm, "First"))
    result = ingest(tmp_path, "--save", "--actor-id", "reviewer")
    saved = json.loads(result.stdout)[0]["frontmatter"]
    assert saved["origin_provenance"]["provenance"]["actor_id"] == "sender"
    assert saved["provenance"]["actor_id"] == "reviewer"
    assert saved["research_run_id"] != "old"
    fm["sources"][0]["url"] += "2"
    path.write_text(research.dump_frontmatter(fm, "Second"))
    assert ingest(tmp_path, "--save").returncode == 2
    assert "First" in (tmp_path / "library/topics/agents/agents.reply.md").read_text()


def test_exact_filters_and_authored_links(tmp_path):
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    for slug, body in [("a", "[source](agents.b.md#raw)"), ("b", "evidence"), ("c", "commentary")]:
        fm = dict(slug="agents." + slug, tags=["sample"], workflow="collection")
        (inputs / f"{slug}.md").write_text(research.dump_frontmatter(
            fm, f"## TL;DR\nRegression\n## Notes\n{body}\n## Raw\n[[agents.c]]"))
    result = ingest(tmp_path, "--save")
    assert result.returncode == 0
    a, b, c = json.loads(result.stdout)
    assert b["frontmatter"]["inbound"] == ["agents.a"]
    assert c["frontmatter"]["inbound"] == []
    with sqlite3.connect(tmp_path / "library/.db.sqlite3") as db:
        import argparse
        db.row_factory = sqlite3.Row
        args = argparse.Namespace(project="sample", tag=None, topic=None, status=None, workflow="collection", n=20)
        q = "regression missingterm"
        assert not research._search_entries(db, args, research._plain_fts_query(q))
        broad = research._plain_fts_query(q, any_term=True)
        assert research._search_entries(db, args, broad)[0]["project"] == "sample"
        for field, wrong in [("tag", "%"), ("project", "sam_le"), ("topic", "agent_"), ("workflow", "synthesis")]:
            assert not research._search_entries(db, argparse.Namespace(**{**vars(args), field: wrong}), broad)


def test_only_reindex_accepts_legacy_capture_day(tmp_path):
    source = {"url": "https://example.org/", "captured": "2026-07-11"}
    fm = {"slug": "agents.old", "sources": [source]}
    with pytest.raises(ValueError, match="timezone"):
        research._entry_row(fm, "", tmp_path / "a.md")
    row = research._entry_row(fm, "", tmp_path / "a.md", reindex=True)
    assert json.loads(row[6])[0]["captured"] == "2026-07-11"
    source["captured_at"] = source.pop("captured")
    with pytest.raises(ValueError, match="timezone"):
        research._entry_row(fm, "", tmp_path / "a.md", reindex=True)
