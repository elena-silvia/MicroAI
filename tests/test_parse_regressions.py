"""Verify-phase regression tests for pdf-parsing (plan docs/plans/2026-11-24-pdf-parsing, amendment 1).

A1 / AC3 / V1-1: parse_document() must refuse every malformed page range with ValueError before
converter.convert() is called and must write no outputs (§3 rule 12: no silent coercion).
The converter is a FAKE at the Docling boundary; the registry and PDF bytes are fakes in tmp_path.
`ingest.parse` is imported inside the tests (Appendix B).
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from docling.datamodel.base_models import ConversionStatus
from docling_core.types.doc import DoclingDocument

PAGES = 87
BODY = b"%PDF-1.7 fake datasheet for regression tests\n"


class FakeConverter:
    """Fakes only DocumentConverter.convert (Docling 2.152 parameter names) and records calls."""

    def __init__(self):
        self.calls: list = []

    def convert(self, source, headers=None, raises_on_error=True, max_num_pages=sys.maxsize,
                max_file_size=sys.maxsize, page_range=(1, sys.maxsize)):
        self.calls.append(page_range)
        return SimpleNamespace(status=ConversionStatus.SUCCESS, document=DoclingDocument(name="fake"))


@pytest.fixture
def reg(tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "a.pdf").write_bytes(BODY)
    entry = {"id": "fake-ds", "vendor": "acme", "part": "X1", "doc_type": "datasheet", "revision": "Rev. 1",
             "url": "https://example.com/a.pdf", "filename": "a.pdf", "sha256": hashlib.sha256(BODY).hexdigest(),
             "pages": PAGES, "status": "ready"}
    sources = tmp_path / "sources.yaml"
    sources.write_text(yaml.safe_dump({"documents": [entry]}), encoding="utf-8")
    return {"sources_path": sources, "raw_dir": raw, "out_dir": tmp_path / "out"}


def _files(out: Path) -> list[str]:
    return sorted(p.name for p in out.rglob("*")) if out.exists() else []


MALFORMED = [
    pytest.param((True, True), id="bool-bool"),
    pytest.param((1, True), id="int-bool"),
    pytest.param((False, 1), id="false-int"),
    pytest.param((1.0, 2.0), id="integral-floats"),
    pytest.param((1.9, 2), id="float-truncation"),
    pytest.param(("3", "4"), id="str-items"),
    pytest.param("1-2", id="str-not-tuple"),
    pytest.param("12", id="two-char-str"),
    pytest.param((b"1", 2), id="bytes-item"),
    pytest.param(b"12", id="bytes-not-tuple"),
    pytest.param((), id="len0"),
    pytest.param((2,), id="len1"),
    pytest.param((1, 2, 3), id="len3"),
    pytest.param((1, float("inf")), id="inf"),
    pytest.param((1, float("nan")), id="nan"),
    pytest.param((0, 5), id="zero-start"),        # green control on current code (already ValueError)
    pytest.param((-1, 2), id="negative"),         # green control
    pytest.param((5, 3), id="start-gt-end"),      # green control
    pytest.param((PAGES, PAGES + 1), id="end-beyond-pages"),  # green control
]


@pytest.mark.parametrize("pages", MALFORMED)
def test_a1_malformed_page_tuple_refused(reg, pages):
    """A1 / AC3 / V1-1: a malformed page range given to parse_document -> ValueError; no convert; no files."""
    from ingest import parse
    fake = FakeConverter()
    with pytest.raises(ValueError):
        parse.parse_document("fake-ds", pages, converter=fake, **reg)
    assert fake.calls == []
    assert _files(reg["out_dir"]) == []


@pytest.mark.parametrize("pages", [(1, 1), (1, PAGES), (PAGES, PAGES)])
def test_a1_valid_int_tuple_still_converts(reg, pages):
    """A1 / AC3 / V1-1 (green control): valid int tuples, incl. the exact page count, convert with that range."""
    from ingest import parse
    fake = FakeConverter()
    result = parse.parse_document("fake-ds", pages, converter=fake, **reg)
    assert [tuple(c) for c in fake.calls] == [pages]
    assert all(type(x) is int for x in fake.calls[0])
    assert result.json_path.is_file() and result.md_path.is_file()
    assert result.stats["pages_requested"] == list(pages)
