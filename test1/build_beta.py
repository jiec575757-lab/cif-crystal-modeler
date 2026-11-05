#!/usr/bin/env python3
"""Build an allowlisted source release; no credentials or reference DB copied."""
import argparse
import ast
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import zipfile

ROOT = Path(__file__).resolve().parent
VERSION = '0.1.0-beta.1'
NAME = f'cif_builder-{VERSION}'
# Function-local imports are invisible to module_closure(); distribute these
# optional adapters together with the source entry point that can call them.
LAZY_MODULES = ['mattergen_runtime', 'mattersim_runtime', 'lapidary_full',
                'lapidary_refiner', 'experimental_ranking', 'robocrys_adapter',
                'chemeleon_backend', 'llm_converter']


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def module_closure(entrypoints):
    seen = set()
    todo = list(entrypoints)
    while todo:
        module = todo.pop()
        if module in seen:
            continue
        seen.add(module)
        tree = ast.parse((ROOT / f'{module}.py').read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name.split('.')[0] for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module.split('.')[0]]
            todo.extend(name for name in names if (ROOT / f'{name}.py').is_file())
    return sorted(seen)


def build(destination, evidence=None, include_reader=True):
    destination = destination.expanduser().resolve()
    destination.mkdir(parents=True, exist_ok=True)
    package = destination / NAME
    archive = destination / f'{NAME}.zip'
    # Rebuilding a named release is explicit; never overwrite existing packages.
    if package.exists() or archive.exists():
        raise FileExistsError(f'已存在发布结果，请使用新的 --output-dir: {destination}')
    package.mkdir()
    source_hashes = {}
    modules = module_closure(['run_cif', 'structure_database', 'compare_structures'])
    for module in modules + [name for name in LAZY_MODULES if name not in modules]:
        source = ROOT / f'{module}.py'
        shutil.copy2(source, package / source.name)
        source_hashes[source.name] = sha256(source)
    shutil.copytree(ROOT / 'release_assets', package, dirs_exist_ok=True)
    (package / 'VERSION').write_text(VERSION + '\n', encoding='utf-8')
    (package / 'tests').mkdir()
    shutil.copy2(ROOT / 'tests/test_semantic_qualifiers.py', package / 'tests/test_semantic_qualifiers.py')
    if include_reader:
        source = ROOT / 'models/text_reader/field_reader.joblib'
        if source.is_file():
            target = package / 'models/text_reader/field_reader.joblib'
            target.parent.mkdir(parents=True)
            shutil.copy2(source, target)
        else:
            include_reader = False
    legacy = package / 'run_cif_file.py'
    original = legacy.read_text(encoding='utf-8')
    original = original.replace('DESCRIPTION_FILE = "/home/zcy/Documents/ChatGPT/cif生成/txt/CuCl"',
                                'DESCRIPTION_FILE = "examples/NaCl.txt"')
    original = original.replace('USE_MATTERGEN = True', 'USE_MATTERGEN = False')
    legacy.write_text(original, encoding='utf-8')
    if evidence:
        shutil.copy2(evidence, package / 'VALIDATION_SUMMARY.json')
    for script in ['install.sh', 'launch.sh']:
        (package / script).chmod(0o755)
    files = sorted(p for p in package.rglob('*') if p.is_file())
    manifest = {'name': NAME, 'version': VERSION,
                'built_at_utc': datetime.now(timezone.utc).isoformat(),
                'distribution': 'Python source beta, Linux tested',
                'entrypoint': 'run_cif.py', 'modules': modules,
                'source_module_sha256': source_hashes,
                'package_only_adjustments': {'run_cif_file.py':
                    ['relative NaCl example path', 'MatterGen default disabled']},
                'includes_small_text_classifier': include_reader,
                'excluded': ['MP credentials', 'local reference database', 'MatterGen/MatterSim weights',
                             'isolated runtimes', 'vendor', 'historic outputs', 'training corpus'],
                'files': {str(p.relative_to(package)): sha256(p) for p in files}}
    (package / 'BUILD_MANIFEST.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    files = sorted(p for p in package.rglob('*') if p.is_file())
    sums = ''.join(f'{sha256(p)}  {p.relative_to(package).as_posix()}\n' for p in files)
    (package / 'SHA256SUMS').write_text(sums, encoding='utf-8')
    with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_DEFLATED) as handle:
        for path in sorted(p for p in package.rglob('*') if p.is_file()):
            handle.write(path, path.relative_to(destination).as_posix())
    (destination / f'{archive.name}.sha256').write_text(f'{sha256(archive)}  {archive.name}\n', encoding='utf-8')
    print(json.dumps({'package': str(package), 'archive': str(archive),
                      'size_bytes': archive.stat().st_size, 'sha256': sha256(archive),
                      'module_count': len(modules)}, ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--evidence', type=Path, help='已完成验证的摘要JSON，随包附带')
    parser.add_argument('--without-reader-model', action='store_true')
    args = parser.parse_args()
    build(args.output_dir, args.evidence, not args.without_reader_model)


if __name__ == '__main__':
    main()
