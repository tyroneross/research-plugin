# SPDX-License-Identifier: Apache-2.0
import importlib.util
import json
from pathlib import Path
import subprocess
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location('reingest', Path(__file__).parents[1] / 'hooks/reingest.py')
hook = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(hook)


def test_multifile_patch_coalesces_one_index_and_retains_failed_batch(tmp_path):
    paths = [tmp_path / 'topics/topic/a.md', tmp_path / 'topics/topic/b.md']
    paths[0].parent.mkdir(parents=True)
    for path in paths:
        path.write_text('entry')
    payload = {'tool_name': 'apply_patch', 'cwd': str(tmp_path), 'tool_input': {'command':
        '\n'.join('*** Update File: ' + str(p) for p in paths)}}
    commands = []
    with patch.dict('os.environ', {'RESEARCH_CONTENT_DIR': str(tmp_path), 'RESEARCH_INDEX_DIR': str(tmp_path)}):
        hook.reingest(payload, runner=lambda args, **kw: commands.append(args) or subprocess.CompletedProcess(args, 0))
        assert sum(args[-1] == 'index' for args in commands) == 1
        assert len(commands) == 3
        assert not list((tmp_path / '.hook-reingest').glob('*.json'))
        hook.reingest(payload, runner=lambda args, **kw: subprocess.CompletedProcess(args, 1))
        assert len(list((tmp_path / '.hook-reingest').glob('*.json'))) == 2


def test_outside_topic_tree_does_no_work(tmp_path):
    with patch.dict('os.environ', {'RESEARCH_CONTENT_DIR': str(tmp_path), 'RESEARCH_INDEX_DIR': str(tmp_path)}):
        hook.reingest({'tool_input': {'file_path': str(tmp_path / 'other.md')}})
    assert not (tmp_path / '.hook-reingest').exists()


def test_invalid_payload_is_ignored():
    for payload in (None, [], 'bad', 3):
        assert hook.edited_paths(payload) == []
        hook.reingest(payload)


def test_native_patch_string_and_arguments_are_supported():
    patch_text = '*** Begin Patch\n*** Update File: topics/topic/a.md\n*** End Patch'
    for tool in ('apply_patch', 'functions.apply_patch'):
        for data in (patch_text, {'command': patch_text}, {'input': patch_text}, {'patch': patch_text}):
            assert hook.edited_paths({'tool_name': tool, 'tool_input': data}) == ['topics/topic/a.md']


def test_corrupt_queue_record_cannot_block_valid_work(tmp_path):
    queue = tmp_path / '.hook-reingest'
    queue.mkdir()
    (queue / 'broken.json').write_text('{')
    path = tmp_path / 'topics/topic/a.md'
    path.parent.mkdir(parents=True)
    path.write_text('entry')
    calls = []
    with patch.dict('os.environ', {'RESEARCH_CONTENT_DIR': str(tmp_path), 'RESEARCH_INDEX_DIR': str(tmp_path)}):
        hook.reingest({'tool_input': {'file_path': str(path)}}, runner=lambda args, **kw: calls.append(args) or subprocess.CompletedProcess(args, 0))
    assert len(calls) == 2
    assert not list(queue.glob('*.json'))
    assert list(queue.glob('*.invalid'))


def test_stale_deleted_file_does_not_block_later_valid_work(tmp_path):
    queue = tmp_path / '.hook-reingest'
    queue.mkdir()
    (queue / 'deleted.json').write_text(json.dumps({'path': str(tmp_path / 'topics/topic/deleted.md')}))
    path = tmp_path / 'topics/topic/a.md'
    path.parent.mkdir(parents=True)
    path.write_text('entry')
    calls = []
    with patch.dict('os.environ', {'RESEARCH_CONTENT_DIR': str(tmp_path), 'RESEARCH_INDEX_DIR': str(tmp_path)}):
        hook.reingest({'tool_input': {'file_path': str(path)}}, runner=lambda args, **kw: calls.append(args) or subprocess.CompletedProcess(args, 0))
    assert len(calls) == 2
    assert not list(queue.glob('*.json'))
    assert list(queue.glob('*.missing'))


def test_queued_outside_path_is_never_saved(tmp_path):
    queue = tmp_path / '.hook-reingest'
    queue.mkdir()
    outside = tmp_path / 'private.md'
    outside.write_text('not a research topic')
    (queue / 'outside.json').write_text(json.dumps({'path': str(outside)}))
    calls = []
    with patch.dict('os.environ', {'RESEARCH_CONTENT_DIR': str(tmp_path), 'RESEARCH_INDEX_DIR': str(tmp_path)}):
        hook.reingest({}, flush=True, runner=lambda args, **kw: calls.append(args) or subprocess.CompletedProcess(args, 0))
    assert calls == []
    assert list(queue.glob('*.invalid'))


def test_failed_save_does_not_starve_successful_entry(tmp_path):
    paths = [tmp_path / 'topics/topic/a.md', tmp_path / 'topics/topic/b.md']
    paths[0].parent.mkdir(parents=True)
    for path in paths:
        path.write_text('entry')
    calls = []
    def runner(args, **kw):
        calls.append(args)
        return subprocess.CompletedProcess(args, 2 if str(paths[0]) in args else 0)
    with patch.dict('os.environ', {'RESEARCH_CONTENT_DIR': str(tmp_path), 'RESEARCH_INDEX_DIR': str(tmp_path)}):
        hook.reingest({'tool_name': 'apply_patch', 'tool_input': {'command': '\n'.join('*** Update File: ' + str(p) for p in paths)}}, runner=runner)
    assert len(calls) == 3
    remaining = list((tmp_path / '.hook-reingest').glob('*.json'))
    assert len(remaining) == 1
    assert json.loads(remaining[0].read_text())['path'] == str(paths[0])
    assert json.loads((tmp_path / '.hook-reingest/status').read_text())['status'] == 'command_failed'


def test_timeout_retains_retry_and_allows_later_work(tmp_path):
    paths = [tmp_path / 'topics/topic/a.md', tmp_path / 'topics/topic/b.md']
    paths[0].parent.mkdir(parents=True)
    for path in paths:
        path.write_text('entry')
    calls = []
    def runner(args, **kw):
        calls.append(args)
        if str(paths[0]) in args:
            assert kw['timeout'] <= 3
            raise subprocess.TimeoutExpired(args, kw['timeout'])
        return subprocess.CompletedProcess(args, 0)
    with patch.dict('os.environ', {'RESEARCH_CONTENT_DIR': str(tmp_path), 'RESEARCH_INDEX_DIR': str(tmp_path)}):
        hook.reingest({'tool_name': 'apply_patch', 'tool_input': {'command': '\n'.join('*** Update File: ' + str(p) for p in paths)}}, runner=runner)
        remaining = list((tmp_path / '.hook-reingest').glob('*.json'))
        assert len(remaining) == 1
        assert json.loads(remaining[0].read_text())['attempts'] == 1
        paths[1].write_text('new entry')
        calls.clear()
        hook.reingest({'tool_input': {'file_path': str(paths[1])}}, runner=runner)
    assert str(paths[1]) in calls[0]


def test_fifo_and_oversized_queue_records_are_quarantined(tmp_path):
    import os
    queue = tmp_path / '.hook-reingest'
    queue.mkdir()
    os.mkfifo(queue / 'fifo.json')
    (queue / 'huge.json').write_text(' ' * 8193)
    with patch.dict('os.environ', {'RESEARCH_CONTENT_DIR': str(tmp_path), 'RESEARCH_INDEX_DIR': str(tmp_path)}):
        hook.reingest({}, flush=True)
        assert len(list(queue.glob('*.invalid'))) == 2
        hook.reingest({}, flush=True)
    assert json.loads((queue / 'status').read_text())['status'] == 'needs_attention'


def test_real_shell_hook_indexes_searchable_entries_and_isolates_failed_save(tmp_path):
    import os, sys
    root = Path(__file__).parents[1]
    content = tmp_path / 'content'
    topic = content / 'topics/topic'
    topic.mkdir(parents=True)
    bad = topic / 'a.md'
    good = topic / 'topic.good.md'
    bad.write_text('No frontmatter or slug')
    good.write_text('---\nslug: topic.good\ntitle: Queue recovery check\ncreated: 2026-11-01\n---\n## TL;DR\nDurable recovery searchable\n## Notes\nLocal test\n## Raw\nFixture\n')
    env = {**os.environ, 'RESEARCH_CONTENT_DIR': str(content), 'RESEARCH_INDEX_DIR': str(tmp_path / 'index'), 'RESEARCH_PROJECTS_DIR': str(tmp_path / 'projects'), 'RESEARCH_PLUGIN_ROOT': str(root)}
    payload = {'tool_name': 'apply_patch', 'cwd': str(content), 'tool_input': {'command': '\n'.join('*** Update File: ' + str(p) for p in (bad, good))}}
    result = subprocess.run(['bash', str(root / 'hooks/post-write-reingest.sh')], input=json.dumps(payload), capture_output=True, text=True, env=env, timeout=15)
    assert result.returncode == 0 and json.loads(result.stdout) == {}, result.stderr
    result = subprocess.run([sys.executable, str(root / 'research.py'), 'search', 'Durable recovery', '--json'], capture_output=True, text=True, env=env, timeout=15)
    assert result.returncode == 0, result.stderr
    assert any(row['slug'] == 'topic.good' for row in json.loads(result.stdout))
    queue = tmp_path / 'index/.hook-reingest'
    assert len(list(queue.glob('*.json'))) == 1
    assert json.loads((queue / 'status').read_text())['status'] == 'command_failed'


def test_large_backlog_makes_bounded_progress_across_flushes(tmp_path):
    queue = tmp_path / '.hook-reingest'
    queue.mkdir()
    topic = tmp_path / 'topics/topic'
    topic.mkdir(parents=True)
    for i in range(80):
        path = topic / f'{i:03}.md'
        path.write_text('entry')
        (queue / f'{i:03}.json').write_text(json.dumps({'path': str(path)}))
    calls = []
    with patch.dict('os.environ', {'RESEARCH_CONTENT_DIR': str(tmp_path), 'RESEARCH_INDEX_DIR': str(tmp_path)}):
        for pending in (48, 16, 0):
            calls.clear()
            hook.reingest({}, flush=True, runner=lambda args, **kw: calls.append(args) or subprocess.CompletedProcess(args, 0))
            assert len(calls) <= 33  # <=32 saves and one index per invocation.
            assert len(list(queue.glob('*.json'))) == pending
    assert json.loads((queue / 'status').read_text())['status'] == 'complete'


def test_retry_bookkeeping_cannot_start_child_after_deadline(tmp_path):
    path = tmp_path / 'topics/topic/a.md'
    path.parent.mkdir(parents=True)
    path.write_text('entry')
    clock = [0.0]
    original_replace = Path.replace
    def replace(source, target):
        result = original_replace(source, target)
        if target.suffix == '.json':
            clock[0] = 13.0
        return result
    calls = []
    with patch.dict('os.environ', {'RESEARCH_CONTENT_DIR': str(tmp_path), 'RESEARCH_INDEX_DIR': str(tmp_path)}), patch.object(hook.time, 'monotonic', side_effect=lambda: clock[0]), patch.object(Path, 'replace', replace):
        hook.reingest({'tool_input': {'file_path': str(path)}}, runner=lambda args, **kw: calls.append(args))
    assert calls == []
    assert json.loads((tmp_path / '.hook-reingest/status').read_text())['status'] == 'deadline'
