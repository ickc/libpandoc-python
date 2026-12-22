"""Wasm filters, run in this process by wasmtime, in libpandoc-rs
(``libpandoc/src/wasm.rs``); here are its arguments, as Python gives them.

A wasm filter is a pandoc JSON filter built for WASI (``wasm32-wasip1``),
such as a panir Rust filter: the document on stdin, the new one on stdout,
the output format as its first argument, the variables libpandoc gives
JSON filters in its environment (``PANDOC_WRITER_OPTIONS`` among them). It
runs sandboxed: no network, no programs, none of this process's
environment variables but those it is given (below), and only the
directories it is given: by default none, as a wasm filter is for code you
don't trust.
``$LIBPANDOC_WASM_DIRS`` gives every filter some, read-only: directories as
``PATH`` lists them (``os.pathsep``; unset or empty: none), read when the
filter runs, as its limits are. A program gives one filter its own instead
(``WasmFilter``'s ``dirs`` and ``preopens``), whatever the variable says.

The filter sees each such directory under its absolute path (``C:\\x`` as
``/c/x`` on Windows), its real one too if a link leads to it, and its path
relative to the working directory (``.``, ``..``, ``../common``, ``img``;
none on another drive), and the working directory as ``.`` when it lies
inside one: so ``../common/part.txt``, ``here.txt`` and absolute names work
as for a native filter. The filter's own libc (wasi-libc) matches the
beginning of a path against those names, without normalising it:
``img/../../common/x`` doesn't work, and a leading ``./`` is not to be
relied on (``./../common/x``; ``./img/x`` when only ``img`` is given): the
same Rust filter drops it built without link-time optimisation and keeps
it, so fails, built with ``lto = true`` (as the one the tests run is). A
symbolic link is refused when it leaves the directory its name is opened
through, even into another one given.

Of the environment it gets the host's own variables, from its conversion
(``PANDOC_VERSION``, ``PANDOC_READER_OPTIONS``, ``PANDOC_WRITER_OPTIONS``,
``PANDOC_INPUT_FORMAT``, ``PANDOC_OUTPUT_FORMAT``, ``PANDOC_SANDBOX``), and
by default none of this process's: environment variables configure
filters (pandoc-ext's pagebreak reads ``PANDOC_PAGEBREAK_HTML_CLASS`` and
``PANDOC_PAGEBREAK_ODT_STYLE``), and they also hold tokens and passwords,
which a filter run without auditing it is not to have.
``$LIBPANDOC_WASM_ENV`` names some to give every filter, with this
process's values: ``NAME,NAME`` (empty entries skipped; one the process
doesn't have is left out), read when the filter runs, as its directories
are. A program gives one filter its own instead (``WasmFilter``'s ``env``:
names, their values this process's when it runs, or a mapping of names to
values; empty: none), whatever the variable says. A name that can't be a
variable's (with ``=``, a NUL or white space) is an error, showing the name
up to an ``=`` only; no error shows a value. The host's own names are never
a grant's.

A filter can't tell a variable not set from one not given, and the host
can't see what a filter looks up, so nothing says one was missing. A
filter reads its configuration better from the document's metadata, which
is in the document for all to see and the same in every host, and takes
the environment as an override at most. This is about wasm filters only:
pandoc in the directory sandbox, and its Lua filters, get the environment
the sandbox gives them, whatever ``$LIBPANDOC_WASM_ENV`` says; Python
filters and JSON filters (programs) see this process's whole environment.

It may call pandoc through the imports of module ``libpandoc`` (libpandoc-rs's
``guest.rs``), which this host answers on this process's pandoc, marked
``"untrusted": true``: libpandoc then runs them in pandoc's sandbox, with no
options that read or write files, fetch or run anything (its list, which
every host shares).

Limits, which pandoc has for no filter: a timeout (wall-clock time, its
calls to pandoc included: each runs with the time the filter has left as
its ``"timeout"``) and a memory limit (the filter's own memory), from
``$LIBPANDOC_WASM_TIMEOUT`` (seconds, as pandoc-server's ``--timeout``) and
``$LIBPANDOC_WASM_MAX_MEMORY`` (bytes, or with k, m or g, as pandoc's
``+RTS -M``), or per filter; none by default, as pandoc. The memory limit
also caps what the filter writes to its standard output (kept here until
it ends) and to its standard error (passed on to ``sys.stderr``), each.
"""

from __future__ import annotations

import codecs
import contextlib
import json
import math
import os
import re
import sys
from collections.abc import Mapping, Sequence
from typing import Any

TIMEOUT_VAR = "LIBPANDOC_WASM_TIMEOUT"
MAX_MEMORY_VAR = "LIBPANDOC_WASM_MAX_MEMORY"
# What a variable's name can't have besides "=": a NUL, white space (Unicode's
# White_Space, as the other hosts take it).
_NOT_IN_A_NAME = re.compile("[\0\t\n\v\f\r \x85\xa0\u1680\u2000-\u200a\u2028\u2029"
                            "\u202f\u205f\u3000]")

# The largest memory limit (an i64); a larger one is no limit in practice.
_MAX_BYTES = 2**62


def checked_timeout(t: Any, what: str = "timeout") -> float | None:
    """A time limit, in seconds, 0 or more (None: none, as 0)."""
    if t is None:
        return None
    if isinstance(t, bool) or not isinstance(t, (int, float)) or not 0 <= t < math.inf:
        raise ValueError(f"{what}: seconds, 0 or more (0: no limit), not {t!r}")
    return t or None


def checked_memory(n: Any, what: str = "max_memory") -> int | None:
    """A memory limit, in bytes, 0 or more (None: none, as 0)."""
    if n is None:
        return None
    if isinstance(n, bool) or not isinstance(n, int) or n < 0:
        raise ValueError(f"{what}: bytes, 0 or more (0: no limit), not {n!r}")
    return min(n, _MAX_BYTES) or None


def parse_timeout(s: str) -> float | None:
    """A timeout in seconds (``$LIBPANDOC_WASM_TIMEOUT``): None if empty or 0."""
    s = s.strip()
    if not s:
        return None
    try:
        return checked_timeout(float(s), TIMEOUT_VAR)
    except ValueError:
        raise ValueError(f"{TIMEOUT_VAR}: seconds, 0 or more (0: no limit), not {s!r}") from None


def parse_memory(s: str) -> int | None:
    """A size in bytes, or with k, m or g (``$LIBPANDOC_WASM_MAX_MEMORY``, as
    pandoc's ``+RTS -M``): None if empty or 0."""
    s = s.strip()
    if not s:
        return None
    m = re.fullmatch(r"([0-9]+)([kKmMgG]?)", s)
    if m is None:
        raise ValueError(f"{MAX_MEMORY_VAR}: bytes, or with k, m or g, not {s!r}")
    return checked_memory(int(m[1]) << {"": 0, "k": 10, "m": 20, "g": 30}[m[2].lower()])


def limits(timeout: Any = None, max_memory: Any = None) -> tuple[float | None, int | None]:
    """A run's limits: those given, else the environment's (None: none)."""
    return (parse_timeout(os.environ.get(TIMEOUT_VAR, "")) if timeout is None
            else checked_timeout(timeout),
            parse_memory(os.environ.get(MAX_MEMORY_VAR, "")) if max_memory is None
            else checked_memory(max_memory))


def check_name(name: str) -> None:
    """A ValueError if ``name`` can't be a variable's: empty, or with ``=``,
    a NUL or white space. It shows the name up to an ``=`` only, as what
    follows may be a value."""
    if "=" in name:
        shown = name.split("=", 1)[0] + "=..."
    elif not name or _NOT_IN_A_NAME.search(name):
        shown = name
    else:
        return
    raise ValueError(f"not a variable's name: {_quoted(shown)}")


def _quoted(s: str) -> str:
    """A name in double quotes, as the other hosts show it (JSON's escapes)."""
    return json.dumps(s, ensure_ascii=False)


class WasmFilterError(RuntimeError):
    """A wasm filter failed: it trapped, exited with a nonzero status, or met
    one of its limits."""


def _to_stderr(decoder: Any, data: bytes) -> None:
    with contextlib.suppress(AttributeError, OSError, ValueError):  # (none, or closed)
        sys.stderr.write(decoder.decode(data))


class WasmFilter:
    """A wasm filter: a pandoc JSON filter built for WASI (``wasm32-wasip1``),
    run in this process by wasmtime, sandboxed.

    It sees no network; pandoc's filter variables and only those of this
    process it is given: by default those ``$LIBPANDOC_WASM_ENV`` names
    (``NAME,NAME``) when it runs, with this process's values then. A program
    gives it its own instead, whatever the variable says: ``env``, a list of
    names (their values this process's when it runs; one it doesn't have
    left out) or a mapping of names to values; ``env=[]``: none. A name that
    can't be a variable's (with ``=``, a NUL or white space) is a ValueError
    here, in the variable a ``WasmFilterError`` when it runs. And it sees
    only the directories it is given: by default those of ``$LIBPANDOC_WASM_DIRS`` when it runs
    (none if unset or empty), read-only. A program gives it its own instead,
    whatever the variable says: ``dirs``, directories of this machine seen
    as the variable's are (the module's documentation: under their absolute
    paths and their paths relative to the working directory), read-only,
    looked at when it runs (one that doesn't exist, or isn't a directory,
    fails it then); and ``preopens``, ``(host, guest, writable)``, a
    directory seen as ``guest`` exactly, writable if so. ``dirs=[]``: none.
    It may call pandoc: in pandoc's sandbox, with options that name no
    files. A filter that fails while it was given no directory says so.

    It fails when it runs longer than ``timeout`` seconds (its calls to
    pandoc included: each runs with the time the filter has left as its
    ``"timeout"``, and one made after that fails at once) or its memory
    would grow past ``max_memory`` bytes.
    None (the default) takes what ``$LIBPANDOC_WASM_TIMEOUT`` and
    ``$LIBPANDOC_WASM_MAX_MEMORY`` say when it runs (none if unset); 0 is no
    limit; a negative one is a ValueError. The memory limit also caps what
    it writes to its standard output and to its standard error (passed on
    to ``sys.stderr``), each.

    Compiled once (and cached on disk by wasmtime); a fresh instance per
    run. In ``filters=``, a path ending in ``.wasm`` is one too.
    """

    def __init__(
        self,
        path: str | os.PathLike[str],
        *,
        dirs: Sequence[str | os.PathLike[str]] | None = None,
        preopens: Sequence[tuple[str | os.PathLike[str], str, bool]] | None = None,
        env: Sequence[str] | Mapping[str, str] | None = None,
        timeout: float | None = None,
        max_memory: int | None = None,
    ) -> None:
        from . import _core

        # (before compiling it, which may take seconds)
        if isinstance(dirs, (str, bytes, os.PathLike)) or isinstance(preopens, (str, bytes)):
            raise TypeError("dirs and preopens are lists: dirs=[d]")
        if any(not isinstance(d, (str, bytes, os.PathLike)) for d in dirs or ()):
            raise TypeError("dirs lists directories (paths); for a directory under a name of "
                            "your own, preopens=[(host, guest, writable)]")
        if any(not (isinstance(p, tuple) and len(p) == 3) for p in preopens or ()):
            raise TypeError("preopens lists (host, guest, writable)")
        self.name = os.fsdecode(path)
        # None: the variable's names, when it runs
        self.env = None if env is None else self._checked_env(env)
        self.dirs = None if dirs is None else [os.fsdecode(d) for d in dirs]
        self.preopens = None if preopens is None else [
            (os.fsdecode(h), g, bool(w)) for h, g, w in preopens]
        checked_timeout(timeout)
        checked_memory(max_memory)
        self.timeout = timeout
        self.max_memory = max_memory
        if sys.platform == "emscripten":
            raise ImportError("wasm filters are not to be had in Pyodide")
        given = None if self.env is None else (
            list(self.env.items()) if isinstance(self.env, dict)
            else [(name, None) for name in self.env])
        self._filter = _core.WasmFilter(
            self.name, self.dirs, self.preopens, given, timeout,
            None if max_memory is None else min(max_memory, _MAX_BYTES))

    def __repr__(self) -> str:
        return f"WasmFilter({self.name!r})"

    def _checked_env(self, env: Any) -> list[str] | dict[str, str]:
        """``env=``: names (a list), or names with values (a mapping of
        strings); a TypeError, or a ValueError naming the filter, if not."""
        if isinstance(env, (str, bytes)):
            raise TypeError('env is a list of names or a mapping: env=["NAME"] or env={"NAME": value}')
        given = dict(env) if isinstance(env, Mapping) else list(env)
        values = given.values() if isinstance(given, dict) else ()
        if any(not isinstance(x, str) for x in [*given, *values]):
            raise TypeError("env's names and values are strings")
        for name in given:
            try:
                check_name(name)
            except ValueError as e:
                raise ValueError(f"{self.name}: {e}") from None
            if isinstance(given, dict) and "\0" in given[name]:
                raise ValueError(f"{self.name}: {name}: its value has a NUL")
        return given

    def __call__(self, doc: bytes, context: bytes) -> bytes:
        """Run the filter on a document (pandoc's JSON), given the context
        libpandoc gives a callback: as a libpandoc callback."""
        limits(self.timeout, self.max_memory)  # (the variables', as Python says them)
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        try:
            return self._filter.run(doc, context, lambda b: _to_stderr(decoder, b))
        except RuntimeError as e:
            raise WasmFilterError(str(e)) from None

    def run(self, doc: bytes, ctx: dict[str, Any]) -> bytes:
        """Run the filter on a document (pandoc's JSON) in a conversion
        (``ctx``: libpandoc's context), in a directory sandbox too seeing
        its own directories, not the sandbox's."""
        return self(doc, json.dumps(ctx).encode())
