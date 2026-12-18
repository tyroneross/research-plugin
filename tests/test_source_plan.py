import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import research


def request(task='a', **overrides):
    item = dict(task=task, url='https://example.org/guide', scope='public en v1',
                locator='page 1', since='2025-01-01T00:00:00Z')
    return {**item, **overrides}


def test_ownership_and_separation(tmp_path):
    rows = [request(), request('b'), request('c', locator='page 2'),
            request('d', scope='v2'), request('e', since='2025-02-01T00:00:00Z')]
    result = research._source_plan(rows, tmp_path, None)
    assert [j['owner'] for j in result['collect']] == ['a','d','e']
    assert result['collect'][0]['needs'] == [
        {'locator': 'page 1', 'tasks': ['a','b']}, {'locator': 'page 2', 'tasks': ['c']}]


def test_reuse_once_and_refuse_stale_modified_or_missing(tmp_path):
    c = sqlite3.connect(':memory:')
    c.row_factory = sqlite3.Row
    c.executescript(research.SCHEMA)
    path = tmp_path / 'saved.txt'
    path.write_text('bounded evidence')
    manifest = dict(url=request()['url'], locator='page 1', raw_ref=str(path),
                    captured_at='2025-01-02T00:00:00Z',
                    content_hash='sha256:' + research._file_sha256(path))
    oid, = research._record_sources_for_entry(c, sources=[manifest], run_id='r', entry_slug='a')
    a = request(capture=path.name, observation=oid)
    result = research._source_plan([a, dict(a, task='b')], tmp_path, c)
    assert result['files_checked'] == 1 and not result['collect']
    assert result['reuse'][0]['tasks'] == ['a', 'b']
    for changes in (dict(locator='page 2'), dict(url='https://other.example/'),
                    dict(since='2025-01-03T00:00:00Z'), dict(observation='absent')):
        assert research._source_plan([{**a, **changes}], tmp_path, c)['collect']
    path.write_text('changed')
    assert research._source_plan([a], tmp_path, c)['collect']
    path.unlink()
    assert research._source_plan([a], tmp_path, c)['collect']


@pytest.mark.parametrize('change', [dict(url='https://user:pass@example.org'), dict(task=''),
                                    dict(capture='../x', observation='x'), dict(capture='x'),
                                    dict(since='2025-01-01')])
def test_bad_input(tmp_path, change):
    with pytest.raises(ValueError):
        research._source_plan([{**request(), **change}], tmp_path, None)


def test_cli_does_not_create_a_database(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(research, 'DB_PATH', tmp_path / 'missing.db')
    path = tmp_path / 'requests.json'
    path.write_text(json.dumps([request(), request('second')]))
    assert research.main(['source-plan', '--file', str(path)]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert len(plan['collect']) == 1
    assert not research.DB_PATH.exists()
