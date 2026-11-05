"""Regression checks for geometry losses used by symmetry-preserving search."""
from pathlib import Path
import sys

import pytest
import numpy as np
from pymatgen.core import Lattice, Structure

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from symmetry_search import _distance_loss
from benchmark_mp_text_generation import _summarize
from modeling_engine import fit_scale


@pytest.mark.parametrize('entry', ['initial', 'constrained'])
def test_actual_atomic_sampling_is_reproducible_and_seed_sensitive(entry):
    from modeling_input import parse_text
    from symmetry_search import generate_initial_candidate, generate_candidates

    request = parse_text('LiF crystallizes in the triclinic P1 space group (No. 1).',
                         use_learned=False)

    def sample(seed):
        if entry == 'initial':
            row, _ = generate_initial_candidate(request, count=4, seed=seed)
            assert row is not None
            return [row['structure']]
        rows, _ = generate_candidates(request, count=2, optimize=False, seed=seed)
        assert rows
        return [row['structure'] for row in rows]

    first, repeated, different = sample(7123), sample(7123), sample(7124)
    assert len(first) == len(repeated)
    for a, b in zip(first, repeated, strict=True):
        assert a.species == b.species
        np.testing.assert_allclose(a.lattice.matrix, b.lattice.matrix, atol=1e-10, rtol=0)
        np.testing.assert_allclose(a.frac_coords, b.frac_coords, atol=1e-10, rtol=0)
    assert not np.allclose(first[0].lattice.matrix, different[0].lattice.matrix)


def test_indexed_neighbors_refine_element_total_without_double_counting():
    from copy import deepcopy

    structure = Structure(Lattice.cubic(10), ['Li', 'F', 'F'],
                          [[0, 0, 0], [.2, 0, 0], [0, .3, 0]])
    base = {'sites': [{'element': 'Li', 'coordination': 2,
                      'neighbor_elements': {'F': 2}, 'bond_ranges': {'F': [2., 3.]}}]}
    refined = deepcopy(base)
    refined['sites'][0]['neighbor_sites'] = {'F1': 1, 'F2': 1}
    indexed_only = deepcopy(refined)
    indexed_only['sites'][0].pop('neighbor_elements')
    assert _distance_loss(structure, refined) == pytest.approx(_distance_loss(structure, base))
    assert _distance_loss(structure, indexed_only) == pytest.approx(_distance_loss(structure, base))


def test_indexed_only_neighbor_counts_still_drive_distance_search():
    request = {'sites': [{'element': 'Cs', 'neighbor_sites': {'I1': 1}}]}
    structure = Structure(Lattice.cubic(30), ['Cs', 'I'], [[0, 0, 0], [.4, 0, 0]])
    assert _distance_loss(structure, request) > 0


def test_search_deadline_returns_already_evaluated_candidates(monkeypatch):
    import symmetry_search as search
    from modeling_input import parse_text

    request = parse_text('LiF crystallizes in the triclinic P1 space group (No. 1).',
                         use_learned=False)
    clock = {'now': 0.}
    original = search.extract_features

    def evaluate_and_expire(*args, **kwargs):
        features = original(*args, **kwargs)
        clock['now'] = 100.
        return features

    monkeypatch.setattr(search.time, 'monotonic', lambda: clock['now'])
    monkeypatch.setattr(search, 'extract_features', evaluate_and_expire)
    rows, report = search.generate_candidates(request, count=10, optimize=True,
                                               seed=7123, time_budget_seconds=1.)
    assert report['time_budget_exhausted'] is True
    assert report['attempts'] == 1
    assert len(rows) == 1
    assert rows[0]['features']['space_group_number'] == 1
    assert rows[0]['constraints']['checks']


def test_distance_loss_uses_each_reported_bond_length_in_a_distribution():
    request = {
        "sites": [{
            "element": "Li",
            "coordination": 2,
            "neighbor_elements": {"F": 2},
            "bond_ranges": {"F": [2.0, 3.0]},
            "bond_distributions": {"F": [
                {"count": 1, "distance": 2.0},
                {"count": 1, "distance": 3.0},
            ]},
        }],
        "length_constraints": {"distribution_tolerance": 0.012},
    }

    def structure(second_distance):
        return Structure(
            Lattice.cubic(10),
            ["Li", "F", "F"],
            [[0, 0, 0], [0.2, 0, 0], [0, second_distance / 10, 0]],
        )

    exact = _distance_loss(structure(3.0), request)
    distorted = _distance_loss(structure(2.9), request)
    assert exact == pytest.approx(0.0)
    assert distorted > exact


def test_distance_loss_penalizes_expected_neighbors_beyond_eight_angstroms():
    request = {
        "sites": [{
            "element": "Li",
            "coordination": 1,
            "neighbor_elements": {"F": 1},
            "bond_ranges": {"F": [2.0, 3.0]},
        }],
    }

    def structure(distance):
        return Structure(
            Lattice.cubic(30),
            ["Li", "F"],
            [[0, 0, 0], [distance / 30, 0, 0]],
        )

    remote = _distance_loss(structure(9.0), request)
    in_range = _distance_loss(structure(2.5), request)
    assert remote > in_range


def test_distance_loss_uses_neighbor_count_when_only_count_is_described():
    request = {
        "sites": [{
            "element": "Cs",
            "coordination": 1,
            "neighbor_elements": {"I": 1},
        }],
    }
    structure = Structure(
        Lattice.cubic(30),
        ["Cs", "I"],
        [[0, 0, 0], [0.4, 0, 0]],
    )

    assert _distance_loss(structure, request) > 0


def test_fit_scale_uses_reported_bond_length_without_changing_fractional_geometry():
    structure = Structure(
        Lattice.cubic(10),
        ["Li", "F"],
        [[0, 0, 0], [0.2, 0, 0]],
    )
    request = {
        "sites": [{"element": "Li", "bond_ranges": {"F": [3.0, 3.0]}}],
    }

    fitted, notes = fit_scale(structure, request)

    assert fitted.lattice.a == pytest.approx(15.0)
    assert fitted.get_distance(0, 1) == pytest.approx(3.0)
    assert fitted.frac_coords == pytest.approx(structure.frac_coords)
    assert any("键长" in note for note in notes)


def test_fit_scale_uses_every_reported_neighbor_in_a_bond_range():
    structure = Structure(
        Lattice.cubic(30),
        ["Ga", "Ga", "Ga"],
        [[0, 0, 0], [2.62 / 30, 0, 0], [0, 2.914077 / 30, 0]],
    )
    request = {
        "sites": [{
            "element": "Ga",
            "coordination": 2,
            "neighbor_elements": {"Ga": 2},
            "bond_ranges": {"Ga": [2.48, 2.76]},
        }],
    }

    fitted, notes = fit_scale(structure, request)
    distances = sorted(fitted.get_neighbors(fitted[0], 4.0), key=lambda neighbor: neighbor.nn_distance)
    ga_distances = [neighbor.nn_distance for neighbor in distances if neighbor.specie.symbol == "Ga"]

    assert len(ga_distances) == 2
    assert min(ga_distances) >= 2.48 - 1e-8
    assert max(ga_distances) <= 2.76 + 1e-8
    assert any("共同可行区间" in note for note in notes)


def test_uniform_bond_scale_reports_incompatible_ranges_without_claiming_success():
    from modeling_engine import _uniform_bond_scale

    scale, compatible = _uniform_bond_scale([
        (2.0, 2.0, 2.1),
        (3.0, 3.2, 3.3),
    ])

    assert not compatible
    assert scale == pytest.approx(1.0615384615)


def test_benchmark_summary_handles_cancelled_case_without_comparison():
    summary = _summarize([{
        "preflight_status": "ok",
        "source_quality": {"high_quality": True},
        "generation_attempted": True,
        "output_written": False,
        "comparison": None,
    }], "development", {})

    assert summary["high_quality_cases"] == 1
    assert summary["high_quality_joint_passes"] == 0
    assert summary["generation_output_written"] == 0
