#!/usr/bin/env python3
"""Optional natural-language augmentation with the real Robocrystallographer."""
from __future__ import annotations
import argparse
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path
import warnings

from pymatgen.core import Structure
from monty.json import MontyEncoder, jsanitize
from structure_database import connect
from build_corpus import split_for_family
from constraints import normalize_description,check_candidate
from structure_features import extract_features

_condenser=None
_describer=None


def validate_text(text, reference_cif, cached_features=None):
    """Check only interpreted constraints; preserve unsupported-text warnings."""
    try:
        c = normalize_description(text)
        if cached_features is None or any(s.get("shape") for s in c["sites"]) or any(
            q.get("opposite_modes") for q in c["sharing"]
        ):
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                features = extract_features(Structure.from_file(reference_cif))
        else:
            features = cached_features
        validation = check_candidate(features, c)
        validation["parsed_site_count"] = len(c["sites"])
        validation["parsed_sharing_count"] = len(c["sharing"])
        validation["parsed_network_count"] = len(c["networks"])
        validation["normalization_warnings"] = c["warnings"]
        return validation
    except Exception as exc:
        return {"complete_validation":False,"accepted":False,"error":f"{type(exc).__name__}: {exc}"}


def audit_one(path):
    record = json.loads(Path(path).read_text(encoding="utf-8"))
    record["parser_validation"] = validate_text(record["description"], record["reference_cif"])
    Path(path).write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    return record


def summarize(records, requested, failures):
    problems = []
    for record in records:
        validation = record["parser_validation"]
        if not validation.get("complete_validation"):
            problems.append({"material_id":record["material_id"],
                "supported_constraints_pass":bool(validation.get("accepted")),
                "unverified_terms":validation.get("unverified_terms",[]),
                "failed_checks":[q for q in validation.get("checks",[]) if not q.get("match")],
                "error":validation.get("error")})
    return {"requested":requested,"generated":len(records),
            "parser_fully_checked":sum(bool(r["parser_validation"].get("complete_validation")) for r in records),
            "supported_constraints_pass":sum(bool(r["parser_validation"].get("accepted")) for r in records),
            "failures":failures,"incomplete_or_rejected":problems,
            "scope":"Algorithm-derived prose paired with reference CIF. These counts measure supported-constraint agreement, not exhaustive prose understanding or physically validated coordination."}


def export_pairs(records, root):
    """Export the algorithm-checked subset without labeling it human truth.

    Family splits are shared with the canonical corpus. Unsupported or rejected
    prose stays in the raw records and manifest rather than entering this subset.
    """
    output = Path(root) / "audited_pairs"
    output.mkdir(parents=True, exist_ok=True)
    counts = {split: 0 for split in ("train", "val", "test")}
    db = connect()
    try:
        for split in counts:
            with (output / (split + ".jsonl")).open("w", encoding="utf-8") as handle:
                for record in sorted(records, key=lambda r: r["material_id"]):
                    if record["split"] != split or not record["parser_validation"].get("complete_validation"):
                        continue
                    row = db.execute("SELECT provenance_json FROM structures WHERE material_id=?",
                                     (record["material_id"],)).fetchone()
                    pair = {key: record[key] for key in
                            ("material_id", "reference_cif", "family_id", "split", "description", "text_source")}
                    pair.update(constraints=normalize_description(record["description"]),
                                parser_validation=record["parser_validation"],
                                source=json.loads(row[0]) if row else None,
                                review_state="algorithm_checked_not_human_reviewed",
                                label_scope="Agreement of parsed constraints only; not exhaustive prose or physical truth.")
                    handle.write(json.dumps(pair, ensure_ascii=False) + "\n")
                    counts[split] += 1
    finally:
        db.close()
    report = {"records": counts, "total": sum(counts.values()),
              "selection": "parser complete_validation=True on the paired CIF",
              "review_state": "algorithm_checked_not_human_reviewed",
              "scope": "Prepared for future text supervision; not used in the current MatterGen CSP fine-tuning.",
              "split_policy": "Same anonymous Wyckoff family hash as mp_corpus; no random paraphrase-level splitting."}
    (output / "manifest.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                                          encoding="utf-8")
    return report


def describe_one(row):
    global _condenser,_describer
    try:
        from robocrys import StructureCondenser,StructureDescriber
        if _condenser is None:
            _condenser=StructureCondenser(use_symmetry_equivalent_sites=True,symprec=.01,simplify_molecules=False)
            _describer=StructureDescriber(bond_length_decimal_places=3)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            condensed=_condenser.condense_structure(Structure.from_file(row["standard_cif"]))
            text=_describer.describe(condensed)
        # Prose extraction and geometric-label agreement are evaluated separately.
        validation=validate_text(text,row["standard_cif"],json.loads(row["feature_json"]))
        return {"material_id":row["material_id"],"reference_cif":row["standard_cif"],"family_id":row["family_id"],
                "split":split_for_family(row["family_id"]),"description":text,"condensed":condensed,
                "text_source":"robocrys 0.2.12 generated from the paired CIF, symprec .01 Angstrom",
                "parser_validation":validation,
                "use":"natural text augmentation; canonical constraint labels remain authoritative; review before text-conditioned training"}
    except Exception as exc:
        return {"material_id":row["material_id"],"error":f"{type(exc).__name__}: {exc}"}


def main():
    p=argparse.ArgumentParser();p.add_argument("--limit",type=int,default=200);p.add_argument("--workers",type=int,default=2)
    p.add_argument("--audit-only",action="store_true",help="Recheck existing paired txt without regenerating Robocrys prose")
    a=p.parse_args()
    root=Path(__file__).resolve().parent / "datasets" / "robocrys";root.mkdir(parents=True,exist_ok=True)
    if a.audit_only:
        paths=sorted(path for path in root.glob("mp-*.json"))
        with ProcessPoolExecutor(max_workers=a.workers) as pool:
            records=list(pool.map(audit_one,paths))
        old=json.loads((root / "manifest.json").read_text()) if (root / "manifest.json").exists() else {}
        report=summarize(records,old.get("requested",len(paths)),old.get("failures",[]))
        report["audited_pairs"] = export_pairs(records, root)
        (root / "manifest.json").write_text(json.dumps(report,indent=2,ensure_ascii=False))
        print(json.dumps({k:v for k,v in report.items() if k!="incomplete_or_rejected"},indent=2))
        return
    db=connect()
    rows=[dict(r) for r in db.execute("SELECT * FROM structures WHERE primitive_nsites<=20 ORDER BY material_id")];db.close()
    rows.sort(key=lambda r:(r["material_id"] not in {"mp-aaaabpuo","mp-aaabfewr"},r["material_id"]))
    failures=[];records=[]
    with ProcessPoolExecutor(max_workers=a.workers) as pool:
        for record in pool.map(describe_one,rows[:a.limit]):
            if "error" in record:
                failures.append(record);continue
            (root / (record["material_id"]+".txt")).write_text(record["description"]+"\n",encoding="utf-8")
            # robocrys uses numpy integer site ids as mapping keys. JSON's
            # encoder never calls default() for keys, so sanitize those too.
            (root / (record["material_id"]+".json")).write_text(json.dumps(jsanitize(record),cls=MontyEncoder,ensure_ascii=False,indent=2))
            records.append(record)
            if len(records)%20==0:print(f"natural descriptions {len(records)}/{min(a.limit,len(rows))}",flush=True)
    report=summarize(records,a.limit,failures)
    report["audited_pairs"] = export_pairs(records, root)
    (root / "manifest.json").write_text(json.dumps(report,indent=2,ensure_ascii=False))
    print(json.dumps({k:v for k,v in report.items() if k!="incomplete_or_rejected"},indent=2))


if __name__=="__main__":main()
