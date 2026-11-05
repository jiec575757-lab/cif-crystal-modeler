#!/usr/bin/env python3
"""Local MP/CIF importer, symmetry standardization, family index and retrieval."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time
import warnings

import numpy as np
from pymatgen.core import Composition, Structure
from pymatgen.io.cif import CifWriter
from pymatgen.symmetry.analyzer import SpacegroupAnalyzer

import pipeline_config as cfg
from structure_features import FEATURE_VERSION, extract_features


def formula_key(formula):
    comp = Composition(formula).element_composition.fractional_composition
    return json.dumps(sorted((e.symbol, round(float(a), 10)) for e, a in comp.items()))


def anonymous_formula_key(formula):
    comp = Composition(formula).element_composition.fractional_composition
    return json.dumps(sorted(round(float(a), 10) for a in comp.values()))


def connect(root=None):
    root = Path(root or cfg.DATABASE_DIR); root.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(root / "structures.sqlite")
    db.row_factory = sqlite3.Row
    db.executescript("""
      PRAGMA journal_mode=WAL;
      CREATE TABLE IF NOT EXISTS structures (
        material_id TEXT PRIMARY KEY, formula TEXT, formula_key TEXT, anonymous_formula TEXT,
        elements TEXT, nelements INTEGER, nsites INTEGER, primitive_nsites INTEGER,
        space_group INTEGER, mp_space_group INTEGER, family_id TEXT, prototype_id TEXT,
        source TEXT, source_sha256 TEXT, energy_above_hull REAL, theoretical INTEGER,
        raw_cif TEXT, standard_cif TEXT, primitive_json TEXT, feature_json TEXT, provenance_json TEXT,
        version TEXT);
      CREATE INDEX IF NOT EXISTS idx_formula_sg ON structures(formula_key,space_group);
      CREATE INDEX IF NOT EXISTS idx_anon_sg ON structures(anonymous_formula,space_group);
      CREATE INDEX IF NOT EXISTS idx_family ON structures(family_id);
      CREATE TABLE IF NOT EXISTS rejected(material_id TEXT PRIMARY KEY, reason TEXT, path TEXT);
    """)
    return db


def import_one(item):
    path, root, kind = item
    path, root = Path(path), Path(root)
    identifier = path.stem
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            if kind == "mp":
                doc = json.loads(path.read_text()); identifier = doc["material_id"]
                structure = Structure.from_dict(doc["structure"])
                provenance = {**doc.get("_download", {}), "material_id": identifier,
                              "mp_symmetry": doc.get("symmetry"),
                              "theoretical": doc.get("theoretical"), "is_stable": doc.get("is_stable"),
                              "energy_above_hull": doc.get("energy_above_hull"),
                              "band_gap": doc.get("band_gap"), "raw_json": str(path)}
                provenance.setdefault("source", "Materials Project summary API")
            else:
                structure = Structure.from_file(path)
                identifier = "local-" + hashlib.sha256(path.read_bytes()).hexdigest()[:20]
                provenance = {"source": "user imported CIF", "input_path": str(path)}; doc = {}
            if not structure.is_ordered:
                raise ValueError("disordered/partial occupancy: not included in ordered-model corpus")
            matrix = structure.distance_matrix.copy(); np.fill_diagonal(matrix, np.inf)
            closest = min(float(matrix.min()), min(structure.lattice.abc))
            if closest < 0.6:
                raise ValueError(f"minimum distance {closest:.4f} Angstrom below import threshold")
            analyzer = SpacegroupAnalyzer(structure, symprec=cfg.SYMPREC, angle_tolerance=cfg.ANGLE_TOLERANCE)
            standard = analyzer.get_conventional_standard_structure(international_monoclinic=True)
            if len(standard) > 320:
                raise ValueError("standard cell exceeds 320 sites; outside current resource budget")
            standard.remove_oxidation_states()
            primitive = SpacegroupAnalyzer(standard, symprec=cfg.SYMPREC,
                                          angle_tolerance=cfg.ANGLE_TOLERANCE).get_primitive_standard_structure()
            features = extract_features(standard, cfg.SYMPREC, cfg.ANGLE_TOLERANCE)
            volume_change = standard.volume / len(standard) / (structure.volume / len(structure)) - 1
            if abs(volume_change) > 0.02:
                raise ValueError("standardization changed volume per atom by more than 2 percent")
            paths = {}
            for folder, s, symprec in [("cif_raw", structure, None), ("cif_standard", standard, cfg.SYMPREC)]:
                out = root / folder / (identifier + ".cif"); out.parent.mkdir(parents=True, exist_ok=True)
                text = str(CifWriter(s, symprec=symprec, angle_tolerance=cfg.ANGLE_TOLERANCE))
                out.write_text(text, encoding="utf-8"); paths[folder] = str(out)
            fpath = root / "features" / (identifier + ".json"); fpath.parent.mkdir(exist_ok=True)
            fpath.write_text(json.dumps(features, ensure_ascii=False), encoding="utf-8")
            provenance.update(symprec=cfg.SYMPREC, angle_tolerance=cfg.ANGLE_TOLERANCE,
                              standardization="pymatgen conventional standard, international monoclinic",
                              volume_per_atom_relative_change=volume_change,
                              neighbor_method=features["neighbor_method"],
                              symmetry_difference=doc.get("symmetry", {}).get("number") != features["space_group_number"])
            row = (identifier, standard.composition.reduced_formula, formula_key(standard.composition),
                   anonymous_formula_key(standard.composition),
                   "-".join(sorted(e.symbol for e in standard.composition.elements)),
                   len(standard.composition.elements), len(standard), len(primitive),
                   features["space_group_number"], doc.get("symmetry", {}).get("number"),
                   features["family_id"], None, provenance["source"],
                   hashlib.sha256(path.read_bytes()).hexdigest(), doc.get("energy_above_hull"),
                   int(doc["theoretical"]) if doc.get("theoretical") is not None else None,
                   paths["cif_raw"], paths["cif_standard"], json.dumps(primitive.as_dict()),
                   json.dumps(features), json.dumps(provenance), FEATURE_VERSION)
            return {"row": row}
    except Exception as exc:
        return {"rejected": (identifier, f"{type(exc).__name__}: {exc}", str(path))}


def import_folder(folder=None, root=None, kind="mp", workers=cfg.FEATURE_WORKERS, limit=None):
    root = Path(root or cfg.DATABASE_DIR); folder = Path(folder or root / "raw")
    db = connect(root)
    # Incremental import preserves indexed structures and their prototype labels.
    # A newer extractor is not permission to overwrite the stored feature cache.
    existing = {r[0] for r in db.execute("SELECT material_id FROM structures")}
    paths = sorted(folder.rglob("*.json" if kind == "mp" else "*.cif"))
    if kind == "mp":
        # Target phases first, so retrieval is available before bulk import finishes.
        targets = {"mp-aaaabpuo", "mp-aaabfewr", "mp-aaacrosd"}
        paths.sort(key=lambda p: (p.stem not in targets, p.name))
    pending = []
    seen = set(existing)
    for path in paths:
        identifier = (path.stem if kind == "mp" else
                      "local-" + hashlib.sha256(path.read_bytes()).hexdigest()[:20])
        if identifier not in seen:
            pending.append(path)
            seen.add(identifier)
    if limit:
        pending = pending[:limit]
    started = time.time(); rejected = 0
    if not pending:
        report = summarize(db, root); db.close()
        print("No new structures to index; stored features and prototype labels preserved.", flush=True)
        return report
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for n, result in enumerate(pool.map(import_one, ((str(p), str(root), kind) for p in pending), chunksize=4), 1):
            if "row" in result:
                db.execute("INSERT OR REPLACE INTO structures VALUES (" + ",".join("?" * 22) + ")", result["row"])
                db.execute("DELETE FROM rejected WHERE material_id=?", (result["row"][0],))
            else:
                rejected += 1
                db.execute("INSERT OR REPLACE INTO rejected VALUES (?,?,?)", result["rejected"])
            if n % 100 == 0 or n == len(pending):
                db.commit(); print(f"indexed {n}/{len(pending)}; rejected={rejected}; seconds={time.time()-started:.1f}", flush=True)
    db.commit(); report = summarize(db, root); db.close()
    return report


def summarize(db=None, root=None):
    root = Path(root or cfg.DATABASE_DIR); own = db is None; db = db or connect(root)
    rows = list(db.execute("SELECT material_id,family_id,prototype_id,space_group,mp_space_group,formula,primitive_nsites FROM structures"))
    families = defaultdict(list)
    for row in rows:
        families[row["family_id"]].append(row["material_id"])
    report = {"imported": len(rows), "rejected": db.execute("SELECT count(*) FROM rejected").fetchone()[0],
              "space_groups": len({r["space_group"] for r in rows}), "coarse_families": len(families),
              "refined_prototypes": len({r["prototype_id"] for r in rows if r["prototype_id"]}),
              "primitive_at_most_20": sum(r["primitive_nsites"] <= 20 for r in rows),
              "symmetry_different_from_mp": sum(r["mp_space_group"] is not None and r["space_group"] != r["mp_space_group"] for r in rows),
              "family_definition": "anonymous Wyckoff orbit signature + SG; coarse family, not proven topological identity",
              "prototype_definition": "within coarse family, anonymous StructureMatcher (ltol=.15, stol=.25, angle_tol=5, scale=True)",
              "feature_version": FEATURE_VERSION,
              "stored_feature_versions": {r["version"]: r["n"] for r in db.execute(
                  "SELECT version,count(*) AS n FROM structures GROUP BY version")}}
    (root / "summary.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    (root / "families.json").write_text(json.dumps(dict(families), indent=2))
    if own:
        db.close()
    return report


def retrieve(formula=None, space_group=None, root=None, anonymous=False, limit=100):
    db = connect(root); clauses, args = [], []
    if formula:
        clauses.append("anonymous_formula=?" if anonymous else "formula_key=?")
        args.append(anonymous_formula_key(formula) if anonymous else formula_key(formula))
    if space_group:
        clauses.append("space_group=?"); args.append(int(space_group))
    query = "SELECT * FROM structures" + (" WHERE " + " AND ".join(clauses) if clauses else "")
    query += " ORDER BY coalesce(energy_above_hull,999),material_id LIMIT ?"; args.append(limit)
    result = [dict(r) for r in db.execute(query, args)]; db.close()
    return result


def refine_prototypes(root=None):
    from pymatgen.analysis.structure_matcher import StructureMatcher
    root = Path(root or cfg.DATABASE_DIR); db = connect(root)
    matcher = StructureMatcher(ltol=.15, stol=.25, angle_tol=5, primitive_cell=True, scale=True)
    rows = list(db.execute("SELECT material_id,family_id,primitive_json FROM structures ORDER BY family_id,material_id"))
    reps = defaultdict(list); total = 0
    for n, row in enumerate(rows, 1):
        s = Structure.from_dict(json.loads(row["primitive_json"])); family = row["family_id"]
        prototype = None
        for pid, reference in reps[family]:
            if matcher.fit_anonymous(s, reference):
                prototype = pid; break
        if prototype is None:
            prototype = f"{family}-{len(reps[family])+1:03d}"; reps[family].append((prototype, s)); total += 1
        db.execute("UPDATE structures SET prototype_id=? WHERE material_id=?", (prototype, row["material_id"]))
        if n % 200 == 0:
            db.commit(); print(f"prototype classification {n}/{len(rows)}; prototypes={total}", flush=True)
    db.commit(); result = summarize(db, root); db.close(); return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__); sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("import-mp"); p.add_argument("--workers", type=int, default=cfg.FEATURE_WORKERS); p.add_argument("--limit", type=int)
    p = sub.add_parser("import-cif"); p.add_argument("folder", type=Path); p.add_argument("--workers", type=int, default=cfg.FEATURE_WORKERS)
    sub.add_parser("summary"); sub.add_parser("classify")
    p = sub.add_parser("search"); p.add_argument("--formula"); p.add_argument("--space-group", type=int)
    args = parser.parse_args()
    if args.command == "import-mp":
        result = import_folder(workers=args.workers, limit=args.limit)
    elif args.command == "import-cif":
        result = import_folder(args.folder, kind="cif", workers=args.workers)
    elif args.command == "classify":
        result = refine_prototypes()
    elif args.command == "search":
        result = [{k: r[k] for k in ["material_id", "formula", "space_group", "family_id", "prototype_id", "standard_cif"]}
                  for r in retrieve(args.formula, args.space_group)]
    else:
        result = summarize()
    print(json.dumps(result, ensure_ascii=False, indent=2))
