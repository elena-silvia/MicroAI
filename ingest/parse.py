"""Parse registered PDFs with Docling into JSON + Markdown under data/parsed/.

Docling is imported only inside build_converter(), so importing this module stays light.
Run: python -m ingest.parse --doc ID [--pages A-B] | --all
"""
from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from ingest.download import RAW_DIR, ROOT, SOURCES, ChecksumError, load_sources, verify

PARSED_DIR = ROOT / "data" / "parsed"
PARSER_SETTINGS = {"do_ocr": False, "do_table_structure": True, "table_mode": "accurate", "do_cell_matching": True}
SOURCE_KEYS = ("id", "vendor", "part", "doc_type", "revision", "filename", "sha256")
HEADING_LABELS = {"section_header", "title"}

_RANGE_RE = re.compile(r"([0-9]+)(?:-([0-9]+))?")


class ParseError(Exception):
    """The document cannot be parsed (bad id, status, missing file, or a failed conversion)."""


def parse_page_range(text: str) -> tuple[int, int]:
    """'A-B' or 'A' (1-based, inclusive) -> (A, B). Raises ValueError when malformed."""
    match = _RANGE_RE.fullmatch(text.strip())
    if match is None:
        raise ValueError(f"invalid page range {text!r}: use 'A-B' or 'A' with whole numbers")
    start = int(match.group(1))
    end = int(match.group(2)) if match.group(2) is not None else start
    _check_range((start, end))
    return start, end


def _check_range(pages) -> tuple[int, int]:
    """Strict: exactly two real ints (no bool, float, str, bytes), 1 <= A <= B. No coercion."""
    if not isinstance(pages, (tuple, list)) or len(pages) != 2:
        raise ValueError(f"invalid page range {pages!r}: need a (start, end) pair of whole numbers")
    start, end = pages
    for value in (start, end):
        if type(value) is not int:
            raise ValueError(f"invalid page range {pages!r}: page numbers must be ints, got {type(value).__name__}")
    if start < 1 or start > end:
        raise ValueError(f"invalid page range {start}-{end}: need 1 <= A <= B")
    return start, end


def output_stem(doc_id: str, pages: tuple[int, int] | None) -> str:
    return doc_id if pages is None else f"{doc_id}__p{pages[0]}-{pages[1]}"


def find_source(doc_id: str, sources: list[dict]) -> dict:
    for entry in sources:
        if entry["id"] == doc_id:
            return entry
    known = ", ".join(sorted(entry["id"] for entry in sources))
    raise ParseError(f"unknown document id {doc_id!r}; known ids: {known}")


def build_converter():
    """A DocumentConverter whose PDF options match PARSER_SETTINGS (Docling imported here)."""
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions, TableFormerMode
    from docling.document_converter import DocumentConverter, PdfFormatOption

    options = PdfPipelineOptions()
    options.do_ocr = PARSER_SETTINGS["do_ocr"]
    options.do_table_structure = PARSER_SETTINGS["do_table_structure"]
    options.table_structure_options.mode = TableFormerMode(PARSER_SETTINGS["table_mode"])
    options.table_structure_options.do_cell_matching = PARSER_SETTINGS["do_cell_matching"]
    return DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)})


def _page_of(item, what: str) -> int:
    if not item.prov:
        raise ParseError(f"{what} has no page provenance")
    return item.prov[0].page_no


def summarize(doc) -> dict:
    """Tables (page, rows, cols, header) and section headings (text, level, page); no page furniture."""
    tables = []
    pages: set[int] = set()
    for table in doc.tables:
        page = _page_of(table, "table")
        pages.add(page)
        header = [str(col) for col in table.export_to_dataframe(doc=doc).columns]
        tables.append({"page": page, "rows": table.data.num_rows, "cols": table.data.num_cols, "header": header})
    headings = []
    for item in doc.texts:
        if item.prov:
            pages.add(item.prov[0].page_no)
        label = item.label.value
        if label not in HEADING_LABELS:
            continue
        level = 0 if label == "title" else item.level
        headings.append({"text": item.text, "level": level, "page": _page_of(item, f"heading {item.text!r}")})
    return {"tables": tables, "headings": headings, "pages": sorted(pages)}


@dataclass
class ParseResult:
    json_path: Path
    md_path: Path
    stats: dict


def _docling_version() -> str:
    for dist in ("docling-slim", "docling"):
        try:
            return importlib.metadata.version(dist)
        except importlib.metadata.PackageNotFoundError:
            continue
    raise ParseError("docling is not installed (pip install -r requirements-ingest.txt)")


def _write_atomic(outputs: dict[Path, str]) -> None:
    """Write every file to a temp name, then os.replace them all; clean the temps on any failure."""
    temps: dict[Path, Path] = {}
    try:
        for final, text in outputs.items():
            tmp = final.with_name(final.name + ".tmp")
            tmp.write_text(text, encoding="utf-8")
            temps[final] = tmp
        for final, tmp in temps.items():
            os.replace(tmp, final)
    finally:
        for tmp in temps.values():
            tmp.unlink(missing_ok=True)


def parse_document(doc_id: str, pages: tuple[int, int] | None = None, *, sources_path: Path = SOURCES,
                   raw_dir: Path = RAW_DIR, out_dir: Path = PARSED_DIR, converter=None) -> ParseResult:
    started = time.monotonic()
    entry = find_source(doc_id, load_sources(sources_path))
    if entry["status"] != "ready":
        raise ParseError(f"{doc_id}: status is {entry['status']!r}, only 'ready' documents can be parsed")
    pdf = raw_dir / entry["filename"]
    if not pdf.is_file():
        raise ParseError(f"{doc_id}: {pdf} not found; run `python -m ingest.download` first")
    verify(pdf, entry["sha256"])
    if pages is not None:
        pages = _check_range(pages)
        total = entry.get("pages")
        if type(total) is not int:
            raise ParseError(f"{doc_id}: registry 'pages' must be a whole number to check a page range, got {total!r}")
        if pages[1] > total:
            raise ValueError(f"page range {pages[0]}-{pages[1]} is beyond the document ({total} pages)")

    if converter is None:
        converter = build_converter()
    result = converter.convert(pdf, raises_on_error=True, page_range=pages or (1, sys.maxsize))
    status = getattr(result.status, "value", str(result.status))
    if status != "success":
        raise ParseError(f"{doc_id}: conversion status is {status!r}, expected 'success'")

    doc = result.document
    summary = summarize(doc)
    wrapper = {
        "source": {key: entry.get(key) for key in SOURCE_KEYS},
        "page_range": list(pages) if pages else None,
        "parser": {"name": "docling", "version": _docling_version(), "settings": PARSER_SETTINGS},
        "summary": summary,
        "document": doc.export_to_dict(),
    }
    stem = output_stem(doc_id, pages)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path, md_path = out_dir / f"{stem}.json", out_dir / f"{stem}.md"
    _write_atomic({json_path: json.dumps(wrapper, ensure_ascii=False, indent=1), md_path: doc.export_to_markdown()})
    stats = {"pages_requested": list(pages) if pages else None, "tables": len(summary["tables"]),
             "headings": len(summary["headings"]), "seconds": round(time.monotonic() - started, 2)}
    return ParseResult(json_path=json_path, md_path=md_path, stats=stats)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ingest.parse", description="Parse registered PDFs with Docling.")
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--doc", action="append", metavar="ID", help="document id (repeatable)")
    group.add_argument("--all", action="store_true", help="parse every ready document")
    ap.add_argument("--pages", metavar="A-B", help="page range (1-based, inclusive); needs exactly one --doc")
    args = ap.parse_args(argv)
    if args.pages is not None and not (args.doc and len(args.doc) == 1):
        ap.error("--pages is allowed only with exactly one --doc")

    try:
        pages = parse_page_range(args.pages) if args.pages is not None else None
        ids = args.doc if args.doc else [d["id"] for d in load_sources() if d["status"] == "ready"]
        for doc_id in ids:
            result = parse_document(doc_id, pages)
            s = result.stats
            shown = f"{pages[0]}-{pages[1]}" if pages else "all"
            print(f"{doc_id} pages={shown} tables={s['tables']} headings={s['headings']} "
                  f"seconds={s['seconds']} -> {result.json_path}")
    except (ParseError, ChecksumError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
