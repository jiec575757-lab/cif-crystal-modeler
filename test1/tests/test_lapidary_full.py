"""Eight-stage strict orchestration and atomic CIF publication."""
import hashlib
import json
from pathlib import Path

import pytest
from pymatgen.core import Lattice, Structure

import lapidary_full
from modeling_input import empty_request, finalize_request


def _nacl_request():
    request = empty_request('NaCl')
    request['space_group'] = 225
    request['original_text'] = 'NaCl crystallizes in the cubic Fm-3m space group (No. 225).'
    return finalize_request(request)


def _parent():
    return Structure.from_spacegroup(225, Lattice.cubic(5.64), ['Na', 'Cl'],
                                     [[0, 0, 0], [.5, 0, 0]])


def _child():
    child = _parent().copy()
    child.scale_lattice(_parent().volume * 1.08)
    return child


def _fake_stages(calls, *, fail=None, robocrys_status='completed', llm_status='completed',
                 rank_status='completed', continuation_status='completed', child=None):
    child = child or _child()
    def model_loader(*args, **kwargs):
        calls.append('model_load')
        if fail == 'model_load': raise RuntimeError('model failed')
        return {'status': 'completed', 'model': object(), 'clip_model': object(),
                'model_loads': 1, 'clip_model_loads': 1, 'checkpoint': None, 'clip_checkpoint': None}
    def sampler(*args, **kwargs):
        calls.append('initial_sampling')
        if fail == 'initial_sampling': raise RuntimeError('sample failed')
        return ([{'structure': _parent(), 'source': 'Chemeleon test', 'sample': 0}], {'status': 'completed', 'generated': 1})
    def robocrys(structure):
        calls.append('robocrys')
        if fail == 'robocrys': raise RuntimeError('robocrys failed')
        return {'status': robocrys_status, 'description': 'NaCl is rock salt.', 'backend': 'test', 'version': '0'}
    def llm(payload, **kwargs):
        calls.append('llm_revision')
        if fail == 'llm_revision': raise RuntimeError('llm failed')
        return json.dumps({'revised_prompt': 'NaCl crystallizes in the cubic Fm-3m space group (No. 225).', 'changes': [],
                           'preserved_constraints': ['space_group'], 'unsupported_changes': []})
    def rank(rows, text, **kwargs):
        calls.append('ranking')
        if fail == 'ranking': raise RuntimeError('ranking failed')
        return {'status': rank_status, 'admission_unchanged': True, 'rows': rows,
                'ranked_indices': [0], 'clip': {'status': 'completed'}, 'smact': {}}
    def continuation(*args, **kwargs):
        calls.append('continuation')
        if fail == 'continuation': raise RuntimeError('continuation failed')
        return {'status': continuation_status, 'structure': child, 'parent_index': 0,
                'parent_source': 'Chemeleon test', 'start_timestep': 2, 'seed': 1,
                'mode': 'official_diffusion_partial_noise', 'steps': 2}
    return {'model_loader': model_loader, 'sampler': sampler, 'robocrys': robocrys,
            'llm_call': llm, 'ranker': rank, 'continuation': continuation}


def test_eight_stages_run_once_in_order(tmp_path):
    calls = []
    result = lapidary_full.run(_nacl_request(), tmp_path, **_fake_stages(calls), seed=1)
    assert result['status'] == 'success', result
    assert calls == ['model_load', 'initial_sampling', 'robocrys', 'llm_revision', 'ranking', 'continuation']
    assert [s['stage'] for s in result['stages']] == list(lapidary_full.STAGES)
    assert all(s['status'] == 'completed' for s in result['stages'])
    assert result['selected_source'] == 'Lapidary partial-noise continuation'
    assert (tmp_path / 'model.cif').is_file()


def test_early_failure_stops_later_stages(tmp_path):
    calls = []
    result = lapidary_full.run(_nacl_request(), tmp_path, **_fake_stages(calls, fail='robocrys'))
    assert result['status'] == 'failed'
    assert calls == ['model_load', 'initial_sampling', 'robocrys']
    assert result['stage_counts'] == {'model_load': 1, 'initial_sampling': 1, 'robocrys': 1}
    assert not (tmp_path / 'model.cif').exists()


def test_noncompleted_stage_status_fails(tmp_path):
    calls = []
    result = lapidary_full.run(_nacl_request(), tmp_path, **_fake_stages(calls, robocrys_status='failed'))
    assert result['status'] == 'failed'
    assert calls == ['model_load', 'initial_sampling', 'robocrys']


def test_injected_models_require_both(tmp_path):
    calls = []
    failed = lapidary_full.run(_nacl_request(), tmp_path, **_fake_stages(calls, fail='model_load'))
    assert failed['status'] == 'failed'
    result = lapidary_full.run(_nacl_request(), tmp_path / 'two', **_fake_stages([]),
                               loaded_model=object(), loaded_clip_model=None)
    assert result['status'] == 'failed'
    assert 'Crystal CLIP' in result['stages'][0]['error']


def test_final_validation_failure_restores_old_cif_with_patch(tmp_path, monkeypatch):
    folder = tmp_path
    old = b'old model bytes\n'
    (folder / 'model.cif').write_bytes(old)
    calls = []
    original_validate = lapidary_full._validate_output
    def validate(path, source, request):
        if Path(path) == (folder / 'model.cif').resolve():
            raise RuntimeError('post publication validation failed')
        return original_validate(path, source, request)
    monkeypatch.setattr(lapidary_full, '_validate_output', validate)
    result = lapidary_full.run(_nacl_request(), folder, **_fake_stages(calls))
    assert result['status'] == 'failed'
    assert (folder / 'model.cif').read_bytes() == old
    assert result['rollback_succeeded'] is True


def test_final_validation_failure_removes_new_cif(tmp_path, monkeypatch):
    folder = tmp_path
    calls = []
    original_validate = lapidary_full._validate_output
    def validate(path, source, request):
        if Path(path) == (folder / 'model.cif').resolve():
            raise RuntimeError('post publication validation failed')
        return original_validate(path, source, request)
    monkeypatch.setattr(lapidary_full, '_validate_output', validate)
    result = lapidary_full.run(_nacl_request(), folder, **_fake_stages(calls))
    assert result['status'] == 'failed'
    assert not (folder / 'model.cif').exists()
    assert result['rollback_succeeded'] is True
