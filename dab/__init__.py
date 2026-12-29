"""Support old dab.* imports and python -m dab.* without duplicating application state."""

import sys
from importlib import import_module
from importlib.util import find_spec, spec_from_loader


class _LegacyModules:
    def find_spec(self, fullname, path, target=None):
        if not fullname.startswith('dab.'):
            return None
        spec = find_spec('dataforge' + fullname[3:])
        if spec is None:
            return None
        return spec_from_loader(
            fullname, self, origin=spec.origin, is_package=spec.submodule_search_locations is not None
        )

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        name = module.__name__
        sys.modules[name] = import_module('dataforge' + name[3:])

    def get_code(self, fullname):
        # runpy requests code without importing the CLI module first.
        name = 'dataforge' + fullname[3:]
        return find_spec(name).loader.get_code(name)


sys.meta_path.insert(0, _LegacyModules())
