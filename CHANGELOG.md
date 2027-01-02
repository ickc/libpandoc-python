# Changelog

## 0.1.0

The first release on PyPI. An alpha: the API can still break.

- pandoc in process, through [libpandoc](https://github.com/ickc/libpandoc)
  v0.2.0, which the wheels carry: conversions, with pandoc's defaults-file
  keys as keyword arguments, and `run`, the command line as it is.
- Documents as [panir](https://github.com/ickc/panir) objects, and filters in
  Python inside a conversion.
- Wasm filters, sandboxed; conversions in a directory sandbox; time limits and
  cancelling; the include step.
- `pfm`, [pandadown](https://github.com/ickc/pandadown)'s Markdown, wherever
  pandoc takes a format.
- The `pandocpy` command.
- The directory sandbox takes the libpandoc.wasm installed in Python's
  prefix (`share/libpandoc/`), where there is one, before downloading it.
- Wheels for Linux (glibc and musl; x86-64 and aarch64), macOS, Windows and
  Pyodide, and a source distribution. Each carries the notices of what is
  built into it, pandadown's among them.
