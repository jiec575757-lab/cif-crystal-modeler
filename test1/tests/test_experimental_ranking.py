"""CLIP/SMACT ordering is auxiliary and cannot alter hard admission."""
import math
import sys
from types import SimpleNamespace

import pytest
from pymatgen.core import Lattice, Structure

import experimental_ranking


def _structure():
    return Structure.from_spacegroup(
        225, Lattice.cubic(5.64), ['Na', 'Cl'], [[0, 0, 0], [.5, 0, 0]])


def _row(structure=None, accepted=True, eligible=True):
    return {'structure': structure if structure is not None else _structure(), 'source': 'test',
            'validation': {'accepted': accepted, 'checks': []},
            'geometry_sanity': {'passed': True},
            'eligible_override': eligible}


def test_checked_scores_requires_complete_bijection():
    import experimental_ranking as er
    eligible = [(0, {}), (2, {})]
    for value in ([], [1.0], [1.0, 2.0, 3.0]):
        with pytest.raises(ValueError, match='count'):
            er._checked_scores(value, eligible)
    records = [{'eligible_index': 0, 'cosine': .5}, {'eligible_index': 0, 'cosine': .7}]
    with pytest.raises(ValueError, match='duplicate'):
        er._checked_scores(records, eligible)
    records = [{'eligible_index': 0, 'cosine': .5}, {'eligible_index': 9, 'cosine': .7}]
    with pytest.raises(ValueError, match='duplicate'):
        er._checked_scores(records, eligible)


@pytest.mark.parametrize('value', [float('nan'), float('inf'), 'bad', object()])
def test_checked_scores_rejects_nonfinite(value):
    import experimental_ranking as er
    with pytest.raises(ValueError):
        er._checked_scores([value], [(0, {})])


def test_smact_normalizes_pass_fail_and_unverified():
    assert experimental_ranking.smact_charge_check('NaCl', checker=lambda f: True)['status'] == 'pass'
    assert experimental_ranking.smact_charge_check('NaCl', checker=lambda f: False)['status'] == 'fail'
    assert experimental_ranking.smact_charge_check('NaCl', checker=lambda f: (1, []))['status'] == 'pass'
    assert experimental_ranking.smact_charge_check('NaCl', checker=lambda f: (0, []))['status'] == 'fail'
    assert experimental_ranking.smact_charge_check('NaCl', checker=lambda f: (_ for _ in ()).throw(ValueError('x')))['status'] == 'unverified'


def test_rank_sorts_smact_pass_then_clip_descending():
    rows = [_row(), _row(), _row(), _row()]
    # admission here is mocked for a deterministic ranking-only test
    from unittest.mock import patch
    def admission(row):
        return {'eligible_model': True} if row is not rows[3] else {'eligible_model': False}
    with patch('candidate_policy.candidate_admission', admission):
        result = experimental_ranking.rank_admitted(
            rows, 'NaCl', clip_scorer=lambda structures, text: [.2, .9, .4],
            smact_checker=lambda formula: True)
    assert result['status'] == 'completed'
    assert result['ranked_indices'] == [1, 2, 0]
    assert result['rows'][-1] is rows[3]


def test_rank_failure_does_not_reorder_or_admit():
    from unittest.mock import patch
    rows = [_row(), _row()]
    with patch('candidate_policy.candidate_admission', lambda row: {'eligible_model': True}):
        result = experimental_ranking.rank_admitted(rows, 'NaCl', clip_scorer=lambda s, t: [1.0])
    assert result['status'] == 'failed'
    assert result['ranking_applied'] is False
    assert result['rows'] == rows


def test_rank_skips_all_rejected():
    from unittest.mock import patch
    rows = [_row()]
    with patch('candidate_policy.candidate_admission', lambda row: {'eligible_model': False}):
        result = experimental_ranking.rank_admitted(rows, 'NaCl', clip_scorer=lambda s, t: pytest.fail('must not call CLIP'))
    assert result['status'] == 'skipped'
    assert result['admission_unchanged'] is True


def test_crystal_clip_real_signature_tensors_and_cosine_order():
    import torch
    from unittest.mock import patch

    class FakeClip:
        device = torch.device('cpu')

        def __init__(self):
            self.text_calls = 0
            self.graph_calls = 0

        def get_text_embeds(self, texts):
            assert isinstance(texts, list) and all(isinstance(text, str) for text in texts)
            assert len(texts) == 3
            self.text_calls += 1
            return torch.tensor([[1., 0.], [1., 0.], [1., 0.]])

        def get_graph_embeds(self, batch):
            self.graph_calls += 1
            assert batch.num_graphs == 3
            # The three candidates deliberately have descending similarity.
            return torch.tensor([[.8, .6], [1., 0.], [0., 1.]])

    rows = [_row(), _row(), _row()]
    model = FakeClip()
    with patch('candidate_policy.candidate_admission', lambda row: {'eligible_model': True}):
        result = experimental_ranking.crystal_clip_scores(
            rows, 'NaCl', loaded_clip_model=(model, None))
    assert result['status'] == 'completed', result
    assert model.text_calls == model.graph_calls == 1
    assert [item['cosine'] for item in result['scores']] == pytest.approx([.8, 1., 0.])


def test_clip_interface_uses_atom_graph_properties():
    from pymatgen.io.ase import AseAtomsAdaptor

    atoms_to_pyg_data = experimental_ranking._atoms_to_pyg_data()
    primitive = _structure().get_primitive_structure()
    batch_data = atoms_to_pyg_data(AseAtomsAdaptor.get_atoms(primitive))
    assert batch_data.natoms.item() == 2
    assert batch_data.atom_types.shape[0] == 2
    assert batch_data.frac_coords.shape == (2, 3)
    assert batch_data.lattices.shape == (1, 3, 3)
