"""Chunk parsed Docling JSON (data/parsed/<stem>.json) into data/chunks/<stem>.jsonl.

Pure JSON: the step-3 wrapper is read as plain dicts, Docling is never imported. The tokenizer is imported
inside load_token_counter() only, so importing this module stays light.

Five passes (plan docs/plans/2026-12-04-chunking §4):
  1. linearize  - resolve `$ref`s depth-first over `body` into a flat element list
  2. denoise    - furniture, page headers/footers, markers, ESP boilerplate, running headers, captionless pictures
  3. structure  - section stack from heading numbers, register blocks, `Table N.` headings as captions,
                  continued-table merging, bit-grid tables dropped inside register blocks
  4. assemble   - text packed toward target_tokens; tables / registers split by row / field within max_tokens
  5. emit       - breadcrumb + text, token counts, oversize flag, chunk ids

Run: python -m ingest.chunk --parsed PATH [--parsed PATH ...] | --all [--max-tokens N] [--target-tokens N]
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Callable

from ingest.parse import PARSED_DIR, ROOT

CHUNKS_DIR: Path = ROOT / "data" / "chunks"
EMBED_MODEL = "BAAI/bge-small-en-v1.5"
DEFAULT_MAX_TOKENS = 512
DEFAULT_TARGET_TOKENS = 350

SCHEMA_NAME = "DoclingDocument"
BREADCRUMB_SEP = " › "
RUNNING_HEADER_MIN_PAGES = 3          # same text on >= this many distinct pages is a running header
SKIPPED_LABELS = {"page_header", "page_footer"}
HEADING_LABELS = {"section_header", "title"}
SOURCE_KEYS = ("id", "vendor", "part", "doc_type", "revision", "sha256")

# Removed wherever they occur in body text, captions and table cells (AC2, amendment 1 CR-1b).
NOISE_PATTERNS = (
    r"Continued on the next page\s*(?:\.\.\.|…)?",
    r"Continued from the previous page\s*(?:\.\.\.|…)?",
    r"Cont['’]d on next page",
    r"Submit Documentation Feedback",
    r"Espressif Systems",
    r"ESP32[-\w]* TRM \(Version [^)]*\)",
)
# Continuation suffix at the end of a caption (`…continued`, `- cont'd from previous page`, `(continued)`).
CONTINUATION_SUFFIX = r"\s*(?:(?:…|\.\.\.)\s*continued|-\s*cont['’]d from previous page|\(continued\))\s*$"

_NOISE_RES = tuple(re.compile(p, re.IGNORECASE) for p in NOISE_PATTERNS)
_SUFFIX_RE = re.compile(CONTINUATION_SUFFIX, re.IGNORECASE)
_WS_RE = re.compile(r"\s+")
_REF_RE = re.compile(r"#/(texts|tables|pictures|groups)/(0|[1-9][0-9]*)")
_SECTION_RE = re.compile(r"(\d+(?:\.\d+)*)\.?\s+\S")
_REGISTER_RE = re.compile(r"Register\s+\d+(?:\.\d+)*\.?\s+([A-Za-z][A-Za-z0-9_]*)\s*\((0x[0-9A-Fa-f]+)\)")
_CAPTION_RE = re.compile(r"(?:Table|Figure|Fig\.?)\s*\d")
_TABLE_CAPTION_RE = re.compile(r"Table\s+(\d+(?:[.\-]\d+)*)")
_TABLE_REGISTER_RE = re.compile(r"\(([A-Za-z][A-Za-z0-9_]*)\s*(?:,|-|–)\s*offset\s+(0x[0-9A-Fa-f]+)\)")
_BIT_NUMBERS_RE = re.compile(r"\d+(?:\s+\d+)*")
_RESET_VALUES_RE = re.compile(r"(?:\d+(?:\s+\d+)*)?(?:\s*Reset)?")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=\S)")


class ChunkError(Exception):
    """The parsed document is malformed (missing keys, wrong schema, dangling $ref, no page provenance)."""


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    doc_id: str
    vendor: str
    part: str
    doc_type: str
    revision: str
    page_start: int
    page_end: int
    section_path: tuple[str, ...]
    chunk_type: str                 # "text" | "table" | "register"
    text: str
    embed_text: str                 # breadcrumb line + "\n" + text
    n_tokens: int                   # count_tokens(embed_text)
    oversize: bool                  # a single row / sentence / field that alone exceeds max_tokens
    table_id: str | None
    register_name: str | None
    register_address: str | None
    source_sha256: str
    parser_version: str

    def to_dict(self) -> dict:
        out = {f.name: getattr(self, f.name) for f in fields(self)}
        out["section_path"] = list(self.section_path)
        return out


@dataclass
class ChunkResult:
    jsonl_path: Path
    stats: dict


# ---------------------------------------------------------------- argument validation (lesson L1)

def _check_budget(max_tokens, target_tokens) -> None:
    for name, value in (("max_tokens", max_tokens), ("target_tokens", target_tokens)):
        if type(value) is not int:
            raise ValueError(f"{name} must be a whole number (int), got {type(value).__name__} {value!r}")
        if value < 1:
            raise ValueError(f"{name} must be >= 1, got {value}")
    if target_tokens > max_tokens:
        raise ValueError(f"target_tokens ({target_tokens}) must be <= max_tokens ({max_tokens})")


def _check_counter(count_tokens) -> None:
    if not callable(count_tokens):
        raise ValueError(f"count_tokens must be callable, got {type(count_tokens).__name__}")


def _check_path(name: str, value) -> None:
    if not isinstance(value, (str, Path)):
        raise ValueError(f"{name} must be a str or Path, got {type(value).__name__}")


def section_level(heading: str) -> int | None:
    """Level from the heading number: '34.6.1 X' -> 3, '33 Foo' -> 1; non-numbered -> None."""
    if not isinstance(heading, str):
        raise ValueError(f"heading must be a str, got {type(heading).__name__}")
    m = _SECTION_RE.match(heading.strip())
    return len(m.group(1).split(".")) if m else None


def _section_number(heading: str) -> tuple[int, ...]:
    return tuple(int(p) for p in _SECTION_RE.match(heading.strip()).group(1).split("."))


# ---------------------------------------------------------------- pass 1: linearize

class _El:
    """One linearized body element (text, heading, table or picture), or one page fragment of a multi-page item.

    top: vertical position of the element's top edge as a 'height' (larger = higher on the page), or None when the
    bbox is missing; in_list: inside a list group; frag: a per-page fragment of an item spanning several pages."""
    __slots__ = ("kind", "label", "text", "lo", "hi", "rows", "skips", "flags", "caption", "cont", "index",
                 "top", "in_list", "frag")

    def __init__(self, kind, label, text, lo, hi, rows=None, flags=None, caption=None, index=None, top=None,
                 in_list=False, frag=False, skips=None):
        self.kind, self.label, self.text, self.lo, self.hi = kind, label, text, lo, hi
        self.rows, self.flags, self.caption, self.cont, self.index = rows, flags, caption, False, index
        self.top, self.in_list, self.frag, self.skips = top, in_list, frag, skips


def _height(prov_entry: dict) -> float | None:
    """Top edge of a prov bbox as a height (larger = higher). BOTTOMLEFT: t; TOPLEFT: -t; unknown -> None.
    Amendment 5 (V3-2): a bbox with any non-finite coordinate (NaN, inf) among l/t/r/b is unknown."""
    box = prov_entry.get("bbox")
    if not isinstance(box, dict):
        return None
    t = box.get("t")
    if isinstance(t, bool) or not isinstance(t, (int, float)):
        return None
    for k in ("l", "t", "r", "b"):
        v = box.get(k)
        if isinstance(v, float) and not math.isfinite(v):
            return None
    origin = box.get("coord_origin")
    if origin == "BOTTOMLEFT":
        return float(t)
    if origin == "TOPLEFT":
        return -float(t)
    return None


def _fragments(item: dict, ref: str, text: str) -> list[tuple[str, int, float | None]]:
    """Split a text item whose prov spans several pages into per-page fragments by prov charspan (end exclusive).
    Returns [(fragment text, page, top)] in prov order.

    Docling charspans index `orig`; `text` is `orig` without a leading list marker ('· ', '- ', '1. '), so spans
    are shifted by that prefix. Rules (amendments 4 and 5, V2-3 / O-1):
    - every span is in range with start <= end, and starts at or after the previous span's end (text order, no
      overlap; touching is fine);
    - consecutive entries on the same page form ONE fragment for that page, positioned by the union of their boxes
      (highest top; unknown if any box is unknown); a page never reappears after a different page, and pages never
      decrease;
    - text outside the spans (before, between, after) may only be whitespace (or the list marker).
    Anything else raises ChunkError: text is never duplicated, reordered or guessed."""
    orig = item.get("orig")
    base = orig if isinstance(orig, str) and orig.endswith(text) else text
    off = len(base) - len(text)

    def gap_ok(a, b):
        return all(ch.isspace() for ch in base[max(a, off):b])

    frags: list[list] = []                     # [page, start, end, top]
    prev_end = 0
    for p in item["prov"]:
        span, page = p.get("charspan"), p["page_no"]
        if (not isinstance(span, list) or len(span) != 2 or any(type(x) is not int for x in span)
                or not 0 <= span[0] <= span[1] <= len(base)):
            raise ChunkError(f"{ref}: multi-page item with an invalid charspan {span!r} (text length {len(base)})")
        if span[0] < prev_end:
            raise ChunkError(f"{ref}: charspan {span!r} on page {page} overlaps or precedes the previous span "
                             f"(ending at {prev_end})")
        if not gap_ok(prev_end, span[0]):
            raise ChunkError(f"{ref}: text before charspan {span!r} on page {page} is not covered by any span")
        top = _height(p)
        if frags and page == frags[-1][0]:     # same page as the previous entry: extend that fragment
            f = frags[-1]
            f[2] = span[1]
            f[3] = max(f[3], top) if f[3] is not None and top is not None else None
        elif frags and page < frags[-1][0] or any(f[0] == page for f in frags):
            raise ChunkError(f"{ref}: multi-page item lists page {page} after page {frags[-1][0]} "
                             "(pages must increase; a page may not reappear after another page)")
        else:
            frags.append([page, span[0], span[1], top])
        prev_end = span[1]
    if not gap_ok(prev_end, len(base)):
        raise ChunkError(f"{ref}: text after the last charspan (from {prev_end}) is not covered by any span")
    return [(text[max(s - off, 0):max(e - off, 0)], page, top) for page, s, e, top in frags]


def _require(mapping, key, kind, where):
    if not isinstance(mapping, dict) or key not in mapping:
        raise ChunkError(f"{where}: missing '{key}'")
    value = mapping[key]
    if not isinstance(value, kind):
        raise ChunkError(f"{where}: '{key}' must be {kind.__name__}, got {type(value).__name__}")
    return value


def _resolve(doc: dict, child, where: str):
    if not isinstance(child, dict) or "$ref" not in child:
        raise ChunkError(f"{where}: child without $ref: {child!r:.80}")
    ref = child["$ref"]
    if not isinstance(ref, str):
        raise ChunkError(f"{where}: $ref must be a string, got {ref!r:.40}")
    m = _REF_RE.fullmatch(ref)
    if not m:
        raise ChunkError(f"{where}: unsupported $ref {ref!r:.60}")
    kind, idx = m.group(1), int(m.group(2))
    items = doc[kind]
    if idx >= len(items):
        raise ChunkError(f"{where}: dangling $ref {ref} ({len(items)} {kind})")
    item = items[idx]
    if not isinstance(item, dict):
        raise ChunkError(f"{ref}: item is not an object")
    return kind, idx, ref, item


def _pages(item: dict, ref: str) -> tuple[int, int]:
    prov = item.get("prov")
    if not isinstance(prov, list) or not prov:
        raise ChunkError(f"{ref}: element without page provenance")
    pages = []
    for p in prov:
        if not isinstance(p, dict) or type(p.get("page_no")) is not int:
            raise ChunkError(f"{ref}: provenance without an integer page_no")
        pages.append(p["page_no"])
    return min(pages), max(pages)


def _children(item: dict, ref: str) -> list:
    children = item.get("children", [])
    if not isinstance(children, list):
        raise ChunkError(f"{ref}: 'children' must be a list")
    return children


def _captions(doc: dict, item: dict, ref: str) -> tuple[str | None, set]:
    caps = item.get("captions", [])
    if not isinstance(caps, list):
        raise ChunkError(f"{ref}: 'captions' must be a list")
    texts, keys = [], set()
    for cap in caps:
        kind, idx, cref, citem = _resolve(doc, cap, f"{ref} caption")
        if kind != "texts":
            raise ChunkError(f"{ref}: caption {cref} is not a text item")
        texts.append(_require(citem, "text", str, cref))
        keys.add((kind, idx))
    return (" ".join(texts) if texts else None), keys


def _merged_continuation(cell: dict, col: int) -> bool:
    """True for grid column `col` repeating a real Docling merged cell (col_span > 1) that starts left of it."""
    span, start = cell.get("col_span"), cell.get("start_col_offset_idx")
    return type(span) is int and span > 1 and type(start) is int and col > start


def _linearize(doc: dict) -> list[_El]:
    """Depth-first over body: skips the furniture layer, page headers/footers and picture children."""
    body = _require(doc, "body", dict, "document")
    out: list[_El] = []
    seen: set = set()
    consumed: set = set()                       # caption items already attached to their table
    work = [(c, "#/body", False) for c in reversed(_children(body, "#/body"))]
    while work:
        child, parent, in_list = work.pop()
        kind, idx, ref, item = _resolve(doc, child, parent)
        key = (kind, idx)
        if key in consumed:
            continue
        if key in seen:
            raise ChunkError(f"{ref}: referenced twice in the body tree")
        seen.add(key)
        if item.get("content_layer", "body") != "body":
            continue
        push = True
        child_in_list = in_list
        if kind == "groups":
            child_in_list = in_list or "list" in str(item.get("label", ""))
        elif kind == "texts":
            label = item.get("label")
            if label in SKIPPED_LABELS:
                continue
            text = _require(item, "text", str, ref)
            lo, hi = _pages(item, ref)
            ekind = "heading" if label in HEADING_LABELS else "text"
            if lo != hi:                        # amendment 2 (V1-1): one element per page fragment
                for ftext, page, top in _fragments(item, ref, text):
                    out.append(_El(ekind, label, ftext, page, page, top=top, in_list=in_list, frag=True))
            else:
                out.append(_El(ekind, label, text, lo, hi, top=_height(item["prov"][0]), in_list=in_list))
        elif kind == "tables":
            lo, hi = _pages(item, ref)
            data = _require(item, "data", dict, ref)
            grid = _require(data, "grid", list, f"{ref}.data")
            rows, skips, flags = [], [], []
            for r, grow in enumerate(grid):
                if not isinstance(grow, list):
                    raise ChunkError(f"{ref}: grid row {r} is not a list")
                cells = [_require(cell, "text", str, f"{ref} cell {r}") for cell in grow]
                rows.append(cells)
                skips.append([_merged_continuation(cell, c) for c, cell in enumerate(grow)])
                flags.append(any(cell.get("column_header") is True for cell in grow))
            caption, keys = _captions(doc, item, ref)
            consumed |= keys
            out.append(_El("table", "table", "", lo, hi, rows=rows, flags=flags, caption=caption, index=idx,
                           top=_height(item["prov"][0]), in_list=in_list, skips=skips))
        elif kind == "pictures":
            lo, hi = _pages(item, ref)
            caption, _ = _captions(doc, item, ref)
            out.append(_El("picture", "picture", "", lo, hi, caption=caption, top=_height(item["prov"][0]),
                           in_list=in_list))
            push = False                        # picture children are diagram text (register bit diagrams)
        if push:
            work.extend((c, ref, child_in_list) for c in reversed(_children(item, ref)))
    return out


# ---------------------------------------------------------------- pass 2: denoise

def _strip_noise(text: str) -> str:
    """Remove noise strings wherever they occur and collapse whitespace."""
    for rx in _NOISE_RES:
        text = rx.sub(" ", text)
    return _WS_RE.sub(" ", text).strip()


def _clean(text: str) -> tuple[str, bool]:
    """_strip_noise, then strip a continuation suffix. Returns (text, was_continued)."""
    text = _strip_noise(text)
    m = _SUFFIX_RE.search(text)
    if m:
        return text[:m.start()].rstrip(), True
    return text, False


def _exempt_from_running(text: str) -> bool:
    """Numbered headings, register headings and table/figure captions are never running headers."""
    return (section_level(text) is not None or _REGISTER_RE.fullmatch(text) is not None
            or _CAPTION_RE.match(text) is not None)


def _is_register_heading(el: _El) -> bool:
    return el.kind != "table" and _REGISTER_RE.fullmatch(el.text) is not None


def _relocate_fragments(kept: list[_El]) -> None:
    """Amendment 2 (V1-1): a page fragment of a multi-page item lying below a register heading on its page belongs to
    the last such heading above it, whatever the reading order. Moves it right after that heading (and after the
    following same-page elements that lie above it). Equal or unknown positions never count as above."""
    heads = [el for el in kept if _is_register_heading(el) and el.top is not None]
    for frag in [el for el in kept if el.frag and el.top is not None]:
        above = [h for h in heads if h.lo == frag.lo and h.top > frag.top]
        if not above:
            continue
        head = min(above, key=lambda h: h.top)          # the closest heading above = the last one above it
        kept.remove(frag)
        i = next(k for k, el in enumerate(kept) if el is head) + 1
        while i < len(kept) and kept[i].lo == frag.lo and kept[i].top is not None and kept[i].top > frag.top:
            i += 1
        kept.insert(i, frag)


def _in_register_mask(kept: list[_El]) -> set:
    """ids of elements inside a register block (after a register heading, before the next other heading)."""
    inside, open_ = set(), False
    for el in kept:
        if _is_register_heading(el):
            open_ = True
        elif el.kind == "heading" and not _TABLE_CAPTION_RE.match(el.text):
            open_ = False
        elif open_:
            inside.add(id(el))
    return inside


def _running_headers(kept: list[_El]) -> set:
    """Amendment 2/3 (V1-2, CR-3): text on >= RUNNING_HEADER_MIN_PAGES distinct pages (not exempt) whose every
    occurrence sits at the top or bottom edge of its page by bbox (only other candidates above it, or only other
    candidates below it; equal positions are neither above nor below; an unknown position, its own or a compared
    item's, is never an edge), and none of whose occurrences is
    inside a register block or a list group."""
    pages: dict[str, set] = {}
    for el in kept:
        if el.kind != "table" and not _exempt_from_running(el.text):
            pages.setdefault(el.text, set()).add(el.lo)
    cands = {t for t, p in pages.items() if len(p) >= RUNNING_HEADER_MIN_PAGES}
    if not cands:
        return set()
    inside = _in_register_mask(kept)
    by_page: dict[int, list] = {}
    for el in kept:
        by_page.setdefault(el.lo, []).append(el)

    def is_cand(el):
        return el.kind != "table" and el.text in cands

    def at_edge(x):
        # amendment 4 (V2-2): an unknown position (own or of a compared item) is never a page edge
        others = [o.top for o in by_page[x.lo] if o is not x and not is_cand(o)]
        if x.top is None or any(t is None for t in others):
            return False
        return not any(t > x.top for t in others) or not any(t < x.top for t in others)

    running = set()
    for text in sorted(cands):
        occ = [el for el in kept if el.kind != "table" and el.text == text]
        if any(el.in_list or id(el) in inside for el in occ):
            continue
        if all(at_edge(el) for el in occ):
            running.add(text)
    return running


def _denoise(elements: list[_El]) -> tuple[list[_El], int]:
    """Returns (kept elements, number of running-header items dropped)."""
    kept: list[_El] = []
    for el in elements:
        if el.kind in ("text", "heading"):
            el.text, el.cont = _clean(el.text)
            if el.text:
                kept.append(el)
        elif el.kind == "picture":
            if el.caption is not None:
                el.caption, _ = _clean(el.caption)
            if el.caption:                      # captionless pictures (logos, bit diagrams) are dropped
                el.text = el.caption
                kept.append(el)
        else:
            if el.caption is not None:
                el.caption, el.cont = _clean(el.caption)
                el.caption = el.caption or None
            el.rows = [[_strip_noise(cell) for cell in row] for row in el.rows]
            kept.append(el)

    _relocate_fragments(kept)
    running = _running_headers(kept)
    out = [el for el in kept if el.kind == "table" or el.text not in running]
    return out, len(kept) - len(out)


# ---------------------------------------------------------------- pass 3: structure

@dataclass
class _TextBlock:
    path: tuple
    units: list = field(default_factory=list)      # (text, lo, hi)


@dataclass
class _TableBlock:
    path: tuple
    index: int
    caption: str | None
    header: list                                     # header rows (cell lists)
    rows: list = field(default_factory=list)         # (cells, merged-continuation flags, lo, hi)
    lo: int = 0
    hi: int = 0


@dataclass
class _RegisterBlock:
    path: tuple
    heading: str
    name: str
    address: str
    lo: int
    units: list = field(default_factory=list)       # (text, lo, hi)


def _is_bit_grid(rows: list) -> bool:
    """ESP register bit diagram (amendment 1 CR-1c, tightened by amendment 2 V1-3): row 0 holds bit positions 0-63,
    non-increasing across the columns (a cell may hold several, e.g. '29 28'); the last row holds reset digits
    and/or 'Reset'."""
    if len(rows) < 2:
        return False
    first = [c for c in rows[0] if c]
    last = [c for c in rows[-1] if c]
    if not first or not last or not all(_BIT_NUMBERS_RE.fullmatch(c) for c in first):
        return False
    bits = [int(n) for c in first for n in c.split()]
    if len(bits) < 2 or any(b > 63 for b in bits) or any(a < b for a, b in zip(bits, bits[1:])):
        return False
    return all(_RESET_VALUES_RE.fullmatch(c) for c in last)


def _table_number(caption: str | None) -> str | None:
    m = _TABLE_CAPTION_RE.match(caption or "")
    return m.group(1) if m else None


def _header_rows(rows: list, flags: list) -> int:
    n = 0
    while n < len(rows) and flags[n]:
        n += 1
    return n


def _continues(prev: _TableBlock, el: _El, adjacent: bool) -> bool:
    """AC4 (amendment 1, CR-1e): continuation caption of prev's caption, or no caption + same header + adjacent."""
    if el.caption is not None:
        if prev.caption is None or not (el.cont or el.caption == prev.caption):
            return False                                    # its own new caption: never merged
        same = (_table_number(el.caption) == _table_number(prev.caption) if _table_number(el.caption)
                else el.caption == prev.caption)
        return same and prev.hi <= el.lo <= prev.hi + 1
    n = _header_rows(el.rows, el.flags)
    return (adjacent and n > 0 and el.rows[:n] == prev.header and el.lo == prev.hi + 1)


def _structure(elements: list[_El]) -> list:
    blocks: list = []
    stack: list = []                 # (number tuple | None, heading text)
    run: _TextBlock | None = None
    reg: _RegisterBlock | None = None
    last_table: _TableBlock | None = None
    adjacent = False                 # nothing but noise since last_table

    def path():
        return tuple(t for _, t in stack)

    i = 0
    while i < len(elements):
        el = elements[i]
        i += 1
        if el.kind == "table":
            if reg is not None and _is_bit_grid(el.rows):
                continue                                    # bit diagram: step 5 material, not a chunk
            run = None
            pairs = list(zip(el.rows, el.skips))
            if last_table is not None and _continues(last_table, el, adjacent):
                h = len(last_table.header)
                if h and el.rows[:h] == last_table.header:
                    pairs = pairs[h:]                       # repeated header row of the continuation part
                last_table.rows.extend((r, s, el.lo, el.hi) for r, s in pairs)
                last_table.hi = max(last_table.hi, el.hi)
            else:
                n = _header_rows(el.rows, el.flags)
                last_table = _TableBlock(path(), el.index, el.caption, el.rows[:n],
                                         [(r, s, el.lo, el.hi) for r, s in pairs[n:]], el.lo, el.hi)
                blocks.append(last_table)
            adjacent = True
            continue

        text = el.text
        m = _REGISTER_RE.fullmatch(text)
        if m:                                               # any label, incl. picture captions (CR-1d)
            if reg is not None and (reg.name, reg.address) == (m.group(1), m.group(2)):
                continue                                    # repeat of the open register's heading
            run, last_table = None, None
            reg = _RegisterBlock(path(), text, m.group(1), m.group(2), el.lo)
            blocks.append(reg)
            continue

        if (el.kind == "heading" or el.label == "caption") and _TABLE_CAPTION_RE.match(text):
            nxt = elements[i] if i < len(elements) else None
            if nxt is not None and nxt.kind == "table" and nxt.caption is None:
                nxt.caption, nxt.cont = text, el.cont      # 'Table N.' heading = caption of the next table
                continue
            el = _El("text", "caption", text, el.lo, el.hi)  # no table to caption: keep as a paragraph

        if el.kind == "heading":
            run, reg, last_table = None, None, None
            while stack and stack[-1][0] is None:
                stack.pop()
            if section_level(text) is None:
                stack.append((None, text))
            else:
                num = _section_number(text)
                while stack and not (len(stack[-1][0]) < len(num) and num[:len(stack[-1][0])] == stack[-1][0]):
                    stack.pop()
                stack.append((num, text))
            continue

        adjacent = False                                    # a paragraph (or figure caption) in between
        if reg is not None:
            reg.units.append((text, el.lo, el.hi))
        else:
            if run is None:
                run = _TextBlock(path())
                blocks.append(run)
            run.units.append((text, el.lo, el.hi))
    return blocks


# ---------------------------------------------------------------- passes 4-5: assemble and emit

def _dot(text: str) -> str:
    """End a value with a period unless it already ends with punctuation."""
    text = text.strip()
    return text if not text or text[-1] in ".!?:;" else text + "."


def _header_names(header: list, ncol: int) -> list[str]:
    """One name per column: the distinct non-empty header-row texts of that column, top to bottom."""
    names = []
    for c in range(ncol):
        parts: list[str] = []
        for row in header:
            v = row[c] if c < len(row) else ""
            if v and (not parts or parts[-1] != v):
                parts.append(v)
        names.append(" ".join(parts))
    return names


def _generic_lines(names: list, rows: list) -> list:
    """AC6 generic table: '- <Header>: <value>; ...' per row; empty cells omitted; a real merged cell (col_span > 1)
    written once; a merged cell spanning the whole row is written alone."""
    out = []
    for cells, skips, lo, hi in rows:
        vals = [(c, v) for c, v in enumerate(cells) if v and not skips[c]]
        if not vals:
            continue
        if len(vals) == 1 and len(cells) > 1 and all(skips[c] for c in range(len(cells)) if c != vals[0][0]):
            out.append((f"- {vals[0][1]}", lo, hi))       # section row: one cell spanning all columns
            continue
        parts = [f"{names[c]}: {v}" if c < len(names) and names[c] else v for c, v in vals]
        out.append(("- " + "; ".join(parts), lo, hi))
    return out


_BIT_COL_RE = re.compile(r"bits?", re.IGNORECASE)
_NAME_COL_RE = re.compile(r"symbol|name", re.IGNORECASE)
_VALUE_COL_RE = re.compile(r"values?", re.IGNORECASE)
_DESC_COL_RE = re.compile(r"description", re.IGNORECASE)
_RESET_COL_RE = re.compile(r"reset(?:\s+value)?", re.IGNORECASE)
_EMPTY_SYMBOLS = {"", "-", "–", "—"}


def _col(names: list, rx) -> int | None:
    return next((c for c, n in enumerate(names) if rx.fullmatch(n.strip())), None)


def _resolve_merges(cells: list, skips: list, desc_c: int | None, bit_c: int) -> list:
    """Amendment 5 (V3-1): read each real Docling merged cell (col_span > 1) once. Columns it covers are blanked.
    CR-5 reading (provisional, to be confirmed at G2): a merge that starts after the Bit column and covers the
    Description column is the description, so its text never becomes a symbol, value option or reset."""
    eff = [c if not (k < len(skips) and skips[k]) else "" for k, c in enumerate(cells)]
    k = 0
    while k < len(cells):
        end = k
        while end + 1 < len(cells) and end + 1 < len(skips) and skips[end + 1]:
            end += 1
        if end > k and desc_c is not None and k != bit_c and k < desc_c <= end:
            eff[desc_c], eff[k] = eff[k], ""
        k = end + 1
    return eff


def _register_table_lines(names: list, rows: list, bit_c: int, name_c: int) -> list:
    """AC6 register table: one line per field (rows grouped by bit + symbol, merged cells resolved):
    '- Bit(s) <b>, <SYM> (reset <r1>, <r2>): <description>. Value <v>: <text>. ...'; reserved:
    '- Bit(s) <b> (reset <r>): Reserved. ... Value <v>: <text>.'. Amendment 4 (V2-1): no source cell is dropped:
    every Value cell and every distinct Reset cell (source order, duplicates once) is written, also on reserved
    lines; only empty and '-' cells are omitted. Extra columns are kept on the line as '<Header>: <value>.'.
    Amendment 5 (V3-1): real merged cells are read once (_resolve_merges)."""
    value_c, desc_c, reset_c = _col(names, _VALUE_COL_RE), _col(names, _DESC_COL_RE), _col(names, _RESET_COL_RE)
    known = {bit_c, name_c, value_c, desc_c, reset_c}
    groups: list[dict] = []
    for raw, skips, lo, hi in rows:
        cells = _resolve_merges(raw, skips, desc_c, bit_c)
        if not any(cells):
            continue

        def get(c):
            return cells[c].strip() if c is not None and c < len(cells) else ""

        bit, sym = get(bit_c), get(name_c)
        g = groups[-1] if groups else None
        if g is None or (bit and bit != g["bit"]) or (sym and g["sym"] and sym != g["sym"]):
            g = {"bit": bit, "sym": "", "rows": [], "lo": lo, "hi": hi}
            groups.append(g)
        if sym and not g["sym"]:
            g["sym"] = sym
        g["rows"].append(cells)
        g["lo"], g["hi"] = min(g["lo"], lo), max(g["hi"], hi)

    out = []
    for g in groups:
        reserved = g["sym"] in _EMPTY_SYMBOLS or g["sym"].lower() == "reserved"
        word = "Bits" if ":" in g["bit"] else "Bit"
        desc, values, extras, resets = [], [], [], []
        for cells in g["rows"]:
            def get(c, cells=cells):
                return cells[c].strip() if c is not None and c < len(cells) else ""
            v, d = get(value_c), get(desc_c)
            if v and v not in _EMPTY_SYMBOLS:
                values.append(f"Value {v}: {_dot(d)}" if d else f"Value {_dot(v)}")
            elif d:
                desc.append(_dot(d))
            r = get(reset_c)
            if r and r not in _EMPTY_SYMBOLS and r not in resets:
                resets.append(r)
            for c, cell in enumerate(cells):
                cell = cell.strip()
                if c not in known and cell and cell not in _EMPTY_SYMBOLS:
                    extra = f"{names[c]}: {_dot(cell)}" if c < len(names) and names[c] else _dot(cell)
                    if extra not in extras:
                        extras.append(extra)
        where = f"{word} {g['bit']}" if g["bit"] else ""
        reset = f" (reset {', '.join(resets)})" if resets else ""
        body = " ".join(desc + values + extras)
        if reserved:
            if not body.lower().startswith("reserved"):
                body = ("Reserved. " + body).strip()
            prefix = f"{where}{reset}".strip()
            line = f"- {prefix}: {body}" if prefix else f"- {body}"
        else:
            head = (f"{where}, {g['sym']}" if where else g["sym"]) + reset
            line = f"- {head}:" + (f" {body}" if body else "")
        out.append((line.rstrip(), g["lo"], g["hi"]))
    return out


def _table_lines(b: "_TableBlock") -> list:
    ncol = max([len(r) for r in b.header] + [len(r[0]) for r in b.rows] + [0])
    names = _header_names(b.header, ncol)
    bit_c, name_c = _col(names, _BIT_COL_RE), _col(names, _NAME_COL_RE)
    if bit_c is not None and name_c is not None:
        return _register_table_lines(names, b.rows, bit_c, name_c)
    return _generic_lines(names, b.rows)


# ESP access types at the end of a field description: (R/W), (RO), (WO), (WT), (R/W/SS/SC), ...
_ACCESS_BODY = r"(?:RO|WO|WT|W1C|W1S|WC|WS|SC|SS|R/[A-Z0-9]+)(?:/[A-Z0-9]+)*"
_ACCESS_END_RE = re.compile(r"\s*\((" + _ACCESS_BODY + r")\)\s*$")
_ACCESS_SPLIT_RE = re.compile(r"\(" + _ACCESS_BODY + r"\)\s+")
_FIELD_RE = re.compile(r"([A-Z][A-Z0-9_]*[A-Z0-9](?:\[\d+(?::\d+)?\])?)\s+")


def _field_name_at(text: str, pos: int) -> re.Match | None:
    m = _FIELD_RE.match(text, pos)
    if m and ("_" in m.group(1) or any(ch.isdigit() for ch in m.group(1))):
        return m
    return None


def _field_lines(units: list) -> list:
    """AC6 ESP field list (amendments 2/3): each source item is split at field-name boundaries (a field name at the
    start, or right after an access type); text that starts no field continues the previous field. One line per
    field: '- NAME (ACCESS): description', access from the trailing access type, else '- NAME: description'."""
    fields_: list[dict] = []
    loose: list = []                                   # text before any field: kept as its own line
    for text, lo, hi in units:
        cuts = [0] + [m.end() for m in _ACCESS_SPLIT_RE.finditer(text) if _field_name_at(text, m.end())]
        for s, e in zip(cuts, cuts[1:] + [len(text)]):
            seg = text[s:e].strip()
            if not seg:
                continue
            m = _field_name_at(seg + " ", 0)
            if m:
                fields_.append({"name": m.group(1), "pieces": [seg[m.end():].strip()], "lo": lo, "hi": hi})
            elif fields_:
                f = fields_[-1]
                f["pieces"].append(seg)
                f["lo"], f["hi"] = min(f["lo"], lo), max(f["hi"], hi)
            else:
                loose.append((seg, lo, hi))
    out = list(loose)
    for f in fields_:
        pieces, access = list(f["pieces"]), None
        for i in range(len(pieces) - 1, -1, -1):
            m = _ACCESS_END_RE.search(pieces[i])
            if m:
                access, pieces[i] = m.group(1), pieces[i][:m.start()].strip()
                break
        desc = " ".join(p for p in pieces if p)
        head = f"- {f['name']} ({access})" if access else f"- {f['name']}"
        out.append((f"{head}: {desc}" if desc else head, f["lo"], f["hi"]))
    return out


class _Assembler:
    def __init__(self, source: dict, parser_version: str, count_tokens, max_tokens: int, target_tokens: int):
        self.source, self.parser_version = source, parser_version
        self.count_tokens, self.max, self.target = count_tokens, max_tokens, target_tokens
        self.chunks: list[Chunk] = []

    def crumb(self, path: tuple) -> str:
        return BREADCRUMB_SEP.join([self.source["part"], self.source["doc_type"], *path])

    def count(self, embed_text: str) -> int:
        n = self.count_tokens(embed_text)
        if type(n) is not int or n < 0:
            raise ValueError(f"count_tokens must return a non-negative int, got {type(n).__name__} {n!r}")
        return n

    def emit(self, ctype, path, text, lo, hi, n, embed, table_id=None, reg_name=None, reg_addr=None):
        s = self.source
        self.chunks.append(Chunk(
            chunk_id=f"{s['id']}-{len(self.chunks):05d}", doc_id=s["id"], vendor=s["vendor"], part=s["part"],
            doc_type=s["doc_type"], revision=s["revision"], page_start=lo, page_end=hi, section_path=path,
            chunk_type=ctype, text=text, embed_text=embed, n_tokens=n, oversize=n > self.max, table_id=table_id,
            register_name=reg_name, register_address=reg_addr, source_sha256=s["sha256"],
            parser_version=self.parser_version))

    def pack(self, crumb: str, head: list, units: list, limit: int, join):
        """Greedy: add units while count(crumb + head + units) <= limit; a unit that alone exceeds it is alone.
        Yields (text, lo, hi, n_tokens, embed_text)."""
        cur, cur_n, cur_embed = [], 0, ""
        for unit in units:
            if cur:
                embed = crumb + "\n" + join(head, cur + [unit])
                n = self.count(embed)
                if n <= limit:
                    cur, cur_n, cur_embed = cur + [unit], n, embed
                    continue
                yield self._piece(head, cur, cur_n, cur_embed, crumb, join)
            cur = [unit]
            cur_embed = crumb + "\n" + join(head, cur)
            cur_n = self.count(cur_embed)
        if cur:
            yield self._piece(head, cur, cur_n, cur_embed, crumb, join)

    @staticmethod
    def _piece(head, cur, n, embed, crumb, join):
        lo = min(u[1] for u in cur)
        hi = max(u[2] for u in cur)
        return embed[len(crumb) + 1:], lo, hi, n, embed

    def text_block(self, b: _TextBlock) -> None:
        crumb = self.crumb(b.path)
        units = []                                          # (text, lo, hi, paragraph index)
        for p, (text, lo, hi) in enumerate(b.units):
            if self.count(crumb + "\n" + text) > self.max:
                sentences = _SENTENCE_SPLIT_RE.split(text)
                units.extend((s, lo, hi, p) for s in sentences)
            else:
                units.append((text, lo, hi, p))

        def join(_head, us):
            out = us[0][0]
            for prev, u in zip(us, us[1:]):
                out += (" " if u[3] == prev[3] else "\n") + u[0]
            return out

        for text, lo, hi, n, embed in self.pack(crumb, [], units, self.target, join):
            self.emit("text", b.path, text, lo, hi, n, embed)

    def table_block(self, b: _TableBlock) -> None:
        """AC6: caption line on top of every piece, then one list line per row (or per field of a register table);
        pieces are row/field groups within max_tokens; a line is never split."""
        crumb = self.crumb(b.path)
        head = [b.caption] if b.caption else []
        units = _table_lines(b)
        if not units and b.header:                          # header-only table: keep its header text
            units = [("- " + "; ".join(v for v in r if v), b.lo, b.hi) for r in b.header if any(r)]
        table_id = f"{self.source['id']}-table-{b.index:04d}"
        m = _TABLE_REGISTER_RE.search(b.caption or "")
        name, addr = (m.group(1), m.group(2)) if m else (None, None)

        def join(h, us):
            return "\n".join(h + [u[0] for u in us])

        if not units:
            if head:
                embed = crumb + "\n" + join(head, [])
                self.emit("table", b.path, join(head, []), b.lo, b.hi, self.count(embed), embed, table_id, name, addr)
            return
        for text, lo, hi, n, embed in self.pack(crumb, head, units, self.max, join):
            self.emit("table", b.path, text, lo, hi, n, embed, table_id, name, addr)

    def register_block(self, b: _RegisterBlock) -> None:
        """AC6: register heading line on top of every piece, then one '- NAME (ACCESS): description' line per field."""
        crumb = self.crumb(b.path)

        def join(h, us):
            return "\n".join(h + [u[0] for u in us])

        units = _field_lines(b.units)
        if not units:                                       # heading only: still a findable register
            embed = crumb + "\n" + b.heading
            self.emit("register", b.path, b.heading, b.lo, b.lo, self.count(embed), embed, None, b.name, b.address)
            return
        first = True
        for text, lo, hi, n, embed in self.pack(crumb, [b.heading], units, self.max, join):
            if first:
                lo, first = min(lo, b.lo), False
            self.emit("register", b.path, text, lo, hi, n, embed, None, b.name, b.address)


def _read_wrapper(wrapper: dict) -> tuple[dict, str, dict]:
    source = _require(wrapper, "source", dict, "wrapper")
    for key in SOURCE_KEYS:
        _require(source, key, str, "source")
    parser = _require(wrapper, "parser", dict, "wrapper")
    version = _require(parser, "version", str, "parser")
    doc = _require(wrapper, "document", dict, "wrapper")
    if doc.get("schema_name") != SCHEMA_NAME:
        raise ChunkError(f"document schema_name must be {SCHEMA_NAME!r}, got {doc.get('schema_name')!r}")
    for kind in ("texts", "tables", "pictures", "groups"):
        _require(doc, kind, list, "document")
    return source, version, doc


def chunk_document(wrapper: dict, count_tokens: Callable[[str], int], *, max_tokens: int = DEFAULT_MAX_TOKENS,
                   target_tokens: int = DEFAULT_TARGET_TOKENS) -> list[Chunk]:
    """Chunk one step-3 wrapper. Bad arguments -> ValueError (L1); malformed document -> ChunkError."""
    return _chunk(wrapper, count_tokens, max_tokens, target_tokens)[0]


def _chunk(wrapper, count_tokens, max_tokens, target_tokens) -> tuple[list[Chunk], int]:
    """chunk_document plus the number of running-header items dropped (for chunk_file stats)."""
    if not isinstance(wrapper, dict):
        raise ValueError(f"wrapper must be a dict, got {type(wrapper).__name__}")
    _check_counter(count_tokens)
    _check_budget(max_tokens, target_tokens)
    source, version, doc = _read_wrapper(wrapper)
    elements, dropped = _denoise(_linearize(doc))
    blocks = _structure(elements)
    asm = _Assembler(source, version, count_tokens, max_tokens, target_tokens)
    for b in blocks:
        if isinstance(b, _TextBlock):
            asm.text_block(b)
        elif isinstance(b, _TableBlock):
            asm.table_block(b)
        else:
            asm.register_block(b)
    return asm.chunks, dropped


# ---------------------------------------------------------------- file / tokenizer / CLI

def load_token_counter(model_name: str = EMBED_MODEL) -> Callable[[str], int]:
    """Real token counter for the embedding model (special tokens included, no truncation)."""
    if not isinstance(model_name, str) or not model_name.strip():
        raise ValueError(f"model_name must be a non-empty str, got {type(model_name).__name__} {model_name!r}")
    try:
        from tokenizers import Tokenizer  # fastembed dependency; imported here only (plan §8)
    except ImportError as exc:
        raise ChunkError("tokenizers is not installed (pip install -r requirements-runtime.txt)") from exc
    tokenizer = Tokenizer.from_pretrained(model_name)
    tokenizer.no_truncation()                # a truncated count would hide over-limit chunks
    tokenizer.no_padding()

    def count_tokens(text: str) -> int:
        return len(tokenizer.encode(text).ids)

    return count_tokens


def _stats(chunks: list[Chunk], dropped_running_headers: int) -> dict:
    by_type = {t: sum(c.chunk_type == t for c in chunks) for t in ("text", "table", "register")}
    total = sum(c.n_tokens for c in chunks)
    return {"chunks": len(chunks), "by_type": by_type,
            "max_tokens_seen": max((c.n_tokens for c in chunks), default=0),
            "mean_tokens": round(total / len(chunks), 1) if chunks else 0.0,
            "oversize": sum(c.oversize for c in chunks),
            "dropped_running_headers": dropped_running_headers}


def _write_atomic(final: Path, text: str) -> None:
    """Write to a temp name, then os.replace; the temp is removed on any failure (no partial JSONL)."""
    tmp = final.with_name(final.name + ".tmp")
    try:
        tmp.write_text(text, encoding="utf-8", newline="\n")
        os.replace(tmp, final)
    finally:
        tmp.unlink(missing_ok=True)


def chunk_file(parsed_path: Path | str, *, out_dir: Path = CHUNKS_DIR,
               count_tokens: Callable[[str], int] | None = None, max_tokens: int = DEFAULT_MAX_TOKENS,
               target_tokens: int = DEFAULT_TARGET_TOKENS) -> ChunkResult:
    """Chunk data/parsed/<stem>.json into <out_dir>/<stem>.jsonl (atomic). count_tokens=None -> real tokenizer."""
    _check_path("parsed_path", parsed_path)
    _check_path("out_dir", out_dir)
    if count_tokens is not None:
        _check_counter(count_tokens)
    _check_budget(max_tokens, target_tokens)
    path = Path(parsed_path)
    if not path.is_file():
        raise ChunkError(f"parsed file not found: {path}")
    try:
        wrapper = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ChunkError(f"cannot read {path}: {exc}") from exc
    if not isinstance(wrapper, dict):
        raise ChunkError(f"{path}: top-level JSON must be an object")
    if count_tokens is None:
        count_tokens = load_token_counter()
    chunks, dropped = _chunk(wrapper, count_tokens, max_tokens, target_tokens)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    jsonl = out / f"{path.stem}.jsonl"
    _write_atomic(jsonl, "".join(json.dumps(c.to_dict(), ensure_ascii=False) + "\n" for c in chunks))
    return ChunkResult(jsonl_path=jsonl, stats=_stats(chunks, dropped))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ingest.chunk", description="Chunk parsed documents into JSONL.")
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--parsed", action="append", metavar="PATH", help="parsed JSON file (repeatable)")
    group.add_argument("--all", action="store_true", help=f"every *.json in {PARSED_DIR}")
    ap.add_argument("--max-tokens", type=int, default=DEFAULT_MAX_TOKENS, metavar="N")
    ap.add_argument("--target-tokens", type=int, default=DEFAULT_TARGET_TOKENS, metavar="N")
    args = ap.parse_args(argv)
    try:
        paths = [Path(p) for p in args.parsed] if args.parsed else sorted(PARSED_DIR.glob("*.json"))
        if not paths:
            raise ChunkError(f"no parsed files in {PARSED_DIR}; run python -m ingest.parse first")
        for p in paths:
            res = chunk_file(p, max_tokens=args.max_tokens, target_tokens=args.target_tokens)
            s = res.stats
            print(f"{p.stem} chunks={s['chunks']} text={s['by_type']['text']} table={s['by_type']['table']} "
                  f"register={s['by_type']['register']} max_tokens={s['max_tokens_seen']} "
                  f"mean={s['mean_tokens']:.1f} oversize={s['oversize']} -> {res.jsonl_path}")
    except (ChunkError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
