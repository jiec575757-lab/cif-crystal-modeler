"""Release integrity and import behavior after relocation to an install path."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from windows_package_layout import (ARCHIVE_NAME, INDEX_NAME, compact_python_packages,
                                    read_manifest, write_manifest)
from windows_runtime_profile import removal_reason


def test_compact_manifest_keeps_full_checks_and_reads_legacy(tmp_path):
    files = {'app/中文文件.py': 'a' * 64, 'runtime/python.exe': 'b' * 64}
    write_manifest(tmp_path, {'version': 'test', 'files': files})
    assert 'files' not in json.loads((tmp_path / 'BUILD_MANIFEST.json').read_text())
    assert read_manifest(tmp_path / 'BUILD_MANIFEST.json')['files'] == files
    sums = (tmp_path / 'SHA256SUMS').read_text().splitlines()
    assert len(sums) == 2
    for row in sums:
        expected, name = row.split('  ')
        assert hashlib.sha256((tmp_path / name).read_bytes()).hexdigest() == expected
    (tmp_path / INDEX_NAME).write_bytes(b'tampered')
    with pytest.raises(ValueError, match='integrity'):
        read_manifest(tmp_path / 'BUILD_MANIFEST.json')
    (tmp_path / 'old.json').write_text(json.dumps({'files': files}))
    assert read_manifest(tmp_path / 'old.json')['files'] == files


def test_archived_subpackages_work_after_move_with_isolated_python(tmp_path):
    runtime = tmp_path / 'stage'
    site = runtime / 'Lib/site-packages'
    for package in ('plotly', 'plotly/graph_objs', 'plotly/validators', 'plotly/graph_objs/nested'):
        folder = site / package
        folder.mkdir(parents=True, exist_ok=True)
        (folder / '__init__.py').write_text('value = 6\n')
    (site / 'plotly/graph_objs/nested/shape.py').write_text('coordination = 6\n')
    (site / 'plotly/validators/check.py').write_text('accepted = True\n')
    summary, records = compact_python_packages(runtime)
    assert summary['archived_files'] == 3
    assert not (site / 'plotly/graph_objs/nested').exists()
    assert {r['path'] for r in records} == {'plotly/graph_objs/nested/__init__.py',
        'plotly/graph_objs/nested/shape.py', 'plotly/validators/check.py'}
    installed = tmp_path / 'installed 中文 path'
    shutil.move(runtime, installed)
    code = ('import sys;sys.path.insert(0,sys.argv[1]);'
            'from plotly.graph_objs.nested import shape;from plotly.validators import check;'
            'assert shape.coordination==6 and check.accepted;'
            f'assert {ARCHIVE_NAME!r} in shape.__file__')
    subprocess.run([sys.executable, '-I', '-B', '-c', code, str(installed / 'Lib/site-packages')], check=True)
    assert compact_python_packages(installed)[0] == summary


def test_archive_rejects_native_or_data_files(tmp_path):
    folder = tmp_path / 'Lib/site-packages/plotly/graph_objs'
    folder.mkdir(parents=True)
    (folder / '__init__.py').write_text('')
    (folder / 'runtime.pyd').write_bytes(b'native')
    with pytest.raises(ValueError, match='pure Python'):
        compact_python_packages(tmp_path)
    assert (folder / 'runtime.pyd').is_file()
    assert not (tmp_path / 'Lib/site-packages' / ARCHIVE_NAME).exists()


def test_development_cleanup_keeps_runtime_resources():
    base = 'Lib/site-packages/'
    for name in ('crystal_toolkit/apps/examples/data.json', 'docs_rst/tutorial.rst',
                 'pyxtal/database/test.db', 'dash/dash-renderer/build/dash_renderer.dev.js',
                 'fontTools/misc/bezierTools.c'):
        assert removal_reason(base + name)
    for name in ('pyxtal/database/k_subgroup.json', 'pyxtal/potentials/Si.sw',
                 'dash/dash-renderer/build/dash_renderer.min.js', 'numpy/testing/__init__.py',
                 'plotly/package_data/plotly.min.js', 'fonttools-1.dist-info/licenses/LICENSE'):
        assert removal_reason(base + name) is None


def test_gui_import_defers_scientific_dependencies():
    root = Path(__file__).resolve().parents[1]
    code = ('import sys;sys.path.insert(0,sys.argv[1]);import cif_gui;'
            'assert not any(n.split(".")[0] in {"numpy","scipy","pymatgen","plotly",'
            '"crystal_toolkit","sklearn"} for n in sys.modules)')
    subprocess.run([sys.executable, '-I', '-B', '-c', code, str(root)], check=True)
