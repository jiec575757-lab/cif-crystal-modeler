"""Resolve the same engine in a source checkout or an installed wheel.

Installed modules are private, with relative imports. No sys.path mutation or
top-level aliases are used, so they cannot shadow another application's modules.
"""
from importlib import import_module, util


def module(name):
    private = f'{__package__}._engine'
    if util.find_spec(private) is not None:
        return import_module(f'{private}.{name}')
    return import_module(name)
