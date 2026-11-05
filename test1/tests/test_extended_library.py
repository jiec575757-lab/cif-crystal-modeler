"""Scientific and parser gates for expanded families and AFLOW fallback."""
import hashlib
import json
import sys
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import cif_builder as b
import prototype_library as library
import run_cif_file as run_cif


def test_rutile_periodic_images_give_correct_corner_and_edge_counts():
    result = b.build_from_description("TiO2 金红石 空间群 136 a=4.594 c=2.959 u=.305; 配位数: Ti=6; 配位对象: Ti=O; 配位截断: Ti=2.2; 角共享和边共享")
    for row in result.checks["constraint_checks"]["connectivity"]["environments"]:
        assert row["ligand_count"] == 6
        assert row["sharing_counts"] == {"corner-sharing": 8, "edge-sharing": 2}


@pytest.mark.parametrize("text,mode,count", [
    ("CdI2 碘化镉型 空间群 164 a=4.25 c=6.86 z=.25 边共享", "edge-sharing", 6),
    ("NiAs 砷化镍型 空间群 194 a=3.62 c=5.03 面共享", "face-sharing", 2),
])
def test_other_periodic_sharing_modes(text, mode, count):
    result = b.build_from_description(text)
    rows = result.checks["constraint_checks"]["connectivity"]["environments"]
    assert all(row["sharing_counts"][mode] == count for row in rows)


def test_absent_face_sharing_is_rejected():
    with pytest.raises(b.ModelError, match="sharing constraint"):
        b.build_from_description("TiO2 金红石 空间群 136 a=4.594 c=2.959 u=.305 面共享")


def test_internal_parameter_names_do_not_override_cell_lengths():
    text = "La2NiO4 k2nif4 空间群 139 a=3.85 c=12.6; parameters: z_a=.36,z_x=.18;"
    spec = b.extract_description(text)
    assert spec["lattice"] == {"a": 3.85, "c": 12.6}
    result = b.build(spec)
    assert len(result.structure) == 14


def test_wrong_internal_parameter_is_rejected():
    with pytest.raises(b.ModelError, match="unknown internal"):
        b.build_from_description("TiO2 rutile 空间群 136 a=4.594 c=2.959; parameters: uu=.305;")


def test_strict_mode_requires_internal_coordinate(tmp_path):
    source = tmp_path / "in.txt"
    source.write_text("TiO2 金红石 空间群 136 a=4.594 c=2.959", encoding="utf-8")
    with pytest.raises(b.ModelError, match="missing internal"):
        b.build_from_file(source, allow_defaults=False)


def test_lattice_completion_uses_symmetry_without_example_defaults(tmp_path):
    source = tmp_path / "in.txt"
    source.write_text("ZnO 纤锌矿 空间群 186 a=3.2495 c=5.2069 u=.382", encoding="utf-8")
    result = b.build_from_file(source, allow_defaults=False)
    assert result.structure.lattice.gamma == pytest.approx(120)
    assert not any("was not supplied" in warning for warning in result.warnings)


def test_spinel_site_counts_and_oxygen_origin_conversion():
    result = b.build_from_description("MgAl2O4 正尖晶石 空间群 227 a=8.0832 u=.261")
    assert len(result.structure) == 56
    assert result.checks["composition"] == {"Mg": 8., "Al": 16., "O": 32.}
    oxygen = next(site for site in result.spec["sites"] if site["element"] == "O")
    assert oxygen["frac_coords"] == pytest.approx([.386]*3)


def test_graphite_has_four_atoms_and_two_distinct_orbits():
    result = b.build_from_description("化学式 C 石墨 空间群 194 a=2.46 c=6.708")
    assert len(result.structure) == 4
    assert {row["actual"] for row in result.checks["wyckoff_checks"]} == {"2b", "2c"}


def test_named_family_and_explicit_number_conflict_is_rejected():
    with pytest.raises(b.ModelError, match="inconsistent"):
        b.extract_description("Fe bcc (No. 225) a=2.87")


def test_parenthesized_formula_is_not_a_space_group_number():
    spec = b.extract_description("化学式 Ca(NO3)2 空间群 P1 a=5 b=6 c=7 alpha=80 beta=85 gamma=95")
    assert spec["formula"] == "Ca(NO3)2"
    assert b.parse_formula(spec["formula"]) == {"Ca": 1, "N": 2, "O": 6}


def test_aflow_quartz_and_bad_mapping():
    result = b.build_from_description("SiO2 空间群 152 AFLOW: A2B_hP9_152_c_a")
    assert len(result.structure) == 9
    assert result.spec["site_mode"] == "full-cell"
    assert result.checks["modeling"]["prototype_source"]["id"] == "A2B_hP9_152_c_a"
    with pytest.raises(b.ModelError, match="prototype_map"):
        b.build_from_description("GeO2 空间群 152 AFLOW: A2B_hP9_152_c_a; 原型映射: Si=O,O=Ge;")


def test_aflow_ambiguous_element_mapping_needs_explicit_choice():
    records = library.aflow_candidates({"Na": 1, "Cl": 1}, "Fm-3m")
    record = next(record for record in records if record["id"] == "AB_cF8_225_a_b")
    with pytest.raises(ValueError, match="element assignment"):
        library.prepare_aflow(record["id"], {"Li": 1, "F": 1})


def test_duplicate_aflow_labels_choose_matching_seed_element():
    result = b.build_from_description("P 空间群 64 AFLOW: A_oC8_64_f")
    assert result.checks["space_group_number_detected"] == 64
    assert result.spec["prototype_source"]["seed_formula"] == "P"


def test_aflow_modderite_distortion_is_preserved_at_tight_symmetry_tolerance():
    result = b.build_from_description("CoAs 空间群 33 AFLOW: AB_oP8_33_a_a")
    assert result.checks["space_group_number_detected"] == 33
    assert result.spec["prototype_source"]["refinement_symprec_angstrom"] == .001


@pytest.mark.parametrize("encoding", ["utf-8-sig", "gb18030"])
def test_text_encoding_and_provenance(tmp_path, encoding):
    source = tmp_path / "structure.txt"
    raw = "NaCl 岩盐 空间群 225 a=5.64".encode(encoding)
    source.write_bytes(raw)
    result = b.build_from_file(source)
    assert result.spec["input_file"]["sha256"] == hashlib.sha256(raw).hexdigest()
    assert len(result.structure) == 8


def test_editable_entry_reads_path_and_never_prompts(monkeypatch, tmp_path):
    source = tmp_path / "text.txt"
    source.write_text("NaCl 岩盐 空间群 225 a=5.64", encoding="utf-8")
    def unexpected_input(*args, **kwargs):
        pytest.fail("no progressive questions are allowed")
    monkeypatch.setattr("builtins.input", unexpected_input)
    monkeypatch.setattr(run_cif, "DESCRIPTION_FILE", str(source))
    monkeypatch.setattr(run_cif, "OUTPUT_CIF", str(tmp_path / "out.cif"))
    monkeypatch.setattr(run_cif, "REPORT_JSON", str(tmp_path / "report.json"))
    monkeypatch.setattr(run_cif, "SAVE_SPEC_JSON", str(tmp_path / "spec.json"))
    assert run_cif.main() == 0
    assert json.loads((tmp_path / "report.json").read_text())["checks"]["site_count"] == 8


def test_coordinate_expression_never_executes_python():
    with pytest.raises(ValueError, match="unsupported"):
        library.evaluate_coordinate("__import__('os').system('echo unsafe')", {})
