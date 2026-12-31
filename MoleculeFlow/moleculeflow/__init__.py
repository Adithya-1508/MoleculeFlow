"""MoleculeFlow development foundation."""

from pathlib import Path as _Path

# The installable package lives under src/moleculeflow; extend the path so
# moleculeflow.* resolves to one identity instead of src.moleculeflow.*.
_src_package = _Path(__file__).resolve().parent.parent / "src" / "moleculeflow"
if _src_package.is_dir() and str(_src_package) not in __path__:
    __path__.append(str(_src_package))
