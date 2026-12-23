"""pandadown's formats (libpandoc-rs registers them): pfm and pandadown:NAME."""

import os

import pytest

import libpandoc as pandoc

needs_wasm = pytest.mark.skipif(not os.environ.get("LIBPANDOC_WASM"),
                                reason="LIBPANDOC_WASM names no libpandoc.wasm")


def test_pfm_is_read_and_written():
    assert pandoc.convert("==a==", from_="pfm+mark", to="html") == "<p><mark>a</mark></p>\n"
    doc = pandoc.read("# A {#b .c}\n\n- *d*\n", "pfm")
    text = pandoc.write(doc, to="pfm")
    assert isinstance(text, str) and pandoc.read(text, "pfm") == doc


def test_filters_and_fragments_with_pfm():
    seen = []

    def f(doc, conversion):
        seen.append(conversion.input_format)
        seen.extend(pandoc.read_many(["*x*"], from_="pfm"))

    assert pandoc.convert("*a*", from_="pfm", to="html", filters=[f]) == "<p><em>a</em></p>\n"
    assert "pfm" in str(seen[0]) and seen[1] == pandoc.read("*x*", "markdown")


def test_the_name_says_the_engine():
    for name in ("pandadown:commonmark_x", "pandoc:commonmark_x"):
        assert pandoc.convert("*a*", from_=name, to="html") == "<p><em>a</em></p>\n"
    assert pandoc.convert("*a*", from_="pfm", to="pandadown:gfm") == "*a*\n"
    assert pandoc.convert("*a*", from_="pfm", to="pandoc:docx").startswith(b"PK")
    with pytest.raises(pandoc.PandocError, match="nonesuch"):
        pandoc.convert("a", from_="pfm+nonesuch", to="html")


def test_pandadowns_html():
    text = "# A *b*\n\na\nb $x$\n\n``` py\nx = 1\n```\n"
    ours = pandoc.convert(text, from_="pfm", to="pandadown:html")
    assert ours == pandoc.convert(text, from_="pfm", to="html", html_math_method="mathjax",
                                  wrap="preserve", syntax_highlighting="none")
    with pytest.raises(pandoc.PandocError, match="fragment"):
        pandoc.convert(text, from_="pfm", to="pandadown:html", standalone=True)


@needs_wasm
def test_pfm_in_the_directory_sandbox():
    sandbox = {"read": []}
    assert pandoc.convert("==a==", from_="pfm+mark", to="html", sandbox=sandbox) == (
        "<p><mark>a</mark></p>\n")
    assert pandoc.convert("*a*", from_="html", to="pfm", sandbox=sandbox) == "\\*a\\*\n"
