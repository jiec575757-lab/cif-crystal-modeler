#!/usr/bin/env python3
"""Run isolated MP text benchmarks concurrently with a hard batch deadline.

Reference CIFs are read by assessment/comparison workers. Generation receives
only the parsed prose request and an index excluding all target compositions.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import importlib.metadata
import multiprocessing as mp
from pathlib import Path
import time

import benchmark_mp_text_generation as benchmark
from generation_runtime import GenerationJob


def assess(case, dataset):
    try:
        row = benchmark._assess_case(case, dataset)
        row.update(preflight_status='ok', output_written=False, comparison=None,
                   generation_attempted=False, generation_status='not_started')
        row['core_source_quality'] = benchmark._core_source_quality(row)
        return row
    except Exception as exc:
        return {'material_id': case['material_id'], 'formula': case.get('formula'),
                'partition': case.get('partition'), 'preflight_status': 'error',
                'error': f'{type(exc).__name__}: {exc}', 'generation_attempted': False,
                'generation_status': 'preflight_error', 'output_written': False,
                'comparison': None}


def collect_report(row, folder):
    path = folder / 'report.json'
    if path.is_file():
        report = json.loads(path.read_text(encoding='utf-8'))
        keys = ('status', 'accepted_model_found', 'selected_source', 'selected',
                'actual_space_group', 'seconds', 'unknown_fields', 'unmet_constraints',
                'selected_reference', 'stages', 'output_written_this_run')
        row['generation_report'] = {key: report.get(key) for key in keys}
        row['generation_report']['candidate_material_ids'] = [
            c.get('material_id') or c.get('reference_material_id')
            for c in report.get('candidates', [])]
        row['generation_report']['candidate_sources'] = [
            c.get('source') for c in report.get('candidates', [])]
    row['output_written'] = (folder / 'model.cif').is_file()


def reconstruction_summary(rows, partition, database_report):
    summary = benchmark._summarize(rows, partition, database_report)
    quality = [r for r in rows if r.get('source_quality', {}).get('high_quality')]
    equivalent = [r for r in quality
                  if (r.get('comparison') or {}).get('strict_high_quality_pass')
                  and (r.get('comparison') or {}).get('structure_matcher_equivalent')]
    geometric = [r for r in quality
                 if (r.get('comparison') or {}).get('high_quality_constraint_pass')
                 and (r.get('comparison') or {}).get('structure_matcher_equivalent')]
    summary.update(
        geometric_structure_reconstruction_passes=len(geometric),
        geometric_structure_reconstruction_rate=len(geometric)/len(quality) if quality else None,
        geometric_structure_reconstruction_target_reached=bool(quality and len(geometric)/len(quality)>=.70),
        geometric_structure_reconstruction_scope='All five supported structural constraint categories plus scaled StructureMatcher equivalence. Preliminary status and missing length scale remain reported separately; no stability claim.',
        strict_structure_reconstruction_passes=len(equivalent),
        strict_structure_reconstruction_rate=len(equivalent)/len(quality) if quality else None,
        strict_structure_reconstruction_target_reached=bool(quality and len(equivalent)/len(quality)>=.70),
        strict_pass_rate_all_requested=summary['high_quality_joint_passes']/len(rows) if rows else None,
        generation_timeouts=sum(r.get('generation_outcome', {}).get('reason') in
                                ('timeout', 'batch_deadline') for r in rows),
        not_run_batch_deadline=sum(r.get('generation_status')=='not_run_batch_deadline' for r in rows),
    )
    return summary


def run(args):
    if args.workers < 1 or args.timeout_seconds <= 0 or not 0 < args.wall_seconds <= 900:
        raise ValueError('Use positive workers/timeouts and a batch wall limit of at most 900 seconds.')
    if not 0 < args.search_seconds < args.timeout_seconds:
        raise ValueError('Search budget must be positive and shorter than the complete job timeout.')
    started = time.monotonic()
    deadline = started + args.wall_seconds
    dataset, output = args.dataset.resolve(), args.output.resolve()
    manifest_path = dataset / 'manifest.json'
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    cases = [c for c in manifest['cases'] if c['partition'] == args.partition]
    if args.case_id:
        cases = [c for c in cases if c['material_id'] in args.case_id]
    if args.limit:
        cases = cases[:args.limit]
    if not cases:
        raise ValueError('No selected cases.')
    if (output / 'run_metadata.json').exists():
        raise FileExistsError('Use a new output directory for each frozen-code run.')
    output.mkdir(parents=True, exist_ok=True)
    masked = output / 'masked_library'
    database_report = benchmark.mask_reference_database(
        args.source_database.resolve(), masked/'structures.sqlite', manifest['cases'],
        benchmark._sha256(manifest_path))
    if database_report['remaining_target_ids'] or database_report['remaining_target_formulas']:
        raise RuntimeError('Target exclusion failed.')
    hashes = benchmark._code_hashes()
    hashes[Path(__file__).name] = benchmark._sha256(Path(__file__))
    metadata = {
        'created_utc': datetime.now(timezone.utc).isoformat(),
        'dataset': str(dataset), 'dataset_manifest_sha256': benchmark._sha256(manifest_path),
        'partition': args.partition, 'case_ids':[c['material_id'] for c in cases],
        'source_code_sha256': hashes, 'timeout_seconds': args.timeout_seconds,
        'batch_wall_seconds': args.wall_seconds, 'workers': args.workers,
        'search': not args.no_search, 'mattergen': False, 'export_visuals': False,
        'search_time_budget_seconds': args.search_seconds,
        'runtime_versions': {name:importlib.metadata.version(name)
                             for name in ('numpy','pymatgen','spglib','pyxtal','scipy')},
        'target_coordinates_or_lattice_supplied_to_generator': False,
        'quality_gate': 'unchanged strict benchmark core-quality gate; omitted categories remain unverified',
        'timeout_scope': 'per generation job; entire assessment/generation/comparison batch also bounded',
        'structure_matcher': {'ltol':.2,'stol':.3,'angle_tol':5,'primitive_cell':True,
                              'scale':True,'attempt_supercell':True},
    }
    benchmark._write_json(output/'run_metadata.json', metadata)
    pool = mp.get_context('spawn').Pool(args.workers)
    rows, active, comparing = {}, {}, {}

    def save(row):
        benchmark._write_json(output/'cases'/row['material_id']/'benchmark.json', row)

    try:
        pending = {c['material_id']:pool.apply_async(assess, (c,dataset)) for c in cases}
        # No target object enters GenerationJob; only the parsed request does.
        while pending and time.monotonic() < deadline:
            for mid, future in list(pending.items()):
                if future.ready():
                    row = future.get()
                    rows[mid] = row
                    save(row)
                    del pending[mid]
                    print(f'preflight [{len(rows)}/{len(cases)}] {mid}: '
                          f"quality={row.get('source_quality',{}).get('high_quality',False)}", flush=True)
            if pending:
                time.sleep(.15)
        queue = []
        for case in cases:
            mid = case['material_id']
            if mid not in rows:
                rows[mid] = {'material_id':mid,'formula':case['formula'],'partition':case['partition'],
                             'preflight_status':'batch_deadline','generation_attempted':False,
                             'generation_status':'not_run_batch_deadline','output_written':False}
            row = rows[mid]
            if row.get('source_quality',{}).get('high_quality'):
                queue.append(mid)
            elif row.get('preflight_status') == 'ok':
                row['generation_status'] = 'skipped_low_source_quality'
            save(row)
        while (queue or active or comparing) and time.monotonic() < deadline:
            while queue and len(active) < args.workers and time.monotonic() < deadline-2:
                mid = queue.pop(0)
                row = rows[mid]
                folder = output/'cases'/mid
                seed = int(hashlib.sha256(mid.encode()).hexdigest()[:8],16)
                row.update(generation_attempted=True, generation_status='running')
                active[mid] = GenerationJob(row['request'], folder,
                    timeout_seconds=min(args.timeout_seconds,max(.1,deadline-time.monotonic()-1)),
                    database_root=masked, search=not args.no_search, use_mattergen=False,
                    seed=seed, export_visuals=False, search_time_budget_seconds=args.search_seconds)
                save(row)
            for mid, job in list(active.items()):
                job.poll()
                if job.timeout_due():
                    job.cancel('timeout',timeout=True)
                if not job.finished:
                    continue
                row = rows[mid]
                row.update(generation_status=job.outcome.get('status'), generation_outcome=job.outcome)
                collect_report(row,output/'cases'/mid)
                del active[mid]
                if row['output_written']:
                    comparing[mid] = pool.apply_async(benchmark._compare_generated,
                        (row,output/'cases'/mid/'model.cif'))
                else:
                    save(row)
                    print(f"generation {mid}: {row['generation_status']}",flush=True)
            for mid, future in list(comparing.items()):
                if not future.ready():
                    continue
                row = rows[mid]
                try:
                    row['comparison'] = future.get()
                    leaked = mid in json.dumps(row.get('generation_report',{}))
                    row['target_material_id_leaked_into_candidates'] = leaked
                    if leaked:
                        for k in ('strict_high_quality_pass','high_quality_constraint_pass',
                                  'core_constraint_pass','core_admitted_pass'):
                            row['comparison'][k] = False
                except Exception as exc:
                    row['comparison_error'] = f'{type(exc).__name__}: {exc}'
                save(row)
                del comparing[mid]
                c = row.get('comparison') or {}
                print(f"comparison {mid}: generation={row['generation_status']} "
                      f"constraints={c.get('strict_high_quality_pass',False)} "
                      f"structure_match={c.get('structure_matcher_equivalent',False)}",flush=True)
            if queue or active or comparing:
                time.sleep(.15)
    finally:
        for mid, job in active.items():
            outcome = job.cancel('batch_deadline',timeout=True)
            rows[mid].update(generation_status='cancelled',generation_outcome=outcome)
            collect_report(rows[mid],output/'cases'/mid)
            save(rows[mid])
        pool.terminate()
        pool.join()
    for row in rows.values():
        if row.get('generation_status') == 'not_started':
            row['generation_status'] = 'not_run_batch_deadline'
        if row['material_id'] in comparing:
            row['comparison_error'] = 'batch_deadline'
        save(row)
    ordered = [rows[c['material_id']] for c in cases]
    summary = reconstruction_summary(ordered,args.partition,database_report)
    summary.update(elapsed_seconds=round(time.monotonic()-started,3),
                   wall_budget_seconds=args.wall_seconds,
                   generated_at_utc=datetime.now(timezone.utc).isoformat())
    benchmark._write_json(output/'summary.json',summary)
    benchmark._write_json(output/'results.json',{'summary':summary,'rows':ordered})
    print(json.dumps({k:v for k,v in summary.items() if k!='database_exclusion'},
                     ensure_ascii=False,indent=2),flush=True)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset',type=Path,required=True)
    parser.add_argument('--source-database',type=Path,default=benchmark.ROOT/'database'/'structures.sqlite')
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--partition',choices=('development','blind'),required=True)
    parser.add_argument('--case-id',nargs='+')
    parser.add_argument('--limit',type=int)
    parser.add_argument('--workers',type=int,default=4)
    parser.add_argument('--timeout-seconds',type=float,default=60.)
    parser.add_argument('--wall-seconds',type=float,default=900.)
    parser.add_argument('--search-seconds',type=float,default=25.,
                        help='Soft PyXtal search budget; keep best evaluated candidates for normal validation/export.')
    parser.add_argument('--no-search',action='store_true')
    run(parser.parse_args())


if __name__=='__main__':
    main()
