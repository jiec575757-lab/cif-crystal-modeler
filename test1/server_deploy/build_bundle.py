#!/usr/bin/env python3
"""创建白名单源码上传包；复制 SQLite 快照，保留全部可检索结构。"""
from datetime import datetime, timezone
from pathlib import Path
from runpy import run_path
import hashlib
import json
import re
import shutil
import sqlite3
import tarfile
import tempfile


ROOT = Path(__file__).resolve().parents[1]
DEPLOY = ROOT / 'server_deploy'


def digest(path):
    value = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def build():
    stamp = datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')
    destination = DEPLOY / 'dist'
    destination.mkdir(exist_ok=True)
    archive = destination / f'cif-modeler-server-{stamp}.tar.gz'
    modules = run_path(str(ROOT / '_python_library_build.py'))['engine_modules']()
    files = [Path(name + '.py') for name in modules]
    files += [Path(name) for name in [
        'run_cif.py', 'local_web.py', 'setup.py', 'pyproject.toml', '_python_library_build.py',
        'PYTHON_LIBRARY.md', 'LOCAL_WEB.md', 'LOCAL_WEB_VALIDATION.md',
        'models/text_reader/field_reader.joblib',
    ]]
    files += sorted(path.relative_to(ROOT) for path in (ROOT / 'cif_modeler').glob('*.py'))
    secret_assignment = re.compile(
        r'''(?im)(?:api[_-]?key|token|password)\s*[:=]\s*['"][A-Za-z0-9_./+\-]{20,}['"]''')
    with tempfile.TemporaryDirectory(prefix='cif-server-build-') as temporary:
        bundle = Path(temporary) / 'cif-modeler-server'
        app = bundle / 'app'
        for relative in sorted(set(files)):
            source = ROOT / relative
            if source.is_symlink() or not source.is_file():
                raise ValueError(f'Unexpected source file: {relative}')
            if source.suffix == '.py' and secret_assignment.search(source.read_text(encoding='utf-8')):
                raise ValueError(f'Possible literal credential; inspect before packaging: {relative}')
            target = app / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)

        database_dir = app / 'database'
        database_dir.mkdir()
        with sqlite3.connect(f'file:{ROOT / "database/structures.sqlite"}?mode=ro', uri=True) as source:
            with sqlite3.connect(database_dir / 'structures.sqlite') as target:
                source.backup(target)
        with sqlite3.connect(database_dir / 'structures.sqlite') as connection:
            rows = connection.execute('SELECT material_id,raw_cif,standard_cif FROM structures').fetchall()
            updates = []
            for identifier, raw, standard in rows:
                portable = []
                for folder, old in [('cif_raw', raw), ('cif_standard', standard)]:
                    name = Path(old).name
                    source = ROOT / 'database' / folder / name
                    if source.is_symlink() or not source.is_file():
                        raise FileNotFoundError(f'{identifier}: {source}')
                    path = database_dir / folder / name
                    path.parent.mkdir(exist_ok=True)
                    shutil.copy2(source, path)
                    portable.append(str(Path('database') / folder / name))
                updates.append((*portable, identifier))
            connection.executemany('UPDATE structures SET raw_cif=?,standard_cif=? WHERE material_id=?', updates)
            assert connection.execute('PRAGMA quick_check').fetchone()[0] == 'ok'

        deploy_dir = bundle / 'deploy'
        deploy_dir.mkdir()
        for name in ['prepare_database.py', 'install_alinux.sh', 'start_loopback.sh', 'smoke_test.py']:
            shutil.copy2(DEPLOY / name, deploy_dir / name)
        shutil.copy2(DEPLOY / 'README.md', bundle / 'README.md')
        (bundle / 'outputs').mkdir()
        inventory = {str(p.relative_to(bundle)): {'bytes': p.stat().st_size, 'sha256': digest(p)}
                     for p in sorted(bundle.rglob('*')) if p.is_file()}
        manifest = {'created_utc': datetime.now(timezone.utc).isoformat(), 'database_records': len(rows),
                    'engine_module_count': len(modules), 'files': inventory,
                    'scope': 'private loopback server and SSH tunnel; existing Caddy untouched',
                    'excluded': ['credentials', 'previous outputs', 'Windows runtimes', 'large generator weights']}
        (bundle / 'MANIFEST.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
        with tarfile.open(archive, 'w:gz', compresslevel=6) as output:
            output.add(bundle, arcname=bundle.name)

    checksum = digest(archive)
    Path(str(archive) + '.sha256').write_text(f'{checksum}  {archive.name}\n', encoding='utf-8')
    print(json.dumps({'archive': str(archive), 'bytes': archive.stat().st_size, 'sha256': checksum,
                      'database_records': len(rows), 'packaged_files': len(inventory)}, ensure_ascii=False, indent=2))
    return archive


if __name__ == '__main__':
    build()
