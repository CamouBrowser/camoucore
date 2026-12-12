"""
A launcher under another of its names (`Product.aliases`).

`camoucore.<alias>` is the launcher's package under that name: its `__init__`
calls `alias()`, so it exports what the launcher exports, and every
`camoucore.<alias>.<module>` is the launcher's module, the same object, never a
second copy with its own state. The package is not put in sys.modules under
the launcher's name for the same reason the browser repositories' wrapper
does not do it (RELEASING.md, "The wrapper packages"): Python would load each
submodule again from the launcher's files.

The npm twin needs no code: package.json exports `camoucore/<alias>` and
`camoucore/<alias>/*.js` from the launcher's own files, and Node loads a file
once whatever specifier reaches it.
"""

import importlib
import importlib.abc
import importlib.util
import sys
from types import ModuleType
from typing import Any, Dict, Optional


class _Finder(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Finds `<alias>.<module>` as the launcher's module."""

    def __init__(self, alias: str, impl: str) -> None:
        self.prefix = alias + "."
        self.impl = impl

    def find_spec(self, fullname: str, path: Any = None, target: Any = None) -> Optional[Any]:
        if not fullname.startswith(self.prefix):
            return None
        real = self.impl + "." + fullname[len(self.prefix):]
        if importlib.util.find_spec(real) is None:
            return None
        return importlib.util.spec_from_loader(fullname, self)

    def create_module(self, spec: Any) -> ModuleType:
        module = importlib.import_module(self.impl + "." + spec.name[len(self.prefix):])
        spec.loader_state = module.__spec__
        return module

    def exec_module(self, module: ModuleType) -> None:
        # The import system has just set the module's __spec__ to the alias's;
        # its relative imports and importlib.reload need its own back.
        module.__spec__ = module.__spec__.loader_state


def alias(package: Dict[str, Any], impl: str) -> None:
    """Make the package whose globals are `package` the launcher `impl`
    (`camoucore.<launcher>`) under the package's own name."""
    launcher = importlib.import_module(impl)
    package["__all__"] = list(launcher.__all__)
    package.update({name: getattr(launcher, name) for name in launcher.__all__})
    package["__getattr__"] = lambda name: getattr(launcher, name)
    # Last, so a file of the alias's own (__main__.py) is still found first.
    if not any(getattr(f, "prefix", None) == package["__name__"] + "." for f in sys.meta_path):
        sys.meta_path.append(_Finder(package["__name__"], impl))
