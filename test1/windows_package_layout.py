"""Compact release bookkeeping and zipimport layout for pure Python modules.

Only allowlisted code trees enter the archive. Native extensions, package data,
distribution metadata and licenses remain at their original filesystem paths.
"""
import gzip
import hashlib
import json
from pathlib import Path
import zipfile


INDEX_NAME = 'BUILD_FILES.json.gz'
ARCHIVE_NAME = 'cif_python_modules.zip'
PYTHON_PACKAGES = ('plotly/graph_objs', 'plotly/validators')


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_manifest(path):
    """Read beta.6 and earlier manifests as well as the compact beta.7 format."""
    path = Path(path)
    manifest = json.loads(path.read_text(encoding='utf-8'))
    if 'files' not in manifest:
        index = manifest['file_index']
        if index['path'] != INDEX_NAME or index['format'] != 'gzip-json-sha256-v1':
            raise ValueError('Unsupported release file index')
        packed = path.parent / index['path']
        if digest(packed) != index['sha256']:
            raise ValueError('Release file index integrity mismatch')
        manifest['files'] = json.loads(gzip.decompress(packed.read_bytes()).decode('utf-8'))
        if len(manifest['files']) != index['count']:
            raise ValueError('Release file index count mismatch')
    for relative in manifest['files']:
        parts = relative.replace('\\', '/').split('/')
        if relative.startswith(('/', '\\')) or ':' in relative or '..' in parts:
            raise ValueError('Unsafe release file path')
    return manifest


def write_manifest(package, manifest):
    """One complete compressed file index; short readable build metadata."""
    package = Path(package)
    metadata = dict(manifest)
    files = metadata.pop('files')
    raw = json.dumps(files, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    packed = package / INDEX_NAME
    packed.write_bytes(gzip.compress(raw, compresslevel=9, mtime=0))
    metadata['file_index'] = {'path': INDEX_NAME, 'format': 'gzip-json-sha256-v1',
                              'sha256': digest(packed), 'count': len(files)}
    (package / 'BUILD_MANIFEST.json').write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    # The full index is not duplicated in a second large text listing.
    (package / 'SHA256SUMS').write_text(''.join(
        f'{digest(package / name)}  {name}\n' for name in ('BUILD_MANIFEST.json', INDEX_NAME)), encoding='utf-8')


def compact_python_packages(runtime):
    """Use standard zipimport, without extraction or global import hooks.

    Each real package's unchanged initializer gains only an extra __path__.
    Its submodules then load lazily from the archive. Paths are derived from
    __file__, so isolated Python and multiprocessing spawn work after moving or
    installing the package. Original code hashes remain in the external audit.
    """
    site = Path(runtime) / 'Lib/site-packages'
    archive_path = site / ARCHIVE_NAME
    audit_path = site / 'CIF_PYTHON_ARCHIVES.json'
    if archive_path.exists():
        summary = json.loads(audit_path.read_text(encoding='utf-8'))
        if summary['sha256'] != digest(archive_path):
            raise ValueError('Existing Python archive integrity mismatch')
        return summary, []
    trees = []
    for relative in PYTHON_PACKAGES:
        tree = site / relative
        files = sorted(p for p in tree.rglob('*') if p.is_file())
        if not (tree / '__init__.py').is_file() or any(p.suffix != '.py' for p in files):
            raise ValueError(f'Only complete pure Python code trees can be archived: {tree}')
        trees.append((relative, tree, files))
    records, initializers = [], []
    with zipfile.ZipFile(archive_path, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for relative, tree, files in trees:
            for source in files:
                # Keep root package initialization and any __file__ references
                # at the original path. All nested packages remain ordinary.
                if source == tree / '__init__.py':
                    continue
                name = source.relative_to(site).as_posix()
                data = source.read_bytes()
                info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                archive.writestr(info, data, compresslevel=6)
                records.append({'path': name, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()})
    for relative, tree, files in trees:
        initializer = tree / '__init__.py'
        original = initializer.read_bytes()
        # These allowlisted initializers have no __future__ imports/docstring.
        # Fail on dependency changes rather than generating invalid syntax.
        if b'from __future__' in original:
            raise ValueError(f'Initializer requires a different bootstrap: {relative}')
        prefix = ("# CIF Builder: submodules load from the bundled Python archive.\n"
                  "import os as _cif_os\n"
                  "__path__.append(_cif_os.path.join(_cif_os.path.dirname(_cif_os.path.dirname(\n"
                  "    _cif_os.path.dirname(__file__))), '" + ARCHIVE_NAME + "', '" +
                  relative.split('/')[0] + "', '" + relative.split('/')[1] + "'))\n"
                  "del _cif_os\n").encode('utf-8')
        initializer.write_bytes(prefix + original)
        initializers.append({'path': initializer.relative_to(site).as_posix(),
                             'original_sha256': hashlib.sha256(original).hexdigest(),
                             'bootstrap_sha256': digest(initializer)})
        for source in files:
            if source != initializer:
                source.unlink()
        for directory in sorted(tree.rglob('*'), key=lambda p: len(p.parts), reverse=True):
            if directory.is_dir() and not any(directory.iterdir()):
                directory.rmdir()
    summary = {'format': 'python-zipimport-v1', 'archive': ARCHIVE_NAME,
               'packages': list(PYTHON_PACKAGES), 'sha256': digest(archive_path),
               'archived_files': len(records), 'original_bytes': sum(r['bytes'] for r in records),
               'archive_bytes': archive_path.stat().st_size, 'initializers': initializers,
               'runtime_extraction': False, 'native_extensions_and_data_archived': False}
    audit_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return summary, records
