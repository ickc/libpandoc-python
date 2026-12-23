#!/usr/bin/env python3
"""The checks of a release (.github/workflows/release.yml; RELEASING.md).

release.py version       the package's version, if pyproject.toml,
                         rust/Cargo.toml and CHANGELOG.md agree on it
release.py notes         its CHANGELOG entry
release.py panir         fails if PyPI has no panir that the package accepts
release.py dist DIR      DIR holds every distribution of the version, and no
                         file over PyPI's limit
"""

import json
import re
import sys
import tomllib
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# PyPI's default limit for one file (docs.pypi.org, "Storage limits"), taken
# as 100 million bytes, the stricter reading of its "100.0 MB"
FILE_LIMIT = 100 * 1000 * 1000


def project() -> dict:
    return tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]


def version() -> str:
    v = project()["version"]
    crate = tomllib.loads((ROOT / "rust/Cargo.toml").read_text())["package"]["version"]
    if crate != v:
        sys.exit(f"pyproject.toml says {v}, rust/Cargo.toml {crate}")
    notes(v)
    return v


def notes(v: str) -> str:
    """The CHANGELOG's entry for `v`, without its heading."""
    entry, on = [], False
    for line in (ROOT / "CHANGELOG.md").read_text().splitlines():
        if line.startswith("## "):
            on = line.split()[1] == v
        elif on:
            entry.append(line)
    text = "\n".join(entry).strip()
    if not text:
        sys.exit(f"CHANGELOG.md has no entry for {v}")
    return text


def panir() -> None:
    """PyPI has a panir in the range the package requires ("panir >=A, <B")."""
    [requirement] = [d for d in project()["dependencies"] if d.startswith("panir")]
    low, high = re.fullmatch(r"panir >=([\d.]+), <([\d.]+)", requirement).groups()

    def numbers(v: str) -> tuple[int, ...]:
        return tuple(int(n) for n in (v + ".0.0").split(".")[:3])

    try:
        with urllib.request.urlopen("https://pypi.org/pypi/panir/json", timeout=30) as r:
            releases = json.load(r)["releases"]
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
        releases = {}
    found = [
        v
        for v, files in releases.items()
        if re.fullmatch(r"[\d.]+", v)
        and numbers(low) <= numbers(v) < numbers(high)
        and any(not f["yanked"] for f in files)
    ]
    if not found:
        sys.exit(f"PyPI has no {requirement}: panir is released first")
    print(f"{requirement}: PyPI has {', '.join(found)}")


def expected(v: str) -> set[str]:
    """The names, but for each platform's version number (macOS's and
    manylinux's follow the runner and the container)."""
    platforms = [
        "manylinux_x86_64", "manylinux_aarch64",
        "musllinux_x86_64", "musllinux_aarch64",
        "macosx_x86_64", "macosx_arm64", "win_amd64",
    ]
    return {
        f"libpandoc-{v}-{python}-{platform}.whl"
        for python in ("cp311-abi3", "cp314-cp314t")
        for platform in platforms
    } | {
        f"libpandoc-{v}-py3-none-pyemscripten_wasm32.whl",
        f"libpandoc-{v}.tar.gz",
    }


def dist(directory: str) -> None:
    v = version()
    files = sorted(Path(directory).iterdir())
    names = {re.sub(r"(manylinux|musllinux|macosx|pyemscripten)(_\d+){2}", r"\1", f.name)
             for f in files}
    want = expected(v)
    if names != want or len(files) != len(want):
        sys.exit(f"missing: {sorted(want - names)}\nnot expected: {sorted(names - want)}\n"
                 f"files: {[f.name for f in files]}")
    large = [f.name for f in files if f.stat().st_size > FILE_LIMIT]
    if large:
        sys.exit(f"over PyPI's {FILE_LIMIT} bytes a file: {large}")
    total = sum(f.stat().st_size for f in files)
    print(f"{len(files)} files, {total / 1e6:.0f} MB")


if __name__ == "__main__":
    match sys.argv[1:]:
        case ["version"]:
            print(version())
        case ["notes"]:
            print(notes(version()))
        case ["panir"]:
            panir()
        case ["dist", directory]:
            dist(directory)
        case _:
            sys.exit(__doc__)
