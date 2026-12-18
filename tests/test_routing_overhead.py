"""The public entry point accepts contracts without files and keeps receipts compact."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]


def route(tmp_path, *args):
    env = dict(os.environ, RESEARCH_BASE_DIR=str(tmp_path / 'unused-library'))
    for key in ('RESEARCH_CONTENT_DIR', 'RESEARCH_INDEX_DIR'):
        env.pop(key, None)
    result = subprocess.run([sys.executable, str(ROOT / 'research.py'), 'route', *args],
                            env=env, capture_output=True, text=True)
    assert not (tmp_path / 'unused-library').exists()
    return result


def test_inline_request_matches_saved_contract_without_writing(tmp_path):
    request = {'query': 'Calculate these supplied values', 'task_shape': 'explain',
               'methods': ['measurement'], 'approaches': [],
               'overrides': {'source_policy': 'supplied', 'computation': 'on_demand', 'persist': False}}
    inline = route(tmp_path, '--request', json.dumps(request), '--json')
    saved = tmp_path / 'request.json'
    saved.write_text(json.dumps(request))
    from_file = route(tmp_path, '--request-file', str(saved), '--json')
    assert inline.returncode == from_file.returncode == 0
    assert json.loads(inline.stdout) == json.loads(from_file.stdout)
    assert json.loads(inline.stdout)['computation'] == 'on_demand'


def test_static_contract_text_requires_verbose(tmp_path):
    args = ['--request', json.dumps({'query': 'Assess outcomes', 'task_shape': 'compare',
                                    'methods': ['qualitative'], 'approaches': ['scenario_analysis']})]
    compact = route(tmp_path, *args, '--json')
    verbose = route(tmp_path, *args, '--json', '--verbose')
    assert compact.returncode == verbose.returncode == 0
    brief, full = json.loads(compact.stdout), json.loads(verbose.stdout)
    assert 'reasons' not in brief and 'calculation_contract' not in brief
    assert full['reasons'] and full['calculation_contract']['required_artifacts']
    for group in ('stages', 'approach_contracts'):
        assert 'required_inputs' not in brief[group][0] and 'completion_rule' not in brief[group][0]
        assert full[group][0]['required_inputs'] and full[group][0]['completion_rule']
    for field in ('status', 'workflow', 'depth', 'computation', 'required_capabilities', 'blockers'):
        assert brief[field] == full[field]
    plain = route(tmp_path, *args)
    assert plain.returncode == 0 and 'Status: planned' in plain.stdout
    assert full['reasons'][0] not in plain.stdout
    assert len(compact.stdout) < len(verbose.stdout)


@pytest.mark.parametrize('contract_text', ['{', '[]', '{"query":"test","unknown":true}'])
def test_invalid_inline_contract_fails_without_traceback(tmp_path, contract_text):
    result = route(tmp_path, '--request', contract_text, '--json')
    assert result.returncode == 2 and 'Traceback' not in result.stderr


def test_route_input_modes_are_exclusive(tmp_path):
    result = route(tmp_path, '--query', 'test', '--request', '{"query":"test"}')
    assert result.returncode == 2


def test_one_tier_definition_and_one_full_flow_preflight():
    skill = (ROOT / 'skills/research/SKILL.md').read_text()
    command = (ROOT / 'commands/research.md').read_text()
    tier_docs = [ROOT / 'skills/research/references' / name for name in ('credibility.md', 'source_scoring.md')]
    definitions = [line for text in [skill] + [p.read_text() for p in tier_docs]
                   for line in text.splitlines() if line.startswith('|') and 'Tier' in line and 'Sources' in line]
    assert len(definitions) == 1
    assert 'research.py" depth ' not in skill
    assert '--request-file <request.json>' not in command
    assert 'read that file directly' in command
    assert 'If the skill file is unavailable' in command


def test_selected_execution_references_do_not_load_selection_guide(tmp_path):
    result = route(tmp_path, '--request', json.dumps({'query': 'Assess this evidence',
                   'approaches': ['thematic_synthesis', 'expert_interview']}), '--json')
    receipt = json.loads(result.stdout)
    assert receipt['approach_selection_required'] is False
    for contract in receipt['approach_contracts']:
        assert 'approach-selection.md' not in contract['reference']
        assert (ROOT / contract['reference'].split('#')[0]).is_file()


def test_overlays_reuse_route_depth_and_gate_selection_guide():
    financial = (ROOT / 'skills/financial-research/SKILL.md').read_text()
    optimization = (ROOT / 'skills/research/references/query-optimization.md').read_text()
    standalone = (ROOT / 'commands/optimize.md').read_text()
    assert 'Reuse its route receipt' in financial
    assert 'approach_selection_required: true' in financial
    assert 'Only standalone optimization without a route receipt' in optimization
    assert 'Only for standalone optimization' in standalone


def test_skill_example_routes_without_retry(tmp_path):
    import shlex

    skill = (ROOT / 'skills/research/SKILL.md').read_text()
    example = next(line for line in skill.splitlines() if ' route --request ' in line)
    args = shlex.split(example)
    result = route(tmp_path, *args[args.index('route') + 1:])
    assert result.returncode == 0, result.stderr
    receipt = json.loads(result.stdout)
    assert receipt['task_shape'] == 'compare'
    assert receipt['depth'] == 'light'
    assert receipt['persist'] is False
    assert not receipt['blockers']


def test_light_skill_loads_full_contract_only_on_demand():
    folder = ROOT / 'skills/research'
    entry = (folder / 'SKILL.md').read_text()
    assert len(entry.encode()) < 6000
    assert '(workflow.md)' in entry
    workflow = (folder / 'workflow.md').read_text()
    for heading in ('### Phase 1', '### Phase 2', '### Phase 6', 'research.py" save'):
        assert heading in workflow


@pytest.mark.parametrize('changes,stance,scope,direct', [
    ({}, 'supports', 'direct', True),
    ({'context': ' MOBILE  '}, 'supports', 'direct', True),
    ({}, 'contradicts', 'direct', False),
    ({}, 'unclear', 'direct', False),
    ({'intervention': 'provider'}, 'supports', 'indirect', False),
    ({'outcome': 'interest'}, 'supports', 'indirect', False),
    ({'context': None}, 'supports', 'unknown', False),
    ({'context': None, 'outcome': 'interest'}, 'supports', 'indirect', False),
])
def test_claim_scope(changes, stance, scope, direct):
    claim = dict(context='mobile', intervention='signature style', outcome='completion')
    data = dict(claim=claim, source={**claim, **changes}, reference='paper table 2',
                finding='Mobile survey results', stance=stance)
    result = subprocess.run([sys.executable, str(ROOT / 'research.py'), 'relevance',
                             '--request', json.dumps(data)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    receipt = json.loads(result.stdout)
    assert receipt['scope'] == scope
    assert receipt['direct_support'] is direct
    assert receipt['missing'] == [k for k, v in changes.items() if v is None]


def test_relevance_example_and_input_validation():
    import shlex

    skill = (ROOT / 'skills/research/SKILL.md').read_text()
    example = next(line for line in skill.splitlines() if ' relevance --request ' in line)
    request = shlex.split(example)[-1]
    cmd = [sys.executable, str(ROOT / 'research.py'), 'relevance', '--request']
    output = subprocess.check_output([*cmd, request], text=True)
    assert json.loads(output)['mismatches'] == ['intervention']
    for invalid in ('{}', '[]', '{"a":1,"a":2}', request.replace('"supports"', '"yes"'),
                    request.replace('"mobile"', 'null'), request.replace('"completion"', '""')):
        r = subprocess.run([*cmd, invalid], text=True, capture_output=True)
        assert r.returncode == 2 and 'invalid relevance request' in r.stderr
