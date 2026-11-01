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
