"""Strict LLM revision and partial-noise helper regressions."""
import json

import pytest
import torch
from pymatgen.core import Lattice, Structure

from lapidary_refiner import (build_revision_request, continuation_metadata,
                              continue_with_partial_noise, llm_revision,
                              _tensor_from_structure)
from modeling_input import empty_request, finalize_request


def _nacl_request(**updates):
    request = empty_request('NaCl')
    request['space_group'] = 225
    request.update(updates)
    return finalize_request(request)


def _response(prompt, **overrides):
    value = {**{'revised_prompt': prompt, 'changes': [], 'preserved_constraints': [],
                'unsupported_changes': []}, **overrides}
    return json.dumps(value)


def _revision(request, prompt):
    return build_revision_request(request, [], {'status': 'completed', 'description': 'NaCl rock salt.'})


def test_unchanged_prompt_completes():
    request = _nacl_request(original_text='NaCl crystallizes in the cubic Fm-3m space group (No. 225).')
    result = llm_revision(_revision(request, request['original_text']),
                          llm_call=lambda payload: _response(request['original_text']))
    assert result['status'] == 'completed'
    assert result['revised_prompt'] == request['original_text']


def test_inferred_prototype_and_default_cell_do_not_block_equivalent_prompt():
    request = _nacl_request(original_text='NaCl crystallizes in the cubic Fm-3m space group (No. 225).')
    assert request.get('prototype_source') in (None, 'inferred_candidate')
    prompt = 'NaCl is a cubic crystal in space group Fm-3m (No. 225).'
    result = llm_revision(_revision(request, prompt),
                          llm_call=lambda payload: _response(prompt))
    assert result['status'] == 'completed', result


@pytest.mark.parametrize('prompt', [
    'NaCl crystallizes in the cubic Fm-3m space group (No. 225). Na(1) is surrounded by six Cl atoms in an octahedron.',
    'NaCl crystallizes in the cubic Fm-3m space group (No. 225). Na(1) is six-coordinate.',
])
def test_explicit_field_changes_are_rejected(prompt):
    request = _nacl_request(original_text='NaCl crystallizes in the cubic Fm-3m space group (No. 225).')
    result = llm_revision(_revision(request, prompt), llm_call=lambda payload: _response(prompt))
    assert result['status'] == 'rejected'
    assert 'changed or unparseable hard facts' in result['reason']


def test_new_cell_fact_is_rejected():
    request = _nacl_request(original_text='NaCl crystallizes in the cubic Fm-3m space group (No. 225).')
    prompt = 'NaCl crystallizes in the cubic Fm-3m space group (No. 225) with lattice Z=8.'
    result = llm_revision(_revision(request, prompt), llm_call=lambda payload: _response(prompt))
    assert result['status'] == 'rejected'
    assert 'added hard facts absent from original: cell' in result['reason']


def test_explicit_prototype_change_is_rejected():
    request = _nacl_request(prototype='rocksalt',
                            original_text='NaCl crystallizes as rock salt in Fm-3m (No. 225).')
    prompt = 'NaCl crystallizes as zincblende in Fm-3m (No. 225).'
    result = llm_revision(_revision(request, prompt), llm_call=lambda payload: _response(prompt))
    assert result['status'] == 'rejected'
    assert 'prototype' in result['reason']


def test_space_group_change_is_rejected():
    request = _nacl_request(original_text='NaCl crystallizes in Fm-3m (No. 225).')
    prompt = 'NaCl crystallizes in Pm-3m (No. 221).'
    result = llm_revision(_revision(request, prompt), llm_call=lambda payload: _response(prompt))
    assert result['status'] == 'rejected'
    assert 'space_group' in result['reason']


def test_unsupported_changes_must_be_empty():
    request = _nacl_request(original_text='NaCl crystallizes in Fm-3m (No. 225).')
    result = llm_revision(_revision(request, request['original_text']),
                          llm_call=lambda payload: _response(request['original_text'],
                                                            unsupported_changes=['add Li']))
    assert result['status'] == 'rejected'
    assert 'unsupported_changes' in result['reason']


def test_markdown_fence_is_rejected():
    request = _nacl_request()
    raw = '```json\n' + _response('NaCl in Fm-3m (No. 225).') + '\n```'
    result = llm_revision(_revision(request, 'NaCl in Fm-3m (No. 225).'),
                          llm_call=lambda payload: raw)
    assert result['status'] == 'failed'
    assert 'Markdown' in result['reason']


def test_invalid_json_and_wrong_schema_are_rejected():
    request = _nacl_request()
    invalid = llm_revision(_revision(request, 'NaCl in Fm-3m (No. 225).'),
                            llm_call=lambda payload: '{not json')
    assert invalid['status'] == 'failed'
    response = json.loads(_response('NaCl in Fm-3m (No. 225).'))
    response['extra'] = 1
    extra = llm_revision(_revision(request, 'NaCl in Fm-3m (No. 225).'),
                         llm_call=lambda payload: json.dumps(response))
    assert extra['status'] == 'failed'


def test_new_negation_or_uncertainty_is_rejected():
    request = _nacl_request(original_text='NaCl crystallizes in Fm-3m (No. 225).')
    prompt = 'NaCl possibly crystallizes in Fm-3m (No. 225).'
    result = llm_revision(_revision(request, prompt), llm_call=lambda payload: _response(prompt))
    assert result['status'] == 'rejected'
    assert 'negation' in result['reason']


def test_private_metadata_is_not_sent_to_llm():
    request = _nacl_request(original_text='NaCl crystallizes in Fm-3m (No. 225).')
    request['_private_token'] = 'TOP-SECRET'
    payloads = []
    def callback(payload, **kwargs):
        payloads.append(payload)
        return _response(request['original_text'])
    result = llm_revision(_revision(request, request['original_text']), llm_call=callback)
    assert result['status'] == 'completed'
    assert 'TOP-SECRET' not in payloads[0]
    assert '_original_request' not in payloads[0]


def test_both_original_and_robocrys_text_enter_request():
    request = _nacl_request(original_text='Original source text.')
    built = build_revision_request(request, [], {'status': 'completed', 'description': 'Robocrys text.'})
    assert built['original_description'] == 'Original source text.'
    assert built['robocrys']['description'] == 'Robocrys text.'


def test_continuation_metadata_is_public_and_filtered():
    metadata = continuation_metadata({'status': 'completed', 'parent_index': 2, 'seed': 3,
                                     'mode': 'official_diffusion_partial_noise', 'private': 'x'})
    assert metadata == {'status': 'completed', 'parent_index': 2, 'seed': 3,
                        'mode': 'official_diffusion_partial_noise'}


def test_chemeleon_tensor_uses_official_niggli_canonicalization():
    structure = Structure(Lattice.from_parameters(4.2, 5.1, 6.3, 73, 84, 112),
                          ['Na', 'Cl'], [[.11, .23, .37], [.71, .67, .43]])
    reduced = structure.get_reduced_structure()
    expected = Structure(lattice=Lattice.from_parameters(*reduced.lattice.parameters),
                         species=reduced.species, coords=reduced.frac_coords,
                         coords_are_cartesian=False)
    loaded = type('Loaded', (), {'device': torch.device('cpu'), 'max_atoms': 104})()
    atom_types, frac, lattice, canonical = _tensor_from_structure(structure, loaded)
    assert canonical.lattice == expected.lattice
    assert canonical.frac_coords == pytest.approx(expected.frac_coords, abs=1e-12)
    assert torch.equal(atom_types, torch.tensor([11, 17], dtype=torch.long))
    assert torch.allclose(frac, torch.tensor(expected.frac_coords, dtype=torch.float32))
    assert torch.allclose(lattice, torch.tensor(expected.lattice.matrix,
                                                dtype=torch.float32).unsqueeze(0))


def test_continuation_with_small_fake_model_runs_predictor_corrector(tmp_path, monkeypatch):
    import sys
    import types

    class Scheduler:
        timesteps = 4
        alphas = torch.tensor([1., .99, .97, .94, .90])
        alphas_cumprod = torch.tensor([1., .98, .94, .87, .78])
        sigmas = torch.tensor([0., .1, .2, .3, .4])
        sigmas_norm = torch.tensor([1., 1., 1., 1., 1.])
        sigma_begin = 1.

    class D3PM:
        def q_sample(self, x, t, noise):
            return x
        def p_logits(self, pred_x_start_logits, x_t_atom_types, t_per_node, noise):
            return x_t_atom_types

    class TextEncoder:
        def get_text_embeds(self, texts, cond_drop_prob=0., device='cpu'):
            return torch.zeros((len(texts), 3), device=device)

    class Model:
        def __call__(self, **kwargs):
            n = kwargs['frac_coords'].shape[0]
            return (torch.zeros((n, 104)), torch.zeros_like(kwargs['lattices']),
                    torch.zeros_like(kwargs['frac_coords']))

    class FakeTrajectory:
        def __init__(self, total_steps):
            self.total_steps = total_steps
            self.steps = {}
        def __setitem__(self, key, value):
            self.steps[key] = value
        def __getitem__(self, key):
            return self.steps[key]
        def get_atoms(self, t=0):
            from ase import Atoms
            return [Atoms('NaCl', positions=[[0,0,0],[1,1,1]], cell=[[5.6,0,0],[0,5.6,0],[0,0,5.6]], pbc=True)]

    module = types.ModuleType('chemeleon.modules.schema')
    module.TrajectoryContainer = FakeTrajectory
    class FakeStep:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)
    module.TrajectoryStep = FakeStep
    monkeypatch.setitem(sys.modules, 'chemeleon', types.ModuleType('chemeleon'))
    monkeypatch.setitem(sys.modules, 'chemeleon.modules', types.ModuleType('chemeleon.modules'))
    monkeypatch.setitem(sys.modules, 'chemeleon.modules.schema', module)

    loaded = types.SimpleNamespace(
        beta_scheduler=Scheduler(), sigma_scheduler=Scheduler(), d3pm=D3PM(),
        model_predictions=Model(), time_embed=lambda t: torch.zeros((len(t), 3)),
        text_encoder=TextEncoder(), max_atoms=104, device=torch.device('cpu'),
        mask_lattice_matrix=torch.ones((1, 3, 3)))
    parent = Structure.from_spacegroup(225, Lattice.cubic(5.64), ['Na', 'Cl'],
                                       [[0, 0, 0], [.5, 0, 0]])
    result = continue_with_partial_noise(loaded, {'structure': parent}, prompt='NaCl',
                                         seed=7, start_timestep=2)
    assert result['status'] == 'completed', result
    assert result['start_timestep'] == 2 and result['seed'] == 7
    assert result['trajectory_steps'] == 3
    assert result['structure'].composition.reduced_formula == 'NaCl'


def test_continuation_missing_model_field_fails_closed():
    from pymatgen.core import Lattice, Structure
    structure = Structure(Lattice.cubic(5.64), ['Na', 'Cl'], [[0, 0, 0], [.5, 0, 0]])
    result = continue_with_partial_noise(type('Loaded', (), {})(), {'structure': structure},
                                         prompt='NaCl', start_timestep=2)
    assert result['status'] == 'continuation_unavailable'
    assert 'missing' in result['reason']
    assert 'missing' in result['reason']
