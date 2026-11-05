"""Geometric gates and the file-to-database/search workflow.

GPU model runs have separate, persisted evidence in outputs/hybrid_tests.
These tests exercise scientific failure modes without loading GPU weights.
"""
import json
from pathlib import Path
import sys
import warnings

import pytest
from pymatgen.core import Structure
from pymatgen.analysis.structure_matcher import StructureMatcher

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cif_builder import build_from_description
from constraints import normalize_description, check_candidate
from hybrid_pipeline import model_file
from prototype_candidates import substitute_candidates
from structure_database import connect, import_one, retrieve, refine_prototypes
from structure_features import extract_features, feature_description, periodic_components, validation_features


@pytest.fixture(scope="module")
def nacl():
    return build_from_description("NaCl 岩盐 空间群 225 a=5.64").structure


@pytest.fixture(scope="module")
def nacl_features(nacl):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return extract_features(nacl)


@pytest.fixture(scope="module")
def local_library(tmp_path_factory, nacl):
    root = tmp_path_factory.mktemp("structure_db")
    source = root / "nacl.cif"
    nacl.to(filename=str(source))
    record = import_one((str(source), str(root), "cif"))
    assert "row" in record, record
    db = connect(root)
    db.execute("INSERT INTO structures VALUES (" + ",".join("?" * 22) + ")", record["row"])
    db.commit(); db.close()
    result = refine_prototypes(root)
    assert result["refined_prototypes"] == 1
    return root


@pytest.mark.parametrize("dimension", [0, 1, 2, 3])
def test_network_dimension_comes_from_periodic_cycles(dimension):
    edges = [(0, 1, (0, 0, 0))]
    translations = [(1, 0, 0), (0, 1, 0), (0, 0, 1)]
    edges += [(0, 0, vector) for vector in translations[:dimension]]
    assert periodic_components(2, edges)[0]["dimension"] == dimension


def test_canonical_constraints_match_and_missing_orbit_is_rejected(nacl_features):
    text = feature_description(nacl_features)
    assert check_candidate(nacl_features, normalize_description(text))["complete_validation"]
    omitted = "\n".join(line for line in text.splitlines() if not line.startswith("Site constraint: Cl"))
    check = check_candidate(nacl_features, normalize_description(omitted))
    assert not check["accepted"]
    assert any(r["constraint"] == "complete_site_elements" and not r["match"] for r in check["checks"])


def test_same_formula_wrong_phase_is_rejected(nacl_features):
    c = normalize_description("NaCl 空间群 221")
    assert not check_candidate(nacl_features, c)["accepted"]


def test_wrong_local_geometry_is_rejected(nacl_features):
    c = normalize_description("NaCl 空间群 225. Na is bonded to six Cl atoms in a tetrahedral geometry.")
    check = check_candidate(nacl_features, c)
    assert not check["accepted"]
    assert any(r["constraint"].endswith("shape_angle_rms") and not r["match"] for r in check["checks"])


def test_original_neighbor_count_conflict_stops_before_search(tmp_path):
    source = ROOT.parent / "txt" / "Li2MnBr4"
    result = model_file(source, tmp_path / "model.cif", use_database=False,
                        use_templates=False, use_pyxtal=False, use_mattergen=False)
    assert result["status"] == "inconsistent_description"
    assert not result["stages"] and not (tmp_path / "model.cif").exists()


def test_robocrys_numbering_is_matched_by_environment():
    path = ROOT / "datasets/robocrys/mp-aaaabpuo.txt"
    cif = ROOT / "database/cif_standard/mp-aaaabpuo.cif"
    if not path.exists() or not cif.exists():
        pytest.skip("local downloaded corpus absent")
    c = normalize_description(path.read_text())
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        check = check_candidate(extract_features(Structure.from_file(cif)), c)
    assert check["accepted"]
    assert check["site_mapping"]["Br2"] == "Br1"
    assert check["site_mapping"]["Br1"] == "Br2"
    assert not check["complete_validation"]  # numeric tilt remains explicit


def test_charges_are_not_site_indices():
    c = normalize_description("Li2O 空间群 225. Li1+ is bonded to four equivalent O2- atoms.")
    assert c["sites"] == [{"label": "Li", "element": "Li", "neighbor_elements": {"O": 4}, "coordination": 4}]


def test_database_import_classification_and_retrieval(local_library):
    rows = retrieve("NaCl", 225, local_library)
    assert len(rows) == 1 and rows[0]["prototype_id"]
    assert not retrieve("NaCl", 221, local_library)
    assert len(retrieve("KBr", 225, local_library, anonymous=True)) == 1


@pytest.mark.parametrize("kind", ["mp", "cif"])
def test_incremental_import_preserves_old_features_and_classification(tmp_path, monkeypatch, kind):
    import hashlib
    import structure_database

    folder = tmp_path / "incoming"
    folder.mkdir()
    source = folder / ("mp-example.json" if kind == "mp" else "example.cif")
    source.write_text("already indexed; reading this as a new structure must fail")
    identifier = (source.stem if kind == "mp" else
                  "local-" + hashlib.sha256(source.read_bytes()).hexdigest()[:20])
    db = connect(tmp_path / "library")
    db.execute("INSERT INTO structures(material_id,family_id,prototype_id,space_group,"
               "mp_space_group,formula,primitive_nsites,feature_json,version) VALUES (?,?,?,?,?,?,?,?,?)",
               (identifier, "family", "family-001", 225, 225, "NaCl", 2,
                '{"cached":true}', "crystalnn-periodic-v1"))
    db.commit(); db.close()

    def unexpected_import(*args, **kwargs):
        raise AssertionError("Feature version changes must not trigger bulk reimport")

    monkeypatch.setattr(structure_database, "ProcessPoolExecutor", unexpected_import)
    report = structure_database.import_folder(folder, tmp_path / "library", kind=kind)
    db = connect(tmp_path / "library")
    row = dict(db.execute("SELECT * FROM structures").fetchone())
    db.close()
    assert report["imported"] == report["refined_prototypes"] == 1
    assert report["stored_feature_versions"] == {"crystalnn-periodic-v1": 1}
    assert row["prototype_id"] == "family-001"
    assert row["feature_json"] == '{"cached":true}'


def test_database_file_output_is_checked_after_cif_roundtrip(tmp_path, local_library, nacl):
    source = tmp_path / "description.txt"
    source.write_text("NaCl 空间群 225 a=5.64\n配位数: Na=6,Cl=6; 配位对象: Na=Cl,Cl=Na;")
    output = tmp_path / "result.cif"
    result = model_file(source, output, database_root=local_library, use_templates=False,
                        use_pyxtal=False, use_mattergen=False)
    assert result["status"] == "success" and result["selected_source"] == "reference database"
    assert result["output_validation"]["complete_validation"]
    assert StructureMatcher(scale=False).fit(nacl, Structure.from_file(output))


def test_substitution_respects_requested_metric(local_library):
    c = normalize_description("KBr 空间群 225 a=6.60\n配位数: K=6,Br=6; 配位对象: K=Br,Br=K;")
    rows, report = substitute_candidates(c, root=local_library)
    assert report["generated"] == 2
    for row in rows:
        assert row["structure"].lattice.abc == pytest.approx((6.6, 6.6, 6.6))
        assert "equilibrium" not in row["assumptions"][0]
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            assert check_candidate(extract_features(row["structure"]), c)["complete_validation"]


def test_pyxtal_explicit_wyckoff_search_without_templates():
    from symmetry_search import generate_candidates
    c = normalize_description("NaCl 空间群 225 a=5.64\n"
        "Site constraint: Na1 element=Na Wyckoff=4a CN=6 neighbors=Cl:6;\n"
        "Site constraint: Cl1 element=Cl Wyckoff=4b CN=6 neighbors=Na:6;")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        rows, report = generate_candidates(c, count=2)
    assert report["generated"] > 0
    assert any(row["constraints"]["complete_validation"] for row in rows)


def test_failed_run_retains_old_output_with_explicit_status(tmp_path):
    source = tmp_path / "wrong.txt"
    source.write_text("Li2MnBr4 空间群 65\n"
        "Li(1) is bonded to two Br(2) and four Br(1) atoms.\n"
        "Mn(1) is bonded to two Br(2) and four Br(1) atoms.\n"
        "Br(1) is bonded to two Li and two Mn atoms.\n"
        "Br(2) is bonded to four Li and one Mn atom.")
    output = tmp_path / "old.cif"; output.write_text("old file")
    r = model_file(source, output)
    assert r["status"] == "inconsistent_description" and not r["output_written_this_run"]
    assert output.read_text() == "old file" and r["existing_output_note"]


def test_hybrid_input_supports_gb18030(tmp_path, local_library):
    source = tmp_path / "chinese.txt"
    source.write_bytes("NaCl 岩盐 空间群 225 a=5.64".encode("gb18030"))
    r = model_file(source, tmp_path / "out.cif", database_root=local_library,
                   use_pyxtal=False, use_mattergen=False)
    assert r["status"] == "success" and r["input_encoding"] == "gb18030"
    assert json.loads((tmp_path / "out.report.json").read_text())["output_written_this_run"]


def test_primitive_candidate_uses_conventional_constraints(tmp_path, monkeypatch, nacl, nacl_features):
    from pymatgen.symmetry.analyzer import SpacegroupAnalyzer
    primitive = SpacegroupAnalyzer(nacl).get_primitive_standard_structure()
    features, convention = validation_features(primitive)
    c = normalize_description(feature_description(nacl_features))
    assert check_candidate(features, c)["complete_validation"]
    assert convention["input_nsites"] == 2 and convention["validation_nsites"] == 8
    assert convention["volume_per_atom_relative_change"] == pytest.approx(0.)
    assert not check_candidate(features, normalize_description("NaCl 空间群 221"))["accepted"]
    import mattergen_backend
    monkeypatch.setattr(mattergen_backend, "generate_candidates", lambda *args, **kwargs:
        ([{"source": "test candidate with primitive cell", "structure": primitive}], {"backend": "test fixture"}))
    source = tmp_path / "description.txt"; source.write_text(feature_description(nacl_features))
    result = model_file(source, tmp_path / "candidate.cif", use_database=False,
                        use_templates=False, use_pyxtal=False, use_mattergen=True)
    assert result["status"] == "success"
    assert result["output_validation"]["complete_validation"]
    assert result["candidates"][0]["validation_cell"]["input_nsites"] == 2


def test_partner_shape_does_not_change_center_geometry():
    c = normalize_description("SrMnO3 空间群 221. Mn(1) is bonded to six O atoms to form MnO6 octahedra "
        "that share corners with six MnO6 octahedra and faces with eight SrO12 cuboctahedra.")
    assert c["sites"][0]["shape"] == "octahedron"
    assert any("polygonal face-sharing" in term for term in c["unverified_terms"])


def test_split_bonds_are_aggregated_and_composite_numbers_remain_whole():
    c = normalize_description("SrB6 空间群 221. Sr(1) is bonded in a 24-coordinate geometry to "
        "twenty-four equivalent B(1) atoms. All Sr(1)-B(1) bond lengths are 3.083 Å. "
        "B(1) is bonded in a 9-coordinate geometry to four equivalent Sr(1) and five equivalent B(1) atoms. "
        "There is one shorter (1.702 Å) and four longer (1.759 Å) B(1)-B(1) bond lengths.")
    assert c["sites"][0]["neighbor_sites"] == {"B1": 24}
    assert c["sites"][1]["bond_ranges"]["B"] == [1.702, 1.759]
    assert not c["warnings"]


def test_bc8_name_does_not_add_a_compound_and_binary_bc8_is_preserved():
    c = normalize_description("Ge is BC8 structured and crystallizes in the cubic Ia-3 space group.")
    assert c["formula"] == "Ge"
    assert normalize_description("BC8 空间群 1")["formula"] == "BC8"
    # Current formula policy retains the first composition and exposes the
    # warning in the public reader; BC8 still counts as a second compound here.
    assert normalize_description("Ge and BC8 空间群 1")["formula"] == "Ge"
    import cif_builder
    assert [q['formula'] for q in cif_builder.formula_diagnostics("Ge and BC8 空间群 1")['candidates']] == ['Ge', 'BC8']


def test_mixed_ligand_polyhedra_are_explicitly_unverified():
    c = normalize_description("Ir3Ta 空间群 221. Ir(1) is bonded to four Ta and eight Ir atoms "
        "to form IrTa4Ir8 cuboctahedra that share corners with twelve IrTa4Ir8 cuboctahedra.")
    assert not c["sharing"]
    assert any("mixed-ligand sharing" in term for term in c["unverified_terms"])


def test_joint_mapping_resolves_equal_coordination_site_labels():
    text = ROOT / "datasets/robocrys/mp-aaaaaadi.txt"
    cif = ROOT / "database/cif_standard/mp-aaaaaadi.cif"
    if not text.exists() or not cif.exists():
        pytest.skip("local downloaded corpus absent")
    c = normalize_description(text.read_text())
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        features = extract_features(Structure.from_file(cif))
    check = check_candidate(features, c)
    assert check["accepted"]
    assert "joint indexed-neighbor" in check["site_mapping_method"]
