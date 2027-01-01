"""Builds libpandoc._core (rust/: libpandoc-rs) against an installed libpandoc.

libpandoc (include/libpandoc.h and the shared library) is looked for in
$LIBPANDOC_PREFIX, then $CONDA_PREFIX / $PREFIX (conda builds), then
sys.prefix. The extension uses the limited API, so the wheel is abi3,
except on free-threaded CPython, which has none (a cp314t wheel).

LIBPANDOC_PYODIDE=1: no extension, for the wheel for Pyodide
(scripts/pyodide-wheel.sh), which carries libpandoc.wasm in _pyodide/.

The wheel's licence files: the package's own (COPYING.md, the GPL), and
those of the libpandoc it bundles, from the prefix: libpandoc's COPYING.md
and THIRD-PARTY-NOTICES (what libpandoc is built from, and the C libraries
a repair tool grafts beside it: GMP, libffi; on musl libstdc++ and libgcc),
or for Pyodide libpandoc.wasm's notices; copied into libpandoc-licenses/. A
prefix may lack them (a development build; conda's, which doesn't bundle
libpandoc). And those of the Rust crates in the extension, and pandadown's
own of the code it came from (both scripts/notices).
"""

import os
import shutil
import sys
import sysconfig
from pathlib import Path

from setuptools import setup
from setuptools_rust import Binding, RustExtension


def find_prefix() -> Path:
    for var in ("LIBPANDOC_PREFIX", "PREFIX", "CONDA_PREFIX"):
        if os.environ.get(var):
            prefix = Path(os.environ[var])
            if sys.platform == "win32" and (prefix / "Library").is_dir():
                prefix = prefix / "Library"
            if (prefix / "include" / "libpandoc.h").is_file():
                return prefix
    return Path(sys.prefix)


prefix = find_prefix()
# libpandoc-rs's build script looks there too, and at $LIBPANDOC_RPATH: where
# the extension finds libpandoc at run time ("$ORIGIN/..." relative to the
# extension; empty: none, for a wheel whose repair tool bundles the library),
# else the directory it was found in. Conda builds need nothing: rattler-build
# makes RPATHs into $PREFIX relative.
os.environ["LIBPANDOC_PREFIX"] = str(prefix)
if os.environ.get("LIBPANDOC_RPATH") == "1":  # what this variable used to take
    del os.environ["LIBPANDOC_RPATH"]
abi3 = not sysconfig.get_config_var("Py_GIL_DISABLED")

pyodide = os.environ.get("LIBPANDOC_PYODIDE") == "1"


def license_files() -> list[str]:
    bundled = Path("libpandoc-licenses")
    shutil.rmtree(bundled, ignore_errors=True)
    if pyodide:
        given = [Path("src/libpandoc/_pyodide/libpandoc-wasm-THIRD-PARTY-NOTICES.txt")]
    else:
        given = [prefix / "COPYING.md", prefix / "THIRD-PARTY-NOTICES",
                 Path("rust/RUST-NOTICES.txt"),
                 Path("rust/pandadown-THIRD-PARTY-NOTICES.md")]
    files = ["COPYING.md"]
    for f in given:
        if f.is_file():
            bundled.mkdir(exist_ok=True)
            shutil.copyfile(f, bundled / f.name)
            files.append(f"{bundled.name}/{f.name}")
    return files


setup(
    rust_extensions=[] if pyodide else [
        RustExtension(
            "libpandoc._core",
            path="rust/Cargo.toml",
            binding=Binding.PyO3,
            py_limited_api=abi3,
            features=["abi3"] if abi3 else [],
            args=["--locked"],
            debug=False,
        )
    ],
    package_data={"libpandoc": ["_pyodide/*.wasm", "_pyodide/*.mjs"]} if pyodide else {},
    license_files=license_files(),
    options={"bdist_wheel": {"py_limited_api": "cp311"}} if abi3 and not pyodide else {},
)
