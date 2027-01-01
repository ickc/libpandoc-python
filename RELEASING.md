# Releasing libpandoc (Python)

The package goes to PyPI as `libpandoc`, with the wheels CI builds and tests
and a source distribution; a GitHub release has the same files and their
`SHA256SUMS`. The version is written in `pyproject.toml` and `rust/Cargo.toml`.

The conda package, `python-libpandoc`, is made in
[pandoc-forge/filters](https://github.com/pandoc-forge/filters)
(`recipes/python-libpandoc`), not here.

## panir comes first

The package requires `panir` from PyPI (`pyproject.toml` has the range), so
panir is released before this package is. CI itself tests with panir's `main`
(`PANIR` in `ci.yml`).

## One-time setup (needs a PyPI account)

- At pypi.org, "Publishing", add a pending trusted publisher: project
  `libpandoc`, owner `ickc`, repository `libpandoc-python`, workflow
  `release.yml`, environment `pypi`.
- In the GitHub repository's settings, create the environment `pypi`
  (optionally with required reviewers, to approve each release).

## Size

PyPI takes by default 100 MB a file and 10 GB a project. A wheel carries
libpandoc and is about 50 MB (Pyodide's about 19 MB); one release is about
730 MB, so the project's limit is reached after about 13 releases. Before
then, delete old releases' files (yanking frees nothing) or ask PyPI for a
higher limit.

## Each release

1. Set the version in `pyproject.toml` and `rust/Cargo.toml`, bring
   `rust/Cargo.lock` up to date, run `scripts/notices`, write the entry in
   `CHANGELOG.md`, commit, push; wait for CI.
2. A rehearsal: run the "Release" workflow by hand (`gh workflow run
   release.yml`). It runs all of CI, builds the source distribution, checks
   every file and builds from the source one; nothing is published.
3. `git tag v0.1.0 && git push origin v0.1.0`. The workflow checks that the tag
   is the package's version and that PyPI has a panir it accepts, runs CI,
   publishes to PyPI (a file already there is left) and makes the GitHub
   release with the CHANGELOG's entry.
