"""Conversions in a directory sandbox: the whole of pandoc runs inside
libpandoc.wasm (pandoc built for WebAssembly), under wasmtime, which gives
it the directories the caller lists and nothing else, as a container's
mounts do. libpandoc-rs does it (``libpandoc/src/sandbox.rs``); here are the
setting, as Python gives it, and the module's download.

The setting: ``"sandbox": {"read": [dirs], "write": [dirs]}`` in a
conversion's options (with, if given, ``"timeout"`` in seconds and
``"max-memory"`` in bytes), or ``$LIBPANDOC_SANDBOX`` and
``$LIBPANDOC_SANDBOX_WRITE`` (lists as ``PATH`` is) for ``run`` and
``pandocpy``. ``"sandbox": True`` keeps meaning pandoc's own sandbox in the
native library.

What the module sees:

- each listed directory at its own absolute path (on Windows ``C:\\x`` is
  ``/c/x``), read-only, or writable if in the write list;
- nothing else: not the user data directory, not ``PANDOC_DATA_DIRS``,
  unless the caller lists them (pandoc inside is then told where they are);
- a private, writable temporary directory, removed after;
- as its working directory, the process's, if that is inside a listed
  directory (else an empty one: relative names find nothing);
- no network (libpandoc.wasm is built without HTTP), no programs; of the
  environment, ``SOURCE_DATE_EPOCH`` only.

The options and arguments go to pandoc untouched. Lua filters run inside;
filters that are programs (JSON filters) fail, as a PDF engine does; Python
filters (functions, ``panir.Filter``s, filter scripts) and wasm filters run
in this process, called back by the module on the calling thread, a wasm
filter seeing its own directories (none by default: ``_wasmfilter``), not
these. They are told that the conversion is
sandboxed (the context's ``"sandbox"``, ``PANDOC_SANDBOX``: true, where the
module tells of pandoc's own sandbox only), so that what they read through
pandoc is read in its sandbox. Limits: ``$LIBPANDOC_WASM_TIMEOUT`` and
``$LIBPANDOC_WASM_MAX_MEMORY`` (or the sandbox's ``"timeout"`` and
``"max-memory"``), as for wasm filters, counted from the module's start. A
cancel token stops the module from outside, as the time limit does (with
untrusted options too: it is never in the options the module gets), and
once a filter returns after a cancel.

The module: ``$LIBPANDOC_WASM``, else the one installed in the
interpreter's prefix (``sys.prefix``:
``share/libpandoc/libpandoc.wasm``, as a conda environment has it), else
libpandoc's release's, downloaded once into the user's cache with its
licence notices beside it (``libpandoc-wasm-THIRD-PARTY-NOTICES.txt``) and
checked against the release's ``SHA256SUMS``. Compiled once per user, into
``libpandoc/compiled`` in the user's cache (about 20 s and 8 GB of memory),
and mapped from there.

Threads: the module runs on a thread of its own, the filters it calls back
on the calling thread.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import sys
import threading
from collections.abc import Callable, Mapping, Sequence
from typing import Any, NamedTuple

from . import _core
from ._wasmfilter import limits

READ_VAR = "LIBPANDOC_SANDBOX"
WRITE_VAR = "LIBPANDOC_SANDBOX_WRITE"
WASM_VAR = "LIBPANDOC_WASM"

# libpandoc's release whose libpandoc.wasm is downloaded when none is given.
RELEASE = "v0.1.1"
RELEASE_URL = f"https://github.com/ickc/libpandoc/releases/download/{RELEASE}/"

logger = logging.getLogger("libpandoc")

_LOCK = threading.Lock()  # one download at a time

Result = tuple[int, bytes, "str | None", "str | None", bytes]


def _refused(message: str, kind: str = "PandocOptionError") -> Exception:
    from . import _error

    return _error(kind, message)


class Dirs(NamedTuple):
    """A sandbox: the directories to read, those to write (and read), and
    its limits (None: the environment's)."""

    read: Sequence[Any] = ()
    write: Sequence[Any] = ()
    timeout: Any = None
    max_memory: Any = None


def from_options(options: Mapping[str, Any]) -> Dirs | None:
    """The sandbox of ``"sandbox": {...}``, if the options have one."""
    s = options.get("sandbox")
    if not isinstance(s, Mapping):
        return None  # (True, False: pandoc's own, in the native library)
    lists: dict[str, list[Any]] = {}
    for k, v in s.items():
        if v is None:
            continue  # (an absent one: no directories, the environment's limit)
        if k in ("read", "write"):
            if isinstance(v, (str, bytes)) or not isinstance(v, Sequence) or not all(
                    isinstance(d, (str, bytes, os.PathLike)) for d in v):
                raise _refused(f"sandbox: {json.dumps(k)} lists directories as strings")
            lists[k] = list(v)
        elif k not in ("timeout", "max-memory"):
            raise _refused(f'sandbox: {json.dumps(k)}: only "read", "write", "timeout" and '
                           f'"max-memory"')
    timeout, max_memory = s.get("timeout"), s.get("max-memory")
    limits(timeout if timeout is not None else 0, max_memory if max_memory is not None else 0)
    return Dirs(lists.get("read", ()), lists.get("write", ()), timeout, max_memory)


def from_env() -> Dirs | None:
    """The sandbox of ``$LIBPANDOC_SANDBOX`` and ``$LIBPANDOC_SANDBOX_WRITE``,
    if either is set (set but empty: no directory)."""
    read, write = os.environ.get(READ_VAR), os.environ.get(WRITE_VAR)
    if read is None and write is None:
        return None
    split = lambda v: [d for d in (v or "").split(os.pathsep) if d]
    return Dirs(split(read), split(write))


# -- the module ----------------------------------------------------------------


def _cache_dir() -> str:
    """Where a downloaded libpandoc.wasm is kept: the user's cache
    (``$XDG_CACHE_HOME``, ``~/.cache``; ``~/Library/Caches`` on macOS,
    ``%LOCALAPPDATA%`` on Windows), ``libpandoc/RELEASE``."""
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA", "")
    elif sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Caches")
    else:
        base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    if not os.path.isabs(base):
        raise _refused(f"no cache directory for libpandoc.wasm: set {WASM_VAR}", "PandocAppError")
    return os.path.join(base, "libpandoc", RELEASE)


# What is downloaded, with the SHA-256 of each (from the release's
# SHA256SUMS): the module, and its licence notices beside it.
NOTICES = "libpandoc-wasm-THIRD-PARTY-NOTICES.txt"
SHA256 = {
    NOTICES: "c1d2ec37cb747e06a487b970cd7acf08cd46af5dc8cf032daf72d7fd42196447",
    "libpandoc.wasm": "4e3b999ff885c28006dd8f3bfc6ad7a05ecd90f634b6cbefd90b788c0d5f567a",
}


def _download(path: str) -> None:
    """libpandoc.wasm of the release and its notices, beside it, each
    checked against its SHA-256 above, written beside where it goes
    and then moved there (never half there; two processes at once each
    write their own); the module last."""
    import hashlib
    import urllib.request

    logger.warning("downloading libpandoc.wasm (libpandoc %s, about 60 MB) into %s, once; "
                   "its first compilation takes about 20 s and 8 GB of memory", RELEASE, path)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        for name, target in ((NOTICES, os.path.join(os.path.dirname(path), NOTICES)),
                             ("libpandoc.wasm", path)):
            part = f"{target}.{os.getpid()}-{threading.get_ident()}.part"
            digest = hashlib.sha256()
            try:
                with urllib.request.urlopen(RELEASE_URL + name, timeout=60) as r, \
                        open(part, "wb") as f:
                    while chunk := r.read(1 << 20):
                        digest.update(chunk)
                        f.write(chunk)
                if digest.hexdigest() != SHA256[name]:
                    raise _refused(
                        f"{RELEASE_URL}{name}: SHA-256 {digest.hexdigest()}, expected "
                        f"{SHA256[name]}", "PandocAppError")
                os.replace(part, target)
            finally:
                with contextlib.suppress(OSError):
                    os.remove(part)
    except OSError as e:  # (urllib's errors among them)
        raise _refused(f"downloading libpandoc.wasm: {e} (or set {WASM_VAR})",
                       "PandocAppError") from None


def _installed() -> str | None:
    """The module installed in the interpreter's prefix, if there is one.
    Only there: it is the sandbox, so nothing of the working directory or
    ``$CONDA_PREFIX`` is taken."""
    path = os.path.join(sys.prefix, "share", "libpandoc", "libpandoc.wasm")
    return path if os.path.isabs(path) and os.path.isfile(path) else None


def _module() -> str | None:
    """Tell the Rust side which libpandoc.wasm to load: ``$LIBPANDOC_WASM``
    (it reads it itself: None here), else the installed one, else the
    release's, downloaded once."""
    if sys.platform == "emscripten":
        raise _refused('a directory sandbox ("sandbox": {"read": [...]}) is not to be had in '
                       "Pyodide, which is in one itself")
    if os.environ.get(WASM_VAR):
        return None
    path = _installed()
    if path is None:
        path = os.path.join(_cache_dir(), "libpandoc.wasm")
        with _LOCK:
            if not os.path.isfile(path):
                _download(path)
    _core.give_wasm(path)
    return path


def _hinted(message: str | None, path: str | None) -> str | None:
    """A module of another version: what to do about it."""
    if message is None or not message.startswith("libpandoc.wasm ") or "needs" not in message:
        return message
    # (an installed one is its package's: removing it is not the remedy)
    return message + (f": set {WASM_VAR} to another" if path is None or path == _installed()
                      else f": remove {path}, and the current one is downloaded")


# -- the entry points ------------------------------------------------------------


def _given(dirs: Dirs) -> tuple[list[str], list[str], float | None, int | None]:
    limits(dirs.timeout, dirs.max_memory)  # (the variables', as Python says them)
    return ([os.fsdecode(d) for d in dirs.read], [os.fsdecode(d) for d in dirs.write],
            dirs.timeout, dirs.max_memory)


def convert(options: Mapping[str, Any], input: bytes | None, dirs: Dirs,
            callbacks: Sequence[Any] = (),
            dumps: Callable[[Any], bytes] = lambda o: json.dumps(o).encode(),
            token: Any = None) -> Result:
    """``convert`` in the sandbox: the options as they are but for
    ``"sandbox"``, with ``"filters"`` naming ``callbacks`` by index; stopped
    from outside when ``token`` (a ``CancelToken``) is cancelled."""
    opts = {k: v for k, v in options.items() if k != "sandbox"}
    path = _module()
    status, output, kind, message, log = _core.sandbox_convert(
        _given(dirs), dumps(opts), input, tuple(callbacks),
        None if token is None else token._id)
    return status, output, kind, _hinted(message, path), log


def convert_args(args: Sequence[bytes], input: bytes | None, dirs: Dirs) -> Result:
    """``run`` in the sandbox: the arguments as they are."""
    path = _module()
    status, output, kind, message, log = _core.sandbox_convert_args(
        _given(dirs), tuple(args), input)
    return status, output, kind, _hinted(message, path), log


def main(argv: Sequence[bytes], filters_json: bytes | None, callbacks: Sequence[Any],
         dirs: Dirs) -> int:
    """The module's pandoc command (``argv``: the program's name first), on
    this process's standard input, output and error; its exit status. A
    failure of the sandbox's own (a directory, a limit) is printed, status
    1. ``filters_json`` (if given) replaces the filters pandoc found, naming
    ``callbacks``: their first exception is raised."""
    from . import PandocError

    try:
        given = _given(dirs)
        path = _module()
    except (PandocError, ValueError) as e:
        print(f"{os.fsdecode(argv[0])}: {e}", file=sys.stderr)
        return 1
    status, why = _core.sandbox_main(given, tuple(argv), filters_json, tuple(callbacks))
    if why is not None:
        print(f"{os.fsdecode(argv[0])}: {_hinted(why, path)}", file=sys.stderr)
    return status
