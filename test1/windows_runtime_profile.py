"""Conservative Windows application profile; never modifies the input runtime.

Only the staged, private runtime is pruned. Scientific code, symmetry/prototype
tables, numerical DLLs, fonts, TLS roots, licenses and distribution metadata
remain. Delta Lake/Arrow are optional warehouse formats unused by this app;
the ordinary MP JSON/HTTP client and its dependencies remain available.
"""
from collections import Counter
from pathlib import Path


PROFILE = 'desktop-compact-v2'
EXCLUDED_DISTRIBUTIONS = {'deltalake', 'arro3-core', 'pyarrow', 'pip'}
WAREHOUSE_PACKAGES = {'deltalake', 'arro3', 'pyarrow'}
NATIVE_DEVELOPMENT_PACKAGES = {'numpy', 'scipy', 'sklearn', 'skimage', 'pandas', 'lxml', 'fontTools'}


def removal_reason(relative):
    parts = Path(relative).parts
    name = parts[-1]
    if parts == ('NEWS.txt',):
        return 'Python release history (license retained)'
    if '__pycache__' in parts or name.endswith(('.pyc', '.pyo')):
        return 'bytecode caches (regenerated on demand)'
    if parts[0] in {'Scripts', 'include', 'libs'}:
        return 'Python development tools and unused CLI launchers'
    if parts[:2] in {('Lib', 'ensurepip'), ('Lib', 'idlelib'), ('Lib', 'turtledemo'), ('Lib', 'test')}:
        return 'Python installer, IDE and demo files'
    if parts[:2] == ('tcl', 'nmake'):
        return 'Tcl build tools'
    if parts[:2] == ('share', 'jupyter'):
        return 'duplicate notebook frontend'
    if parts[:2] != ('Lib', 'site-packages') or len(parts) < 3:
        return None
    package = parts[2]
    if package in WAREHOUSE_PACKAGES or any(
            package.startswith(dist.replace('-', '_') + '-') and package.endswith('.dist-info')
            for dist in EXCLUDED_DISTRIBUTIONS - {'pip'}):
        return 'unused Delta Lake and Arrow warehouse formats'
    if package == 'pip' or (package.startswith('pip-') and package.endswith('.dist-info')):
        return 'pip installer (not used by the application)'
    # Keep all other dist-info/license files, including pip uninstall provenance
    # in the external removal log. Do not remove shared runtime test helpers,
    # e.g. numpy.testing, scipy._lib._testutils, sympy.testing, sklearn.utils.
    if package.endswith('.dist-info'):
        return None
    if ('tests' in parts[3:] or parts[3:4] == ('test',) or package == 'tests'
            or 'benchmarks' in parts[3:]):
        return 'dependency test suites and benchmarks'
    if package in {'docs', 'docs_rst'}:
        return 'third-party documentation sources'
    if parts[2:5] == ('crystal_toolkit', 'apps', 'examples'):
        return 'Crystal Toolkit example applications and example data'
    if parts[2:] == ('pyxtal', 'database', 'test.db'):
        return 'PyXtal bundled demonstration database (symmetry tables retained)'
    if parts[2:] == ('dash', 'dash-renderer', 'build', 'dash_renderer.dev.js'):
        return 'Dash development renderer (production renderer retained)'
    if (package in {'jupyterlab_plotly', 'jupyterlab-extension'} or
            parts[2:4] == ('share', 'jupyter') or
            (package in {'plotly', 'dash'} and parts[3:4] == ('labextension',))):
        return 'duplicate notebook frontend'
    if name.endswith('.map') and package in {'dash', 'dash_mp_components', 'crystal_toolkit', 'plotly'}:
        return 'browser debug source maps'
    if package in NATIVE_DEVELOPMENT_PACKAGES and Path(name).suffix in {
            '.h', '.hpp', '.c', '.cpp', '.pyx', '.pxd', '.lib', '.pdb'}:
        return 'native extension build sources and headers'
    return None


def prune_runtime(runtime):
    """Return an auditable removal list; caller must pass a staging directory."""
    runtime = Path(runtime)
    if not (runtime / 'python.exe').is_file() or not (runtime / 'Lib/site-packages').is_dir():
        raise ValueError('Expected a staged private Windows Python runtime')
    records = []
    for path in sorted(runtime.rglob('*')):
        if path.is_symlink():
            raise ValueError(f'Unexpected symlink in private runtime: {path}')
        if not path.is_file():
            continue
        relative = path.relative_to(runtime)
        reason = removal_reason(relative)
        if reason:
            records.append({'path': relative.as_posix(), 'bytes': path.stat().st_size, 'reason': reason})
            path.unlink()
    for directory in sorted(runtime.rglob('*'), key=lambda p: len(p.parts), reverse=True):
        if directory.is_dir() and not any(directory.iterdir()):
            directory.rmdir()
    totals = Counter()
    counts = Counter()
    for row in records:
        totals[row['reason']] += row['bytes']
        counts[row['reason']] += 1
    summary = {'profile': PROFILE, 'removed_bytes': sum(totals.values()), 'removed_files': len(records),
               'removed_distributions': sorted(EXCLUDED_DISTRIBUTIONS),
               'categories': {key: {'bytes': value, 'files': counts[key]} for key, value in sorted(totals.items())},
               'preserved': ['scientific algorithms and numerical DLLs', 'symmetry and prototype data',
                             'learned text reader', 'Crystal Toolkit production assets',
                             'PNG and standalone HTML exports', 'licenses and runtime metadata']}
    return summary, records
