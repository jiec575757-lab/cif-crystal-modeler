"""Direct text-file workflows and reproducible explicit cells; no dialogue."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import cif_builder as builder
import describe


def no_prompt(*args, **kwargs):
    pytest.fail("the file workflow must never request interactive input")


def test_partial_description_uses_reported_defaults_without_prompt(monkeypatch, tmp_path):
    monkeypatch.setattr("builtins.input", no_prompt)
    source = tmp_path / "description.txt"
    source.write_text("Sr2MnSbO6 空间群 Fm-3m", encoding="utf-8")
    result = builder.build_from_file(source)
    assert result.checks["site_count"] == 40
    assert result.spec["oxygen_x"] == .25
    assert any("lattice" in warning for warning in result.warnings)
    assert result.spec["input_file"]["path"] == str(source.resolve())


def test_strict_file_mode_requires_missing_scale(tmp_path):
    source = tmp_path / "description.txt"
    source.write_text("Sr2MnSbO6 空间群 Fm-3m", encoding="utf-8")
    with pytest.raises(builder.ModelError, match="lattice"):
        builder.build_from_file(source, allow_defaults=False)


def test_missing_spacegroup_fails_without_prompt(monkeypatch, tmp_path):
    monkeypatch.setattr("builtins.input", no_prompt)
    source = tmp_path / "description.txt"
    source.write_text("NaCl a=5.64 Å", encoding="utf-8")
    report, output = tmp_path / "error.json", tmp_path / "NaCl.cif"
    assert builder.main(["generate", "--description", str(source), "--output", str(output), "--report", str(report)]) == 1
    assert not output.exists()
    assert json.loads(report.read_text())["status"] == "error"


@pytest.mark.parametrize("phrase,number", [
    ("the orthorhombic Cmmm space group (No. 65)", 65),
    ("the orthorhombic Pnma space group (No. 62)", 62),
    ("the monoclinic P21/c space group (No. 14)", 14),
    ("the tetragonal P42/mnm space group (No. 136)", 136),
    ("the trigonal R-3c space group (No. 167)", 167),
    ("Cmmm 空间群 (No. 65)", 65),
    ("space group (No. 65)", 65),
    ("空间群: 编号 65", 65),
])
def test_spacegroup_before_noun_and_parenthesized_number(phrase, number):
    spec = builder.extract_description(f"化学式: Li2MnBr4\nCrystallizes in {phrase}.")
    assert builder.SpaceGroup(spec["space_group"]).int_number == number


def test_reversed_spacegroup_symbol_number_conflict_is_rejected():
    with pytest.raises(builder.ModelError, match="inconsistent"):
        builder.extract_description("Li2MnBr4 in the Cmmm space group (No. 62).")


def test_li2mnbr4_file_reports_missing_model_instead_of_missing_spacegroup(tmp_path):
    source = tmp_path / "Li2MnBr4.txt"
    source.write_text(
        "Li2MnBr4 is cation-ordered edge-sharing LiBr6/MnBr6 octahedral "
        "framework structured and crystallizes in the orthorhombic Cmmm "
        "space group (No. 65).", encoding="utf-8",
    )
    spec = builder.read_description_spec(source)
    assert spec["formula"] == "Li2MnBr4"
    assert spec["space_group"] == "Cmmm"
    with pytest.raises(builder.ModelError, match="structure is underdetermined.*Li2MnBr4.*Cmmm"):
        builder.build_from_file(source)


def test_perovskite_roles_from_text_override_formula_order():
    result = builder.build_from_description("TiSrO3 空间群 Pm-3m a=3.905; 位点元素: A=Sr,B=Ti,X=O; 配位数: Sr=12,Ti=6")
    assert result.spec["role_elements"]["A"] == "Sr"
    assert result.checks["constraint_checks"]["coordination"]["Sr"]["match"]


def test_inspect_and_file_cli_save_reusable_spec(monkeypatch, tmp_path):
    monkeypatch.setattr("builtins.input", no_prompt)
    report = tmp_path / "inspect.json"
    assert builder.main(["inspect", "--description-text", "NaCl", "--report", str(report)]) == 0
    content = json.loads(report.read_text())
    assert content["spec"]["space_group"] is None
    assert any("space_group" in item for item in content["missing_information"])
    source = tmp_path / "description.txt"
    source.write_text("NaCl 岩盐 空间群 Fm-3m a=5.64; 配位数: Na=6,Cl=6", encoding="utf-8")
    output, saved = tmp_path / "NaCl.cif", tmp_path / "input.json"
    assert builder.main(["generate", "--description", str(source), "--output", str(output), "--save-spec", str(saved)]) == 0
    assert output.exists()
    repeated = builder.build(json.loads(saved.read_text()))
    assert repeated.checks["site_count"] == 8


def test_nonorthogonal_description_preserves_angles_and_explicit_sites():
    spec = {"formula": "C", "space_group": "P21/c", "lattice": {"a": 5.1, "b": 5.3, "c": 7.2, "alpha": 90, "beta": 108, "gamma": 90}, "sites": [{"element": "C", "label": "C1", "frac_coords": [.123, .234, .345], "wyckoff": "4e"}]}
    text = describe.describe(spec)
    parsed = builder.extract_description(text)
    assert parsed["lattice"]["beta"] == 108
    assert parsed["sites"][0]["wyckoff"] == "4e"
    assert builder.build(parsed).checks["space_group_number_detected"] == 14


@pytest.mark.parametrize("text,fragment", [
    ("NaCl in space group Fm-3m (No. 221)", "inconsistent"),
    ("NaCl in space group Fm-3m a=5.6 Å a=6.0 Å", "conflicting"),
])
def test_conflicting_descriptions_do_not_silently_choose_one(text, fragment):
    with pytest.raises(builder.ModelError, match=fragment):
        builder.extract_description(text)


def test_multiple_formulas_preserve_first_and_warning():
    spec=builder.extract_description('NaCl and MgO in space group Fm-3m')
    assert spec['formula']=='NaCl'
    assert any('MULTIPLE_FORMULAS' in w for w in spec['warnings'])


def test_inconsistent_multiple_connectivity_fails():
    with pytest.raises(builder.ModelError, match="edge/face"):
        builder.build_from_description("SrTiO3 in space group Pm-3m corner-sharing and edge-sharing")


def test_units_and_chained_lattice_are_parsed():
    spec = builder.extract_description("MgO in space group Fm-3m a=b=c=0.421 nm")
    assert spec["lattice"] == {"a": 4.21, "b": 4.21, "c": 4.21}
    assert builder.build(spec).structure.lattice.a == pytest.approx(4.21)


def test_description_emits_and_recovers_internal_parameter_and_roles():
    spec = {"formula": "Sr2MnSbO6", "space_group": "Fm-3m", "prototype": "double_perovskite", "lattice": 8, "oxygen_x": .24, "element_roles": {"Sr": "A", "Mn": "B1", "Sb": "B2", "O": "X"}}
    recovered = builder.extract_description(describe.describe(spec))
    assert recovered["oxygen_x"] == .24
    assert recovered["element_roles"] == spec["element_roles"]


def test_invalid_chemical_element_rejected():
    with pytest.raises(builder.ModelError, match="unknown chemical element"):
        builder.parse_formula("Xx2O")


def test_declared_prototype_is_not_replaced_by_formula_inference():
    with pytest.raises(builder.ModelError, match="AX2"):
        builder.build_from_description("NaCl fluorite space group Fm-3m a=5.64 Å")


def test_nonzero_tilt_in_prose_is_not_ignored():
    with pytest.raises(builder.ModelError, match="tilting|low-symmetry"):
        builder.build_from_description("SrTiO3 perovskite space group Pm-3m a=3.905 Å octahedral tilt=10 degrees")


@pytest.mark.parametrize("description", [
    "NaCl: rocksalt cubic Fm-3m a=5.64 Å, Na/Cl CN6.",
    "MgO: rocksalt cubic Fm-3m a=4.21 Å, Mg/O CN6.",
    "SrTiO3: cubic perovskite Pm-3m a=3.905 Å, Sr CN12 Ti CN6, corner sharing TiO6 no tilt.",
    "CeO2: fluorite Fm-3m a=5.411 Å, Ce CN8 O CN4.",
])
def test_cn_tokens_do_not_become_spurious_carbon_nitride_formula(description):
    result = builder.build_from_description(description)
    assert result.checks["formula_match"]


@pytest.mark.parametrize("lattice", [0, -1, float("nan"), float("inf"), {"a": 5, "alpha": 1, "beta": 1, "gamma": 179}])
def test_invalid_lattice_scale_or_metric_is_rejected(lattice):
    with pytest.raises(builder.ModelError):
        builder.parse_lattice(lattice)


def test_low_symmetry_lattice_is_not_silently_assumed_cubic():
    with pytest.raises(builder.ModelError, match="all six"):
        builder.build({"formula": "C", "space_group": "P21/c", "lattice": {"a": 5.1}, "sites": [{"element": "C", "frac_coords": [.123, .234, .345]}]})


@pytest.mark.parametrize("parameter", ["oxygen_x=-0.1", "oxygen_x=.5", "coordination_cutoff=-1"])
def test_invalid_signed_parameters_in_text_are_not_ignored(parameter):
    with pytest.raises(builder.ModelError):
        builder.build_from_description(f"Sr2MnSbO6 double perovskite Fm-3m a=8 Å {parameter}")


def test_explicit_sites_do_not_require_template_oxygen_parameter():
    spec = {"formula": "Sr2MnSbO6", "prototype": "double_perovskite", "space_group": "Fm-3m", "lattice": 8,
            "sites": [{"element": "O", "frac_coords": [.24, 0, 0]}]}
    assert not any("oxygen_x" in item for item in builder.missing_information(spec))


def test_normalized_explicit_spec_can_be_described_and_rebuilt():
    spec = {"formula": "C", "space_group": "P21/c", "lattice": {"a": 5.1, "b": 5.3, "c": 7.2, "alpha": 90, "beta": 108, "gamma": 90}, "sites": [{"element": "C", "frac_coords": [.123, .234, .345], "wyckoff": "4e"}]}
    normalized = builder.build(spec).spec
    assert normalized["prototype"] is None
    repeated = builder.build_from_description(describe.describe(normalized))
    assert repeated.checks["space_group_number_detected"] == 14
