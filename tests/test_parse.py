"""Step 3 unit tests: PDF parsing with Docling (plan docs/plans/2026-11-24-pdf-parsing).

Docling models are never used here. The converter is a FAKE at the boundary the plan names
(`convert(source, raises_on_error=..., page_range=...)` returning an object with `.status` and
`.document`). `.status` uses the real `ConversionStatus`. `.document` is a REAL `DoclingDocument`
built programmatically (more faithful than a hand-made fake: it provides `tables`, `texts`,
`export_to_dict()`, `export_to_markdown()` and `export_to_dataframe(doc=...)` exactly as Docling does).

Sources are fake: a tmp `sources.yaml` and tiny fake PDF bytes in `tmp_path` (never real PDFs).
`ingest.parse` is imported inside each test (Appendix B) so the file collects on Base.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from docling.datamodel.base_models import ConversionStatus
from docling_core.types.doc import (
    BoundingBox,
    ContentLayer,
    DocItemLabel,
    DoclingDocument,
    ProvenanceItem,
    Size,
    TableCell,
    TableData,
)

ROOT = Path(__file__).resolve().parents[1]

EXPECTED_SETTINGS = {"do_ocr": False, "do_table_structure": True, "table_mode": "accurate", "do_cell_matching": True}
SOURCE_KEYS = ("id", "vendor", "part", "doc_type", "revision", "filename", "sha256")
GOOD_BYTES = b"%PDF-1.7\n% fake datasheet for unit tests\n"


# ---------------------------------------------------------------- helpers

def _parse():
    from ingest import parse  # inside the test: new module on Base (Appendix B)
    return parse


def _prov(page: int) -> ProvenanceItem:
    return ProvenanceItem(page_no=page, bbox=BoundingBox(l=0, t=10, r=10, b=0), charspan=(0, 1))


def _table(doc: DoclingDocument, page: int | None, rows: list[list[str]], header: bool) -> None:
    cells = []
    for i, row in enumerate(rows):
        for j, text in enumerate(row):
            cells.append(TableCell(start_row_offset_idx=i, end_row_offset_idx=i + 1,
                                   start_col_offset_idx=j, end_col_offset_idx=j + 1,
                                   text=text, column_header=header and i == 0))
    data = TableData(num_rows=len(rows), num_cols=len(rows[0]), table_cells=cells)
    doc.add_table(data=data, prov=_prov(page) if page is not None else None)


def make_doc() -> DoclingDocument:
    """A small real DoclingDocument; items deliberately NOT in page order.

    Expected summary:
      tables:   (p7, 3x3, ['Bit','Symbol','Reset']), (p4, 2x2, no column header -> ['0','1'])
      headings: ('34.6.1 USART configuration register', 2, p7), ('Big Title', 0, p5)
      pages:    [3, 4, 5, 7]  (the text without provenance contributes nothing)
    Page header / footer sit on p7 (a page that has content anyway), so `pages` does not
    depend on whether furniture counts.
    """
    doc = DoclingDocument(name="fake")
    for p in (3, 4, 5, 7):
        doc.add_page(page_no=p, size=Size(width=600, height=800))
    doc.add_text(label=DocItemLabel.PAGE_HEADER, text="UM11126 Chapter 34: LPC55S6x USART",
                 prov=_prov(7), content_layer=ContentLayer.FURNITURE)
    doc.add_heading("34.6.1 USART configuration register", level=2, prov=_prov(7))
    _table(doc, 7, [["Bit", "Symbol", "Reset"], ["0", "ENABLE", "0"], ["3:2", "DATALEN", "0x0"]], header=True)
    doc.add_title("Big Title", prov=_prov(5))
    doc.add_text(label=DocItemLabel.TEXT, text="Body text on page three.", prov=_prov(3))
    _table(doc, 4, [["a", "b"], ["c", "d"]], header=False)
    doc.add_text(label=DocItemLabel.TEXT, text="Text without provenance.")
    doc.add_text(label=DocItemLabel.PAGE_FOOTER, text="All information provided in this document is subject to legal disclaimers.",
                 prov=_prov(7), content_layer=ContentLayer.FURNITURE)
    return doc


EXPECTED_TABLES = [
    {"page": 4, "rows": 2, "cols": 2, "header": ["0", "1"]},
    {"page": 7, "rows": 3, "cols": 3, "header": ["Bit", "Symbol", "Reset"]},
]
EXPECTED_HEADINGS = [
    {"text": "Big Title", "level": 0, "page": 5},
    {"text": "34.6.1 USART configuration register", "level": 2, "page": 7},
]
EXPECTED_PAGES = [3, 4, 5, 7]


class FakeConverter:
    """Fakes only `DocumentConverter.convert` (same parameter names as Docling 2.152)."""

    def __init__(self, status=ConversionStatus.SUCCESS, document=None, exc: Exception | None = None):
        self.status, self.exc = status, exc
        self.document = document if document is not None else make_doc()
        self.calls: list[dict] = []

    def convert(self, source, headers=None, raises_on_error=True, max_num_pages=sys.maxsize,
                max_file_size=sys.maxsize, page_range=(1, sys.maxsize)):
        self.calls.append({"source": source, "raises_on_error": raises_on_error, "page_range": page_range})
        if self.exc is not None:
            raise self.exc
        return SimpleNamespace(status=self.status, document=self.document)


@dataclass
class Registry:
    sources: Path
    raw: Path
    out: Path
    docs: dict

    def kwargs(self, converter):
        return {"sources_path": self.sources, "raw_dir": self.raw, "out_dir": self.out, "converter": converter}


def _entry(doc_id, filename, sha, status="ready", pages=20, **extra):
    e = {"id": doc_id, "vendor": "acme", "part": "X1", "doc_type": "datasheet", "revision": "Rev. 9",
         "url": f"https://example.com/{filename}", "filename": filename, "sha256": sha,
         "pages": pages, "status": status}
    e.update(extra)
    return e


@pytest.fixture
def registry(tmp_path) -> Registry:
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "fake.pdf").write_bytes(GOOD_BYTES)
    (raw / "bad.pdf").write_bytes(GOOD_BYTES + b"tampered")
    (raw / "todo.pdf").write_bytes(GOOD_BYTES)
    (raw / "cli.pdf").write_bytes(GOOD_BYTES)
    good = hashlib.sha256(GOOD_BYTES).hexdigest()
    docs = [
        _entry("fake-ds", "fake.pdf", good),
        _entry("fake-bad", "bad.pdf", good),
        _entry("fake-missing", "missing.pdf", good),
        {"id": "fake-todo", "vendor": "acme", "part": "X1", "doc_type": "errata", "filename": "todo.pdf", "status": "todo"},
        # real registry ids, so CLI tests work whichever registry main() consults for ids
        _entry("esp32s3-ds", "cli.pdf", good, pages=87),
        _entry("lpc55s6x-ds", "bad.pdf", good, pages=135),
    ]
    sources = tmp_path / "sources.yaml"
    sources.write_text(yaml.safe_dump({"documents": docs}, sort_keys=False), encoding="utf-8")
    return Registry(sources=sources, raw=raw, out=tmp_path / "out" / "parsed", docs={d["id"]: d for d in docs})


def _files(out: Path) -> list[str]:
    return sorted(p.name for p in out.rglob("*")) if out.exists() else []


def _jsonable(obj):
    return json.loads(json.dumps(obj))


def _installed_docling_versions() -> set[str]:
    found = set()
    for dist in ("docling-slim", "docling"):
        try:
            found.add(importlib.metadata.version(dist))
        except importlib.metadata.PackageNotFoundError:
            pass
    return found


def _exit_code(main, argv) -> int:
    try:
        return main(argv)
    except SystemExit as exc:  # argparse errors exit through SystemExit(2)
        return exc.code


def _route_main(monkeypatch, parse, registry: Registry, fake: FakeConverter) -> None:
    """Make main() use the tmp registry and the fake converter (no real Docling, no data/parsed)."""
    original = parse.parse_document

    def routed(doc_id, pages=None, **_ignored):
        return original(doc_id, pages, **registry.kwargs(fake))

    monkeypatch.setattr(parse, "parse_document", routed)
    monkeypatch.setattr(parse, "build_converter", lambda: fake)


# ---------------------------------------------------------------- T1–T3 pure helpers

@pytest.mark.parametrize("text, expected", [("600-610", (600, 610)), ("12", (12, 12)), (" 3-5 ", (3, 5)), ("7-7", (7, 7))])
def test_t1_parse_page_range_valid(text, expected):
    """T1 / AC1: 'A-B' and 'A' forms (surrounding whitespace stripped) give (A, B) / (A, A)."""
    result = _parse().parse_page_range(text)
    assert result == expected
    assert isinstance(result, tuple) and all(type(x) is int for x in result)


@pytest.mark.parametrize("text", ["", "0-5", "5-3", "a-b", "1-2-3", "-5", "5-"])
def test_t2_parse_page_range_rejects(text):
    """T2 / AC3: malformed page ranges raise ValueError."""
    with pytest.raises(ValueError):
        _parse().parse_page_range(text)


@pytest.mark.parametrize("text", ["0", "   ", "1--2", "1,2", "1.5", "1 2", "x"])
def test_m2_parse_page_range_rejects_more_malformed(text):
    """M2 / AC3: more malformed forms (A < 1 single page, blank, double dash, separators, floats)."""
    with pytest.raises(ValueError):
        _parse().parse_page_range(text)


def test_t3_output_stem():
    """T3 / AC1: '<id>' for a whole document, '<id>__p<A>-<B>' for a page range."""
    parse = _parse()
    assert parse.output_stem("lpc55s6x-um", None) == "lpc55s6x-um"
    assert parse.output_stem("lpc55s6x-um", (640, 640)) == "lpc55s6x-um__p640-640"
    assert parse.output_stem("esp32s3-trm", (944, 956)) == "esp32s3-trm__p944-956"


def test_t4_find_source_unknown_id_lists_known(registry):
    """T4 / AC3: unknown id -> ParseError whose message lists the known ids."""
    from ingest.download import load_sources
    parse = _parse()
    sources = load_sources(registry.sources)
    assert parse.find_source("fake-ds", sources)["filename"] == "fake.pdf"
    with pytest.raises(parse.ParseError) as info:
        parse.find_source("nope-xyz", sources)
    for known in registry.docs:
        assert known in str(info.value)


# ---------------------------------------------------------------- T5 settings

def test_t5_build_converter_matches_settings():
    """T5 / AC2: OCR off, table structure on, TableFormer ACCURATE, cell matching on; == PARSER_SETTINGS."""
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import TableFormerMode
    from docling.document_converter import DocumentConverter
    parse = _parse()
    assert parse.PARSER_SETTINGS == EXPECTED_SETTINGS
    converter = parse.build_converter()
    assert isinstance(converter, DocumentConverter)
    opts = converter.format_to_options[InputFormat.PDF].pipeline_options
    assert opts.do_ocr is False
    assert opts.do_table_structure is True
    assert opts.table_structure_options.mode == TableFormerMode.ACCURATE
    assert opts.table_structure_options.do_cell_matching is True
    actual = {"do_ocr": opts.do_ocr, "do_table_structure": opts.do_table_structure,
              "table_mode": opts.table_structure_options.mode.value,
              "do_cell_matching": opts.table_structure_options.do_cell_matching}
    assert actual == parse.PARSER_SETTINGS


# ---------------------------------------------------------------- T6 happy path

def test_t6_parse_document_page_range_writes_wrapped_outputs(registry):
    """T6 / AC1: fake converter; both files under out_dir (created if absent), stem has the range,
    JSON keys exactly, source metadata from sources.yaml, parser block, converter call."""
    parse = _parse()
    fake = FakeConverter()
    result = parse.parse_document("fake-ds", (2, 3), **registry.kwargs(fake))

    assert isinstance(result, parse.ParseResult)
    assert result.json_path == registry.out / "fake-ds__p2-3.json"
    assert result.md_path == registry.out / "fake-ds__p2-3.md"
    assert result.json_path.is_file() and result.md_path.is_file()

    data = json.loads(result.json_path.read_text(encoding="utf-8"))
    assert set(data) == {"source", "page_range", "parser", "summary", "document"}
    entry = registry.docs["fake-ds"]
    for key in SOURCE_KEYS:
        assert data["source"][key] == entry[key], key
    assert data["page_range"] == [2, 3]
    assert data["parser"]["name"] == "docling"
    assert data["parser"]["settings"] == EXPECTED_SETTINGS == parse.PARSER_SETTINGS
    assert data["parser"]["version"] in _installed_docling_versions()
    assert sorted(data["summary"]["tables"], key=lambda t: t["page"]) == EXPECTED_TABLES
    assert sorted(data["summary"]["headings"], key=lambda h: h["page"]) == EXPECTED_HEADINGS
    assert data["summary"]["pages"] == EXPECTED_PAGES
    assert data["document"] == _jsonable(fake.document.export_to_dict())
    assert result.md_path.read_text(encoding="utf-8") == fake.document.export_to_markdown()

    assert len(fake.calls) == 1
    call = fake.calls[0]
    assert Path(call["source"]).resolve() == (registry.raw / "fake.pdf").resolve()
    assert call["raises_on_error"] is True
    assert tuple(call["page_range"]) == (2, 3)

    assert result.stats["pages_requested"] == [2, 3]
    assert result.stats["tables"] == 2 and result.stats["headings"] == 2
    assert isinstance(result.stats["seconds"], float) and result.stats["seconds"] >= 0
    assert set(result.stats) == {"pages_requested", "tables", "headings", "seconds"}


def test_t6b_parse_document_whole_document(registry):
    """T6b / AC1: no range -> stem '<id>', page_range null, convert gets (1, sys.maxsize)."""
    parse = _parse()
    fake = FakeConverter()
    result = parse.parse_document("fake-ds", **registry.kwargs(fake))
    assert result.json_path == registry.out / "fake-ds.json"
    assert result.md_path == registry.out / "fake-ds.md"
    data = json.loads(result.json_path.read_text(encoding="utf-8"))
    assert data["page_range"] is None
    assert result.stats["pages_requested"] is None
    assert tuple(fake.calls[0]["page_range"]) == (1, sys.maxsize)


def test_m1_no_leftover_temp_files(registry):
    """M1 / AC1: after success, out_dir holds exactly <stem>.json and <stem>.md (atomic write, no temp files)."""
    parse = _parse()
    parse.parse_document("fake-ds", (2, 3), **registry.kwargs(FakeConverter()))
    assert _files(registry.out) == ["fake-ds__p2-3.json", "fake-ds__p2-3.md"]


def test_m5_rerun_overwrites_existing_outputs(registry):
    """M5 / AC1: a second run over existing outputs succeeds and replaces them (no FileExistsError)."""
    parse = _parse()
    parse.parse_document("fake-ds", (2, 3), **registry.kwargs(FakeConverter()))
    doc2 = DoclingDocument(name="second")
    doc2.add_page(page_no=2, size=Size(width=600, height=800))
    doc2.add_heading("Second run heading", level=1, prov=_prov(2))
    result = parse.parse_document("fake-ds", (2, 3), **registry.kwargs(FakeConverter(document=doc2)))
    data = json.loads(result.json_path.read_text(encoding="utf-8"))
    assert data["summary"]["headings"] == [{"text": "Second run heading", "level": 1, "page": 2}]
    assert "Second run heading" in result.md_path.read_text(encoding="utf-8")
    assert _files(registry.out) == ["fake-ds__p2-3.json", "fake-ds__p2-3.md"]


# ---------------------------------------------------------------- T7–T10 refusals

def test_t7_checksum_mismatch_refused_before_convert(registry):
    """T7 / AC3: checksum mismatch -> download.ChecksumError; converter not called; no files."""
    from ingest.download import ChecksumError
    parse = _parse()
    fake = FakeConverter()
    with pytest.raises(ChecksumError):
        parse.parse_document("fake-bad", (1, 2), **registry.kwargs(fake))
    assert fake.calls == []
    assert _files(registry.out) == []


@pytest.mark.parametrize("doc_id, hint", [("fake-missing", "download"), ("fake-todo", None), ("unknown-id", None)])
def test_t8_missing_todo_unknown_refused(registry, doc_id, hint):
    """T8 / AC3: missing PDF (with downloader hint) / todo (even with a file) / unknown id -> ParseError; no convert; no files."""
    parse = _parse()
    fake = FakeConverter()
    with pytest.raises(parse.ParseError) as info:
        parse.parse_document(doc_id, **registry.kwargs(fake))
    if hint:
        assert hint in str(info.value).lower()
    assert fake.calls == []
    assert _files(registry.out) == []


def test_m6_path_like_id_refused(registry):
    """M6 / AC3: a path-like id is just an unknown id -> ParseError; nothing written anywhere."""
    parse = _parse()
    fake = FakeConverter()
    with pytest.raises(parse.ParseError):
        parse.parse_document("../raw/fake", **registry.kwargs(fake))
    assert fake.calls == []
    assert _files(registry.out) == []


def test_t9_page_range_beyond_document_refused(registry):
    """T9 / AC3: B > pages -> ValueError, no convert; B == pages is allowed (boundary)."""
    parse = _parse()
    fake = FakeConverter()
    with pytest.raises(ValueError):
        parse.parse_document("fake-ds", (20, 21), **registry.kwargs(fake))
    with pytest.raises(ValueError):
        parse.parse_document("fake-ds", (1, 10_000), **registry.kwargs(fake))
    assert fake.calls == []
    assert _files(registry.out) == []
    parse.parse_document("fake-ds", (20, 20), **registry.kwargs(fake))
    assert tuple(fake.calls[0]["page_range"]) == (20, 20)


@pytest.mark.parametrize("pages", [(0, 5), (5, 3), (-1, 2)])
def test_m3_malformed_tuple_range_refused(registry, pages):
    """M3 / AC3: a malformed range tuple given straight to parse_document -> ValueError; no convert; no files."""
    parse = _parse()
    fake = FakeConverter()
    with pytest.raises(ValueError):
        parse.parse_document("fake-ds", pages, **registry.kwargs(fake))
    assert fake.calls == []
    assert _files(registry.out) == []


@pytest.mark.parametrize("status", [s for s in ConversionStatus if s != ConversionStatus.SUCCESS], ids=lambda s: s.value)
def test_t10_non_success_status_refused(registry, status):
    """T10 / AC3: any status other than SUCCESS (incl. PARTIAL_SUCCESS, FAILURE) -> ParseError naming it; no files."""
    parse = _parse()
    with pytest.raises(parse.ParseError) as info:
        parse.parse_document("fake-ds", (1, 2), **registry.kwargs(FakeConverter(status=status)))
    message = str(info.value).lower()
    assert status.value in message or status.name.lower() in message
    assert _files(registry.out) == []


def test_m7_converter_exception_leaves_no_files(registry):
    """M7 / AC3: the converter raising (Docling's real ConversionError) propagates loudly; no files written."""
    from docling.exceptions import ConversionError
    parse = _parse()
    with pytest.raises((ConversionError, parse.ParseError)):
        parse.parse_document("fake-ds", (1, 2), **registry.kwargs(FakeConverter(exc=ConversionError("boom"))))
    assert _files(registry.out) == []


# ---------------------------------------------------------------- T11 summary

def test_t11_summarize_tables_headings_pages():
    """T11 / AC4: tables (page, rows, cols, header as str), headings only SECTION_HEADER (level) and
    TITLE (level 0), page headers/footers and body text excluded, pages sorted unique."""
    parse = _parse()
    summary = parse.summarize(make_doc())
    assert set(summary) == {"tables", "headings", "pages"}
    assert sorted(summary["tables"], key=lambda t: t["page"]) == EXPECTED_TABLES
    assert sorted(summary["headings"], key=lambda h: h["page"]) == EXPECTED_HEADINGS
    assert summary["pages"] == EXPECTED_PAGES
    for table in summary["tables"]:
        assert all(type(h) is str for h in table["header"])
    texts = [h["text"] for h in summary["headings"]]
    assert not any("legal disclaimers" in t or "UM11126" in t or "Body text" in t for t in texts)
    json.dumps(summary)  # plain JSON-serialisable values


def test_t11b_summarize_empty_document():
    """T11b / AC4: a document with no items -> empty lists."""
    assert _parse().summarize(DoclingDocument(name="empty")) == {"tables": [], "headings": [], "pages": []}


# ---------------------------------------------------------------- T12 CLI

def test_t12_main_single_doc_with_pages(registry, monkeypatch, capsys):
    """T12 / AC1: `--doc X --pages A-B` -> exit 0 and one report line ending with the JSON path."""
    parse = _parse()
    fake = FakeConverter()
    _route_main(monkeypatch, parse, registry, fake)
    assert _exit_code(parse.main, ["--doc", "esp32s3-ds", "--pages", "2-3"]) == 0
    out = capsys.readouterr().out
    line = re.compile(r"^esp32s3-ds pages=2-3 tables=2 headings=2 seconds=\S+ -> .*esp32s3-ds__p2-3\.json\s*$", re.M)
    assert line.search(out), out
    assert tuple(fake.calls[0]["page_range"]) == (2, 3)
    assert _files(registry.out) == ["esp32s3-ds__p2-3.json", "esp32s3-ds__p2-3.md"]


@pytest.mark.parametrize("argv", [
    ["--all", "--pages", "1-2"],
    ["--doc", "esp32s3-ds", "--doc", "fake-ds", "--pages", "1-2"],
    ["--doc", "esp32s3-ds", "--all"],
    [],
    ["--pages", "1-2"],
])
def test_t12_main_argument_errors_exit_2(registry, monkeypatch, argv):
    """T12 + M4 / AC1: --pages only with exactly one --doc; --doc/--all exclusive and required -> exit 2."""
    parse = _parse()
    fake = FakeConverter()
    _route_main(monkeypatch, parse, registry, fake)
    assert _exit_code(parse.main, argv) == 2
    assert fake.calls == []
    assert _files(registry.out) == []


@pytest.mark.parametrize("argv", [["--doc", "no-such-doc"], ["--doc", "lpc55s6x-ds", "--pages", "1-2"]],
                         ids=["unknown-id", "checksum-mismatch"])
def test_t12_main_refusals_exit_1(registry, monkeypatch, capsys, argv):
    """T12 / AC3: unknown id (ParseError) or checksum mismatch (ChecksumError) -> exit 1, message on stderr."""
    parse = _parse()
    fake = FakeConverter()
    _route_main(monkeypatch, parse, registry, fake)
    assert _exit_code(parse.main, argv) == 1
    err = capsys.readouterr().err
    assert err.strip(), "expected an error message on stderr"
    assert fake.calls == []
    assert _files(registry.out) == []


@pytest.mark.parametrize("pages", ["5-3", "0-2", "abc"])
def test_m4_main_malformed_pages_fails(registry, monkeypatch, pages):
    """M4 / AC3: malformed --pages fails (exit 1 via ValueError, or 2 if argparse validates it); nothing converted."""
    parse = _parse()
    fake = FakeConverter()
    _route_main(monkeypatch, parse, registry, fake)
    assert _exit_code(parse.main, ["--doc", "esp32s3-ds", "--pages", pages]) in (1, 2)
    assert fake.calls == []
    assert _files(registry.out) == []


# ---------------------------------------------------------------- dependency boundary

def _modules_after_import(module: str) -> list[str]:
    code = (f"import sys; sys.path.insert(0, {str(ROOT)!r}); import {module}; "
            "import json; print(json.dumps(sorted(m for m in sys.modules if m == 'docling' or m.startswith('docling.'))))")
    proc = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip())


def test_m8_importing_parse_does_not_load_docling():
    """M8 / AC2 + §8: Docling is imported inside build_converter, so `import ingest.parse` stays light."""
    assert _modules_after_import("ingest.parse") == []


def test_m9_agent_and_web_never_load_docling():
    """M9 / §8 (GREEN CONTROL, passes on Base): runtime packages never import Docling."""
    assert _modules_after_import("agent") == []
    assert _modules_after_import("web") == []
