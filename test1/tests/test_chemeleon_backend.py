"""Optional text backend integration and hard admission regressions."""

from types import SimpleNamespace

import pytest
from pymatgen.core import Lattice, Structure
from pymatgen.io.ase import AseAtomsAdaptor

import chemeleon_backend
from candidate_policy import candidate_admission
from lapidary_loop import run_feedback_loop
from benchmark_mp_text_generation import _experimental_options
from modeling_engine import evaluate
from modeling_engine import generate_request
from modeling_input import empty_request, finalize_request


def _nacl_request():
    request = empty_request('NaCl')
    request['space_group'] = 225
    return finalize_request(request)


def test_no_checkpoints_means_no_implicit_download(tmp_path, monkeypatch):
    monkeypatch.setattr(chemeleon_backend.cfg, 'CHEMELEON_MODEL', None)
    monkeypatch.setattr(chemeleon_backend.cfg, 'CHEMELEON_CLIP_MODEL', None)
    monkeypatch.delenv('CIFBUILDER_CHEMELEON_MODEL', raising=False)
    monkeypatch.delenv('CIFBUILDER_CHEMELEON_CLIP_MODEL', raising=False)
    monkeypatch.setattr(chemeleon_backend, '_load_module',
                        lambda: pytest.fail('未配置权重时不应加载模型'))
    rows, report = chemeleon_backend.generate_candidates(_nacl_request(), tmp_path)
    assert rows == []
    assert report['status'] == 'unavailable'
    assert '未进行自动下载' in report['reason']


def test_prompt_uses_formula_symmetry_and_site_facts():
    request = _nacl_request()
    request['crystal_system'] = 'cubic'
    request['sites'] = [{'label': 'Na1', 'element': 'Na', 'coordination': 6,
                         'neighbor_elements': {'Cl': 6}, 'shape': 'octahedral'}]
    request['sharing'] = [{'center_element': 'Na', 'partner_element': 'Na',
                           'ligand': 'Cl', 'counts': {'edge-sharing': 4}}]
    request['graph_dimension'] = 3
    prompt = chemeleon_backend.prompt_from_request(request)
    assert 'NaCl' in prompt and 'No. 225' in prompt
    assert 'cubic crystal system' in prompt
    assert 'Na1 is 6-coordinate including 6 Cl atoms' in prompt
    assert 'octahedral' in prompt
    assert 'Na-centered' in prompt and 'Cl' in prompt and 'edge-sharing' in prompt
    assert 'three-dimensional network' in prompt


def test_mock_model_output_is_converted_then_hard_checked(tmp_path, monkeypatch):
    model_ckpt = tmp_path / 'model.ckpt'
    clip_ckpt = tmp_path / 'clip.ckpt'
    model_ckpt.touch()
    clip_ckpt.touch()
    # Same composition, but a deliberately generic P1 arrangement.
    wrong_group = Structure(Lattice.from_parameters(4.7, 5.3, 6.1, 83, 92, 107),
                            ['Na', 'Cl'], [[0.13, 0.21, 0.34], [0.61, 0.77, 0.82]])

    class FakeModel:
        def eval(self):
            return self

        def sample(self, **kwargs):
            assert kwargs['text_input']
            assert kwargs['n_atoms'] == 8
            return [AseAtomsAdaptor.get_atoms(wrong_group)]

    monkeypatch.setattr(chemeleon_backend, '_load_module', lambda: SimpleNamespace(Chemeleon=object()))
    monkeypatch.setattr(chemeleon_backend, '_model_from_local', lambda *args, **kwargs: FakeModel())
    rows, report = chemeleon_backend.generate_candidates(
        _nacl_request(), tmp_path, count=1, model=model_ckpt, clip_model=clip_ckpt)
    assert report['status'] == 'completed' and len(rows) == 1
    checked = evaluate(rows[0], _nacl_request())
    assert checked['actual_space_group'] != 225
    assert not candidate_admission(checked)['can_select']
    assert (tmp_path / 'round_0_prompt.json').is_file()
    assert rows[0]['formula_units_z'] == 4
    assert rows[0]['sample_atom_count'] == 8


def test_sampling_cell_size_respects_space_group_multiplicities():
    assert chemeleon_backend._atom_count_plan({'formula': 'CsPbI3', 'space_group': 62})[0] == {
        'formula_units_z': 4, 'n_atoms': 20}
    assert chemeleon_backend._atom_count_plan({'formula': 'TlGeBr3', 'space_group': 166})[0] == {
        'formula_units_z': 3, 'n_atoms': 15}
    assert chemeleon_backend._atom_count_plan({'formula': 'Sr2MnSbO6', 'space_group': 225})[0] == {
        'formula_units_z': 4, 'n_atoms': 40}


def test_partial_wyckoff_mentions_do_not_fix_cell_size():
    """A single described orbit cannot define Z for the whole formula."""
    request = {'formula': 'CsPbI3', 'space_group': 62,
               'sites': [{'element': 'Cs', 'wyckoff': '4c'}],
               'site_counts_complete': False}
    assert chemeleon_backend._atom_count_plan(request)[0] == {
        'formula_units_z': 4, 'n_atoms': 20}


def test_sampling_budget_is_split_across_compatible_cell_sizes(tmp_path, monkeypatch):
    model_ckpt, clip_ckpt = tmp_path / 'model.ckpt', tmp_path / 'clip.ckpt'
    model_ckpt.touch()
    clip_ckpt.touch()
    atoms = AseAtomsAdaptor.get_atoms(Structure(Lattice.cubic(5.6), ['Na', 'Cl'],
                                                 [[0, 0, 0], [.5, .5, .5]]))
    calls = []

    class FakeModel:
        def eval(self):
            return self

        def sample(self, **kwargs):
            calls.append((kwargs['n_atoms'], kwargs['n_samples']))
            return [atoms.copy() for _ in range(kwargs['n_samples'])]

    monkeypatch.setattr(chemeleon_backend, '_load_module', lambda: SimpleNamespace(Chemeleon=object()))
    monkeypatch.setattr(chemeleon_backend, '_model_from_local', lambda *args, **kwargs: FakeModel())
    rows, report = chemeleon_backend.generate_candidates(
        _nacl_request(), tmp_path, count=3, model=model_ckpt, clip_model=clip_ckpt)
    assert calls == [(8, 2), (16, 1)]
    assert len(rows) == 3 and report['generated'] == 3
    assert [row['formula_units_z'] for row in rows] == [4, 4, 8]


def test_feedback_retries_and_stops_on_hard_acceptance(tmp_path):
    calls = []

    def generate_once(output_dir, *, prompt_feedback=None, round_index, **kwargs):
        calls.append(prompt_feedback)
        return [{'round': round_index}], {'status': 'completed', 'round': round_index}

    def evaluate_row(row):
        if row['round'] == 0:
            return {'validation': {'accepted': False, 'checks': [
                {'constraint': 'space_group', 'match': False, 'expected': 225, 'actual': 1}]}}
        return {'validation': {'accepted': True, 'checks': [
            {'constraint': 'space_group', 'match': True, 'expected': 225, 'actual': 225}]}}

    rows, report = run_feedback_loop(_nacl_request(), tmp_path, generate_once=generate_once,
                                     evaluate=evaluate_row, rounds=5,
                                     is_accepted=lambda row: row['validation']['accepted'])
    assert len(rows) == 2
    assert report['rounds_run'] == 2
    assert calls[0] is None
    assert 'space_group' in calls[1]


def test_unavailable_generator_does_not_retry(tmp_path):
    calls = []

    def generate_once(*args, **kwargs):
        calls.append(kwargs)
        return [], {'status': 'unavailable', 'reason': 'no local model'}

    rows, report = run_feedback_loop(_nacl_request(), tmp_path, generate_once=generate_once,
                                     evaluate=lambda row: row, rounds=4)
    assert rows == []
    assert report['rounds_run'] == 1
    assert len(calls) == 1


def test_feedback_retries_when_admission_fails_without_explicit_failed_check(tmp_path):
    prompts = []

    def generate_once(output_dir, *, prompt_feedback=None, round_index, **kwargs):
        prompts.append(prompt_feedback)
        return [{'round': round_index}], {'status': 'completed'}

    def evaluate_row(row):
        return {'validation': {'accepted': False, 'checks': []}}

    _, report = run_feedback_loop(_nacl_request(), tmp_path, generate_once=generate_once,
                                  evaluate=evaluate_row, rounds=2)
    assert report['rounds_run'] == 2
    assert prompts[0] is None
    assert 'hard-admission' in prompts[1]


def test_full_pipeline_rejects_wrong_formula_and_space_group(tmp_path, monkeypatch):
    """Bad experimental samples remain diagnostics, never the selected CIF."""
    wrong_formula = Structure(Lattice.cubic(5.6), ['Na', 'Cl', 'Cl'],
                              [[0, 0, 0], [.5, 0, 0], [0, .5, 0]])
    wrong_group = Structure(Lattice.from_parameters(4.7, 5.3, 6.1, 83, 92, 107),
                            ['Na', 'Cl'], [[.13, .21, .34], [.61, .77, .82]])

    def samples(*args, **kwargs):
        return ([{'structure': wrong_formula.copy(), 'source': 'Chemeleon wrong formula'},
                 {'structure': wrong_group.copy(), 'source': 'Chemeleon wrong symmetry'}],
                {'status': 'completed', 'generated': 2})

    monkeypatch.setattr(chemeleon_backend, 'generate_candidates', samples)
    result = generate_request(_nacl_request(), tmp_path / 'out', search=False,
                              database_root=tmp_path / 'empty_reference_library',
                              use_chemeleon=True, export_visuals=False)
    stage = next(s for s in result['stages'] if s.get('backend') == 'LapidaryEngine-compatible feedback loop')
    assert stage['runs'][0]['accepted'] == 0
    assert any('候选组成与输入不一致' in s.get('error', '') for s in result['stages'])
    wrong = next(c for c in result['candidates'] if c['source'] == 'Chemeleon wrong symmetry')
    assert wrong['admission']['status'] == 'rejected_space_group'
    assert result['selected_source'] not in {'Chemeleon wrong formula', 'Chemeleon wrong symmetry'}
    assert result['symmetry_validation']['requested_group_matches_final_geometry']


def test_strict_benchmark_records_weights_and_forwards_backend_options(tmp_path, monkeypatch):
    model = tmp_path / 'model.ckpt'
    clip = tmp_path / 'clip.ckpt'
    model.write_bytes(b'model fixture')
    clip.write_bytes(b'clip fixture')
    monkeypatch.setattr(chemeleon_backend, 'availability', lambda **kwargs: {
        'available': True, 'import_module': '/source/chemeleon/__init__.py',
        'source_checkout': '/source',
    })
    args = SimpleNamespace(chemeleon=True, chemeleon_model=model,
                           chemeleon_clip_model=clip, chemeleon_count=7,
                           lapidary_rounds=2)
    options, metadata = _experimental_options(args)
    assert options['use_chemeleon'] is True
    assert options['chemeleon_count'] == 7
    assert options['lapidary_feedback_rounds'] == 2
    assert options['chemeleon_allow_download'] is False
    assert metadata['checkpoint_sha256'] != metadata['clip_checkpoint_sha256']
    assert metadata['availability']['source_checkout'] == '/source'


def test_strict_benchmark_does_not_label_missing_weights_as_experiment(tmp_path):
    args = SimpleNamespace(chemeleon=True, chemeleon_model=tmp_path / 'missing.ckpt',
                           chemeleon_clip_model=tmp_path / 'also_missing.ckpt',
                           chemeleon_count=4, lapidary_rounds=0)
    with pytest.raises(FileNotFoundError):
        _experimental_options(args)
