"""Regression tests for the reproducible CIF benchmark runner."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest


TEST_DIR = Path(__file__).resolve().parents[1]
WORKSPACE = TEST_DIR.parent
sys.path.insert(0, str(TEST_DIR))

import benchmark  # noqa: E402
import independent_reference  # noqa: E402


def test_independent_reference_generation_writes_manifest(tmp_path: Path) -> None:
    reference_dir = tmp_path / "independent"
    records = independent_reference.generate(reference_dir)

    assert len(records) == len(independent_reference.CASES) == 7
    manifest = json.loads((reference_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["builder_used"] is False
    assert manifest["method"].startswith("ASE spacegroup.crystal")
    assert {record["name"] for record in manifest["records"]} == {
        case.name for case in independent_reference.CASES
    }
    assert all((reference_dir / f"{case.name}.cif").is_file() for case in independent_reference.CASES)


def test_batch_runner_reports_seven_strict_passes(tmp_path: Path) -> None:
    reference_dir = tmp_path / "reference"
    output_dir = tmp_path / "benchmark"
    independent_reference.generate(reference_dir)

    summary = benchmark.run_benchmark(
        reference_dir=reference_dir,
        output_dir=output_dir,
        reference_source="ase-independent-test",
    )

    assert summary["all_pass"] is True
    assert summary["status_counts"] == {
        "pass": 7,
        "missing_reference": 0,
        "builder_error": 0,
        "comparison_error": 0,
    }
    assert summary["description_source"] == "independent_reference.CASES"
    assert (output_dir / "summary.json").is_file()
    assert (output_dir / "summary.md").is_file()
    for case in independent_reference.CASES:
        prefix = output_dir / case.name
        assert prefix.with_suffix(".cif").is_file()
        assert output_dir.joinpath(f"{case.name}.comparison.json").is_file()
        assert output_dir.joinpath(f"{case.name}.comparison.md").is_file()


def test_missing_reference_is_reported_without_skipping_builder(tmp_path: Path) -> None:
    reference_dir = tmp_path / "reference"
    output_dir = tmp_path / "benchmark"
    independent_reference.generate(reference_dir)
    (reference_dir / "NaCl.cif").unlink()

    summary = benchmark.run_benchmark(
        reference_dir=reference_dir,
        output_dir=output_dir,
        cases=["NaCl"],
    )
    record = summary["cases"][0]
    assert record["status"] == "missing_reference"
    assert summary["status_counts"] == {
        "pass": 0,
        "missing_reference": 1,
        "builder_error": 0,
        "comparison_error": 0,
    }
    assert Path(record["candidate_cif"]).is_file()
    assert record["error"]["type"] == "MissingReference"


def test_builder_error_is_recorded_for_invalid_description(tmp_path: Path) -> None:
    summary = benchmark.run_benchmark(
        reference_dir=tmp_path / "reference",
        output_dir=tmp_path / "benchmark",
        input_descriptions={"NaCl": "this text contains no structure inputs"},
        cases=["NaCl"],
    )
    record = summary["cases"][0]
    assert record["status"] == "builder_error"
    assert summary["status_counts"]["builder_error"] == 1
    assert "formula" in record["error"]["message"]


def test_comparison_mismatch_is_reported_as_comparison_error(tmp_path: Path) -> None:
    reference_dir = tmp_path / "reference"
    output_dir = tmp_path / "benchmark"
    independent_reference.generate(reference_dir, ["NaCl"])
    path = reference_dir / "NaCl.cif"
    path.write_text(path.read_text(encoding="utf-8").replace("5.64", "5.65"), encoding="utf-8")

    summary = benchmark.run_benchmark(
        reference_dir=reference_dir,
        output_dir=output_dir,
        cases=["NaCl"],
    )
    record = summary["cases"][0]
    assert record["status"] == "comparison_error"
    assert record["comparison"]["formula_match"] is True
    assert record["comparison"]["lattice_match"] is False
    assert record["error"]["type"] == "ComparisonMismatch"


def test_external_reference_source_and_full_input_descriptions_are_preserved(tmp_path: Path) -> None:
    reference_dir = TEST_DIR / "reference" / "llm_gpt6sol"
    if not (reference_dir / "full_input_descriptions.json").is_file():
        pytest.skip("designated GPT-6-sol reference input file is not available")
    summary = benchmark.run_benchmark(
        reference_dir=reference_dir,
        output_dir=tmp_path / "benchmark",
        reference_source="gpt-6-sol-designated-reference",
    )
    assert summary["reference_source"] == "gpt-6-sol-designated-reference"
    assert summary["description_source"].endswith("full_input_descriptions.json")
    assert summary["reference_manifest_metadata"]["model"] == "gpt-6-sol"
    assert len(summary["cases"]) == 7
    assert summary["all_pass"] is True


def test_cli_fail_on_error_returns_nonzero_for_comparison_error(tmp_path: Path) -> None:
    reference_dir = tmp_path / "reference"
    independent_reference.generate(reference_dir, ["NaCl"])
    path = reference_dir / "NaCl.cif"
    path.write_text(path.read_text(encoding="utf-8").replace("5.64", "5.65"), encoding="utf-8")

    status = benchmark.main(
        [
            "--reference-dir",
            str(reference_dir),
            "--output-dir",
            str(tmp_path / "cli-output"),
            "--case",
            "NaCl",
            "--fail-on-error",
        ]
    )
    assert status == 1
