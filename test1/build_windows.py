#!/usr/bin/env python3
"""Build a private-runtime Windows x64 installer and portable archive on Linux.

Runtime input: official Python 3.13.5 x64 MSI components extracted together,
with the Windows wheels installed under Lib/site-packages. Tool inputs: MinGW
GCC and NSIS with amd64-unicode stubs. Nothing is installed into the host OS.
"""
import argparse
from datetime import datetime, timezone
from email.parser import Parser
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import zipfile

from build_beta import LAZY_MODULES, module_closure
from windows_runtime_profile import EXCLUDED_DISTRIBUTIONS, prune_runtime
from windows_package_layout import compact_python_packages, read_manifest, write_manifest, INDEX_NAME

ROOT = Path(__file__).resolve().parent
ASSETS = ROOT / 'windows_assets'
VERSION = 'V1.0'
FILE_VERSION = '1.0.0.0'
PYTHON_API_VERSION = '1.0.0'
APP_NAME = 'CIF晶体结构建模软件'
NAME = f'CIFBuilder-{VERSION}-Windows-x64'


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def dependencies(runtime, wheels=None, prior_manifest=None):
    """Record exact installed versions and original distributable hashes."""
    wheel_records = {}
    if prior_manifest:
        parent = read_manifest(prior_manifest)
        for row in parent['dependencies']:
            key = re.sub(r'[-_.]+', '-', row['name']).lower()
            wheel_records[(key, row['version'])] = row
        # Establish that the reused binaries still match the verified release.
        for rel, expected in parent['files'].items():
            if rel.startswith('runtime/'):
                path = runtime / rel[len('runtime/'):]
                if not path.is_file() or sha256(path) != expected:
                    raise ValueError(f'Parent runtime integrity mismatch: {rel}')
    wheel_paths = sorted(wheels.glob('*.whl')) if wheels else []
    wheel_paths += sorted((runtime / 'Lib/ensurepip/_bundled').glob('*.whl'))
    for path in wheel_paths:
        with zipfile.ZipFile(path) as archive:
            metadata = next(n for n in archive.namelist() if n.endswith('.dist-info/METADATA'))
            fields = Parser().parsestr(archive.read(metadata).decode('utf-8'))
        key = re.sub(r'[-_.]+', '-', fields['Name']).lower()
        wheel_records[(key, fields['Version'])] = {'name': fields['Name'], 'version': fields['Version'],
                              'wheel': path.name, 'sha256': sha256(path)}
    installed = []
    for directory in sorted((runtime / 'Lib/site-packages').glob('*.dist-info')):
        fields = Parser().parsestr((directory / 'METADATA').read_text(encoding='utf-8'))
        key = re.sub(r'[-_.]+', '-', fields['Name']).lower()
        original = wheel_records.get((key, fields['Version']))
        if not original:
            raise ValueError(f'Original wheel missing/version mismatch: {fields["Name"]}')
        installed.append({**original, 'license': fields.get('License-Expression') or fields.get('License', ''),
                          'metadata': f'runtime/Lib/site-packages/{directory.name}/METADATA'})
    return sorted(installed, key=lambda d: d['name'].lower())


def build(args):
    runtime = args.runtime_dir.expanduser().resolve()
    wheels = args.wheels_dir.expanduser().resolve() if args.wheels_dir else None
    destination = args.output_dir.expanduser().resolve()
    required = ['python.exe', 'pythonw.exe', 'python313.dll', 'vcruntime140.dll',
                'Lib/os.py', 'DLLs/_tkinter.pyd', 'tcl/tcl8.6/init.tcl']
    for name in required:
        if not (runtime / name).is_file():
            raise FileNotFoundError(runtime / name)
    for path in [p for p in [args.gcc, args.launcher_exe, args.makensis, args.python_provenance] if p]:
        if not path.is_file():
            raise FileNotFoundError(path)
    installed = dependencies(runtime, wheels, args.dependency_manifest)
    destination.mkdir(parents=True, exist_ok=True)
    package = destination / NAME
    installer = destination / f'{NAME}-Setup.exe'
    portable = destination / f'{NAME}-Portable.zip'
    if any(p.exists() for p in [package, installer, portable]):
        raise FileExistsError(f'Use a new output directory; release already exists: {destination}')
    package.mkdir()
    app = package / 'app'
    app.mkdir()
    print('Copying private Windows runtime...', flush=True)
    shutil.copytree(runtime, package / 'runtime', ignore=shutil.ignore_patterns(
        '__pycache__', '*.pyc', '*.pyo', 'direct_url.json'))
    print('Applying compact desktop runtime profile...', flush=True)
    optimization, removed = prune_runtime(package / 'runtime')
    print('Consolidating allowlisted pure Python modules...', flush=True)
    python_archive, archived_files = compact_python_packages(package / 'runtime')
    optimization['python_archive'] = python_archive
    (destination / 'PYTHON_ARCHIVE_CONTENTS.json').write_text(
        json.dumps(archived_files, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    installed = [d for d in installed if re.sub(r'[-_.]+', '-', d['name']).lower() not in EXCLUDED_DISTRIBUTIONS]
    (destination / 'RUNTIME_REMOVALS.json').write_text(json.dumps(removed, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    (package / 'SIZE_OPTIMIZATION.json').write_text(json.dumps(optimization, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    modules = sorted(set(module_closure(['run_cif', 'structure_database', 'compare_structures',
                                         'audit_cif_facts']) + LAZY_MODULES))
    source_hashes = {}
    for module in modules:
        source = ROOT / f'{module}.py'
        shutil.copy2(source, app / source.name)
        source_hashes[source.name] = sha256(source)
    shutil.copytree(ROOT / 'cif_modeler', app / 'cif_modeler',
                    ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '*.pyo'))
    for source in sorted((ROOT / 'cif_modeler').rglob('*.py')):
        source_hashes[source.relative_to(ROOT).as_posix()] = sha256(source)
    for filename in ['windows_launcher.pyw', 'windows_selftest.py']:
        shutil.copy2(ASSETS / filename, app / filename)
        source_hashes[filename] = sha256(ASSETS / filename)
    shutil.copy2(ROOT / 'release_assets/smoke_test.py', app / 'smoke_test.py')
    shutil.copytree(ROOT / 'release_assets/examples', app / 'examples')
    model = ROOT / 'models/text_reader/field_reader.joblib'
    (app / 'models/text_reader').mkdir(parents=True)
    shutil.copy2(model, app / 'models/text_reader/field_reader.joblib')
    (app / 'VERSION').write_text(VERSION + '\n', encoding='utf-8')
    legacy = app / 'run_cif_file.py'
    text = legacy.read_text(encoding='utf-8')
    text = re.sub(r'^DESCRIPTION_FILE\s*=.*$', 'DESCRIPTION_FILE = "examples/NaCl.txt"', text, flags=re.M)
    text = re.sub(r'^USE_MATTERGEN\s*=.*$', 'USE_MATTERGEN = False', text, flags=re.M)
    legacy.write_text(text, encoding='utf-8')
    (package / '使用说明.txt').write_text((ASSETS / '使用说明.txt').read_text(encoding='utf-8'), encoding='utf-8-sig')
    for name in ['FACTS_WORKFLOW.md', 'PYTHON_LIBRARY.md', 'requirements-viewer.txt']:
        shutil.copy2(ROOT / name, app / name)
    for name in ['版本说明.md', '软著准备说明.md']:
        shutil.copy2(ASSETS / name, package / name)
    lock = ''.join(f'{d["name"]}=={d["version"]} --hash=sha256:{d["sha256"]}\n' for d in installed)
    (app / 'requirements-windows-lock.txt').write_text(lock, encoding='utf-8')
    notices = ['CIF Builder bundled software notices', '',
               'Python 3.13.5: python.org official Windows x64 installer components.',
               'Python license: runtime/LICENSE.txt. Tcl/Tk license: runtime/tcl/*/license.terms.',
               'Microsoft VC runtime DLLs are included in the official Python components.',
               'Dependency license texts and metadata are retained in runtime/Lib/site-packages.',
               'Exact Windows wheel versions and hashes: app/requirements-windows-lock.txt.', '']
    notices.extend(f'{d["name"]} {d["version"]}\n  License metadata: {d["metadata"]}' for d in installed)
    (package / 'THIRD_PARTY_NOTICES.txt').write_text('\n'.join(notices) + '\n', encoding='utf-8')

    if args.launcher_exe:
        print('Reusing verified, unchanged Unicode GUI launcher...', flush=True)
        if not args.dependency_manifest:
            raise ValueError('--launcher-exe requires --dependency-manifest for integrity verification')
        parent = read_manifest(args.dependency_manifest)
        if sha256(args.launcher_exe) != parent['files']['CIFBuilder.exe']:
            raise ValueError('Launcher does not match parent manifest')
        shutil.copy2(args.launcher_exe, package / 'CIFBuilder.exe')
    else:
        print('Compiling Unicode GUI launcher...', flush=True)
        subprocess.run([str(args.gcc.resolve()), '-municode', '-mwindows', '-O2', '-s', '-static',
                        '-o', str(package / 'CIFBuilder.exe'), str(ASSETS / 'launcher.c')], check=True)
    manifest = {'name': NAME, 'version': VERSION, 'architecture': 'Windows x86-64',
                'built_at_utc': datetime.now(timezone.utc).isoformat(),
                'entrypoint': 'CIFBuilder.exe', 'offline': True, 'admin_required': False,
                'python_provenance': json.loads(args.python_provenance.read_text(encoding='utf-8')),
                'dependencies': installed, 'modules': modules, 'source_module_sha256': source_hashes,
                'includes_small_text_classifier': True,
                'includes_crystal_toolkit_viewer': True,
                'includes_facts_audit': True,
                'python_api_version': PYTHON_API_VERSION,
                'runtime_profile': optimization,
                'parent_manifest_sha256': sha256(args.dependency_manifest) if args.dependency_manifest else None,
                'data_locations': {'outputs': 'Windows Documents/CIFBuilder/outputs',
                                   'reference_database': '%LOCALAPPDATA%/CifBuilder/database',
                                   'logs': '%LOCALAPPDATA%/CifBuilder/logs'},
                'excluded': ['MP credentials', 'local reference database', 'MatterGen/MatterSim weights',
                             'Linux runtimes', 'vendor', 'historic outputs', 'training corpus'],
                'package_only_adjustments': {'run_cif_file.py': ['relative example path', 'MatterGen disabled']},
                'files': {p.relative_to(package).as_posix(): sha256(p)
                          for p in sorted(package.rglob('*')) if p.is_file()}}
    write_manifest(package, manifest)
    result = {'package': str(package), 'module_count': len(modules), 'dependency_count': len(installed),
              'package_size_bytes': sum(p.stat().st_size for p in package.rglob('*') if p.is_file()),
              'package_files': sum(p.is_file() for p in package.rglob('*')), 'runtime_profile': optimization}
    if args.stage_only:
        (destination / 'BUILD_RESULT.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return result
    return archive_release(destination, args.makensis)


def archive_release(destination, makensis):
    """Archive a previously staged and validated release, without recopying it."""
    destination = Path(destination).resolve()
    package = destination / NAME
    installer = destination / f'{NAME}-Setup.exe'
    portable = destination / f'{NAME}-Portable.zip'
    result = json.loads((destination / 'BUILD_RESULT.json').read_text()) if (destination / 'BUILD_RESULT.json').exists() else {}
    manifest = read_manifest(package / 'BUILD_MANIFEST.json')
    for rel, expected in manifest['files'].items():
        if sha256(package / rel) != expected:
            raise ValueError(f'Changed staged file: {rel}')
    expected_files = set(manifest['files']) | {'BUILD_MANIFEST.json', INDEX_NAME, 'SHA256SUMS'}
    actual_files = {p.relative_to(package).as_posix() for p in package.rglob('*') if p.is_file()}
    if actual_files != expected_files:
        raise ValueError(f'Unexpected staged files: {sorted(actual_files - expected_files)[:20]}; '
                         f'missing files: {sorted(expected_files - actual_files)[:20]}')
    if installer.exists() or portable.exists():
        raise FileExistsError('Release archives already exist')
    print('Compressing Windows installer...', flush=True)
    subprocess.run([str(Path(makensis).resolve()), '-V2', f'-DAPP_VERSION={VERSION}',
                    f'-DAPP_NAME={APP_NAME}', f'-DFILE_VERSION={FILE_VERSION}', f'-DPAYLOAD={package}',
                    f'-DINSTALLER={installer}', str(ASSETS / 'installer.nsi')], check=True)
    print('Compressing portable archive...', flush=True)
    with zipfile.ZipFile(portable, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path in sorted(package.rglob('*')):
            if path.is_file():
                archive.write(path, path.relative_to(destination).as_posix())
    result.update(package=str(package), module_count=len(manifest['modules']), dependency_count=len(manifest['dependencies']),
                  package_size_bytes=sum(p.stat().st_size for p in package.rglob('*') if p.is_file()),
                  package_files=sum(p.is_file() for p in package.rglob('*')), runtime_profile=manifest['runtime_profile'])
    for name, path in [('installer', installer), ('portable', portable)]:
        digest = sha256(path)
        path.with_name(path.name + '.sha256').write_text(f'{digest}  {path.name}\n', encoding='utf-8')
        result[name] = {'path': str(path), 'size_bytes': path.stat().st_size, 'sha256': digest}
    (destination / 'BUILD_RESULT.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime-dir', type=Path, required=True)
    parser.add_argument('--wheels-dir', type=Path)
    parser.add_argument('--dependency-manifest', type=Path, help='Reuse and verify exact dependencies from an existing release')
    parser.add_argument('--python-provenance', type=Path, required=True)
    launcher = parser.add_mutually_exclusive_group(required=True)
    launcher.add_argument('--gcc', type=Path)
    launcher.add_argument('--launcher-exe', type=Path, help='Reuse an unchanged launcher verified against the parent manifest')
    parser.add_argument('--makensis', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--stage-only', action='store_true', help='Stage for runtime verification before archive_release()')
    args = parser.parse_args()
    if not args.wheels_dir and not args.dependency_manifest:
        parser.error('Specify --wheels-dir or --dependency-manifest')
    build(args)


if __name__ == '__main__':
    main()
