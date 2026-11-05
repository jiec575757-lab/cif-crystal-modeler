"""Build the existing engine as private library modules, preserving source use."""
from pathlib import Path
from runpy import run_path

from setuptools import setup

# PEP 517 build hooks need not put the checkout on sys.path.
BuildEngine = run_path(str(Path(__file__).resolve().parent / '_python_library_build.py'))['BuildEngine']

setup(cmdclass={'build_py': BuildEngine})
