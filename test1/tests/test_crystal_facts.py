"""Loss detection at each boundary, using geometry rather than renderer strings."""
from copy import deepcopy
import hashlib

import pytest
from pymatgen.core import Lattice, Structure

from constraints import check_candidate
from coordinate_reconstruction import reconstruct
from crystal_facts import (audit_expression, audit_readback, extract_cif_facts,
                           facts_request, render_description)
from modeling_input import parse_text
from structure_features import extract_features, validation_features
from symmetry_export import geometry_difference


@pytest.fixture(params=["rocksalt", "distorted_perovskite"])
def reference(tmp_path, request):
    if request.param == "rocksalt":
        s = Structure.from_spacegroup("Fm-3m", Lattice.cubic(5.64),
            ["Na", "Cl"], [[0, 0, 0], [.5, .5, .5]])
    else:
        s = Structure.from_spacegroup("Pnma", Lattice.orthorhombic(5.4, 7.6, 5.45),
            ["Ca", "Ti", "O", "O"],
            [[.02, .25, .99], [0, 0, .5], [.49, .25, .08], [.28, .04, .72]])
    path = tmp_path / (request.param + ".cif")
    s.to(filename=path)
    return path


@pytest.fixture
def facts(reference):
    return extract_cif_facts(reference)


def test_extraction_preserves_source_and_records_explicit_periodic_atoms(reference, facts):
    assert facts["source"]["sha256"] == hashlib.sha256(reference.read_bytes()).hexdigest()
    f = facts["features"]
    assert facts["cell"]["atom_count"] == len(f["atoms"])
    assert sum(o["multiplicity"] for o in f["orbits"]) == len(f["atoms"])
    assert f["periodic_neighbors"] and f["periodic_sharing"]
    lattice = Lattice.from_parameters(**f["lattice"])
    for n in f["periodic_neighbors"]:
        a, b = f["atoms"][n["center_index"]], f["atoms"][n["neighbor_index"]]
        distance = lattice.get_distance_and_image(a["frac_coords"], b["frac_coords"],
                                                  jimage=n["image"])[0]
        assert distance == pytest.approx(n["distance"], abs=1e-9)


@pytest.mark.parametrize("mode", ["reconstruction", "modeling"])
def test_render_and_actual_parser_preserve_facts(facts, mode):
    text, coverage = render_description(facts, mode)
    parsed = parse_text(text, use_learned=False)
    assert audit_expression(facts, text, mode)["passed"]
    readback = audit_readback(facts, parsed, mode)
    assert readback["passed"], readback["failed_fields"]
    assert facts["source"]["path"] not in text
    assert coverage["source"] == "structured JSON facts only"
    assert not any("rock-salt ordered" in term for term in parsed.get("unverified_terms", []))
    if mode == "modeling":
        assert not any("frac_coords" in s for s in parsed["sites"])
        assert "periodic_sharing" not in parsed
        assert not parsed.get("explicit_coordinates", {}).get("usable", False)


def test_complete_numeric_text_reconstructs_the_same_structure(facts):
    text, _ = render_description(facts)
    parsed = parse_text(text, use_learned=False)
    candidates, diagnostics = reconstruct(parsed, max_candidates=1)
    assert candidates, diagnostics
    assert not diagnostics["material_database_used"]
    atoms = facts["features"]["atoms"]
    original = Structure(Lattice.from_parameters(**facts["cell"]["lattice"]),
                         [a["element"] for a in atoms], [a["frac_coords"] for a in atoms])
    difference = geometry_difference(original, candidates[0]["structure"])
    assert difference["site_count_preserved"]
    assert difference["max_site_displacement_A"] < 3e-4


def test_missing_and_corrupted_text_are_not_silently_accepted(facts):
    text, _ = render_description(facts)
    removed = "\n".join(line for line in text.splitlines()
                         if not line.startswith("Bond distances for "))
    parsed = parse_text(removed, use_learned=False)
    readback = audit_readback(facts, parsed)
    assert not readback["passed"]
    assert any("bond_distributions" in field for field in readback["failed_fields"])
    altered = text.replace("Site ordering: fully ordered.", "Site ordering: unknown.")
    assert not audit_expression(facts, altered)["passed"]
    altered_request = deepcopy(parse_text(text, use_learned=False))
    altered_request["space_group"] = 1
    assert "space_group" in audit_readback(facts, altered_request)["failed_fields"]


def test_candidate_checks_detect_wrong_cn_bond_split_and_periodic_vertex(facts):
    expected = facts_request(facts)
    correct = check_candidate(facts["features"], expected)
    assert correct["accepted"], [c for c in correct["checks"] if not c["match"]]
    wrong = deepcopy(expected)
    wrong["sites"][0]["coordination"] += 1
    assert not check_candidate(facts["features"], wrong)["accepted"]
    wrong = deepcopy(expected)
    site = next(s for s in wrong["sites"] if s["bond_distributions"])
    element = next(iter(site["bond_distributions"]))
    site["bond_distributions"][element][0]["distance"] += .2
    checks = check_candidate(facts["features"], wrong)["checks"]
    assert any("bond_distribution" in c["constraint"] and not c["match"] for c in checks)
    wrong = deepcopy(expected)
    wrong["periodic_neighbors"][0]["neighbor"]["image"][0] += 5
    wrong["periodic_sharing"][0]["vertices"][0]["image"][0] += 5
    failed = [c["constraint"] for c in check_candidate(facts["features"], wrong)["checks"]
              if not c["match"]]
    assert "facts.periodic_neighbors.0" in failed
    assert "facts.periodic_sharing.0" in failed


def test_partial_occupancy_is_explicitly_rejected(tmp_path):
    path = tmp_path / "partial.cif"
    Structure(Lattice.cubic(5.64), [{"Na": .5}, "Cl"], [[0, 0, 0], [.5, .5, .5]]).to(filename=path)
    with pytest.raises(ValueError, match="partial/mixed occupancy"):
        extract_cif_facts(path)


@pytest.mark.parametrize("site_mode", ["all atoms in the cell", "inequivalent sites"])
def test_primitive_tables_keep_input_multiplicity_in_candidate_validation(site_mode):
    text = f'''Formula: NaCl
Space group: 225
Primitive cell; {site_mode} are listed.
cell atoms: 2
a=3.9880822459 Å, b=3.9880822459 Å, c=3.9880822459 Å
alpha=60, beta=60, gamma=60
| label | element | fractional coordinates | multiplicity | Wyckoff | occupancy | coordination number |
|---|---|---|---|---|---|---|
| Na1 | Na | (0, 0, 0) | 1 | 1a | 1 | 6 |
| Cl1 | Cl | (1/2, 1/2, 1/2) | 1 | 1b | 1 | 6 |
'''
    parsed = parse_text(text, use_learned=False)
    assert parsed['cell']['basis'] == 'primitive'
    assert all('wyckoff' not in site for site in parsed['sites'])
    candidates, diagnostics = reconstruct(parsed, max_candidates=1)
    assert candidates, diagnostics
    candidate = candidates[0]['structure']
    raw = extract_features(candidate)
    conventional, _ = validation_features(candidate)
    conventional['input_cell'] = {'lattice': raw['lattice'], 'nsites': len(candidate)}
    result = check_candidate(conventional, parsed, coordinate_features=raw)
    assert result['accepted'], [c for c in result['checks'] if not c['match']]


def test_source_evidence_maps_long_unchanged_numeric_appendix_exactly():
    from hybrid_text import SourceDocument
    original = '  \n' + ('Periodic neighbor of Na1: Cl1 at (0.5, 0.5, 0.5) '
                         'translated by (0, 0, 0); distance 2.820000 Angstrom.\n') * 700 + '\n'
    doc = SourceDocument(original)
    assert len(doc.char_map) == len(doc.normalized)
    evidence = doc.line_evidence(doc.lines[350])
    assert evidence['quote'] == doc.lines[350]['text']
    assert original[evidence['start']:evidence['end']] == evidence['quote']


def test_carbon_site_counts_are_not_reported_as_unread_lattice_lengths():
    text = 'Formula: Li4CO4\nSpace group: 14\nInequivalent site counts: C=1, Li=2, O=2.\n'
    parsed = parse_text(text, use_learned=False)
    review = next(r for r in parsed['text_review']['sentences']
                  if r['text'].startswith('Inequivalent site counts:'))
    assert review['status'] == 'represented'
    assert not review['reasons']
    invalid = parse_text(text.replace('C=1', 'C=unknown'), use_learned=False)
    invalid_review = next(r for r in invalid['text_review']['sentences']
                          if r['text'].startswith('Inequivalent site counts:'))
    assert invalid_review['reasons']
    assert any(t.startswith('数值事实未读取:') for t in invalid['unverified_terms'])
