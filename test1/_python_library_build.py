"""Allowlisted wheel/sdist build; no DB, credentials, outputs or runtimes.

The working application keeps its original imports. Only distribution copies
are changed to package-relative imports in cif_modeler._engine, so a library
install does not pollute Python's top-level module namespace.
"""
import ast
from pathlib import Path
import shutil

from setuptools.command.build_py import build_py


ROOT = Path(__file__).resolve().parent
ENTRYPOINTS = ['modeling_engine', 'modeling_input', 'generation_runtime', 'cif_gui', 'structure_display', 'crystal_viewer']
EXTRA_SCRIPTS = [
    'mattergen_runtime', 'mattersim_runtime',
    # Loaded lazily by the experimental and converter entry points.  Keep this
    # explicit: static import analysis cannot see imports inside functions.
    'lapidary_full', 'lapidary_refiner', 'experimental_ranking',
    'robocrys_adapter', 'chemeleon_backend', 'llm_converter',
]
READER = Path('models/text_reader/field_reader.joblib')


def engine_modules():
    seen=set();todo=list(ENTRYPOINTS)
    while todo:
        name=todo.pop()
        if name in seen:continue
        seen.add(name)
        tree=ast.parse((ROOT/f'{name}.py').read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            names=[]
            if isinstance(node,ast.Import):names=[a.name.split('.')[0] for a in node.names]
            elif isinstance(node,ast.ImportFrom) and node.module and node.level==0:names=[node.module.split('.')[0]]
            todo.extend(n for n in names if (ROOT/f'{n}.py').is_file())
    return sorted(seen|set(EXTRA_SCRIPTS))


def relative_imports(source, local_modules):
    """Edit import statements only; preserve source comments and other code."""
    tree=ast.parse(source);lines=source.splitlines(keepends=True);offsets=[0]
    for line in lines:offsets.append(offsets[-1]+len(line))
    edits=[]
    def offset(line,column):
        # AST columns are UTF-8 byte offsets; a Chinese source line can differ.
        prefix=lines[line-1].encode('utf-8')[:column].decode('utf-8')
        return offsets[line-1]+len(prefix)
    for node in ast.walk(tree):
        replacement=None
        if isinstance(node,ast.ImportFrom) and node.level==0 and node.module and node.module.split('.')[0] in local_modules:
            node.level=1;replacement=ast.unparse(node)
        elif isinstance(node,ast.Import) and any(a.name.split('.')[0] in local_modules for a in node.names):
            statements=[]
            for alias in node.names:
                if alias.name in local_modules:
                    statements.append('from . import '+alias.name+(' as '+alias.asname if alias.asname else ''))
                else:
                    if alias.name.split('.')[0] in local_modules:raise ValueError('Unsupported dotted local import: '+alias.name)
                    statements.append(ast.unparse(ast.Import(names=[alias])))
            replacement='; '.join(statements)
        if replacement is not None:
            edits.append((offset(node.lineno,node.col_offset),offset(node.end_lineno,node.end_col_offset),replacement))
    for start,end,replacement in sorted(edits,reverse=True):source=source[:start]+replacement+source[end:]
    ast.parse(source)
    return source


class BuildEngine(build_py):
    def get_source_files(self):
        return super().get_source_files()+[f'{m}.py' for m in engine_modules()]+[str(READER),'_python_library_build.py']

    def run(self):
        super().run()
        target=Path(self.build_lib)/'cif_modeler/_engine'
        if target.exists():shutil.rmtree(target)
        target.mkdir(parents=True)
        (target/'__init__.py').write_text('"""Private application engine; use the public cif_modeler API."""\n',encoding='utf-8')
        names=engine_modules()
        for name in names:
            source=(ROOT/f'{name}.py').read_text(encoding='utf-8')
            (target/f'{name}.py').write_text(relative_imports(source,set(names)),encoding='utf-8')
        if not (ROOT/READER).is_file():raise FileNotFoundError('Missing shipped text reader: '+str(ROOT/READER))
        (target/READER).parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(ROOT/READER,target/READER)

    def get_outputs(self,include_bytecode=1):
        paths=super().get_outputs(include_bytecode)
        target=Path(self.build_lib)/'cif_modeler/_engine'
        return paths+[str(p) for p in target.rglob('*') if p.is_file()]
