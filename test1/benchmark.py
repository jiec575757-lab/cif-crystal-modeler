#!/usr/bin/env python3
"""Run reproducible CIF-builder comparisons against independent references.

The benchmark intentionally treats a comparison mismatch as a reported
``comparison_error`` rather than silently presenting it as a successful run.
The four case states are:

``pass``
    The candidate CIF parsed and all comparison checks, including
    ``strict_equal``, passed.
``missing_reference``
    The builder produced a CIF, but the requested reference file is absent.
``builder_error``
    The natural-language description could not be converted into a valid CIF.
``comparison_error``
    Both files were available, but parsing/comparison failed or the resulting
    structures differed.

By default the descriptions are taken from ``reference_dir`` when that
directory contains ``full_input_descriptions.json`` or
``input_descriptions.json``.  This keeps a model-reference run on exactly the
same text used to derive that reference.  If neither file exists, the
descriptions embedded in :mod:`independent_reference` are used.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Iterable, Mapping


ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cif_builder  # noqa: E402
import compare_structures  # noqa: E402
import independent_reference  # noqa: E402


DEFAULT_REFERENCE_DIR = ROOT / "reference" / "independent"
DEFAULT_OUTPUT_DIR = ROOT / "benchmarks" / "latest"
SUMMARY_JSON_NAME = "summary.json"
SUMMARY_MD_NAME = "summary.md"


def _json_load(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"could not read JSON file {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON in {path}: {exc}") from exc


def load_input_descriptions(path: Path) -> dict[str, str]:
    """Load a JSON mapping or a directory containing actual txt inputs."""

    payload = ({source.stem: source.read_text(encoding="utf-8-sig") for source in sorted(path.glob("*.txt"))}
               if path.is_dir() else _json_load(path))
    if not isinstance(payload, dict):
        raise ValueError(f"input descriptions must be a JSON object: {path}")
    descriptions: dict[str, str] = {}
    for name, description in payload.items():
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"input description has an invalid case name: {name!r}")
        if not isinstance(description, str) or not description.strip():
            raise ValueError(f"input description for {name!r} must be non-empty text")
        descriptions[name] = description.strip()
    if not descriptions:
        raise ValueError(f"input descriptions are empty: {path}")
    return descriptions


def discover_input_descriptions(reference_dir: Path) -> tuple[dict[str, str], str]:
    """Choose reference-local descriptions, then fall back to CASES."""

    for filename in ("full_input_descriptions.json", "input_descriptions.json"):
        candidate = reference_dir / filename
        if candidate.is_file():
            return load_input_descriptions(candidate), str(candidate)
    return (
        {case.name: case.description for case in independent_reference.CASES},
        "independent_reference.CASES",
    )


def _read_reference_manifest(reference_dir: Path) -> tuple[dict[str, Any] | None, str | None]:
    path = reference_dir / "manifest.json"
    if not path.is_file():
        return None, None
    try:
        payload = _json_load(path)
    except ValueError as exc:
        # A malformed manifest should remain visible in the summary, but it
        # should not prevent comparison of otherwise valid CIF files.
        return {"manifest_error": str(exc)}, str(path)
    if not isinstance(payload, dict):
        return {"manifest_error": "manifest must be a JSON object"}, str(path)
    return payload, str(path)


def _default_reference_source(manifest: Mapping[str, Any] | None) -> str:
    if manifest:
        for key in ("source", "generator", "method"):
            value = manifest.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return "unspecified-reference"


def _safe_case_name(name: str) -> str:
    """Keep case-derived output files inside the selected output directory."""

    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", name).strip("._")
    return safe or "case"


def _error_record(exc: BaseException) -> dict[str, str]:
    return {"type": type(exc).__name__, "message": str(exc) or repr(exc)}


def _case_names(
    descriptions: Mapping[str, str], cases: Iterable[str] | None
) -> list[str]:
    if cases:
        selected = list(cases)
        if len(set(selected)) != len(selected):
            raise ValueError("--case may not contain duplicate names")
        return selected
    # Preserve the independent case order when all seven names are present;
    # otherwise retain the JSON insertion order for custom benchmark suites.
    known = [case.name for case in independent_reference.CASES if case.name in descriptions]
    extras = [name for name in descriptions if name not in known]
    return known + extras


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )


def _write_markdown(summary: Mapping[str, Any], path: Path) -> None:
    counts = summary["status_counts"]
    lines = [
        "# CIF builder benchmark",
        "",
        f"- Reference directory: `{summary['reference_dir']}`",
        f"- Reference source: `{summary['reference_source']}`",
        f"- Description source: `{summary['description_source']}`",
        f"- Candidate output directory: `{summary['output_dir']}`",
        "",
        "## Status counts",
        "",
        "| status | count |",
        "| --- | ---: |",
    ]
    for status in ("pass", "missing_reference", "builder_error", "comparison_error"):
        lines.append(f"| `{status}` | {int(counts.get(status, 0))} |")
    lines.extend(
        [
            "",
            "## Cases",
            "",
            "| case | status | strict_equal | candidate CIF | reference CIF |",
            "| --- | --- | --- | --- | --- |",
        ]
    )
    for record in summary["cases"]:
        comparison = record.get("comparison") or {}
        strict = comparison.get("strict_equal", "")
        lines.append(
            "| `{case}` | `{status}` | `{strict}` | `{candidate}` | `{reference}` |".format(
                case=record["case"],
                status=record["status"],
                strict=strict,
                candidate=record.get("candidate_cif", ""),
                reference=record.get("reference_cif", ""),
            )
        )
        if record.get("error"):
            error = record["error"]
            lines.append(f"\n  Error: `{error.get('type', 'Error')}: {error.get('message', '')}`\n")
    lines.extend(
        [
            "",
            "`pass` requires the candidate and reference to satisfy the comparator's "
            "strict equality gate. A mismatch is retained as `comparison_error` "
            "with its full comparison JSON.",
            "",
        ]
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def run_benchmark(
    *,
    reference_dir: Path,
    output_dir: Path,
    reference_source: str | None = None,
    input_descriptions: Path | Mapping[str, str] | None = None,
    cases: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Build and compare selected cases, returning the complete summary.

    ``input_descriptions`` may be a JSON path, a mapping for programmatic
    callers, or ``None`` to discover a reference-local input file.  The
    function always writes ``summary.json`` and ``summary.md`` under
    ``output_dir`` before returning, including when individual cases fail.
    """

    reference_dir = Path(reference_dir).expanduser().resolve()
    output_dir = Path(output_dir).expanduser().resolve()
    if input_descriptions is None:
        descriptions, description_source = discover_input_descriptions(reference_dir)
    elif isinstance(input_descriptions, (str, Path)):
        description_path = Path(input_descriptions).expanduser().resolve()
        descriptions = load_input_descriptions(description_path)
        description_source = str(description_path)
    else:
        descriptions = dict(input_descriptions)
        if any(not isinstance(name, str) or not isinstance(text, str) or not text.strip()
               for name, text in descriptions.items()):
            raise ValueError("input_descriptions mapping must contain non-empty string values")
        description_source = "programmatic mapping"

    selected_names = _case_names(descriptions, cases)
    manifest, manifest_path = _read_reference_manifest(reference_dir)
    source = (reference_source or _default_reference_source(manifest)).strip()
    if not source:
        source = "unspecified-reference"
    output_dir.mkdir(parents=True, exist_ok=True)

    records: list[dict[str, Any]] = []
    for name in selected_names:
        description = descriptions.get(name)
        candidate_path = output_dir / f"{_safe_case_name(name)}.cif"
        reference_path = reference_dir / f"{name}.cif"
        record: dict[str, Any] = {
            "case": name,
            "status": None,
            "reference_source": source,
            "description": description,
            "candidate_cif": str(candidate_path),
            "reference_cif": str(reference_path),
        }

        if description is None:
            record["status"] = "builder_error"
            record["error"] = {
                "type": "MissingDescription",
                "message": f"no input description was supplied for case {name!r}",
            }
            records.append(record)
            continue

        try:
            input_path = output_dir / "inputs" / f"{_safe_case_name(name)}.txt"
            input_path.parent.mkdir(parents=True, exist_ok=True)
            input_path.write_text(description + "\n", encoding="utf-8")
            result = cif_builder.build_from_file(input_path)
            record["input_txt"] = str(input_path)
            candidate_path.write_text(result.cif_text, encoding="utf-8")
            _write_json(output_dir / f"{_safe_case_name(name)}.spec.json", result.spec)
            _write_json(output_dir / f"{_safe_case_name(name)}.report.json",
                        {"spec": result.spec, "warnings": result.warnings, "checks": result.checks})
            record["builder"] = {
                "spec": result.spec,
                "warnings": list(result.warnings),
                "checks": result.checks,
            }
        except Exception as exc:  # keep the remaining cases running
            record["status"] = "builder_error"
            record["error"] = _error_record(exc)
            records.append(record)
            continue

        if not reference_path.is_file():
            record["status"] = "missing_reference"
            record["error"] = {
                "type": "MissingReference",
                "message": f"reference CIF does not exist: {reference_path}",
            }
            records.append(record)
            continue

        comparison_json = output_dir / f"{_safe_case_name(name)}.comparison.json"
        comparison_report = output_dir / f"{_safe_case_name(name)}.comparison.md"
        record["comparison_json"] = str(comparison_json)
        record["comparison_report"] = str(comparison_report)
        try:
            candidate, candidate_warnings = compare_structures._load_structure(candidate_path)
            reference, reference_warnings = compare_structures._load_structure(reference_path)
            comparison = compare_structures.compare_structures(candidate, reference)
            comparison["input_warnings"] = {
                "candidate": candidate_warnings,
                "reference": reference_warnings,
            }
            _write_json(comparison_json, comparison)
            comparison_report.parent.mkdir(parents=True, exist_ok=True)
            comparison_report.write_text(
                compare_structures.human_report(
                    comparison, str(candidate_path), str(reference_path)
                )
                + "\n",
                encoding="utf-8",
            )
            record["comparison"] = comparison["comparison"]
            if comparison["comparison"]["strict_equal"]:
                record["status"] = "pass"
            else:
                record["status"] = "comparison_error"
                record["error"] = {
                    "type": "ComparisonMismatch",
                    "message": "candidate and reference failed the strict equality gate",
                }
        except Exception as exc:  # parse failures and comparator failures
            record["status"] = "comparison_error"
            record["error"] = _error_record(exc)
        records.append(record)

    status_counts = Counter(record["status"] for record in records)
    summary: dict[str, Any] = {
        "generator": "test1/benchmark.py",
        "reference_dir": str(reference_dir),
        "reference_source": source,
        "reference_manifest": manifest_path,
        "reference_manifest_metadata": manifest,
        "description_source": description_source,
        "output_dir": str(output_dir),
        "cases_requested": selected_names,
        "cases": records,
        "status_counts": {
            status: int(status_counts.get(status, 0))
            for status in ("pass", "missing_reference", "builder_error", "comparison_error")
        },
        "all_pass": bool(records) and all(record["status"] == "pass" for record in records),
    }
    _write_json(output_dir / SUMMARY_JSON_NAME, summary)
    _write_markdown(summary, output_dir / SUMMARY_MD_NAME)
    return summary


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate builder CIFs and compare them with independent reference CIFs"
    )
    parser.add_argument("--reference-dir", type=Path, default=DEFAULT_REFERENCE_DIR)
    parser.add_argument(
        "--reference-source",
        help="provenance label stored in summary (for example gpt-6-sol)",
    )
    parser.add_argument(
        "--input-descriptions",
        "--description-file",
        dest="input_descriptions",
        type=Path,
        help="JSON 描述映射或包含 *.txt 输入的文件夹",
    )
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--case", action="append", dest="cases", help="case name; repeatable")
    parser.add_argument(
        "--fail-on-error",
        action="store_true",
        help="return status 1 if any selected case is not pass",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    try:
        summary = run_benchmark(
            reference_dir=args.reference_dir,
            output_dir=args.output_dir,
            reference_source=args.reference_source,
            input_descriptions=args.input_descriptions,
            cases=args.cases,
        )
    except (OSError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 1 if args.fail_on_error and not summary["all_pass"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
