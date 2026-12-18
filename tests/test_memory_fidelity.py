"""Memory must retain caveats, and distinguish a hit in the body from a title."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import research


def test_repeated_headings_and_fenced_examples():
    body = """A scope limitation
## Notes
Earlier observation
~~~md
## Raw
example
~~~
## notes
The correction is provisional
## Raw
Study A
## Raw
Study B
"""
    sections = research.split_sections(body)
    assert sections['raw'] == 'Study A\n\nStudy B'
    assert sections['notes'] == body.split('## Notes')[0] + '\n' + (
        'Earlier observation\n~~~md\n## Raw\nexample\n~~~\n\nThe correction is provisional')
    assert research.split_sections('No special headings')['notes'] == 'No special headings'


@pytest.mark.parametrize('question,expected', [
    ('What do we know about "New York" latency?', '"New York" "latency"'),
    ('please show me the update', '"update"'),
    ('which notes mention no approval', '"no" "approval"'),
    ('"find the" limit', '"find the" "limit"'),
    ('Find C++ testing', '"C++" "testing"'),
])
def test_recall_preserves_constraints(question, expected):
    assert research._recall_query(question) == expected


def test_store_retrieve_and_correct(tmp_path):
    env = dict(os.environ, RESEARCH_CONTENT_DIR=str(tmp_path / 'content'),
               RESEARCH_INDEX_DIR=str(tmp_path / 'index'),
               RESEARCH_PROJECTS_DIR=str(tmp_path / 'projects'))
    def run(*args):
        return subprocess.check_output([sys.executable, str(ROOT / 'research.py'), *args],
                                       text=True, env=env)
    run('init')
    source = tmp_path / 'source.md'
    body = """---
slug: ui.checks
title: Prototype Walkthrough
topics: [ui]
status: evergreen
created: 2026-12-18
reviewed: 2026-12-18
workflow: collection
sources: []
---
Pilot participants only.
## TL;DR
Latency is uncertain.
## Notes
Latency did not predict completion.
## Notes
Replication pending.
## Raw
No external validation.
"""
    source.write_text(body)
    run('save', '--file', str(source), '--no-index')
    canonical = tmp_path / 'content/topics/ui/ui.checks.md'
    original = canonical.read_bytes()
    def hits(q, *args):
        return json.loads(run('search', q, '--json', *args))
    q = 'what did we learn about latency completion'
    assert not hits(q)
    row, = hits(q, '--recall')
    assert row['section'] == 'notes' and row['passage_match']
    assert '[Latency] did not predict [completion]' in row['snippet']
    assert row['workflow'] == 'collection'
    assert hits('participants') and hits('replication')
    assert not hits(q + ' payroll', '--recall')
    assert not hits('walkthrough')[0]['passage_match']
    assert canonical.read_bytes() == original
    canonical.write_bytes(original.replace(b'Replication pending.', b'Replication inconclusive.'))
    run('reindex-entry', '--file', str(canonical))
    assert not hits('pending')
    assert hits('inconclusive')[0]['section'] == 'notes'


def test_fence_inline_and_stemmed_terms(tmp_path):
    import sqlite3
    from argparse import Namespace

    assert research.split_sections('```inline```\n## Raw\nEvidence')['raw'] == 'Evidence'
    conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    conn.executescript(research.SCHEMA)
    conn.execute("INSERT INTO entries (slug,path,tldr,notes) VALUES ('a','p','run runs running','run budget')")
    args = Namespace(tag=None, topic=None, project=None, status=None, n=3)
    row, = research._search_entries(conn, args, research._recall_query('find run budget'))
    research._show_passage(row)
    assert row['section'] == 'notes'


def test_single_pass_ingest(tmp_path, monkeypatch):
    from unittest.mock import patch

    for key in ('BASE_DIR', 'CONTENT_DIR', 'INDEX_DIR', 'GIT_FOLDER'):
        monkeypatch.setattr(research, key, tmp_path)
    monkeypatch.setattr(research, 'DB_PATH', tmp_path / '.db.sqlite3')
    source = tmp_path / 'test.md'
    source.write_text('---\nslug: pilot.fixture\ntitle: Fixture\ntopics: [pilot]\n---\n## Notes\nFirst')
    for command in (['save', '--file', str(source), '--no-index'], ['sync', '--no-index'],
                    ['reindex-entry', '--file', str(tmp_path / 'topics/pilot/pilot.fixture.md')]):
        with patch.object(research, 'parse_frontmatter', wraps=research.parse_frontmatter) as parse, \
             patch.object(research, 'split_sections', wraps=research.split_sections) as split:
            assert research.main(command) == 0
            assert parse.call_count == split.call_count == 1
