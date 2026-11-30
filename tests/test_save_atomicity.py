"""Persistence regressions use disposable libraries and actual CLI/hook execution."""
import argparse
import importlib.util
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

import research

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def library(tmp_path, monkeypatch):
    base = tmp_path / 'library'
    monkeypatch.setenv('RESEARCH_BASE_DIR', str(base))
    for name in ('RESEARCH_CONTENT_DIR', 'RESEARCH_INDEX_DIR', 'RESEARCH_PROJECTS_DIR', 'RESEARCH_RUN_ID'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('RESEARCH_PROJECTS_DIR', str(tmp_path / 'projects'))
    monkeypatch.setenv('RESEARCH_PLUGIN_ROOT', str(ROOT))
    return base


def draft(tmp_path, **fields):
    path = tmp_path / 'draft.md'
    fm = {'slug': 'rust.registry', 'title': 'Rust registry', 'created': '2026-11-01', **fields}
    path.write_text(research.dump_frontmatter(fm, '## TL;DR\nSearchable crate registry\n## Notes\nFixture\n## Raw\nEvidence\n'))
    return path


def cli(*args):
    return subprocess.run([sys.executable, str(ROOT / 'research.py'), *args], capture_output=True, text=True)


@pytest.mark.parametrize('fields', [
    {'corroboration': 'high'}, {'corroboration': 1.5}, {'corroboration': True},
    {'sources': [{'url': 'https://example.com', 'captured': '2026-11-01'}]},
    {'sources': [{'url': 'https://example.com', 'captured_at': '2026-11-01T12:00:00'}]},
    {'sources': [{'url': 'https://example.com', 'published': 'yesterday'}]},
    {'sources': [{'url': 'https://example.com', 'modified': 'yesterday'}]},
    {'title': {'invalid': 'mapping'}}, {'tags': 'invalid'},
])
def test_invalid_save_never_writes_or_removes_source(library, tmp_path, fields):
    source = draft(tmp_path, **fields)
    original = source.read_bytes()
    result = cli('save', '--file', str(source), '--move-source')
    assert result.returncode == 2, result.stderr
    assert source.read_bytes() == original
    assert not library.exists()
    assert 'Traceback' not in result.stderr


def test_invalid_update_preserves_canonical_and_search_row(library, tmp_path):
    source = draft(tmp_path)
    assert cli('save', '--file', str(source)).returncode == 0
    canonical = library / 'topics/rust/rust.registry.md'
    original = canonical.read_bytes()
    with sqlite3.connect(library / '.db.sqlite3') as conn:
        row = conn.execute('SELECT * FROM entries').fetchall()
    draft(tmp_path, corroboration='high')
    assert cli('save', '--file', str(source), '--move-source').returncode == 2
    assert canonical.read_bytes() == original
    assert source.exists()
    with sqlite3.connect(library / '.db.sqlite3') as conn:
        assert conn.execute('SELECT * FROM entries').fetchall() == row


def test_atomic_replace_failure_rolls_back_db_and_retains_source(library, tmp_path, monkeypatch):
    for key in ('BASE_DIR', 'CONTENT_DIR', 'INDEX_DIR'):
        monkeypatch.setattr(research, key, library)
    monkeypatch.setattr(research, 'DB_PATH', library / '.db.sqlite3')
    source = draft(tmp_path)
    original_replace = Path.replace
    def fail_canonical(path, target):
        if target.name == 'rust.registry.md':
            assert path.suffix == '.tmp'
            assert research.parse_frontmatter(path.read_text())[0]['slug'] == 'rust.registry'
            raise OSError('simulated rename failure')
        return original_replace(path, target)
    monkeypatch.setattr(Path, 'replace', fail_canonical)
    args = argparse.Namespace(file=str(source), move_source=True, skip_symlink=True, skip_index=True)
    with pytest.raises(OSError, match='rename failure'):
        research.cmd_save(args)
    assert source.exists()
    assert not list((library / 'topics').rglob('*.md'))
    assert not list((library / 'topics').rglob('*.tmp'))
    with sqlite3.connect(library / '.db.sqlite3') as conn:
        assert conn.execute('SELECT count(*) FROM entries').fetchone()[0] == 0


def test_move_source_happens_after_indexing(library, tmp_path, monkeypatch):
    for key in ('BASE_DIR', 'CONTENT_DIR', 'INDEX_DIR'):
        monkeypatch.setattr(research, key, library)
    monkeypatch.setattr(research, 'DB_PATH', library / '.db.sqlite3')
    source = draft(tmp_path)
    def failed_index():
        assert source.exists()
        raise OSError('index failure')
    monkeypatch.setattr(research, '_rebuild_indexes', failed_index)
    args = argparse.Namespace(file=str(source), move_source=True, skip_symlink=True, skip_index=False)
    with pytest.raises(OSError, match='index failure'):
        research.cmd_save(args)
    assert source.exists()


def test_real_edit_hook_preserves_authorship_and_updates_search(library, tmp_path):
    source = draft(tmp_path)
    result = cli('save', '--file', str(source), '--run-id', 'run-original', '--actor-type', 'human',
                 '--actor-id', 'fixture-author', '--host', 'fixture', '--session-id', 'fixture', '--tool-version', 'fixture')
    assert result.returncode == 0, result.stderr
    canonical = library / 'topics/rust/rust.registry.md'
    canonical.write_text(canonical.read_text().replace('Searchable crate registry', 'Zirconium crates searchable'))
    original = canonical.read_bytes()
    with sqlite3.connect(library / '.db.sqlite3') as conn:
        runs = conn.execute('SELECT * FROM research_runs').fetchall()
        events = conn.execute('SELECT * FROM audit_events').fetchall()
    payload = {'tool_input': {'file_path': str(canonical)}}
    result = subprocess.run([sys.executable, str(ROOT / 'hooks/reingest.py')], input=json.dumps(payload), capture_output=True, text=True)
    assert result.returncode == 0
    assert canonical.read_bytes() == original
    fm, _ = research.parse_frontmatter(canonical.read_text())
    assert fm['research_run_id'] == 'run-original' and fm['provenance']['actor_type'] == 'human'
    with sqlite3.connect(library / '.db.sqlite3') as conn:
        assert conn.execute('SELECT * FROM research_runs').fetchall() == runs
        assert conn.execute('SELECT * FROM audit_events').fetchall() == events
    result = cli('search', 'Zirconium', '--json')
    assert result.returncode == 0 and json.loads(result.stdout)[0]['slug'] == 'rust.registry'


def test_hook_retry_exhaustion_is_durable_and_reported_by_doctor(library, tmp_path):
    spec = importlib.util.spec_from_file_location('retry_hook', ROOT / 'hooks/reingest.py')
    hook = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hook)
    path = library / 'topics/rust/rust.invalid.md'
    path.parent.mkdir(parents=True)
    path.write_text('---\n- malformed\n---\nbody\n')
    calls = []
    def fail(args, **kwargs):
        calls.append(args)
        return subprocess.CompletedProcess(args, 2)
    hook.reingest({'tool_input': {'file_path': str(path)}}, runner=fail)
    for _ in range(hook.MAX_ATTEMPTS + 2):
        hook.reingest({}, flush=True, runner=fail)
    assert len(calls) == hook.MAX_ATTEMPTS
    assert all(args[2] == 'reindex-entry' for args in calls)
    queue = library / '.hook-reingest'
    assert not list(queue.glob('*.json')) and len(list(queue.glob('*.failed'))) == 1
    result = cli('doctor', '--json')
    report = json.loads(result.stdout)
    assert result.returncode == 1 and report['checks']['hook_reingest']['passed'] is False
    assert report['checks']['frontmatter']['malformed'][0]['reason'] == 'frontmatter must be an object'
    assert report['checks']['hook_reingest']['records'][0].endswith('.failed')
