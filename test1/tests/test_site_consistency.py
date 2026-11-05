"""Quantity consistency gates for text, keyword and candidate entry points."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from cif_builder import build_from_description
from constraints import check_candidate, check_site_consistency, normalize_description
from modeling_catalog import GEOMETRIES
from modeling_engine import generate_request
from modeling_input import (empty_request, finalize_request, parse_text,
                            request_summary, set_environment)
from structure_features import extract_features


BAFE_TEXT = """BaFe2P2O7F2 crystallizes in the orthorhombic Pmmn space group (No. 59).
Fe(1) is surrounded by four O atoms and two F atoms in a distorted FeO4F2 octahedron.
P(1) is surrounded by four O atoms in a distorted PO4 tetrahedron, with one O(1), one O(2), and two O(3) neighbors.
Ba(1) is eight-coordinate, with four O(3) and four F(1) neighbors.
O(1) is bonded to two P atoms.
O(2) is bonded to one P and two Fe atoms.
O(3) is bonded to one P, one Fe, and one Ba atom.
F(1) is bonded to two Fe and two Ba atoms.
"""


def check_site(**fields):
    return check_site_consistency({"sites": [{"label": "Fe1", "element": "Fe", **fields}]})


@pytest.mark.parametrize("learned", [False, True])
def test_mixed_ligands_and_site_breakdown_are_not_overwritten(learned):
    request = parse_text(BAFE_TEXT, use_learned=learned)
    sites = {s["label"]: s for s in request["sites"]}
    assert sites["Fe1"]["coordination"] == 6
    assert sites["Fe1"]["neighbor_elements"] == {"O": 4, "F": 2}
    assert sites["P1"]["coordination"] == 4
    assert sites["P1"]["neighbor_elements"] == {"O": 4}
    assert sites["P1"]["neighbor_sites"] == {"O1": 1, "O2": 1, "O3": 2}
    assert request["consistency_check"]["consistent"] and not request["warnings"]


def test_legacy_normalizer_uses_same_gate_and_correct_mixed_total():
    request = normalize_description(BAFE_TEXT)
    assert request["sites"][0]["coordination"] == 6
    assert request["consistency_check"]["consistent"]


@pytest.mark.parametrize("learned", [False, True])
def test_user_full_prose_does_not_assign_pronoun_neighbors_to_ligand(learned):
    text = BAFE_TEXT.replace("P(1) is", "Its oxygen neighbors consist of two O(2) and two O(3) atoms, "
                             "and its fluorine neighbors are two F(1) atoms.\nP(1) is")
    request = parse_text(text, use_learned=learned)
    sites = {s["label"]: s for s in request["sites"]}
    assert sites["O2"]["neighbor_elements"] == {"P": 1, "Fe": 2}
    assert "neighbor_sites" not in sites["O2"]
    assert sites['Fe1']['neighbor_elements'] == {'O':4,'F':2}
    assert sites['Fe1']['neighbor_sites'] == {'O2':2,'O3':2,'F1':2}
    assert sites['Fe1']['coordination'] == 6
    assert request["consistency_check"]["consistent"] and not request["warnings"]
    assert not any('代词未归属' in term for term in request['unverified_terms'])


def test_count_field_markers_are_not_chemical_elements():
    request = parse_text("Formula: K3Cu(CN)4\nSite constraint: Cu1 element=Cu Wyckoff=6a CN=4 neighbors=C:4 bonds=C:1.94581-1.96015;")
    assert request["sites"][0]["neighbor_elements"] == {"C": 4}
    assert request["consistency_check"]["consistent"]


@pytest.mark.parametrize("fields,consistent", [
    ({"coordination": 6, "neighbor_elements": {"O": 4, "F": 2}}, True),
    ({"coordination": 4, "neighbor_elements": {"O": 4, "F": 2}}, False),
    ({"coordination": 6, "neighbor_elements": {"O": 4}}, False),
    ({"coordination": 6, "neighbor_elements": {"O": 4}, "neighbor_elements_partial": True}, True),
    ({"coordination": 3, "neighbor_elements": {"O": 4}, "neighbor_elements_partial": True}, False),
    ({"coordination": 6, "neighbor_sites": {"O1": 2, "O2": 4}}, True),
    ({"coordination": 6, "neighbor_sites": {"O1": 2}}, False),
    ({"coordination": 6, "neighbor_sites": {"O1": 2}, "neighbor_sites_partial": True}, True),
    ({"coordination": 1, "neighbor_sites": {"O1": 2}, "neighbor_sites_partial": True}, False),
    ({"shape": "octahedron", "coordination": 4}, False),
    ({"shape": "octahedron", "neighbor_elements": {"O": 4}}, False),
    ({"shape": "octahedron", "neighbor_elements": {"O": 4}, "neighbor_elements_partial": True}, True),
    ({"shape": "octahedron", "neighbor_sites": {"O1": 4}}, False),
    ({"shape": "octahedron", "neighbor_sites": {"O1": 4}, "neighbor_sites_partial": True}, True),
    ({"coordination": 0, "neighbor_elements": {}, "neighbor_sites": {}}, True),
    ({"coordination": None, "neighbor_elements": {"O": 4, "F": None}}, True),
    ({"coordination": 6, "neighbor_sites": {"O1": 4, "O2": None}}, True),
    ({"coordination": 6, "neighbor_elements": {"O": 7, "F": None}}, False),
    ({"geometry_preference": "irregular", "coordination": 4, "neighbor_elements": {"O": 4}}, True),
    ({}, True),
])
def test_complete_partial_unknown_and_shape_constraints(fields, consistent):
    original = deepcopy(fields)
    result = check_site(**fields)
    assert result["consistent"] is consistent
    assert fields == original  # Validation must not repair conflicting explicit input.
    if not consistent:
        assert result["warnings"] and any(not q["match"] for q in result["checks"])


@pytest.mark.parametrize("elements,indexed,element_partial,site_partial,consistent", [
    ({"O": 4}, {"O1": 1, "O2": 1, "O3": 2}, False, False, True),
    ({"O": 2}, {"O1": 1, "O2": 1, "O3": 2}, False, False, False),
    ({"O": 4}, {"O1": 2, "O2": 1}, False, False, False),
    ({"O": 4, "F": 2}, {"O1": 3}, False, True, True),
    ({"O": 2}, {"O1": 3}, True, True, False),
    ({"O": 4}, {"O1": 4, "F1": 2}, True, False, True),
    ({"O": 4}, {"O1": 4, "F1": 2}, False, False, False),
    ({"O": 4}, {"O1": 1, "O2": None}, False, False, True),
    ({"O": None}, {"O1": 4}, False, False, True),
])
def test_elemental_totals_against_indexed_site_totals(elements, indexed, element_partial, site_partial, consistent):
    result = check_site(neighbor_elements=elements, neighbor_sites=indexed,
                        neighbor_elements_partial=element_partial,
                        neighbor_sites_partial=site_partial)
    assert result["consistent"] is consistent
    if not consistent:
        assert any(q["rule"].startswith("neighbor_elements_vs_neighbor_sites") and not q["match"]
                   for q in result["checks"])


@pytest.mark.parametrize("fields,consistent", [
    ({"coordination": 4, "neighbor_elements": {"O": 3}, "neighbor_sites": {"F1": 2}}, False),
    ({"coordination": 5, "neighbor_elements": {"O": 3}, "neighbor_sites": {"F1": 2}}, True),
    ({"coordination": 4, "neighbor_elements": {"O": 3}, "neighbor_sites": {"O1": 3}}, True),
    ({"shape": "octahedron", "neighbor_elements": {"O": 4}, "neighbor_sites": {"F1": 3}}, False),
])
def test_disjoint_partial_lists_cannot_exceed_total_or_shape(fields, consistent):
    result = check_site(**fields, neighbor_elements_partial=True, neighbor_sites_partial=True)
    assert result["consistent"] is consistent


@pytest.mark.parametrize("shape", GEOMETRIES)
def test_all_catalog_geometries_have_count_checks(shape):
    cn = GEOMETRIES[shape][1]
    assert check_site(shape=shape, coordination=cn)["consistent"]
    assert not check_site(shape=shape, coordination=cn + 1)["consistent"]


@pytest.mark.parametrize("invalid", [-1, 2.5, float("inf"), True, "six"])
def test_invalid_quantities_are_explicit_conflicts(invalid):
    assert not check_site(coordination=invalid)["consistent"]
    assert not check_site(neighbor_elements={"O": invalid})["consistent"]


def test_explicit_summary_conflict_is_preserved():
    request = parse_text("Formula: PO4\nP(1) is surrounded by three O atoms in a PO4 tetrahedron, "
                         "with one O(1), one O(2), and two O(3) neighbors.")
    site = request["sites"][0]
    assert site["neighbor_elements"] == {"O": 3}
    assert sum(site["neighbor_sites"].values()) == 4
    assert not request["consistency_check"]["consistent"]


def test_explicit_mixed_total_and_zero_are_not_silently_replaced():
    request = parse_text("Formula: FeOF\nFe(1) is four-coordinate, surrounded by four O atoms and two F atoms in an octahedron.")
    assert request["sites"][0]["coordination"] == 4
    assert not request["consistency_check"]["consistent"]
    zero = parse_text("Formula: He\nHe1周围有四个He原子，总配位数为0。")
    assert zero["sites"][0]["coordination"] == 0
    assert zero["sites"][0]["neighbor_elements"] == {"He": 4}
    assert not zero["consistency_check"]["consistent"]


def test_including_marks_partial_prose_list():
    request = parse_text("Formula: FeOF\nFe(1) is six-coordinate, including four O atoms in an octahedron.")
    assert request["sites"][0]["neighbor_elements_partial"]
    assert request["consistency_check"]["consistent"]


def test_keyword_gate_is_idempotent_and_refreshes_old_findings():
    request = empty_request("NaCl")
    set_environment(request, "Na", {"Na": 0, "Cl": 4}, "octahedron")
    request = finalize_request(request)
    assert not request["consistency_check"]["consistent"]
    assert finalize_request(request) == request
    assert "冲突" in request_summary(request)
    set_environment(request, "Na", {"Na": 0, "Cl": 6}, "octahedron")
    fixed = finalize_request(request)
    assert fixed["consistency_check"]["consistent"] and not fixed["warnings"]


@pytest.fixture(scope="module")
def nacl_features():
    return extract_features(build_from_description("NaCl 岩盐 空间群 225 a=5.64").structure)


def test_candidate_gate_rechecks_unfinalized_and_stale_requests(nacl_features):
    request = empty_request("NaCl")
    request["sites"] = [{"label": "Na", "element": "Na", "coordination": 4,
                         "neighbor_elements": {"Cl": 6}, "shape": "octahedron"}]
    # Missing or stale 'consistent=True' metadata must not bypass the gate.
    request["consistency_check"] = {"consistent": True, "checks": [], "warnings": []}
    result = check_candidate(nacl_features, request)
    assert not result["accepted"]
    assert not result["description_consistency"]["consistent"]
    assert any(q["constraint"] == "description_consistency" and not q["match"] for q in result["checks"])


def test_candidate_accepts_partial_site_counts_and_none(nacl_features):
    request = empty_request("NaCl")
    request["sites"] = [{"label": "Na1", "element": "Na", "coordination": None,
                         "neighbor_elements": {"Cl": 6, "Na": None},
                         "neighbor_sites": {"Cl1": 6, "Na1": None}}]
    result = check_candidate(nacl_features, request)
    assert result["accepted"] and result["description_consistency"]["consistent"]
    assert result["description_consistency"]["unknown_fields"]


@pytest.mark.parametrize('minimum,matched', [(4, True), (6, True), (7, False)])
def test_candidate_compares_explicit_minimum_to_measured_count(nacl_features, minimum, matched):
    request = empty_request('NaCl')
    request['sites'] = [{'label': 'Na1', 'element': 'Na',
                         'neighbor_elements': {'Cl': minimum},
                         'neighbor_elements_partial': True,
                         'neighbor_elements_lower_bounds': {'Cl': minimum}}]
    result = check_candidate(nacl_features, request)
    assert result['accepted'] is matched


def test_partial_exact_count_still_requires_the_stated_count(nacl_features):
    request = empty_request('NaCl')
    request['sites'] = [{'label': 'Na1', 'element': 'Na', 'neighbor_elements': {'Cl': 4},
                         'neighbor_elements_partial': True}]
    assert not check_candidate(nacl_features, request)['accepted']


def test_conflict_writes_preliminary_cif_and_persisted_findings(tmp_path):
    request = empty_request("NaCl")
    request.update(prototype="rocksalt", space_group=225, lattice={"a": 5.64})
    set_environment(request, "Na", {"Na": 0, "Cl": 4}, "octahedron")
    result = generate_request(request, tmp_path / "output", search=False, database_root=tmp_path / "db")
    assert result["status"] == "preliminary"
    assert Path(result["output"]).is_file()
    report = json.loads((tmp_path / "output/report.json").read_text())
    assert not report["request"]["consistency_check"]["consistent"]
    assert not report["output_validation"]["description_consistency"]["consistent"]
    assert any(q["constraint"] == "description_consistency" for q in report["unmet_constraints"])
