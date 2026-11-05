"""Physical geometry regressions for bounded missing-information searches."""
import json
from pathlib import Path
import sys
import warnings

import numpy as np
import pytest
from pymatgen.core import Structure
from pymatgen.symmetry.analyzer import SpacegroupAnalyzer

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cif_builder import build_from_description
from constraints import normalize_description, check_candidate
from hybrid_pipeline import model_file
from missing_search import occupation_candidates, impose_lattice
from structure_features import validation_features
from mattergen_backend import composition_plan


def run_sr(tmp_path, suffix, extra="", **options):
    source = tmp_path / (suffix + ".txt")
    source.write_text("Sr2MnSbO6 双钙钛矿 空间群 Fm-3m " + extra)
    return model_file(source, tmp_path / (suffix + ".cif"), use_database=False,
                      use_pyxtal=False, use_mattergen=False, explore_missing=True,
                      missing_count=4, **options)


def test_partial_description_yields_ranges_and_no_claim_of_unique_structure(tmp_path):
    r = run_sr(tmp_path, "partial", parameter_ranges={"lattice.a": [7.6, 8.4], "oxygen_x": [.23, .27]})
    assert r["status"] == "success", r.get("error")
    assert r["accepted_candidates"] >= 3
    summary = r["candidate_summary"]
    assert summary["lattice_ranges"]["a"]["min"] == pytest.approx(7.6)
    assert summary["lattice_ranges"]["a"]["max"] == pytest.approx(8.4)
    assert summary["sampled_parameter_ranges"]["oxygen_x"]["min"] == pytest.approx(.23)
    assert summary["sampled_parameter_ranges"]["oxygen_x"]["max"] == pytest.approx(.27)
    assert summary["uncertainty"]["statistical_confidence"] is None
    assert not summary["uncertainty"]["unique_reconstruction_established"]
    assert all(q["space_group"] == 225 for q in r["candidates"] if q["eligible"])
    for q in r["candidates"]:
        if q.get("occupation", {}).get("B_ordering") in {"layered", "columnar"}:
            assert not q["eligible"]
            assert any(x["constraint"] == "space_group" and not x["match"] for x in q["constraints"]["checks"])


@pytest.mark.parametrize("extra,fixed_key,value", [("a=8", "a", 8.), ("oxygen_x=.24", "oxygen_x", .24)])
def test_supplied_parameter_remains_fixed_when_other_geometry_is_searched(tmp_path, extra, fixed_key, value):
    r = run_sr(tmp_path, fixed_key, extra, search_orderings=False,
               parameter_ranges={"lattice.a": [7.6, 8.4], "oxygen_x": [.23, .27]})
    assert r["status"] == "success" and r["accepted_candidates"] > 1, r.get("error")
    for q in r["candidates"]:
        if not q["eligible"]:
            continue
        if fixed_key == "a":
            assert q["geometry"]["lattice"]["a"] == pytest.approx(value)
        else:
            # Geometry must retain the prescribed Mn-O/Sb-O split while scale
            # varies. Compare bond length divided by conventional-cell a.
            a = q["geometry"]["lattice"]["a"]
            orbits = {o["element"]: o for o in q["geometry"]["orbits"]}
            assert orbits["Mn"]["bond_ranges"]["O"][0] / a == pytest.approx(value, abs=2e-6)
            assert orbits["Sb"]["bond_ranges"]["O"][0] / a == pytest.approx(.5-value, abs=2e-6)


def test_complete_geometry_is_not_overridden_by_search_ranges(tmp_path):
    r = run_sr(tmp_path, "fixed", "a=8 oxygen_x=.24", search_orderings=False,
               parameter_ranges={"lattice.a": [6., 7.], "oxygen_x": [.26, .28]})
    assert r["status"] == "success" and r["accepted_candidates"] == 1
    assert r["candidate_summary"]["lattice_ranges"]["a"]["span"] < 1e-8


def test_explicit_occupation_and_ordering_are_preserved():
    built = build_from_description("Sr2MnSbO6 双钙钛矿 空间群225")
    row = {"source": "fixture template", "structure": built.structure, "template_spec": built.spec}
    c = normalize_description("Sr2MnSbO6 双钙钛矿 空间群225 位点元素: A=Sr,B1=Mn,B2=Sb,X=O;")
    rows, report = occupation_candidates(c, [row])
    assert not rows and report["status"] == "fixed"
    c = normalize_description("Sr2MnSbO6 双钙钛矿 空间群225 B位岩盐有序")
    rows, report = occupation_candidates(c, [row])
    assert not rows and report["status"] == "fixed"


@pytest.fixture(scope="module")
def pbs_references():
    return {mid: Structure.from_dict(json.loads((ROOT / "outputs/PbS_example/mp_raw" / (mid + ".json")).read_text())["structure"])
            for mid in ("mp-aaacjjku", "mp-aaackclz")}


def test_matching_pbs_formula_and_sg_do_not_override_coordination(pbs_references):
    c = normalize_description((ROOT / "examples/PbS_Pnma_supported.txt").read_text())
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        checked = {mid: check_candidate(validation_features(s, require_angles=True)[0], c)
                   for mid, s in pbs_references.items()}
    assert checked["mp-aaackclz"]["complete_validation"]
    assert not checked["mp-aaacjjku"]["accepted"]
    assert any(q["constraint"] == "Pb.coordination" and q["actual"] == 5 and not q["match"]
               for q in checked["mp-aaacjjku"]["checks"])


def test_partial_lattice_projection_survives_pyxtal_axis_permutation(pbs_references):
    from pyxtal import pyxtal
    s = pbs_references["mp-aaackclz"]
    standard = SpacegroupAnalyzer(s, symprec=.01).get_conventional_standard_structure()
    p = pyxtal(); p.from_seed(standard, tol=.01)
    projected = impose_lattice(p.to_pymatgen(), {"a": 4.3})
    f, _ = validation_features(projected)
    assert f["space_group_number"] == 62
    assert f["lattice"]["a"] == pytest.approx(4.3)
    assert f["lattice"]["b"] == pytest.approx(standard.lattice.b)
    assert f["lattice"]["c"] == pytest.approx(standard.lattice.c)


def test_pyxtal_filters_incompatible_Z_and_searches_unknown_axes():
    from symmetry_search import generate_candidates, _representation_variables
    from pyxtal import pyxtal
    c = normalize_description("PbS 空间群 Pnma a=4.272704")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        rows, report = generate_candidates(c, count=4, optimize=False)
    assert report["compatible_Z"] == [4, 8]
    assert {x["Z"] for x in report["skipped_incompatible_Z"]} == {1, 2}
    assert len(rows) > 1 and all(row["Z"] in {4, 8} for row in rows)
    assert all(row["features"]["lattice"]["a"] == pytest.approx(4.272704) for row in rows)
    assert np.ptp([row["features"]["lattice"]["b"] for row in rows]) > .1
    p = pyxtal(); p.from_seed(rows[0]["structure"], tol=.01)
    _, locations, _, bounds = _representation_variables(p, c)
    assert any(i == 0 and hi-lo > .1 for (i, j), (lo, hi) in zip(locations, bounds))


def test_unknown_sg_is_reported_as_finite_assumption(monkeypatch):
    import pipeline_config
    from symmetry_search import generate_candidates
    monkeypatch.setattr(pipeline_config, "SEARCH_SPACE_GROUPS", [225, 221])
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        rows, report = generate_candidates(normalize_description("NaCl"), count=4, optimize=False)
    assert rows
    assert {row["assumed_space_group"] for row in rows} <= {225, 221}
    assert {q["space_group"] for q in report["group_searches"]} == {225, 221}


def test_optimizer_distinguishes_large_lengths_from_angles():
    from types import SimpleNamespace
    from symmetry_search import _representation_variables
    p = SimpleNamespace(group=SimpleNamespace(number=14),
                        get_1D_representation=lambda: SimpleNamespace(x=[[14, 45., 5., 7., 110.]]))
    _, locations, _, bounds = _representation_variables(p, normalize_description("PbS 空间群 P21/c"))
    limits = dict(zip(locations, bounds))
    assert limits[(0, 1)] == pytest.approx((31.5, 60.75))
    assert limits[(0, 4)] == pytest.approx((95., 125.))


@pytest.mark.parametrize("description,expected", [
    ("PbS 空间群 Pnma", [(4, {"Pb": 4, "S": 4}), (8, {"Pb": 8, "S": 8})]),
    ("NaCl 空间群 Fm-3m", [(1, {"Na": 1, "Cl": 1}), (2, {"Na": 2, "Cl": 2})]),
])
def test_mattergen_conditions_primitive_counts_for_requested_symmetry(description, expected):
    plan, skipped = composition_plan(normalize_description(description), 8)
    assert [(q["primitive_Z"], q["composition"]) for q in plan] == expected
    assert sum(q["requested"] for q in plan) == 8
    assert all(sum(q["composition"].values()) <= 20 for q in plan)


def test_unverified_input_blocks_strict_success_without_futile_gpu_sampling(tmp_path, monkeypatch):
    import mattergen_backend
    def should_not_run(*args, **kwargs):
        raise AssertionError("no GPU generation can implement an unsupported validator")
    monkeypatch.setattr(mattergen_backend, "generate_candidates", should_not_run)
    source = tmp_path / 'unsupported_tilt.txt'
    source.write_text((ROOT.parent / 'txt/PbS').read_text() + '\nOctahedral tilt angles are 12 degrees.\n', encoding='utf-8')
    r = model_file(source, tmp_path / "original.cif", use_database=False,
                   use_templates=False, use_pyxtal=True, use_mattergen=True, explore_missing=True)
    assert r["status"] == "no_accepted_candidate"
    assert not r["output_written_this_run"]
    assert r["failure_diagnosis"]["reasons"] and r["constraints"]["unverified_terms"]
    assert any(q["backend"] == "PyXtal / MatterGen" and q["status"] == "skipped" for q in r["stages"])
