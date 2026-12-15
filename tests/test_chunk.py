"""Step 4 unit tests: chunking parsed Docling JSON (plan docs/plans/2026-12-04-chunking).

Documents are SYNTHETIC: plain dicts shaped exactly like the step-3 wrapper around a Docling
`DoclingDocument` export (`body.children` `$ref`s into `texts` / `tables` / `pictures` / `groups`,
`label`, `content_layer`, `prov[0].page_no`, tables `data.grid[r][c].text` + `table_cells[].column_header`,
`captions` refs, picture `children`). No vendor text: every name (`ACME`, `FOO_CTRL_REG`, ...) is invented.

Token counter: a deterministic FAKE, `fake_count(text) = len(text.split())` (whitespace word count).
The real tokenizer cannot be downloaded here; it is checked on the laptop (`integration`, test_chunk_samples.py).
Budget tests use a small `max_tokens` so splitting is really exercised; boundary tests calibrate
"exactly at max" from one unconstrained run, then re-run at N and N-1 (independent invariant checks).

`ingest.chunk` is imported inside each test (Appendix B) so this file collects on Base.
"""

from __future__ import annotations

import copy
import dataclasses
import json
import re
from pathlib import Path

import pytest

SEP = " › "  # " › " breadcrumb separator (plan §4 step 5)

SOURCE = {
    "id": "acme-um",
    "vendor": "acme",
    "part": "ACME100",
    "doc_type": "reference_manual",
    "revision": "Rev. 1",
    "filename": "acme_um.pdf",
    "sha256": "ab" * 32,
}
PARSER = {"name": "docling", "version": "9.9.9",
          "settings": {"do_ocr": False, "do_table_structure": True, "table_mode": "accurate", "do_cell_matching": True}}

AC1_FIELDS = ["chunk_id", "doc_id", "vendor", "part", "doc_type", "revision", "page_start", "page_end",
              "section_path", "chunk_type", "text", "embed_text", "n_tokens", "oversize", "table_id",
              "register_name", "register_address", "source_sha256", "parser_version"]


def fake_count(text: str) -> int:
    """Deterministic fake token counter: whitespace word count."""
    return len(text.split())


def _chunk():
    from ingest import chunk  # inside the test: new module on Base (Appendix B)
    return chunk


# ---------------------------------------------------------------- synthetic Docling-shaped builder

class Doc:
    """Builds a step-3 wrapper dict whose `document` mimics a DoclingDocument export."""

    def __init__(self, page_range=(1, 20)):
        self.texts, self.tables, self.pictures, self.groups = [], [], [], []
        self.body = {"self_ref": "#/body", "children": [], "content_layer": "body", "name": "_root_", "label": "unspecified"}
        self.page_range = list(page_range)

    # -- internals
    def _node(self, ref):
        if ref == "#/body":
            return self.body
        _, kind, idx = ref.split("/")
        return getattr(self, kind)[int(idx)]

    def _attach(self, ref, parent):
        self._node(parent)["children"].append({"$ref": ref})

    @staticmethod
    def _prov(page):
        return [{"page_no": page, "bbox": {"l": 50.0, "t": 700.0, "r": 500.0, "b": 680.0, "coord_origin": "BOTTOMLEFT"},
                 "charspan": [0, 0]}]

    # -- items
    def text(self, text, page, label="text", layer="body", parent="#/body", attach=True, prov=True):
        ref = f"#/texts/{len(self.texts)}"
        item = {"self_ref": ref, "parent": {"$ref": parent}, "children": [], "content_layer": layer,
                "label": label, "prov": self._prov(page) if prov else [], "orig": text, "text": text}
        if label == "section_header":
            item["level"] = 1  # Docling marks every heading as level 1
        self.texts.append(item)
        if attach:
            self._attach(ref, parent)
        return ref

    def heading(self, text, page, **kw):
        return self.text(text, page, label="section_header", **kw)

    def furniture(self, text, page, label="page_footer", parent="#/body"):
        return self.text(text, page, label=label, layer="furniture", parent=parent)

    def group(self, label="list", parent="#/body", layer="body"):
        ref = f"#/groups/{len(self.groups)}"
        self.groups.append({"self_ref": ref, "parent": {"$ref": parent}, "children": [], "content_layer": layer,
                            "name": label, "label": label})
        self._attach(ref, parent)
        return ref

    def table(self, rows, page, caption=None, header=True, parent="#/body"):
        ref = f"#/tables/{len(self.tables)}"
        cells, grid = [], []
        for r, row in enumerate(rows):
            grid_row = []
            for c, txt in enumerate(row):
                cell = {"bbox": {"l": 1.0, "t": 1.0, "r": 2.0, "b": 2.0, "coord_origin": "TOPLEFT"},
                        "row_span": 1, "col_span": 1, "start_row_offset_idx": r, "end_row_offset_idx": r + 1,
                        "start_col_offset_idx": c, "end_col_offset_idx": c + 1, "text": txt,
                        "column_header": bool(header and r == 0), "row_header": False, "row_section": False,
                        "fillable": False}
                cells.append(cell)
                grid_row.append(cell)
            grid.append(grid_row)
        item = {"self_ref": ref, "parent": {"$ref": parent}, "children": [], "content_layer": "body",
                "label": "table", "prov": self._prov(page), "captions": [], "references": [], "footnotes": [],
                "annotations": [],
                "data": {"table_cells": cells, "num_rows": len(rows), "num_cols": len(rows[0]) if rows else 0,
                         "orientation": None, "grid": grid}}
        self.tables.append(item)
        self._attach(ref, parent)
        if caption is not None:
            cap = self.text(caption, page, label="caption", parent=ref)  # caption is a child of the table
            item["captions"].append({"$ref": cap})
        return ref

    def picture(self, page, children=(), caption=None, parent="#/body"):
        ref = f"#/pictures/{len(self.pictures)}"
        item = {"self_ref": ref, "parent": {"$ref": parent}, "children": [], "content_layer": "body",
                "label": "picture", "prov": self._prov(page), "captions": [], "references": [], "footnotes": [],
                "annotations": []}
        self.pictures.append(item)
        self._attach(ref, parent)
        for child in children:
            self.text(child, page, parent=ref)  # diagram text belongs to the picture
        if caption is not None:
            cap = self.text(caption, page, label="caption", parent=ref)
            item["captions"].append({"$ref": cap})
        return ref

    def wrapper(self, source=None):
        document = {"schema_name": "DoclingDocument", "version": "1.12.0", "name": "acme_um",
                    "origin": {"mimetype": "application/pdf", "binary_hash": 1, "filename": "acme_um.pdf"},
                    "furniture": {"self_ref": "#/furniture", "children": [], "content_layer": "furniture",
                                  "name": "_root_", "label": "unspecified"},
                    "body": self.body, "groups": self.groups, "texts": self.texts, "pictures": self.pictures,
                    "tables": self.tables, "key_value_items": [], "form_items": [],
                    "pages": {str(p): {"size": {"width": 595.0, "height": 842.0}, "page_no": p}
                              for p in range(self.page_range[0], self.page_range[1] + 1)}}
        return copy.deepcopy({"source": dict(source or SOURCE), "page_range": list(self.page_range),
                              "parser": dict(PARSER), "summary": {"tables": []}, "document": document})


# ---------------------------------------------------------------- helpers

def run(wrapper, max_tokens=200, target_tokens=150, count=fake_count):
    return _chunk().chunk_document(wrapper, count, max_tokens=max_tokens, target_tokens=target_tokens)


def check_invariants(chunks, max_tokens, source=SOURCE, parser=PARSER, count=fake_count):
    """AC1/AC5 invariants every chunk list must satisfy."""
    mod = _chunk()
    seqs = []
    for c in chunks:
        assert isinstance(c, mod.Chunk)
        m = re.fullmatch(re.escape(source["id"]) + r"-(\d{5})", c.chunk_id)
        assert m, c.chunk_id
        seqs.append(int(m.group(1)))
        assert (c.doc_id, c.vendor, c.part, c.doc_type, c.revision, c.source_sha256, c.parser_version) == (
            source["id"], source["vendor"], source["part"], source["doc_type"], source["revision"],
            source["sha256"], parser["version"])
        assert c.chunk_type in ("text", "table", "register")
        assert type(c.page_start) is int and type(c.page_end) is int and c.page_start <= c.page_end
        assert isinstance(c.section_path, tuple) and all(isinstance(s, str) for s in c.section_path)
        assert isinstance(c.text, str) and c.text.strip(), "empty chunk text"
        assert type(c.n_tokens) is int and c.n_tokens == count(c.embed_text)
        assert type(c.oversize) is bool
        if c.oversize:
            assert c.n_tokens > max_tokens
        else:
            assert c.n_tokens <= max_tokens, (c.n_tokens, max_tokens, c.text[:80])
        if c.section_path:
            crumb = SEP.join([source["part"], source["doc_type"], *c.section_path])
            assert c.embed_text == crumb + "\n" + c.text
        else:
            assert c.embed_text.endswith("\n" + c.text)
        for leak in ("#/texts/", "#/tables/", "#/pictures/", "#/groups/", "$ref", "self_ref"):
            assert leak not in c.text and leak not in c.embed_text
        if c.chunk_type == "text":
            assert c.table_id is None and c.register_name is None and c.register_address is None
        if c.chunk_type == "table":
            assert isinstance(c.table_id, str) and c.table_id
        if c.chunk_type == "register":
            assert isinstance(c.register_name, str) and c.register_name
    assert len(set(c.chunk_id for c in chunks)) == len(chunks)
    if seqs:
        assert seqs[0] in (0, 1) and seqs == list(range(seqs[0], seqs[0] + len(seqs))), seqs


def all_text(chunks):
    return "\n".join(c.text for c in chunks)


def basic_doc():
    d = Doc()
    d.furniture("ACME Corp", 1, label="page_header")
    d.heading("1 Introduction", 1)
    d.text("The ACME100 is a small widget controller. It has many registers.", 1)
    d.heading("1.1 Features", 1)
    g = d.group("list")
    d.text("Feature one is fast.", 1, label="list_item", parent=g)
    d.text("Feature two is cheap.", 1, label="list_item", parent=g)
    d.heading("2 Registers", 2)
    d.text("All registers are 32 bits wide.", 2)
    d.table([["HdrName", "HdrOffset", "HdrNotes"], ["FOO_CTRL", "0x000", "control"], ["FOO_STAT", "0x004", "status"]],
            2, caption="Table 1. ACME register map")
    d.furniture("ACME confidential", 2)
    return d


def assert_list_rows(c, key):
    """Amendment 2 (AC6): a generic table piece has no '|' grid row; every line holding a row key is one
    '- HdrName: <key...>; HdrOffset: ...; HdrNotes: ...' list line (header names inline, once per row)."""
    lines = c.text.splitlines()
    assert not any(re.fullmatch(r"\s*\|.*\|\s*", line) for line in lines) and " | " not in c.text, c.text[:80]
    rows = [line for line in lines if key in line]
    assert rows, c.text[:80]
    for line in rows:
        assert line.startswith("- HdrName: " + key) and "; HdrOffset: " in line and "; HdrNotes: " in line, line
        assert line.count("HdrName") == 1


def exit_code(fn, argv):
    try:
        return fn(argv)
    except SystemExit as exc:  # argparse errors exit through SystemExit(2)
        return exc.code


# ================================================================= T1 / T2  (AC1)

def test_t1_chunk_fields_types_ids():
    """T1 / AC1: Chunk fields in AC1 order; types; to_dict JSON-serializable with section_path as list;
    ids unique and f"{doc_id}-{seq:05d}" in emission order; metadata copied from the wrapper source."""
    mod = _chunk()
    assert [f.name for f in dataclasses.fields(mod.Chunk)] == AC1_FIELDS
    chunks = run(basic_doc().wrapper())
    assert chunks and isinstance(chunks, list)
    check_invariants(chunks, 200)
    types = {c.chunk_type for c in chunks}
    assert {"text", "table"} <= types
    for c in chunks:
        d = c.to_dict()
        assert list(d.keys()) == AC1_FIELDS
        assert isinstance(d["section_path"], list) and d["section_path"] == list(c.section_path)
        assert json.loads(json.dumps(d, ensure_ascii=False)) == d
    # constants named by the plan
    assert mod.EMBED_MODEL == "BAAI/bge-small-en-v1.5"
    assert mod.DEFAULT_MAX_TOKENS == 512 and type(mod.DEFAULT_MAX_TOKENS) is int
    assert mod.DEFAULT_TARGET_TOKENS == 350 and type(mod.DEFAULT_TARGET_TOKENS) is int
    from ingest.parse import ROOT
    assert mod.CHUNKS_DIR == ROOT / "data" / "chunks"
    assert issubclass(mod.ChunkError, Exception)


def test_t1b_chunk_is_frozen():
    """T1 / AC1: Chunk is a frozen dataclass (stable ids cannot be rewritten after emission)."""
    mod = _chunk()
    c = run(basic_doc().wrapper())[0]
    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(c, "chunk_id", "x")


def test_t1c_reading_order_follows_body_tree():
    """T1 / AC1: chunks follow the body tree order, not the texts[] index; orphan items not reachable from body are excluded."""
    d = Doc()
    h = d.heading("1 Order", 1, attach=False)        # texts/0
    a = d.text("ZETA sentence comes first in body.", 1, attach=False)   # texts/1
    b = d.text("ALPHA sentence comes second in body.", 1, attach=False)  # texts/2
    d.text("ORPHAN sentence never referenced.", 1, attach=False)         # texts/3 (orphan)
    d.body["children"] = [{"$ref": h}, {"$ref": b}, {"$ref": a}]
    chunks = run(d.wrapper())
    check_invariants(chunks, 200)
    txt = all_text(chunks)
    assert "ORPHAN" not in txt
    assert txt.index("ALPHA") < txt.index("ZETA")


def test_t2_deterministic_jsonl_bytes(tmp_path):
    """T2 / AC1: same input and settings -> byte-identical JSONL (two runs, two output dirs)."""
    mod = _chunk()
    src = tmp_path / "acme-um__p1-20.json"
    src.write_text(json.dumps(basic_doc().wrapper()), encoding="utf-8")
    r1 = mod.chunk_file(src, out_dir=tmp_path / "a", count_tokens=fake_count, max_tokens=60, target_tokens=40)
    r2 = mod.chunk_file(src, out_dir=tmp_path / "b", count_tokens=fake_count, max_tokens=60, target_tokens=40)
    assert r1.jsonl_path.read_bytes() == r2.jsonl_path.read_bytes()
    assert r1.stats == r2.stats
    w = basic_doc().wrapper()
    assert [c.to_dict() for c in run(w)] == [c.to_dict() for c in run(copy.deepcopy(w))]


# ================================================================= T3 / T4 / T5  (AC2)

def test_t3_furniture_headers_footers_picture_children_excluded():
    """T3 / AC2: furniture layer (anywhere in the tree), page headers/footers, picture children and
    captionless pictures are excluded; a captioned picture keeps its caption exactly once."""
    d = Doc()
    d.furniture("FURN_HEADER_ACME", 1, label="page_header")
    d.heading("1 Overview", 1)
    d.text("Body paragraph KEEPME one.", 1)
    d.picture(1)  # captionless logo
    d.picture(1, children=["DIAGBIT31", "DIAG_FIELD_NAME", "0 0 1"], caption="Figure 1. ACME block diagram")
    d.picture(1, children=["LOGOCHILD_TEXT"])  # captionless picture with children
    kv = d.group("key_value_area")
    d.furniture("FURN_FOOTER_IN_GROUP", 1, parent=kv)
    d.text("BODYLAYER_PAGE_FOOTER", 1, label="page_footer")   # footer label even in body layer
    d.text("BODYLAYER_PAGE_HEADER", 1, label="page_header")
    t = d.table([["HdrA", "HdrB"], ["v1", "v2"]], 1, caption="Table 1. ACME things")
    d.furniture("FURN_UNDER_TABLE", 1, parent=t)              # furniture child of a table (real Docling shape)
    d.furniture("FURN_TEXT_LABEL", 1, label="text")            # furniture layer with a body-ish label
    d.text("Body paragraph KEEPME two.", 1)
    chunks = run(d.wrapper())
    check_invariants(chunks, 200)
    txt = all_text(chunks) + "\n".join(c.embed_text for c in chunks)
    for bad in ("FURN_HEADER_ACME", "FURN_FOOTER_IN_GROUP", "BODYLAYER_PAGE_FOOTER", "BODYLAYER_PAGE_HEADER",
                "FURN_UNDER_TABLE", "FURN_TEXT_LABEL", "DIAGBIT31", "DIAG_FIELD_NAME", "LOGOCHILD_TEXT"):
        assert bad not in txt, bad
    assert "KEEPME one" in txt and "KEEPME two" in txt
    assert all_text(chunks).count("Figure 1. ACME block diagram") == 1


def test_t4_running_headers_dropped_numbered_and_two_page_kept():
    """T4 / AC2: same text on >=3 distinct pages is dropped whatever its label (section_header/caption/text),
    also from section paths; a numbered heading repeated on 3 pages is kept; text on only 2 pages is kept;
    3 repeats on ONE page is not a running header."""
    d = Doc()
    d.heading("ACME Family Manual", 1)
    d.heading("5 Widgets", 1)
    d.heading("5.1 Repeated Topic", 1)
    d.text("Para on page one.", 1)
    d.text("TWICE seen sentence.", 1)
    d.text("SAMEPAGE thrice.", 1)
    d.text("SAMEPAGE thrice.", 1)
    d.text("SAMEPAGE thrice.", 1)
    d.text("ACME Family Manual", 2, label="caption")
    d.heading("5.1 Repeated Topic", 2)
    d.text("Para on page two.", 2)
    d.text("TWICE seen sentence.", 2)
    d.text("ACME Family Manual", 3)
    d.heading("5.1 Repeated Topic", 3)
    d.text("Para on page three.", 3)
    chunks = run(d.wrapper())
    check_invariants(chunks, 200)
    txt = all_text(chunks)
    assert "ACME Family Manual" not in txt
    assert all("ACME Family Manual" not in s for c in chunks for s in c.section_path)
    assert any("5.1 Repeated Topic" in c.section_path for c in chunks)
    assert txt.count("TWICE seen sentence.") == 2
    assert txt.count("SAMEPAGE thrice.") == 3
    for p in ("Para on page one.", "Para on page two.", "Para on page three."):
        assert p in txt


def test_t5_continuation_markers_dropped_caption_suffix_stripped():
    """T5 / AC2: continuation marker items (text or heading label) are dropped; caption suffixes
    '…continued' and \" - cont'd from previous page\" are stripped."""
    d = Doc()
    d.heading("1 Things", 1)
    d.text("Real paragraph KEEP1.", 1)
    d.text("Continued on the next page...", 1)
    d.heading("Continued from the previous page...", 2)
    d.text("Continued from the previous page...", 2)
    d.text("Real paragraph KEEP2.", 2)
    d.heading("2 Orphans", 3)
    d.table([["HdrA", "HdrB"], ["ORPH1", "x"]], 3, caption="Table 9. ACME list …continued")
    d.heading("3 More orphans", 4)
    d.table([["HdrC", "HdrD"], ["ORPH2", "y"]], 4, caption="Table 9.2-1 - cont'd from previous page")
    chunks = run(d.wrapper())
    check_invariants(chunks, 200)
    txt = all_text(chunks)
    assert "KEEP1" in txt and "KEEP2" in txt
    for bad in ("Continued on the next page", "Continued from the previous page", "continued", "cont'd"):
        assert bad not in txt, bad
    assert all("Continued" not in s for c in chunks for s in c.section_path)
    t1 = [c for c in chunks if "ORPH1" in c.text]
    t2 = [c for c in chunks if "ORPH2" in c.text]
    assert t1 and all("Table 9. ACME list" in c.text for c in t1)
    assert t2 and all("Table 9.2-1" in c.text for c in t2)


def test_m3_embedded_continuation_markers_stripped():
    """M3 / AC2 (S3 on real ESP data): a marker glued to the start or end of a text item is removed,
    the rest of the item is kept."""
    d = Doc()
    d.heading("1 Fields", 1)
    d.text("FOO_ALPHA Set this bit to enable alpha. (R/W) Continued on the next page...", 1)
    d.text("Continued from the previous page... FOO_BETA Set this bit to enable beta. (R/W)", 2)
    chunks = run(d.wrapper())
    check_invariants(chunks, 200)
    txt = all_text(chunks)
    assert "Continued on the next page" not in txt and "Continued from the previous page" not in txt
    assert "FOO_ALPHA Set this bit to enable alpha. (R/W)" in txt
    assert "FOO_BETA Set this bit to enable beta. (R/W)" in txt


# ================================================================= T6 / T7  (AC3)

@pytest.mark.parametrize("heading,level", [
    ("34.6.1 X", 3), ("26.6 Register Summary", 2), ("33 Foo", 1), ("34.3.2.1 Wake-up from sleep", 4),
    ("Overview", None), ("Register 26.9. FOO_CONF0_REG (0x0020)", None), ("Table 629. ACME thing", None),
    ("", None), ("Chapter 34: ACME things", None),
])
def test_t6_section_level_cases(heading, level):
    """T6 / AC3: section_level from heading numbering; non-numbered -> None."""
    assert _chunk().section_level(heading) == level


def test_t6b_section_path_from_numbering_and_boundaries():
    """T6 / AC3: path rebuilt from numbering (7 -> 7.2 -> 7.2.1; sibling 7.3 pops 7.2.x; missing
    ancestors omitted); text never crosses a section boundary even when everything would fit in one chunk."""
    d = Doc()
    d.heading("7 Top", 1)
    d.text("PARA_A in seven.", 1)
    d.heading("7.2 Middle", 1)
    d.text("PARA_B in seven two.", 1)
    d.heading("7.2.1 Deep", 1)
    d.text("PARA_C in seven two one.", 1)
    d.heading("7.3 Sibling", 2)
    d.text("PARA_D in seven three.", 2)
    d.heading("7.4.2 Orphan deep", 2)   # 7.4 missing
    d.text("PARA_E in seven four two.", 2)
    d.heading("8 Next", 2)
    d.text("PARA_F in eight.", 2)
    chunks = run(d.wrapper(), max_tokens=500, target_tokens=500)
    check_invariants(chunks, 500)
    expect = {
        "PARA_A": ("7 Top",),
        "PARA_B": ("7 Top", "7.2 Middle"),
        "PARA_C": ("7 Top", "7.2 Middle", "7.2.1 Deep"),
        "PARA_D": ("7 Top", "7.3 Sibling"),
        "PARA_E": ("7 Top", "7.4.2 Orphan deep"),
        "PARA_F": ("8 Next",),
    }
    for key, path in expect.items():
        holders = [c for c in chunks if key in c.text]
        assert len(holders) == 1, key
        assert holders[0].section_path == path, (key, holders[0].section_path)
        others = [k for k in expect if k != key and k in holders[0].text]
        assert not others, f"{key} shares a chunk with {others}"


def test_t7_table_heading_is_caption_not_section():
    """T7 / AC3: a 'Table N.' heading (mislabelled section_header) is treated as the next table's caption,
    not as a section; the enclosing numbered section continues."""
    d = Doc()
    d.heading("4 Pins", 1)
    d.text("Pins are described below.", 1)
    d.heading("Table 12. ACME pin description", 1)
    d.table([["HdrPin", "HdrType"], ["PIN_A", "I/O"], ["PIN_B", "O"]], 1)
    d.text("PARA_AFTER the table.", 1)
    chunks = run(d.wrapper())
    check_invariants(chunks, 200)
    for c in chunks:
        assert all(not s.startswith("Table 12") for s in c.section_path)
    tbl = [c for c in chunks if c.chunk_type == "table"]
    assert tbl and all(c.section_path == ("4 Pins",) for c in tbl)
    assert all("Table 12. ACME pin description" in c.text for c in tbl)
    after = [c for c in chunks if "PARA_AFTER" in c.text]
    assert after and after[0].section_path == ("4 Pins",)


# ================================================================= T8  (AC4, continued tables + ordering)

HDR = ["HdrName", "HdrOffset", "HdrNotes"]


def _rows(prefix, n, start=0):
    return [[f"{prefix}{i:02d}", f"0x{4 * i:03X}", f"notes for row {i}"] for i in range(start, start + n)]


def _two_part_doc(part2_caption, between=None, part1_caption="Table 7. ACME widget registers",
                  part2_header=HDR, running=False):
    d = Doc()
    if running:  # a running header on >=3 pages so it is noise
        d.heading("ACME Running Head", 1)
    d.heading("2 Registers", 1)
    d.text("Intro paragraph for registers.", 1)
    d.table([HDR] + _rows("ROW_P1_", 4), 1, caption=part1_caption)
    d.furniture("Page footer one", 1)
    d.furniture("Page header two", 2, label="page_header")
    if between == "heading":
        d.heading("2.1 Sub", 2)
    if between == "running":
        d.heading("ACME Running Head", 2)
    d.table([part2_header] + _rows("ROW_P2_", 3, start=4), 2, caption=part2_caption)
    d.heading("3 After", 3)
    if running:
        d.text("ACME Running Head", 3, label="caption")
    d.text("Closing paragraph.", 3)
    return d


def _tables(chunks):
    by = {}
    for c in chunks:
        if c.chunk_type == "table":
            by.setdefault(c.table_id, []).append(c)
    return by


@pytest.mark.parametrize("case", [
    dict(part2_caption="Table 7. ACME widget registers …continued"),
    dict(part2_caption="Table 7 - cont'd from previous page"),
    dict(part2_caption=None),                                              # same header, no heading between
    dict(part2_caption=None, part1_caption=None),                          # both captionless (summary-table shape)
    dict(part2_caption="Table 7. ACME widget registers …continued", between="running", running=True),
], ids=["ellipsis-continued", "contd-from-previous", "no-caption-same-header", "both-captionless",
        "running-header-between"])
def test_t8_continued_table_merged(case):
    """T8 / AC4: a table continued on the next page (continuation caption, or same header with no heading
    in between; noise between does not count) is ONE logical table: one table_id, pages 1-2, all rows in
    order exactly once, the part-2 header row not duplicated as data, caption without the suffix."""
    d = _two_part_doc(**case)
    chunks = run(d.wrapper(), max_tokens=500, target_tokens=300)
    check_invariants(chunks, 500)
    tables = _tables(chunks)
    assert len(tables) == 1, {k: len(v) for k, v in tables.items()}
    pieces = next(iter(tables.values()))
    assert min(c.page_start for c in pieces) == 1 and max(c.page_end for c in pieces) == 2
    joined = "\n".join(c.text for c in pieces)
    keys = [f"ROW_P1_{i:02d}" for i in range(4)] + [f"ROW_P2_{i:02d}" for i in range(4, 7)]
    pos = [joined.index(k) for k in keys]
    assert pos == sorted(pos)
    for k in keys:
        assert joined.count(k) == 1, k
    for c in pieces:
        assert_list_rows(c, "ROW_")  # amendment 2 (AC6): one "- Header: value; ..." line per row, no grid
        assert "continued" not in c.text and "cont'd" not in c.text
        if case.get("part1_caption", "x") is not None:
            assert "Table 7. ACME widget registers" in c.text
    # the merged table is then split by rows under a small budget: still one table, rows whole and once
    small = run(d.wrapper(), max_tokens=45, target_tokens=30)
    check_invariants(small, 45)
    stables = _tables(small)
    assert len(stables) == 1
    spieces = next(iter(stables.values()))
    assert len(spieces) >= 2
    sjoined = "\n".join(c.text for c in spieces)
    for k in keys:
        assert sjoined.count(k) == 1, k
        holder = next(c for c in spieces if k in c.text)
        assert f"notes for row {int(k[-2:])}" in holder.text, f"row {k} split"
    for c in spieces:
        assert_list_rows(c, "ROW_")


@pytest.mark.parametrize("variant", ["heading-between", "header-differs"])
def test_t8b_not_merged(variant):
    """T8 / AC4 ordering: same header but a numbered heading in between -> two tables;
    no caption and a different header -> two tables."""
    if variant == "heading-between":
        d = _two_part_doc(part2_caption=None, between="heading")
    else:
        d = _two_part_doc(part2_caption=None, part2_header=["HdrA", "HdrB", "HdrC"])
    chunks = run(d.wrapper(), max_tokens=500, target_tokens=300)
    check_invariants(chunks, 500)
    tables = _tables(chunks)
    assert len(tables) == 2
    first, second = sorted(tables.values(), key=lambda cs: cs[0].chunk_id)
    assert all(c.page_start == 1 and c.page_end == 1 for c in first)
    assert all(c.page_start == 2 and c.page_end == 2 for c in second)
    assert all("ROW_P2_" not in c.text for c in first) and all("ROW_P1_" not in c.text for c in second)
    if variant == "heading-between":
        assert all(c.section_path == ("2 Registers", "2.1 Sub") for c in second)


# ================================================================= T9 / T10  (AC4 split + NXP register tables)

def _big_table_doc(nrows=12, caption="Table 3. ACME register map"):
    d = Doc()
    d.heading("3 Map", 1)
    d.table([HDR] + [[f"KEY{i:02d}", f"0x{4 * i:03X}", f"description words for row number {i} here"]
                     for i in range(nrows)], 1, caption=caption)
    return d


def _assert_table_pieces(pieces, nrows, caption="Table 3. ACME register map"):
    joined = "\n".join(c.text for c in pieces)
    for i in range(nrows):
        holders = [c for c in pieces if f"KEY{i:02d}" in c.text]
        assert len(holders) == 1, f"row {i} in {len(holders)} pieces"
        h = holders[0].text
        assert f"0x{4 * i:03X}" in h and f"row number {i} here" in h, f"row {i} split"
    pos = [joined.index(f"KEY{i:02d}") for i in range(nrows)]
    assert pos == sorted(pos)
    for c in pieces:
        assert c.text.count(caption) == 1
        assert c.text.splitlines()[0] == caption  # amendment 2 (AC6): caption line on top of every piece
        assert_list_rows(c, "KEY")
    for i in range(nrows):  # amendment 2 (AC6): the exact list line of each row
        line = f"- HdrName: KEY{i:02d}; HdrOffset: 0x{4 * i:03X}; HdrNotes: description words for row number {i} here"
        assert sum(line in c.text.splitlines() for c in pieces) == 1, line


def test_t9_table_split_rows_whole_header_caption_repeated():
    """T9 / AC4: over-budget table -> row groups, no row split, header and caption repeated in every piece,
    every piece <= max_tokens, single table_id."""
    chunks = run(_big_table_doc().wrapper(), max_tokens=50, target_tokens=30)
    check_invariants(chunks, 50)
    pieces = [c for c in chunks if c.chunk_type == "table"]
    assert len(pieces) >= 3
    assert len({c.table_id for c in pieces}) == 1
    assert not any(c.oversize for c in pieces)
    _assert_table_pieces(pieces, 12)


def test_t9b_table_budget_exactly_at_max_and_one_over():
    """T9 / AC5 budget edge: a table whose single piece costs N tokens stays one piece at max=N and is split
    (all pieces <= N-1, none oversize) at max=N-1."""
    w = _big_table_doc(nrows=6).wrapper()
    whole = [c for c in run(w, max_tokens=5000, target_tokens=5000) if c.chunk_type == "table"]
    assert len(whole) == 1
    n = whole[0].n_tokens
    at = [c for c in run(w, max_tokens=n, target_tokens=n) if c.chunk_type == "table"]
    assert len(at) == 1 and at[0].n_tokens == n and at[0].oversize is False
    over_all = run(w, max_tokens=n - 1, target_tokens=n - 1)
    check_invariants(over_all, n - 1)
    over = [c for c in over_all if c.chunk_type == "table"]
    assert len(over) >= 2 and all(c.n_tokens <= n - 1 and c.oversize is False for c in over)
    _assert_table_pieces(over, 6)


def test_t9c_single_oversize_row_emitted_alone():
    """T9 / AC5: a row that alone exceeds max is emitted alone with oversize=True; other pieces stay <= max."""
    d = Doc()
    d.heading("3 Map", 1)
    long_desc = " ".join(f"w{i}" for i in range(80))
    d.table([HDR, ["KEY00", "0x000", "short"], ["KEYBIG", "0x004", long_desc], ["KEY02", "0x008", "short too"]],
            1, caption="Table 3. ACME register map")
    chunks = run(d.wrapper(), max_tokens=40, target_tokens=30)
    check_invariants(chunks, 40)
    big = [c for c in chunks if "KEYBIG" in c.text]
    assert len(big) == 1 and big[0].oversize is True and big[0].n_tokens > 40
    assert "w79" in big[0].text and "KEY00" not in big[0].text and "KEY02" not in big[0].text
    assert sum(c.oversize for c in chunks) == 1


@pytest.mark.parametrize("caption,name,addr", [
    ("Table 12. ACME Control register (CTRL, offset 0x004)", "CTRL", "0x004"),
    ("Table 13. ACME FIFO status register (FIFOSTAT0, offset 0xE04)", "FIFOSTAT0", "0xE04"),
    ("Table 14. ACME pin list", None, None),
])
def test_t10_register_table_caption(caption, name, addr):
    """T10 / AC4: NXP-style register table caption -> register_name/register_address on every piece
    (chunk_type stays 'table'); a plain caption -> None/None."""
    d = Doc()
    d.heading("5 Regs", 1)
    d.table([["HdrBit", "HdrSymbol", "HdrDescription"]] + [[str(i), f"SYM{i}", f"bit {i} meaning"] for i in range(10)],
            1, caption=caption)
    chunks = run(d.wrapper(), max_tokens=45, target_tokens=30)
    check_invariants(chunks, 45)
    pieces = [c for c in chunks if c.chunk_type == "table"]
    assert len(pieces) >= 2
    for c in pieces:
        assert (c.register_name, c.register_address) == (name, addr)


def test_t10b_register_table_continued_keeps_register():
    """T10 / AC4: a continued NXP register table keeps register_name/address on all merged pieces."""
    d = Doc()
    d.heading("5 Regs", 1)
    hdr = ["HdrBit", "HdrSymbol", "HdrDescription"]
    d.table([hdr] + [[str(i), f"SYM{i}", "meaning"] for i in range(4)], 1,
            caption="Table 12. ACME Control register (CTRL, offset 0x004)")
    d.heading("ACME Running Head", 2)
    d.table([hdr] + [[str(i), f"SYM{i}", "meaning"] for i in range(4, 8)], 2,
            caption="Table 12. ACME Control register (CTRL, offset 0x004) …continued")
    d.heading("ACME Running Head", 3)
    d.heading("ACME Running Head", 4)
    d.heading("5.1 Next", 4)
    d.text("Next section text.", 4)
    chunks = run(d.wrapper(), max_tokens=500, target_tokens=300)
    check_invariants(chunks, 500)
    tables = _tables(chunks)
    assert len(tables) == 1
    pieces = next(iter(tables.values()))
    assert all((c.register_name, c.register_address) == ("CTRL", "0x004") for c in pieces)
    assert "SYM0" in pieces[0].text and "SYM7" in pieces[-1].text
    assert max(c.page_end for c in pieces) == 2


# ================================================================= T11  (AC4 ESP-style registers)

FIELDS_P1 = [f"FOO_F{i:02d}" for i in range(8)]
FIELDS_P2 = [f"FOO_F{i:02d}" for i in range(8, 12)]


def _register_doc(heading_label="section_header"):
    d = Doc()
    d.heading("9 Registers", 1)
    d.heading("9.1 FOO Registers", 1)
    d.text("Addresses are relative to the FOO base.", 1)
    d.text("Register 9.4. FOO_CTRL_REG (0x0010)", 1, label=heading_label)
    d.table([["31", "30 29", "28", "", "3 2", "1", "0"], ["0", "0 0", "1", "0", "0 0", "0", "Reset"]], 1, header=False)
    d.picture(1, children=["(reserved)", "DIAG_ONLY_31", "FOO_F00", "0 0 0"])
    for f in FIELDS_P1:
        d.text(f"{f} Set this bit to enable the {f.lower()} feature of the block. (R/W)", 1)
    d.text("Continued on the next page...", 1)
    d.furniture("Page footer FOO", 1)
    d.text("Register 9.4. FOO_CTRL_REG (0x0010)", 2, label=heading_label)
    d.heading("Continued from the previous page...", 2)
    for f in FIELDS_P2:
        d.text(f"{f} Set this bit to enable the {f.lower()} feature of the block. (R/W)", 2)
    d.heading("Register 9.5. FOO_STAT_REG (0x0014)", 2)
    d.picture(2, children=["DIAG_ONLY_STAT"])
    d.text("FOO_BUSY The block is busy. (RO)", 2)
    d.heading("9.2 Other things", 3)
    d.text("PARA_AFTER_REGS in another section.", 3)
    return d


def _field_counts(chunks, fields):
    txt = all_text(chunks)
    return {f: len(re.findall(r"(?<![A-Za-z0-9_])" + re.escape(f) + r"(?![A-Za-z0-9_])", txt)) for f in fields}


@pytest.mark.parametrize("heading_label", ["section_header", "caption"])
def test_t11_register_block(heading_label):
    """T11 / AC4: one register block per register heading (section_header or caption label): heading + field
    list merged across pages (continuation heading merged), bit-grid table and diagram text excluded,
    register_name/address from the heading; the block ends at the next heading of any kind."""
    chunks = run(_register_doc(heading_label).wrapper(), max_tokens=500, target_tokens=300)
    check_invariants(chunks, 500)
    ctrl = [c for c in chunks if c.register_name == "FOO_CTRL_REG"]
    assert len(ctrl) == 1, "continuation heading must merge into the same register block (fits in one chunk)"
    assert all(c.chunk_type == "register" and c.register_address == "0x0010" for c in ctrl)
    assert min(c.page_start for c in ctrl) == 1 and max(c.page_end for c in ctrl) == 2
    assert _field_counts(ctrl, FIELDS_P1 + FIELDS_P2) == {f: 1 for f in FIELDS_P1 + FIELDS_P2}
    assert _field_counts(chunks, FIELDS_P1 + FIELDS_P2) == {f: 1 for f in FIELDS_P1 + FIELDS_P2}
    stat = [c for c in chunks if c.register_name == "FOO_STAT_REG"]
    assert stat and all(c.register_address == "0x0014" and c.chunk_type == "register" for c in stat)
    assert "FOO_BUSY" in all_text(stat) and "FOO_BUSY" not in all_text(ctrl)
    assert not [c for c in chunks if c.chunk_type == "table"], "bit-grid table must not become a chunk"
    txt = all_text(chunks)
    for bad in ("DIAG_ONLY_31", "DIAG_ONLY_STAT", "(reserved)", "30 29", "Continued", "Page footer FOO"):
        assert bad not in txt, bad
    after = [c for c in chunks if "PARA_AFTER_REGS" in c.text]
    assert len(after) == 1 and after[0].chunk_type == "text"
    assert after[0].section_path == ("9 Registers", "9.2 Other things")
    assert "FOO_BUSY" not in after[0].text


def test_t11b_register_split_heading_repeated():
    """T11 / AC4: an over-budget register is split by field, the heading repeated in every piece, each field
    in exactly one piece, every piece <= max."""
    chunks = run(_register_doc().wrapper(), max_tokens=60, target_tokens=40)
    check_invariants(chunks, 60)
    ctrl = [c for c in chunks if c.register_name == "FOO_CTRL_REG"]
    assert len(ctrl) >= 2
    for c in ctrl:
        assert "FOO_CTRL_REG (0x0010)" in c.text
        assert c.oversize is False
    assert _field_counts(ctrl, FIELDS_P1 + FIELDS_P2) == {f: 1 for f in FIELDS_P1 + FIELDS_P2}
    joined = all_text(ctrl)
    pos = [joined.index(f"- {f} (R/W): Set") for f in FIELDS_P1 + FIELDS_P2]  # amendment 2 (AC6) field lines
    assert pos == sorted(pos)


def test_t11c_register_budget_exactly_at_max_and_one_over():
    """T11 / AC5 budget edge: register block costing N tokens is one chunk at max=N and split at max=N-1."""
    d = Doc()
    d.heading("9 Registers", 1)
    d.heading("Register 9.4. FOO_CTRL_REG (0x0010)", 1)
    for f in FIELDS_P1[:4]:
        d.text(f"{f} Set this bit. (R/W)", 1)
    w = d.wrapper()
    whole = [c for c in run(w, max_tokens=5000, target_tokens=5000) if c.chunk_type == "register"]
    assert len(whole) == 1
    n = whole[0].n_tokens
    at = [c for c in run(w, max_tokens=n, target_tokens=n) if c.chunk_type == "register"]
    assert len(at) == 1 and at[0].n_tokens == n and not at[0].oversize
    over_all = run(w, max_tokens=n - 1, target_tokens=n - 1)
    check_invariants(over_all, n - 1)
    over = [c for c in over_all if c.chunk_type == "register"]
    assert len(over) >= 2 and all(not c.oversize for c in over)
    assert _field_counts(over, FIELDS_P1[:4]) == {f: 1 for f in FIELDS_P1[:4]}


def test_m9_numeric_table_not_under_register_heading_is_kept():
    """M9 / AC2 control: a header-less all-numbers first-row table that is NOT directly after a register heading
    is a real table (only bit grids directly under a register heading are noise)."""
    d = Doc()
    d.heading("6 Timing", 1)
    d.text("Timing values follow.", 1)
    d.table([["10", "20", "30"], ["NUMTAB_A", "NUMTAB_B", "NUMTAB_C"]], 1, header=False)
    chunks = run(d.wrapper())
    check_invariants(chunks, 200)
    assert any(c.chunk_type == "table" and "NUMTAB_A" in c.text for c in chunks)


# ================================================================= T12  (AC5 packing / budget)

def test_t12_text_packing_toward_target():
    """T12 / AC5: paragraphs are packed toward target at paragraph boundaries: no paragraph split, every chunk
    <= max, a chunk above target holds a single paragraph, and no chunk could have absorbed the next paragraph
    of its section and stayed within target."""
    d = Doc()
    d.heading("1 Packing", 1)
    paras = [f"PARA{i:02d} " + " ".join(["word"] * (4 + i % 5)) + "." for i in range(20)]
    for p in paras:
        d.text(p, 1)
    target, mx = 30, 45
    chunks = run(d.wrapper(), max_tokens=mx, target_tokens=target)
    check_invariants(chunks, mx)
    textc = [c for c in chunks if c.chunk_type == "text"]
    assert 1 < len(textc) < len(paras)
    for p in paras:
        assert sum(p in c.text for c in textc) == 1, p
    for c in textc:  # target is the packing goal: only a lone paragraph may exceed it
        if c.n_tokens > target:
            assert sum(p in c.text for p in paras) == 1, (c.n_tokens, c.text[:60])
    for c, nxt in zip(textc, textc[1:]):
        first_next = min((p for p in paras if p in nxt.text), key=paras.index)
        assert c.n_tokens + fake_count(first_next) > target, (c.n_tokens, first_next)


def test_t12b_all_fits_one_chunk_and_breadcrumb():
    """T12 / AC5: a section that fits within target is one chunk; embed_text = breadcrumb + newline + text;
    n_tokens = count_tokens(embed_text)."""
    d = Doc()
    d.heading("1 Small", 1)
    d.heading("1.1 Smaller", 1)
    for i in range(3):
        d.text(f"Short paragraph {i}.", 1)
    chunks = run(d.wrapper(), max_tokens=100, target_tokens=80)
    check_invariants(chunks, 100)
    textc = [c for c in chunks if all(f"Short paragraph {i}." in c.text for i in range(3))]
    assert len(textc) == 1
    c = textc[0]
    assert c.section_path == ("1 Small", "1.1 Smaller")
    assert c.embed_text.startswith("ACME100" + SEP + "reference_manual" + SEP + "1 Small" + SEP + "1.1 Smaller\n")
    assert c.n_tokens == fake_count(c.embed_text)


def test_t12c_long_paragraph_split_by_sentences():
    """T12 / AC5: an over-long paragraph is split at sentence boundaries; each sentence intact in exactly one
    chunk, in order, none oversize."""
    d = Doc()
    d.heading("1 Long", 1)
    sentences = [f"Sentence S{i:02d} has a few plain words." for i in range(15)]
    d.text(" ".join(sentences), 1)
    chunks = run(d.wrapper(), max_tokens=30, target_tokens=25)
    check_invariants(chunks, 30)
    textc = [c for c in chunks if c.chunk_type == "text"]
    assert len(textc) >= 3 and not any(c.oversize for c in textc)
    for s in sentences:
        assert sum(s in c.text for c in textc) == 1, s
    joined = all_text(textc)
    pos = [joined.index(s) for s in sentences]
    assert pos == sorted(pos)


def test_t12d_text_budget_exactly_at_max_and_one_over():
    """T12 / AC5 budget edge: text costing N tokens is one chunk at max=target=N, split into <=N-1 pieces at N-1."""
    d = Doc()
    d.heading("1 Edge", 1)
    sentences = [f"Edge sentence E{i} is here." for i in range(4)]
    d.text(" ".join(sentences), 1)
    w = d.wrapper()
    whole = [c for c in run(w, max_tokens=5000, target_tokens=5000) if c.chunk_type == "text"]
    assert len(whole) == 1
    n = whole[0].n_tokens
    at = [c for c in run(w, max_tokens=n, target_tokens=n) if c.chunk_type == "text"]
    assert len(at) == 1 and at[0].n_tokens == n and at[0].oversize is False and at[0].text == whole[0].text
    over_all = run(w, max_tokens=n - 1, target_tokens=n - 1)
    check_invariants(over_all, n - 1)
    over = [c for c in over_all if c.chunk_type == "text"]
    assert len(over) >= 2 and all(c.oversize is False for c in over)
    for s in sentences:
        assert sum(s in c.text for c in over) == 1


def test_t12e_single_oversize_paragraph_alone():
    """T12 / AC5: one sentence longer than max is emitted alone with oversize=True (no silent truncation);
    neighbours are separate, not oversize."""
    d = Doc()
    d.heading("1 Huge", 1)
    d.text("Before paragraph.", 1)
    huge = "HUGE " + " ".join(f"t{i}" for i in range(60))
    d.text(huge, 1)
    d.text("After paragraph.", 1)
    chunks = run(d.wrapper(), max_tokens=20, target_tokens=15)
    check_invariants(chunks, 20)
    big = [c for c in chunks if "HUGE" in c.text]
    assert len(big) == 1 and big[0].oversize is True and "t59" in big[0].text and "t0 " in big[0].text
    assert "Before paragraph." not in big[0].text and "After paragraph." not in big[0].text
    assert sum(c.oversize for c in chunks) == 1


def test_t12f_minimum_budget_one_token():
    """T12 / AC5/L1 boundary: max=target=1 is valid; every chunk is then oversize (each alone), nothing lost."""
    chunks = run(basic_doc().wrapper(), max_tokens=1, target_tokens=1)
    check_invariants(chunks, 1)
    assert chunks and all(c.oversize for c in chunks)
    txt = all_text(chunks)
    for s in ("Feature one is fast.", "Feature two is cheap.", "FOO_CTRL", "FOO_STAT"):
        assert s in txt


# ================================================================= T13  (AC5 / L1 type-class matrix + ChunkError)

class IntSub(int):
    pass


BAD_INTS = [True, False, 1.0, 512.0, "512", None, 0, -1, IntSub(100), 1.5, float("nan"), float("inf"), b"5"]
BAD_INT_IDS = ["True", "False", "1.0", "512.0", "str", "None", "zero", "negative", "int-subclass", "1.5", "nan",
               "inf", "bytes"]


@pytest.mark.parametrize("bad", BAD_INTS, ids=BAD_INT_IDS)
def test_t13_max_tokens_type_class(bad):
    """T13 / AC5 / L1: max_tokens must be an exact int >= 1 (no bool/float/str/None/subclass) -> ValueError."""
    mod = _chunk()
    with pytest.raises(ValueError):
        mod.chunk_document(basic_doc().wrapper(), fake_count, max_tokens=bad, target_tokens=1)


@pytest.mark.parametrize("bad", BAD_INTS, ids=BAD_INT_IDS)
def test_t13_target_tokens_type_class(bad):
    """T13 / AC5 / L1: target_tokens must be an exact int >= 1 -> ValueError."""
    mod = _chunk()
    with pytest.raises(ValueError):
        mod.chunk_document(basic_doc().wrapper(), fake_count, max_tokens=100, target_tokens=bad)


def test_t13_target_greater_than_max_rejected_equal_ok():
    """T13 / AC5 / L1: target > max -> ValueError; target == max is valid; defaults are valid."""
    mod = _chunk()
    w = basic_doc().wrapper()
    with pytest.raises(ValueError):
        mod.chunk_document(w, fake_count, max_tokens=10, target_tokens=11)
    assert mod.chunk_document(w, fake_count, max_tokens=50, target_tokens=50)
    assert mod.chunk_document(w, fake_count)


@pytest.mark.parametrize("bad", [None, 5, "len", b"x", [len]], ids=["None", "int", "str", "bytes", "list"])
def test_t13_count_tokens_not_callable(bad):
    """T13 / L1: count_tokens must be callable -> ValueError."""
    with pytest.raises(ValueError):
        _chunk().chunk_document(basic_doc().wrapper(), bad, max_tokens=100, target_tokens=50)


@pytest.mark.parametrize("bad", [None, [], "{}", b"{}", 5, ("source",)], ids=["None", "list", "str", "bytes", "int", "tuple"])
def test_t13_wrapper_not_dict(bad):
    """T13 / L1: wrapper must be a dict -> ValueError."""
    with pytest.raises(ValueError):
        _chunk().chunk_document(bad, fake_count, max_tokens=100, target_tokens=50)


@pytest.mark.parametrize("bad", [None, 3, 3.1, b"34.1 X", ["34.1 X"]], ids=["None", "int", "float", "bytes", "list"])
def test_t13_section_level_non_str(bad):
    """T13 / L1: section_level(non-str) -> ValueError."""
    with pytest.raises(ValueError):
        _chunk().section_level(bad)


@pytest.mark.parametrize("bad", [None, 5, b"BAAI/bge-small-en-v1.5", ["x"]], ids=["None", "int", "bytes", "list"])
def test_t13_load_token_counter_model_name_type(bad):
    """T13 / L1: load_token_counter(model_name) non-str -> ValueError, raised before any tokenizer import."""
    with pytest.raises(ValueError):
        _chunk().load_token_counter(bad)


def _write(tmp_path, wrapper, name="acme-um__p1-20.json"):
    p = tmp_path / name
    p.write_text(json.dumps(wrapper), encoding="utf-8")
    return p


@pytest.mark.parametrize("bad", [None, 123, b"x.json", ["x.json"], 1.5], ids=["None", "int", "bytes", "list", "float"])
def test_t13_chunk_file_parsed_path_type(tmp_path, bad):
    """T13 / L1: chunk_file parsed_path must be Path/str -> ValueError."""
    with pytest.raises(ValueError):
        _chunk().chunk_file(bad, out_dir=tmp_path, count_tokens=fake_count)


@pytest.mark.parametrize("bad", [123, b"out", ["out"], None], ids=["int", "bytes", "list", "None"])
def test_t13_chunk_file_out_dir_type(tmp_path, bad):
    """T13 / L1: chunk_file out_dir must be Path/str -> ValueError."""
    src = _write(tmp_path, basic_doc().wrapper())
    with pytest.raises(ValueError):
        _chunk().chunk_file(src, out_dir=bad, count_tokens=fake_count)


@pytest.mark.parametrize("kw", [
    {"max_tokens": True}, {"max_tokens": 512.0}, {"max_tokens": "512"}, {"max_tokens": 0},
    {"target_tokens": False}, {"target_tokens": 350.0}, {"target_tokens": "350"}, {"target_tokens": -5},
    {"max_tokens": 10, "target_tokens": 20}, {"count_tokens": "len"}, {"count_tokens": 3},
], ids=lambda kw: "-".join(f"{k}={v!r}" for k, v in kw.items()))
def test_t13_chunk_file_entry_path_validates(tmp_path, kw):
    """T13 / L1 entry path: chunk_file validates the same arguments as chunk_document -> ValueError, no output."""
    src = _write(tmp_path, basic_doc().wrapper())
    args = {"out_dir": tmp_path / "out", "count_tokens": fake_count, **kw}
    with pytest.raises(ValueError):
        _chunk().chunk_file(src, **args)
    assert not (tmp_path / "out").exists() or not any((tmp_path / "out").iterdir())


def test_t13_str_paths_accepted(tmp_path):
    """T13 / L1 control: str parsed_path and str out_dir are valid."""
    src = _write(tmp_path, basic_doc().wrapper())
    res = _chunk().chunk_file(str(src), out_dir=str(tmp_path / "o"), count_tokens=fake_count)
    assert Path(res.jsonl_path) == tmp_path / "o" / "acme-um__p1-20.jsonl"


def _malformed_cases():
    cases = {}
    for key in ("source", "document", "parser"):
        w = basic_doc().wrapper(); del w[key]; cases[f"no-{key}"] = w
    for key in ("id", "vendor", "part", "doc_type", "revision", "sha256"):
        w = basic_doc().wrapper(); del w["source"][key]; cases[f"no-source-{key}"] = w
    w = basic_doc().wrapper(); del w["parser"]["version"]; cases["no-parser-version"] = w
    w = basic_doc().wrapper(); w["document"]["schema_name"] = "SomethingElse"; cases["schema-name"] = w
    w = basic_doc().wrapper(); del w["document"]["schema_name"]; cases["no-schema-name"] = w
    w = basic_doc().wrapper(); del w["document"]["body"]; cases["no-body"] = w
    for ref in ("#/texts/999", "#/tables/9", "#/pictures/0", "#/groups/42", "#/texts/-1", "#/nope/0",
                "#/texts/x", "texts/0", ""):
        w = basic_doc().wrapper(); w["document"]["body"]["children"].append({"$ref": ref}); cases[f"ref[{ref}]"] = w
    w = basic_doc().wrapper(); w["document"]["texts"][1]["prov"] = []; cases["text-empty-prov"] = w
    w = basic_doc().wrapper(); del w["document"]["texts"][1]["prov"]; cases["text-no-prov"] = w
    w = basic_doc().wrapper(); w["document"]["tables"][0]["prov"] = []; cases["table-empty-prov"] = w
    d = basic_doc(); d.picture(2, caption="Figure 2. ACME thing"); w = d.wrapper()
    w["document"]["pictures"][0]["prov"] = []; cases["picture-empty-prov"] = w
    return cases


MALFORMED = _malformed_cases()


@pytest.mark.parametrize("name", list(MALFORMED))
def test_t13_malformed_document_chunk_error(name):
    """T13 / AC1 fail loudly: malformed wrapper/document (missing keys, wrong schema_name, dangling or
    forged $ref incl. negative index, element without page provenance) -> ChunkError (never KeyError/
    IndexError/TypeError, never silently skipped)."""
    mod = _chunk()
    with pytest.raises(mod.ChunkError):
        mod.chunk_document(copy.deepcopy(MALFORMED[name]), fake_count, max_tokens=100, target_tokens=50)


# ================================================================= T14  (AC1 chunk_file / main)

def test_t14_chunk_file_writes_jsonl_and_stats(tmp_path):
    """T14 / AC1: chunk_file writes <out_dir>/<stem>.jsonl (out_dir created), one JSON object per line equal to
    chunk_document's to_dict() in order; stats are correct; no temp files left behind."""
    mod = _chunk()
    w = _register_doc().wrapper()
    src = _write(tmp_path, w)
    out = tmp_path / "nested" / "chunks"
    res = mod.chunk_file(src, out_dir=out, count_tokens=fake_count, max_tokens=60, target_tokens=40)
    assert isinstance(res, mod.ChunkResult)
    assert Path(res.jsonl_path) == out / "acme-um__p1-20.jsonl"
    lines = Path(res.jsonl_path).read_text(encoding="utf-8").splitlines()
    expected = [c.to_dict() for c in mod.chunk_document(w, fake_count, max_tokens=60, target_tokens=40)]
    assert [json.loads(line) for line in lines] == expected
    assert sorted(p.name for p in out.iterdir()) == ["acme-um__p1-20.jsonl"]
    s = res.stats
    assert s["chunks"] == len(expected)
    for t in ("text", "table", "register"):
        assert s["by_type"].get(t, 0) == sum(e["chunk_type"] == t for e in expected)
    assert sum(s["by_type"].values()) == len(expected)
    assert s["max_tokens_seen"] == max(e["n_tokens"] for e in expected)
    assert s["mean_tokens"] == pytest.approx(sum(e["n_tokens"] for e in expected) / len(expected), abs=0.051)
    assert s["oversize"] == sum(e["oversize"] for e in expected)


def test_t14b_missing_or_invalid_file_chunk_error(tmp_path):
    """T14 / AC1: missing parsed file -> ChunkError; invalid JSON -> ChunkError; nothing written."""
    mod = _chunk()
    with pytest.raises(mod.ChunkError):
        mod.chunk_file(tmp_path / "nope.json", out_dir=tmp_path / "o", count_tokens=fake_count)
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(mod.ChunkError):
        mod.chunk_file(bad, out_dir=tmp_path / "o", count_tokens=fake_count)
    assert not (tmp_path / "o").exists() or not any((tmp_path / "o").iterdir())


def test_t14c_no_partial_jsonl_on_error(tmp_path):
    """T14 / §8 fail loudly: a failure mid-way leaves no partial/temp file and keeps a previous good JSONL intact."""
    mod = _chunk()
    src = _write(tmp_path, basic_doc().wrapper())
    out = tmp_path / "o"
    good = mod.chunk_file(src, out_dir=out, count_tokens=fake_count, max_tokens=60, target_tokens=40)
    before = Path(good.jsonl_path).read_bytes()
    calls = {"n": 0}

    def flaky(text):
        calls["n"] += 1
        if calls["n"] >= 3:
            raise RuntimeError("counter exploded")
        return fake_count(text)

    with pytest.raises((RuntimeError, mod.ChunkError)):
        mod.chunk_file(src, out_dir=out, count_tokens=flaky, max_tokens=60, target_tokens=40)
    assert Path(good.jsonl_path).read_bytes() == before
    assert sorted(p.name for p in out.iterdir()) == ["acme-um__p1-20.jsonl"]
    fresh = tmp_path / "fresh"
    calls["n"] = 0
    with pytest.raises((RuntimeError, mod.ChunkError)):
        mod.chunk_file(src, out_dir=fresh, count_tokens=flaky, max_tokens=60, target_tokens=40)
    assert not fresh.exists() or not any(fresh.iterdir())


def test_t14d_count_tokens_none_uses_load_token_counter(tmp_path, monkeypatch):
    """T14 / AC1: count_tokens=None -> load_token_counter() is used."""
    mod = _chunk()
    used = {}

    def fake_loader(model_name=mod.EMBED_MODEL):
        used["model"] = model_name
        return fake_count

    monkeypatch.setattr(mod, "load_token_counter", fake_loader)
    src = _write(tmp_path, basic_doc().wrapper())
    res = mod.chunk_file(src, out_dir=tmp_path / "o")
    assert used == {"model": "BAAI/bge-small-en-v1.5"}
    assert res.stats["chunks"] > 0


REPORT_RE = re.compile(r"^(?P<stem>\S+) chunks=(?P<n>\d+) text=(?P<t>\d+) table=(?P<b>\d+) register=(?P<r>\d+) "
                       r"max_tokens=(?P<m>\d+) mean=(?P<mean>[0-9.]+) oversize=(?P<o>\d+) -> (?P<path>.+)$")


def _cli_env(monkeypatch, tmp_path):
    mod = _chunk()
    monkeypatch.setattr(mod, "load_token_counter", lambda model_name=mod.EMBED_MODEL: fake_count)
    orig = mod.chunk_file

    def redirected(parsed_path, **kw):
        kw["out_dir"] = tmp_path / "cli_out"
        return orig(parsed_path, **kw)

    monkeypatch.setattr(mod, "chunk_file", redirected)
    return mod


def test_t14e_main_success_report_line(tmp_path, monkeypatch, capsys):
    """T14 / AC1: main --parsed PATH (repeatable) -> exit 0 and one report line per file with correct numbers."""
    mod = _cli_env(monkeypatch, tmp_path)
    a = _write(tmp_path, basic_doc().wrapper(), "acme-um__p1-20.json")
    b = _write(tmp_path, _register_doc().wrapper(), "acme-um__p2-30.json")
    assert exit_code(mod.main, ["--parsed", str(a), "--parsed", str(b), "--max-tokens", "60", "--target-tokens", "40"]) == 0
    lines = [l for l in capsys.readouterr().out.splitlines() if l.strip()]
    assert len(lines) == 2
    for line, stem in zip(lines, ("acme-um__p1-20", "acme-um__p2-30")):
        m = REPORT_RE.match(line)
        assert m, line
        assert m["stem"] == stem
        out = tmp_path / "cli_out" / f"{stem}.jsonl"
        assert Path(m["path"]) == out
        rows = [json.loads(x) for x in out.read_text(encoding="utf-8").splitlines()]
        assert int(m["n"]) == len(rows)
        assert int(m["t"]) == sum(r["chunk_type"] == "text" for r in rows)
        assert int(m["b"]) == sum(r["chunk_type"] == "table" for r in rows)
        assert int(m["r"]) == sum(r["chunk_type"] == "register" for r in rows)
        assert int(m["m"]) == max(r["n_tokens"] for r in rows)
        assert int(m["o"]) == sum(r["oversize"] for r in rows)


def test_t14f_main_exit_codes(tmp_path, monkeypatch, capsys):
    """T14 / AC1: main -> 1 on ChunkError (missing file) with a stderr message; 2 on argparse errors
    (neither --parsed nor --all, non-int --max-tokens)."""
    mod = _cli_env(monkeypatch, tmp_path)
    assert exit_code(mod.main, ["--parsed", str(tmp_path / "missing.json")]) == 1
    assert capsys.readouterr().err.strip()
    assert exit_code(mod.main, []) == 2
    good = _write(tmp_path, basic_doc().wrapper())
    assert exit_code(mod.main, ["--parsed", str(good), "--max-tokens", "abc"]) == 2
    assert exit_code(mod.main, ["--parsed", str(good), "--target-tokens", "1.5"]) == 2


# ================================================================= M  (attack-matrix locked tests)

def test_m1_input_wrapper_not_mutated():
    """M1 tampering/leak: chunk_document never mutates the caller's wrapper."""
    w = _register_doc().wrapper()
    snapshot = copy.deepcopy(w)
    run(w, max_tokens=60, target_tokens=40)
    assert w == snapshot


def test_m2_table_caption_emitted_once():
    """M2 ordering: a caption that is a child of its table (Docling tree) appears once, inside the table chunk,
    never also as a standalone text chunk."""
    chunks = run(basic_doc().wrapper())
    check_invariants(chunks, 200)
    holders = [c for c in chunks if "Table 1. ACME register map" in c.text]
    assert len(holders) == 1 and holders[0].chunk_type == "table"
    assert holders[0].text.count("Table 1. ACME register map") == 1


def test_m4_nested_groups_in_order():
    """M4 entry paths: list items in nested groups are linearized depth-first in body order."""
    d = Doc()
    d.heading("1 Lists", 1)
    g = d.group("list")
    d.text("ITEM_1 first.", 1, label="list_item", parent=g)
    g2 = d.group("list", parent=g)
    d.text("ITEM_2 nested.", 1, label="list_item", parent=g2)
    d.text("ITEM_3 last.", 1, label="list_item", parent=g)
    chunks = run(d.wrapper())
    check_invariants(chunks, 200)
    txt = all_text(chunks)
    assert txt.index("ITEM_1") < txt.index("ITEM_2") < txt.index("ITEM_3")


def test_m5_unicode_preserved_through_jsonl(tmp_path):
    """M5 malformed/unicode: non-ASCII text (µ, Ω, ≥, CJK, emoji, combining marks) is preserved verbatim in chunks
    and survives the JSONL round trip."""
    mod = _chunk()
    d = Doc()
    d.heading("1 Électrique – Ω", 1)
    para = "Delay ≥ 5 µs at 25 °C; R = 10 kΩ; 中文说明; ok ✅; é combining."
    d.text(para, 1)
    w = d.wrapper()
    chunks = run(w)
    check_invariants(chunks, 200)
    assert any(para in c.text for c in chunks)
    assert chunks[0].section_path == ("1 Électrique – Ω",)
    res = mod.chunk_file(_write(tmp_path, w), out_dir=tmp_path / "o", count_tokens=fake_count)
    rows = [json.loads(x) for x in Path(res.jsonl_path).read_text(encoding="utf-8").splitlines()]
    assert rows == [c.to_dict() for c in chunks]


def test_m6_empty_and_furniture_only_documents(tmp_path):
    """M6 malformed/empty: an empty body or a furniture-only body is valid -> no chunks, empty JSONL, chunks=0."""
    mod = _chunk()
    empty = Doc().wrapper()
    assert run(empty) == []
    d = Doc()
    d.furniture("ACME header", 1, label="page_header")
    d.furniture("ACME footer", 1)
    assert run(d.wrapper()) == []
    res = mod.chunk_file(_write(tmp_path, empty), out_dir=tmp_path / "o", count_tokens=fake_count)
    assert Path(res.jsonl_path).read_bytes() == b""
    assert res.stats["chunks"] == 0


def test_m7_counter_called_on_embed_text_only():
    """M7 budget: n_tokens is the injected counter applied to embed_text (a counter that is not word-based
    must be honoured, not re-estimated)."""
    def char_count(text):
        return len(text) // 4 + 1

    chunks = run(basic_doc().wrapper(), max_tokens=100, target_tokens=60, count=char_count)
    check_invariants(chunks, 100, count=char_count)


def test_m8_no_heading_document():
    """M8 legacy/edge: text with no heading at all is still chunked with an empty section_path."""
    d = Doc()
    d.text("Lonely paragraph without any heading.", 1)
    chunks = run(d.wrapper())
    check_invariants(chunks, 200)
    assert len(chunks) == 1 and chunks[0].section_path == () and "Lonely paragraph" in chunks[0].text


def test_m10_pages_from_provenance():
    """M10 citations: page_start/page_end come from element provenance (a text chunk spanning pages 3-4)."""
    d = Doc()
    d.heading("1 Span", 3)
    d.text("On page three.", 3)
    d.text("On page four.", 4)
    chunks = run(d.wrapper(), max_tokens=200, target_tokens=150)
    check_invariants(chunks, 200)
    c = [c for c in chunks if "On page three." in c.text and "On page four." in c.text]
    assert len(c) == 1 and (c[0].page_start, c[0].page_end) == (3, 4)


# ================================================================= amendment 1 (CR-1): T15-T19
# The four ESP noise strings below are named verbatim by plan AC2 (amendment 1, CR-1b): publisher page boilerplate,
# not document content. Everything else stays synthetic.

NOISE_STRINGS = ("Cont'd on next page", "Submit Documentation Feedback", "Espressif Systems",
                 "ESP32-S3 TRM (Version 1.8)")
REG_LABELS = ["section_header", "caption", "text", "picture_caption"]


def _reg_heading(d, text, page, label, diagram=()):
    """Place a register heading with the given label (picture_caption = caption of a diagram picture)."""
    if label == "picture_caption":
        d.picture(page, children=list(diagram) or ["DIAGTXT_" + text.split()[2]], caption=text)
    else:
        d.text(text, page, label=label)


def _fields(prefix, n):
    return [f"{prefix}_F{i:02d}" for i in range(n)]


def _field_text(f):
    return f"{f} Set this bit to enable the {f.lower()} feature. (R/W)"


@pytest.mark.parametrize("label", REG_LABELS)
def test_t15_register_heading_on_four_pages_not_a_running_header(label):
    """T15 / AC2+AC3 (amendment 1, CR-1a): a register heading repeated on 4 pages (any label) is never a running
    header: the register keeps all its fields across p1-p4 (one block), none land in the previous register."""
    d = Doc()
    d.heading("9 Registers", 1)
    d.heading("Register 9.4. FOO_PREV_REG (0x0010)", 1)
    for f in _fields("PREV", 2):
        d.text(_field_text(f), 1)
    big = _fields("BIG", 8)
    head = "Register 9.5. FOO_BIG_REG (0x0014)"
    for page in (1, 2, 3, 4):
        _reg_heading(d, head, page, label)
        if page > 1:
            d.heading("Continued from the previous page...", page)
        for f in big[(page - 1) * 2:page * 2]:
            d.text(_field_text(f), page)
        if page < 4:
            d.text("Continued on the next page...", page)
    d.heading("9.9 After", 5)
    d.text("PARA_AFTER the register.", 5)
    chunks = run(d.wrapper(), max_tokens=1000, target_tokens=600)
    check_invariants(chunks, 1000)
    bigc = [c for c in chunks if c.register_name == "FOO_BIG_REG"]
    assert len(bigc) == 1, [c.register_name for c in chunks]
    assert bigc[0].register_address == "0x0014" and (bigc[0].page_start, bigc[0].page_end) == (1, 4)
    assert _field_counts(bigc, big) == {f: 1 for f in big}
    prev = [c for c in chunks if c.register_name == "FOO_PREV_REG"]
    assert prev and not any(f in all_text(prev) for f in big)
    assert _field_counts(chunks, big) == {f: 1 for f in big}
    # split under a small budget: still only FOO_BIG_REG pieces hold its fields, heading repeated
    small = run(d.wrapper(), max_tokens=40, target_tokens=30)
    check_invariants(small, 40)
    sb = [c for c in small if c.register_name == "FOO_BIG_REG"]
    assert len(sb) >= 2 and all("FOO_BIG_REG (0x0014)" in c.text for c in sb)
    assert _field_counts(sb, big) == {f: 1 for f in big}


def test_t15b_table_and_figure_captions_repeated_on_three_pages_kept():
    """T15 / AC2 (amendment 1, CR-1a): table and figure captions are never running headers: a table continued over
    4 pages keeps its caption in every piece and all rows; a figure caption used on 3 pages is kept each time."""
    d = Doc()
    d.heading("4 Lists", 1)
    d.table([HDR] + _rows("LONG_", 3, 0), 1, caption="Table 4. ACME long list")
    for page in (2, 3, 4):
        d.table([HDR] + _rows("LONG_", 3, 3 * (page - 1)), page, caption="Table 4. ACME long list …continued")
    d.heading("5 Figures", 5)
    for page in (5, 6, 7):
        d.picture(page, children=["FIGDIAG"], caption="Figure 2. ACME timing")
        d.text(f"Figure text on page {page}.", page)
    chunks = run(d.wrapper(), max_tokens=500, target_tokens=300)
    check_invariants(chunks, 500)
    tables = _tables(chunks)
    assert len(tables) == 1
    pieces = next(iter(tables.values()))
    assert (min(c.page_start for c in pieces), max(c.page_end for c in pieces)) == (1, 4)
    assert all(c.text.count("Table 4. ACME long list") == 1 for c in pieces)
    joined = "\n".join(c.text for c in pieces)
    assert all(joined.count(f"LONG_{i:02d}") == 1 for i in range(12))
    assert all_text(chunks).count("Figure 2. ACME timing") == 3


@pytest.mark.parametrize("noise", NOISE_STRINGS + ("ESP32-S3 TRM (Version 2.0)",))
def test_t16_esp_noise_strings_removed_everywhere(noise):
    """T16 / AC2 (amendment 1, CR-1b): ESP boilerplate noise is removed as a whole item, as a table child (direct
    and inside a group under the table), and when merged at the start, middle or end of a field description or
    paragraph; the rest of the merged text is kept."""
    d = Doc()
    d.heading("3 Things", 1)
    d.text("Plain paragraph KEEP_P1 here.", 1)
    d.text(noise, 1)                                                     # whole item
    d.text(f"Plain paragraph KEEP_P2 here. {noise}", 1)                  # merged at end of a paragraph
    t = d.table([["HdrA", "HdrB"], ["TROW1", "x"], ["TROW2", "y"]], 1, caption="Table 3. ACME rows")
    d.text(noise, 1, parent=t)                                           # direct table child
    g = d.group("key_value_area", parent=t)
    d.text(noise, 1, parent=g)                                           # table child inside a group
    d.heading("Register 3.1. FOO_N_REG (0x0008)", 2)
    d.text(f"{noise} FOO_NA Set this bit to enable a. (R/W)", 2)         # merged at start
    d.text(f"FOO_NB Set this bit to enable b. (R/W) {noise} FOO_NC Set this bit to enable c. (R/W)", 2)  # middle
    d.text(f"FOO_ND Set this bit to enable d. (R/W) {noise}", 2)         # end
    d.heading("3.2 After", 3)
    d.text("Closing KEEP_P3.", 3)
    chunks = run(d.wrapper(), max_tokens=500, target_tokens=300)
    check_invariants(chunks, 500)
    txt = all_text(chunks)
    for bad in NOISE_STRINGS + (noise,):
        assert bad not in txt, bad
    assert "Espressif" not in txt and "TRM (Version" not in txt and "Cont'd" not in txt
    for keep in ("KEEP_P1", "Plain paragraph KEEP_P2 here.", "KEEP_P3", "TROW1", "TROW2"):
        assert keep in txt, keep
    reg = all_text([c for c in chunks if c.register_name == "FOO_N_REG"])
    for f in ("FOO_NA", "FOO_NB", "FOO_NC", "FOO_ND"):  # amendment 2 (AC6): field lines, text kept
        assert re.search(r"(?<![A-Za-z0-9_])" + f + r"(?![A-Za-z0-9_])", reg), f
        assert f"Set this bit to enable {f[-1].lower()}." in reg, f
    for f in ("FOO_NA", "FOO_ND"):  # one field per source item -> its own AC6 line
        assert f"- {f} (R/W): Set this bit to enable {f[-1].lower()}." in reg.splitlines(), f


BITROW = ["31", "30 29", "28", "", "3 2", "1", "0"]
RESETROW = ["0 0 0", "0 0", "1", "0", "0 0", "0", "0 Reset"]


@pytest.mark.parametrize("flags,picture_between", [
    ("none", False), ("none", True), ("partial", True), ("partial", False), ("all", True),
])
def test_t17_bit_grid_dropped_whatever_header_flags(flags, picture_between):
    """T17 / AC2 (amendment 1, CR-1c): inside a register block a table whose row 0 is all bit numbers and whose last
    row holds reset values is dropped, whatever its column-header flags and even with a diagram picture between it
    and the heading; a normal table with a real header inside the register block is kept."""
    d = Doc()
    d.heading("9 Registers", 1)
    d.heading("Register 9.6. FOO_GRID_REG (0x0018)", 1)
    if picture_between:
        d.picture(1, children=["DIAG_GRID", "(reserved)"])
    ref = d.table([BITROW, RESETROW], 1, header=(flags != "none"))
    if flags == "partial":
        tbl = d.tables[int(ref.split("/")[-1])]
        for i, cell in enumerate(tbl["data"]["grid"][0]):
            cell["column_header"] = i % 2 == 0
    for f in _fields("GRID", 3):
        d.text(_field_text(f), 1)
    d.table([["HdrValue", "HdrMeaning"], ["0", "MEANING_OFF"], ["1", "MEANING_ON"]], 1,
            caption="Table 9. ACME FOO_GRID values")
    d.heading("9.9 After", 2)
    d.text("PARA_AFTER.", 2)
    chunks = run(d.wrapper(), max_tokens=500, target_tokens=300)
    check_invariants(chunks, 500)
    txt = all_text(chunks)
    assert "30 29" not in txt and "0 Reset" not in txt and "DIAG_GRID" not in txt and "(reserved)" not in txt
    for c in chunks:
        if c.chunk_type == "table":
            assert "MEANING_ON" in c.text, f"bit grid emitted as table: {c.text[:60]}"
    assert "HdrMeaning" in txt and "MEANING_OFF" in txt and "MEANING_ON" in txt
    reg = [c for c in chunks if c.register_name == "FOO_GRID_REG"]
    assert reg and _field_counts(reg, _fields("GRID", 3)) == {f: 1 for f in _fields("GRID", 3)}


@pytest.mark.parametrize("open_label", REG_LABELS)
@pytest.mark.parametrize("repeat_label", REG_LABELS)
def test_t18_register_heading_any_label_opens_register(open_label, repeat_label):
    """T18 / AC3 (amendment 1, CR-1d): a register heading opens a register whatever its label (section_header,
    caption, text, picture caption); its diagram text is excluded; the next page's repeat of the open register's
    heading (any label) does not open a new one; fields never leak into the previous register."""
    d = Doc()
    d.heading("9 Registers", 1)
    d.heading("Register 9.1. FOO_A_REG (0x0000)", 1)
    for f in _fields("AREG", 2):
        d.text(_field_text(f), 1)
    _reg_heading(d, "Register 9.2. FOO_B_REG (0x0004)", 1, open_label, diagram=["DIAG_B_BITS", "FOO_B_DIAGNAME"])
    for f in _fields("BREG", 3):
        d.text(_field_text(f), 1)
    _reg_heading(d, "Register 9.2. FOO_B_REG (0x0004)", 2, repeat_label, diagram=["DIAG_B_AGAIN"])
    for f in _fields("BREG", 6)[3:]:
        d.text(_field_text(f), 2)
    _reg_heading(d, "Register 9.3. FOO_C_REG (0x0008)", 2, open_label, diagram=["DIAG_C_BITS"])
    d.text(_field_text("CREG_F00"), 2)
    chunks = run(d.wrapper(), max_tokens=1000, target_tokens=600)
    check_invariants(chunks, 1000)
    by = {}
    for c in chunks:
        if c.chunk_type == "register":
            by.setdefault(c.register_name, []).append(c)
    assert set(by) == {"FOO_A_REG", "FOO_B_REG", "FOO_C_REG"}
    assert [c.register_address for c in by["FOO_B_REG"]] == ["0x0004"]
    assert (by["FOO_B_REG"][0].page_start, by["FOO_B_REG"][0].page_end) == (1, 2)
    assert by["FOO_C_REG"][0].register_address == "0x0008"
    assert _field_counts(by["FOO_B_REG"], _fields("BREG", 6)) == {f: 1 for f in _fields("BREG", 6)}
    assert not any(f in all_text(by["FOO_A_REG"]) for f in _fields("BREG", 6))
    assert "CREG_F00" in all_text(by["FOO_C_REG"]) and "CREG_F00" not in all_text(by["FOO_B_REG"])
    txt = all_text(chunks)
    for bad in ("DIAG_B_BITS", "FOO_B_DIAGNAME", "DIAG_B_AGAIN", "DIAG_C_BITS"):
        assert bad not in txt


@pytest.mark.parametrize("case,merged", [
    (dict(part2_caption="Table 8. ACME other registers"), False),                        # own new caption
    (dict(part2_caption="Table 8. ACME other registers", part1_caption=None), False),     # first captionless
    (dict(part2_caption="Table 8. ACME other registers", between="running", running=True), False),
    (dict(part2_caption=None), True),                                                     # captionless, same header
    (dict(part2_caption="Table 7. ACME widget registers …continued"), True),          # continuation
    (dict(part2_caption="Table 7 - cont'd from previous page"), True),
], ids=["own-caption", "own-caption-first-captionless", "own-caption-running-between", "captionless-same-header",
        "ellipsis-continued", "contd-from-previous"])
def test_t19_merge_rule_own_caption_never_merged(case, merged):
    """T19 / AC4 (amendment 1, CR-1e): the next table with its own new (non-continuation) caption and the same header
    is NOT merged; a captionless same-header table on the next page IS merged; a continuation caption IS merged."""
    chunks = run(_two_part_doc(**case).wrapper(), max_tokens=500, target_tokens=300)
    check_invariants(chunks, 500)
    tables = _tables(chunks)
    assert len(tables) == (1 if merged else 2)
    if not merged:
        first, second = sorted(tables.values(), key=lambda cs: cs[0].chunk_id)
        assert all("ROW_P2_" not in c.text for c in first) and all("ROW_P1_" not in c.text for c in second)
        assert all("Table 8. ACME other registers" in c.text for c in second)
        assert all("Table 8. ACME other registers" not in c.text for c in first)
        assert all(c.page_end == 1 for c in first) and all(c.page_start == 2 for c in second)


# ================================================================= amendment 2 (CR-2): T20-T25

def _bbox(t, b, l=60.0, r=520.0):
    return {"l": l, "t": t, "r": r, "b": b, "coord_origin": "BOTTOMLEFT"}


def _set_prov(d, ref, *frags):
    """frags: (page, top, bottom, start, end) -> prov entries with real bbox and charspan (end exclusive)."""
    node = d._node(ref)
    node["prov"] = [{"page_no": p, "bbox": _bbox(t, b), "charspan": [s, e]} for p, t, b, s, e in frags]
    if node.get("label") == "picture":
        for cap in node["captions"]:
            cn = d._node(cap["$ref"])
            cn["prov"] = [{"page_no": frags[0][0], "bbox": _bbox(frags[0][1] + 20, frags[0][1] + 10),
                           "charspan": [0, len(cn["text"])]}]


@pytest.mark.parametrize("order,position", [("before", "below"), ("after", "below"), ("before", "above")])
@pytest.mark.parametrize("label", ["section_header", "picture_caption"])
def test_t20_multi_page_fragment_goes_to_register_by_page_position(order, position, label):
    """T20 / AC3+AC4 (amendment 2, V1-1): an item whose prov spans p1-p2 is split by prov charspan. The p1 fragment
    stays with the p1 register; a p2 fragment lying BELOW (by bbox) the p2 register heading belongs to that register
    even when reading order puts the item before the heading; a p2 fragment ABOVE the p2 heading (and before it in
    reading order) stays with the p1 register. Furniture text inside the fragment is removed."""
    d = Doc()
    d.heading("9 Registers", 1)
    h1 = d.heading("Register 9.1. FOO_A_REG (0x0000)", 1)
    _set_prov(d, h1, (1, 780, 770, 0, 34))
    for i, f in enumerate(("FOO_A1", "FOO_A2")):
        r = d.text(f"{f} Set this bit to enable {f.lower()}. (R/W)", 1)
        _set_prov(d, r, (1, 600 - 100 * i, 560 - 100 * i, 0, 40))
    p2_fields = ("FOO_B1", "FOO_B2") if position == "below" else ("FOO_A4", "FOO_A5")
    frag1 = "FOO_A3 Set this bit to enable foo_a3. (R/W) Submit Documentation Feedback"
    frag2 = " ".join(f"{f} Set this bit to clear {f.lower()}. (WT)" for f in p2_fields)
    text = frag1 + " " + frag2
    head2 = "Register 9.2. FOO_B_REG (0x0004)"
    frag2_box = (600, 300) if position == "below" else (790, 700)
    head2_box = (760, 631) if position == "below" else (600, 500)

    def add_merged():
        r = d.text(text, 1)
        _set_prov(d, r, (1, 60, 30, 0, len(frag1)), (2, frag2_box[0], frag2_box[1], len(frag1) + 1, len(text)))

    def add_head2():
        if label == "picture_caption":
            r = d.picture(2, children=["DIAG_B"], caption=head2)
        else:
            r = d.heading(head2, 2)
        _set_prov(d, r, (2, head2_box[0], head2_box[1], 0, 0 if label == "picture_caption" else len(head2)))

    if order == "before":
        add_merged()
        add_head2()
    else:
        add_head2()
        add_merged()
    r = d.text("FOO_B3 Set this bit to clear foo_b3. (WT)", 2)
    _set_prov(d, r, (2, 250, 220, 0, 41))
    w = d.wrapper()
    for mx, tg in ((1000, 600), (40, 30)):
        chunks = run(w, max_tokens=mx, target_tokens=tg)
        check_invariants(chunks, mx)
        a = [c for c in chunks if c.register_name == "FOO_A_REG"]
        b = [c for c in chunks if c.register_name == "FOO_B_REG"]
        assert a and b and all(c.register_address == "0x0004" for c in b)
        a_txt, b_txt = all_text(a), all_text(b)
        want_a = ["FOO_A1", "FOO_A2", "FOO_A3"] + (list(p2_fields) if position == "above" else [])
        want_b = (list(p2_fields) if position == "below" else []) + ["FOO_B3"]
        assert _field_counts(a, want_a) == {f: 1 for f in want_a}, (mx, a_txt[:200])
        assert _field_counts(b, want_b) == {f: 1 for f in want_b}, (mx, b_txt[:200])
        assert not any(_field_counts(b, [f])[f] for f in want_a) and not any(_field_counts(a, [f])[f] for f in want_b)
        assert "Submit Documentation Feedback" not in all_text(chunks)
        assert all(c.page_start == 2 and c.page_end == 2 for c in b), [(c.page_start, c.page_end) for c in b]
        if position == "below":
            assert all(c.page_start == 1 and c.page_end == 1 for c in a), [(c.page_start, c.page_end) for c in a]


REP = "0: Not add"  # real ESP split-field text (V1-2)


def _rh_doc(kind):
    """Doc for T21. kind selects where the repeated text REP sits on pages 1-3."""
    d = Doc()
    for page in (1, 2, 3):
        if kind in ("first", "first-last-mix") and not (kind == "first-last-mix" and page == 2):
            d.heading(REP, page) if page == 1 else d.text(REP, page, label="caption")
        d.heading(f"{page} Section{page}", page)
        d.text(f"Body paragraph one on page {page}.", page)
        if kind == "middle":
            d.text(REP, page)
        if kind == "middle-some-pages" and page == 3:
            d.text(REP, page)
        d.text(f"Body paragraph two on page {page}.", page)
        if kind == "first-last-mix" and page == 2:
            d.text(REP, page)  # last body element of page 2
        if kind == "register":
            d.heading(f"Register {page}.1. FOO_R{page}_REG (0x000{page})", page)
            d.text(f"FOO_R{page}_EN Set this bit. (R/W)", page)
            d.text(REP, page)  # last element of the page, but inside a register block
        if kind == "list":
            g = d.group("list")
            d.text(f"Step one of page {page}.", page, label="list_item", parent=g)
            d.text(REP, page, label="list_item", parent=g)  # last element, inside a list
    if kind == "middle-some-pages":  # first on p1 and p2, middle on p3 -> not on every page an edge -> kept
        for page in (1, 2):
            first = d.text(REP, page)
            d.body["children"].remove({"$ref": first})
            idx = next(i for i, c in enumerate(d.body["children"])
                       if d._node(c["$ref"])["prov"][0]["page_no"] == page)
            d.body["children"].insert(idx, {"$ref": first})
    _geometry_follows_order(d)
    return d


def _geometry_follows_order(d):
    """Give every body item a bbox that descends down its page in reading order (geometry agrees with order)."""
    seen = {}

    def walk(node):
        for ch in node["children"]:
            item = d._node(ch["$ref"])
            if "prov" in item and item["prov"]:
                page = item["prov"][0]["page_no"]
                k = seen.get(page, 0)
                seen[page] = k + 1
                item["prov"][0]["bbox"] = _bbox(780 - 30 * k, 765 - 30 * k)
            if not ch["$ref"].startswith("#/pictures/"):
                walk(item)

    walk(d.body)


@pytest.mark.parametrize("kind,dropped", [
    ("first", 3), ("first-last-mix", 3), ("middle", 0), ("middle-some-pages", 0), ("register", 0), ("list", 0),
])
def test_t21_running_header_only_at_page_edges(kind, dropped, tmp_path):
    """T21 / AC2 (amendment 2, V1-2): text repeated on >=3 pages is a running header only if it is the first or last
    body element on every page where it appears (here reading order and page geometry agree). A repeat in the
    middle of a page, an edge repeat on only some pages, and a repeat inside a register block or a list group are
    real content and kept. stats['dropped_running_headers'] counts the removed items."""
    mod = _chunk()
    w = _rh_doc(kind).wrapper()
    chunks = run(w, max_tokens=500, target_tokens=300)
    check_invariants(chunks, 500)
    n = all_text(chunks).count(REP)
    assert all(REP not in s for c in chunks for s in c.section_path) or dropped == 0
    assert n == 3 - dropped, (kind, n)
    for page in (1, 2, 3):
        assert f"Body paragraph one on page {page}." in all_text(chunks)
    res = mod.chunk_file(_write(tmp_path, w), out_dir=tmp_path / "o", count_tokens=fake_count,
                         max_tokens=500, target_tokens=300)
    assert "dropped_running_headers" in res.stats, sorted(res.stats)
    assert res.stats["dropped_running_headers"] == dropped
    assert type(res.stats["dropped_running_headers"]) is int


@pytest.mark.parametrize("rows,kept", [
    ([["31", "30 29", "28", "", "3 2", "1", "0"], ["0", "0 0", "1", "0", "0 0", "0", "0 Reset"]], False),
    ([["31", "24", "23 16", "15", "0"], ["0", "0", "0 0", "1", "Reset"]], False),
    ([["7", "6", "5", "4"], ["0", "1", "0", "0"]], False),                       # reset values only, no 'Reset'
    ([["0", "1", "2"], ["9600", "19200", "115200"]], True),                     # ascending: value table
    ([["3", "2", "1", "0"], ["slow", "fast", "faster", "fastest"]], True),     # last row not reset values
    ([["128", "64", "32"], ["1", "2", "3"]], True),                             # not bit positions 0-63
    ([["0", "1"], ["10", "20"]], True),                                         # 2x2 numeric data
], ids=["esp-grid", "esp-grid-2", "reset-digits-only", "ascending-values", "text-last-row", "over-63", "2x2-data"])
@pytest.mark.parametrize("header", [False, True])
def test_t22_bit_grid_vs_numeric_tables_in_register(rows, kept, header):
    """T22 / AC2 (amendment 2, V1-3): inside a register block only a true bit grid (row 0 bit positions 0-63,
    non-increasing; last row reset digits and/or 'Reset') is dropped, whatever the header flags; any other numeric
    table is kept with every cell value."""
    d = Doc()
    d.heading("9 Registers", 1)
    d.heading("Register 9.7. FOO_NUM_REG (0x001C)", 1)
    d.picture(1, children=["DIAG_NUM"])
    d.text("FOO_NUM_F0 Set this bit. (R/W)", 1)
    d.table(rows, 1, header=header)
    d.heading("9.9 After", 2)
    d.text("PARA_AFTER.", 2)
    chunks = run(d.wrapper(), max_tokens=500, target_tokens=300)
    check_invariants(chunks, 500)
    txt = all_text(chunks)
    tables = [c for c in chunks if c.chunk_type == "table"]
    if kept:
        ttxt = all_text(tables)
        assert tables, "numeric data table dropped as a bit grid"
        for v in [c for r in rows for c in r if c]:
            assert re.search(r"(?<![0-9A-Za-z])" + re.escape(v) + r"(?![0-9A-Za-z])", ttxt), (v, ttxt[:200])
    else:
        assert not tables
        assert "Reset" not in txt and "DIAG_NUM" not in txt
    assert "FOO_NUM_F0" in all_text([c for c in chunks if c.register_name == "FOO_NUM_REG"])


GEN_CAPTION = "Table 5. ACME baud settings"


def _generic_doc(extra_rows=0, cont=False):
    d = Doc()
    d.heading("5 Baud", 1)
    rows = [["Rate", "Divider", "Notes"],
            ["9600", "10", "slow"],
            ["19200", "5", ""],                       # empty cell omitted
            ["Group A", "Group A", "Group A"],        # merged section row: written once
            ["X1", "Y1", "X1"]]                       # non-adjacent repeat: both kept
    rows += [[f"R{i:02d}", f"{i}", f"note {i}"] for i in range(extra_rows)]
    if cont:
        d.table(rows[:3], 1, caption=GEN_CAPTION)
        ref = d.table([rows[0]] + rows[3:], 2, caption=GEN_CAPTION + " …continued")
        _merge_row(d, ref, 1)
    else:
        ref = d.table(rows, 1, caption=GEN_CAPTION)
        _merge_row(d, ref, 3)
    return d


def _merge_row(d, ref, r):
    """Make grid row r one merged cell spanning all columns, as Docling exports it (one cell, col_span = n,
    repeated in every grid column)."""
    data = d._node(ref)["data"]
    row = data["grid"][r]
    cell = dict(row[0], col_span=len(row), start_col_offset_idx=0, end_col_offset_idx=len(row))
    data["table_cells"] = [c for c in data["table_cells"] if c not in row] + [cell]
    data["grid"][r] = [cell] * len(row)


@pytest.mark.parametrize("cont", [False, True], ids=["single", "continued"])
def test_t23_generic_table_as_list_lines(cont):
    """T23 / AC6 (amendment 2): a generic table is the caption line (suffix removed) then one
    '- Header: value; ...' line per row; empty cells omitted; a merged cell repeated in adjacent columns written
    once; every cell value present; no '|' grid."""
    chunks = run(_generic_doc(cont=cont).wrapper(), max_tokens=500, target_tokens=300)
    check_invariants(chunks, 500)
    pieces = [c for c in chunks if c.chunk_type == "table"]
    assert len(pieces) == 1
    lines = pieces[0].text.splitlines()
    assert lines[0] == GEN_CAPTION
    assert "- Rate: 9600; Divider: 10; Notes: slow" in lines
    assert "- Rate: 19200; Divider: 5" in lines
    assert "- Rate: X1; Divider: Y1; Notes: X1" in lines
    grp = [line for line in lines if "Group A" in line]
    assert len(grp) == 1 and grp[0].startswith("- ") and grp[0].count("Group A") == 1
    assert len(lines) == 5 and " | " not in pieces[0].text and "continued" not in pieces[0].text
    assert [line for line in lines[1:] if not line.startswith("- ")] == []


def test_t23b_generic_table_split_caption_on_every_piece():
    """T23 / AC6: a split generic table repeats the caption line on top of every piece; each row line is whole and
    appears exactly once; no value lost."""
    chunks = run(_generic_doc(extra_rows=20).wrapper(), max_tokens=40, target_tokens=30)
    check_invariants(chunks, 40)
    pieces = [c for c in chunks if c.chunk_type == "table"]
    assert len(pieces) >= 3
    for c in pieces:
        assert c.text.splitlines()[0] == GEN_CAPTION
    all_lines = [line for c in pieces for line in c.text.splitlines()[1:]]
    for i in range(20):
        assert all_lines.count(f"- Rate: R{i:02d}; Divider: {i}; Notes: note {i}") == 1, i


REG_CAPTION = "Table 12. ACME FOO control register (FOOCTRL, offset 0x010)"
REG_ROWS = [
    ["Bit", "Symbol", "Value", "Description", "Reset value"],
    ["0", "FOO_EN", "", "Enable the foo block.", "0"],
    ["0", "FOO_EN", "1", "Enabled. Foo runs.", "0"],
    ["0", "", "0", "Disabled. Foo stops.", "0"],                  # merged symbol cell left empty; value order 1, 0
    ["1", "-", "-", "Reserved. Read value is undefined.", "-"],
    ["3:2", "FOO_MODE", "", "Selects the foo mode.", "0"],
    ["3:2", "FOO_MODE", "0x0", "Mode A.", ""],
    ["3:2", "FOO_MODE", "0x1", "Mode B.", ""],
    ["7:4", "-", "-", "Reserved.", "-"],
    ["8", "FOO_GO", "", "Start foo.", "1"],
]
REG_LINES = [
    "- Bit 0, FOO_EN (reset 0): Enable the foo block. Value 1: Enabled. Foo runs. Value 0: Disabled. Foo stops.",
    "- Bits 3:2, FOO_MODE (reset 0): Selects the foo mode. Value 0x0: Mode A. Value 0x1: Mode B.",
    "- Bit 8, FOO_GO (reset 1): Start foo.",
]


def _regtable_doc(rows=REG_ROWS, caption=REG_CAPTION):
    d = Doc()
    d.heading("5 Regs", 1)
    d.table(rows, 1, caption=caption)
    return d


@pytest.mark.parametrize("hdr", [
    ["Bit", "Symbol", "Value", "Description", "Reset value"],
    ["BITS", "Name", "Value", "Description", "Reset Value"],
    ["bit", "symbol", "value", "description", "reset value"],
], ids=["Bit-Symbol", "BITS-Name", "lowercase"])
def test_t24_register_table_one_line_per_field(hdr):
    """T24 / AC6 (amendment 2): a register table (bit column Bit/Bits + name column Symbol/Name, any case) is one line
    per field: '- Bit <b>, <SYM> (reset <r>): <desc>' ('Bits' when b has ':'), value rows appended as ' Value v: text.'
    in source order (merged cells resolved), reserved rows '- Bit(s) <b>: Reserved. <rest>', fields in source order;
    register_name/address from the caption."""
    chunks = run(_regtable_doc([hdr] + REG_ROWS[1:]).wrapper(), max_tokens=500, target_tokens=300)
    check_invariants(chunks, 500)
    pieces = [c for c in chunks if c.chunk_type == "table"]
    assert len(pieces) == 1 and (pieces[0].register_name, pieces[0].register_address) == ("FOOCTRL", "0x010")
    lines = pieces[0].text.splitlines()
    assert lines[0] == REG_CAPTION
    for want in REG_LINES:
        assert want in lines, (want, lines)
    res1 = [line for line in lines if re.match(r"- Bits? 1: ", line)]
    assert len(res1) == 1 and res1[0].startswith("- Bit 1: Reserved.") and "Read value is undefined." in res1[0]
    assert res1[0].count("Reserved") == 1
    res74 = [line for line in lines if re.match(r"- Bits? 7:4: ", line)]
    assert len(res74) == 1 and re.fullmatch(r"- Bits? 7:4: Reserved\.", res74[0].rstrip())
    order = [lines.index(REG_LINES[0]), lines.index(res1[0]), lines.index(REG_LINES[1]), lines.index(res74[0]),
             lines.index(REG_LINES[2])]
    assert order == sorted(order) and len(lines) == 6
    assert " | " not in pieces[0].text


def test_t24b_register_table_split_never_splits_a_field():
    """T24 / AC6: a split register table repeats the caption line on every piece and never splits a field line;
    every field (and every value option) appears exactly once."""
    rows = [REG_ROWS[0]]
    for i in range(12):
        rows += [[str(i), f"FLD{i:02d}", "", f"Field {i} does things.", "0"],
                 [str(i), f"FLD{i:02d}", "0", f"Off {i}.", ""],
                 [str(i), f"FLD{i:02d}", "1", f"On {i}.", ""]]
    chunks = run(_regtable_doc(rows).wrapper(), max_tokens=45, target_tokens=30)
    check_invariants(chunks, 45)
    pieces = [c for c in chunks if c.chunk_type == "table"]
    assert len(pieces) >= 3 and len({c.table_id for c in pieces}) == 1
    lines = []
    for c in pieces:
        ls = c.text.splitlines()
        assert ls[0] == REG_CAPTION
        lines += ls[1:]
    for i in range(12):
        want = f"- Bit {i}, FLD{i:02d} (reset 0): Field {i} does things. Value 0: Off {i}. Value 1: On {i}."
        assert lines.count(want) == 1, want
    assert len(lines) == 12


def test_t24c_register_table_extra_column_not_lost():
    """T24 / AC6 'nothing lost': an extra column of a register table (e.g. Access) keeps its value on the field's
    own line."""
    rows = [["Bit", "Symbol", "Description", "Reset value", "Access"],
            ["0", "FOO_RDY", "Ready flag.", "0", "ACC_RO"],
            ["1", "FOO_ERR", "Error flag.", "0", "ACC_W1C"]]
    chunks = run(_regtable_doc(rows).wrapper(), max_tokens=500, target_tokens=300)
    check_invariants(chunks, 500)
    lines = all_text([c for c in chunks if c.chunk_type == "table"]).splitlines()
    rdy = [line for line in lines if "FOO_RDY" in line]
    err = [line for line in lines if "FOO_ERR" in line]
    assert len(rdy) == 1 and rdy[0].startswith("- Bit 0, FOO_RDY (reset 0): Ready flag.") and "ACC_RO" in rdy[0]
    assert len(err) == 1 and err[0].startswith("- Bit 1, FOO_ERR (reset 0): Error flag.") and "ACC_W1C" in err[0]


ESP_FIELDS = [
    ("FOO_EN Set this bit to enable foo. (R/W)", "- FOO_EN (R/W): Set this bit to enable foo."),
    ("FOO_ST Status of foo. (RO)", "- FOO_ST (RO): Status of foo."),
    ("FOO_CLR Set this bit to clear foo. (WT)", "- FOO_CLR (WT): Set this bit to clear foo."),
    ("FOO_SEND Send one XON. (R/W/SS/SC)", "- FOO_SEND (R/W/SS/SC): Send one XON."),
    ("FOO_WR Write only value. (WO)", "- FOO_WR (WO): Write only value."),
    ("FOO_MODE 0: Mode A; 1: Mode B. (R/W)", "- FOO_MODE (R/W): 0: Mode A; 1: Mode B."),
    ("FOO_CLK Uses the clock (see note). (R/W)", "- FOO_CLK (R/W): Uses the clock (see note)."),
    ("FOO_NOTE Describes something without an access type", "- FOO_NOTE: Describes something without an access type"),
    ("Submit Documentation Feedback FOO_X Set x. (R/W)", "- FOO_X (R/W): Set x."),
]
ESP_HEAD = "Register 9.4. FOO_CTRL_REG (0x0010)"


def test_t25_esp_field_list_lines():
    """T25 / AC6 (amendment 2): an ESP register is the heading line then one '- NAME (ACCESS): description' line per
    field (trailing access of the source item; none -> '- NAME: description'), in source order."""
    d = Doc()
    d.heading("9 Registers", 1)
    d.heading(ESP_HEAD, 1)
    for src, _ in ESP_FIELDS:
        d.text(src, 1)
    chunks = run(d.wrapper(), max_tokens=500, target_tokens=300)
    check_invariants(chunks, 500)
    reg = [c for c in chunks if c.register_name == "FOO_CTRL_REG"]
    assert len(reg) == 1
    lines = reg[0].text.splitlines()
    assert lines[0] == ESP_HEAD
    assert lines[1:] == [want for _, want in ESP_FIELDS]


def test_t25b_esp_field_list_split_repeats_heading():
    """T25 / AC6: a split ESP register repeats the heading line on top of every piece; every field line is whole
    and appears exactly once, in order."""
    d = Doc()
    d.heading("9 Registers", 1)
    d.heading(ESP_HEAD, 1)
    wants = []
    for i in range(14):
        d.text(f"FOO_F{i:02d} Set this bit to configure part {i} of foo. (R/W)", 1 + i // 7)
        wants.append(f"- FOO_F{i:02d} (R/W): Set this bit to configure part {i} of foo.")
    chunks = run(d.wrapper(), max_tokens=40, target_tokens=30)
    check_invariants(chunks, 40)
    reg = [c for c in chunks if c.register_name == "FOO_CTRL_REG"]
    assert len(reg) >= 3
    got = []
    for c in reg:
        ls = c.text.splitlines()
        assert ls[0] == ESP_HEAD
        got += ls[1:]
    assert got == wants


# ================================================================= amendment 4 (Verify attempt 2): A1-A3

A1_CAPTION = "Table 14. ACME BAR register (BARCTL, offset 0x020)"
A1_HDR = ["Bit", "Symbol", "Value", "Description", "Reset value"]


def _a1_reserved_rows(sym, value, reset):
    """A data field, one reserved row with the given Value/Reset cells, another data field."""
    return [A1_HDR,
            ["0", "BAR_EN", "", "Enable bar.", "0"],
            ["3:1", sym, value, "Reserved bits stay zero.", reset],
            ["4", "BAR_GO", "", "Start bar.", "1"]]


def _a1_lines(chunks):
    pieces = [c for c in chunks if c.chunk_type == "table"]
    assert pieces and all(c.text.splitlines()[0] == A1_CAPTION for c in pieces)
    return [line for c in pieces for line in c.text.splitlines()[1:]]


@pytest.mark.parametrize("sym", ["-", "", "Reserved", "RESERVED"], ids=["dash", "empty", "Reserved", "RESERVED"])
@pytest.mark.parametrize("value,reset", [("", "0"), ("", "NA"), ("RV_VAL7", ""), ("RV_VAL7", "RV_RST9"),
                                         ("-", "0"), ("RV_VAL7", "-"), ("-", "-"), ("", "")],
                         ids=["reset0", "resetNA", "value", "value+reset", "dashvalue+reset0", "value+dashreset",
                              "dash-dash", "empty-empty"])
def test_a1_reserved_row_value_and_reset_cells_kept(sym, value, reset):
    """A1 / AC6 (amendment 4, V2-1): a reserved row (symbol '-', empty, 'Reserved', any case) stays one line
    '- Bits 3:1: Reserved. <rest of description>' plus its non-empty, non-'-' cells: ' Value <v>: <text>.' and
    ' (reset <r>)'. Every such cell appears exactly once on that line; '-' and empty cells are omitted (no
    '(reset -)', no 'Value -'). Neighbouring fields are unchanged."""
    chunks = run(_regtable_doc(_a1_reserved_rows(sym, value, reset), A1_CAPTION).wrapper(),
                 max_tokens=500, target_tokens=300)
    check_invariants(chunks, 500)
    lines = _a1_lines(chunks)
    res = [line for line in lines if line.startswith("- Bits 3:1")]
    assert len(res) == 1, lines
    line = res[0]
    assert "Reserved" in line and "Reserved bits stay zero." in line, line
    if reset not in ("", "-"):
        assert line.count(f"(reset {reset})") == 1, line
    else:
        assert "(reset" not in line, line
    if value not in ("", "-"):
        assert line.count(f"Value {value}") == 1, line
    else:
        assert "Value" not in line, line
    assert "- Bit 0, BAR_EN (reset 0): Enable bar." in lines and "- Bit 4, BAR_GO (reset 1): Start bar." in lines
    assert len(lines) == 3


@pytest.mark.parametrize("resets,want", [
    (["RA", "RA", "RB"], "RA, RB"),
    (["RB", "", "RA", "-", "RB"], "RB, RA"),
    (["RA", "RB", "RC", "RB", "RA"], "RA, RB, RC"),
    (["", "RA", "RA"], "RA"),
    (["-", "-", "-"], None),
], ids=["two", "order-kept-dash-empty", "three-dups", "late-first", "all-dash"])
def test_a1b_field_lists_every_distinct_reset(resets, want):
    """A1 / AC6 (amendment 4, V2-1): a field whose rows carry different reset values lists them all, once each, in
    source order: '- Bit 0, BAR_MODE (reset r1, r2): ...'. Empty and '-' cells are omitted. Every value option
    stays on the field's line in source order."""
    rows = [A1_HDR] + [["0", "BAR_MODE", "" if i == 0 else f"0x{i}", f"Text {i}.", r] for i, r in enumerate(resets)]
    chunks = run(_regtable_doc(rows, A1_CAPTION).wrapper(), max_tokens=500, target_tokens=300)
    check_invariants(chunks, 500)
    lines = _a1_lines(chunks)
    assert len(lines) == 1, lines
    head = "- Bit 0, BAR_MODE" + (f" (reset {want})" if want else "") + ": Text 0."
    assert lines[0].startswith(head), (head, lines[0])
    assert lines[0].count("(reset") == (1 if want else 0)
    opts = [f"Value 0x{i}: Text {i}." for i in range(1, len(resets))]
    pos = [lines[0].index(o) for o in opts]
    assert pos == sorted(pos)


def test_a1c_reserved_and_reset_cells_on_every_entry_path(tmp_path, monkeypatch, capsys):
    """A1 / AC6 + AC1 (amendment 4, V2-1): the kept reserved Value/Reset cells and the multi-reset list are the same
    through chunk_document, chunk_file (JSONL) and the CLI."""
    mod = _chunk()
    rows = [A1_HDR,
            ["0", "BAR_SEL", "", "Select.", "RS1"],
            ["0", "BAR_SEL", "1", "One.", "RS2"],
            ["7:1", "Reserved", "RV_V", "Keep zero.", "RV_R"]]
    w = _regtable_doc(rows, A1_CAPTION).wrapper()
    direct = _a1_lines(run(w, max_tokens=500, target_tokens=300))
    res = mod.chunk_file(_write(tmp_path, w), out_dir=tmp_path / "o", count_tokens=fake_count,
                         max_tokens=500, target_tokens=300)
    jsonl = [json.loads(x) for x in res.jsonl_path.read_text(encoding="utf-8").splitlines()]
    cli_mod = _cli_env(monkeypatch, tmp_path)
    p = _write(tmp_path, w, "acme-um__p3-4.json")
    assert exit_code(cli_mod.main, ["--parsed", str(p), "--max-tokens", "500", "--target-tokens", "300"]) == 0
    cli_rows = [json.loads(x) for x in (tmp_path / "cli_out" / "acme-um__p3-4.jsonl").read_text("utf-8").splitlines()]
    for got in (direct,
                [ln for r in jsonl if r["chunk_type"] == "table" for ln in r["text"].splitlines()[1:]],
                [ln for r in cli_rows if r["chunk_type"] == "table" for ln in r["text"].splitlines()[1:]]):
        sel = [ln for ln in got if "BAR_SEL" in ln]
        assert len(sel) == 1 and sel[0].startswith("- Bit 0, BAR_SEL (reset RS1, RS2): Select."), got
        rsv = [ln for ln in got if ln.startswith("- Bits 7:1")]
        assert len(rsv) == 1 and "Value RV_V" in rsv[0] and "(reset RV_R)" in rsv[0] and "Keep zero." in rsv[0], got


A2_REP = "ACME family manual"   # running-header-like text, top of every page


def _a2_doc(unknown):
    """Pages 1-3: A2_REP first on the page, then body (geometry descends in reading order). `unknown` removes bboxes:
    ('cand' | 'neigh' | 'table', pages, form) with form 'missing' (no bbox key) or 'empty' ({})."""
    d = Doc()
    refs = {}
    for page in (1, 2, 3):
        refs[("cand", page)] = d.text(A2_REP, page)
        if page == 1:
            d.heading("1 Intro", 1)
        refs[("neigh", page)] = d.text(f"Body one on page {page}.", page)
        refs[("table", page)] = d.table([["HdrK", "HdrV"], [f"K{page}", f"V{page}"]], page)
        d.text(f"Body two on page {page}.", page)
    _geometry_follows_order(d)
    if unknown:
        what, pages, form = unknown
        for page in pages:
            prov = d._node(refs[(what, page)])["prov"][0]
            if form == "missing":
                del prov["bbox"]
            else:
                prov["bbox"] = {}
    return d


A2_CASES = {
    "all-known (control)": (None, 3),
    "cand-all-pages": (("cand", (1, 2, 3)), 0),
    "cand-one-page": (("cand", (3,)), 0),
    "neighbour-all-pages": (("neigh", (1, 2, 3)), 0),
    "neighbour-one-page": (("neigh", (2,)), 0),
    "table-neighbour-one-page": (("table", (1,)), 0),
}


@pytest.mark.parametrize("form", ["missing", "empty"])
@pytest.mark.parametrize("case", list(A2_CASES), ids=list(A2_CASES))
def test_a2_unknown_position_is_never_a_page_edge(case, form, tmp_path):
    """A2 / AC2 (amendment 4, V2-2): an item whose own position, or the position of an item it is compared with on
    that page (body text or table), is unknown (bbox missing or {}) is never at the page edge, so text repeated on
    3 pages is kept on every page (no partial drop) and stats['dropped_running_headers'] is 0. With all positions
    known (control) the same top-of-page text is dropped on all 3 pages and counted 3. Body text is never lost."""
    mod = _chunk()
    unknown, dropped = A2_CASES[case]
    if unknown:
        unknown = (*unknown, form)
    w = _a2_doc(unknown).wrapper()
    chunks = run(w, max_tokens=500, target_tokens=300)
    check_invariants(chunks, 500)
    txt = all_text(chunks)
    assert txt.count(A2_REP) == 3 - dropped, (case, txt.count(A2_REP))
    for page in (1, 2, 3):
        assert f"Body one on page {page}." in txt and f"Body two on page {page}." in txt
    res = mod.chunk_file(_write(tmp_path, w), out_dir=tmp_path / "o", count_tokens=fake_count,
                         max_tokens=500, target_tokens=300)
    assert res.stats["dropped_running_headers"] == dropped
    rows = [json.loads(x) for x in res.jsonl_path.read_text(encoding="utf-8").splitlines()]
    assert sum(r["text"].count(A2_REP) for r in rows) == 3 - dropped


A3_TEXT = "Alpha beta. Gamma delta. Epsilon zeta."   # spans: [0,11] [12,24] [25,38]


def _a3_doc(spans, marker=""):
    """One multi-page text item; spans: [(page, start, end)] in prov order, indexing orig = marker + A3_TEXT."""
    d = Doc()
    d.heading("1 Intro", 1)
    ref = d.text(A3_TEXT, 1)
    node = d._node(ref)
    node["orig"] = marker + A3_TEXT
    node["prov"] = [{"page_no": p, "bbox": _bbox(500 - 10 * i, 490 - 10 * i), "charspan": [s, e]}
                    for i, (p, s, e) in enumerate(spans)]
    d.text("Closing paragraph.", 3)
    return d


A3_BAD = {
    "overlap": [(1, 0, 18), (2, 8, 38)],
    "overlap-by-one": [(1, 0, 12), (2, 11, 38)],
    "overlap-three-pages": [(1, 0, 11), (2, 12, 26), (3, 24, 38)],
    "same-span-twice": [(1, 0, 38), (2, 0, 38)],
    "pages-out-of-order": [(2, 0, 11), (1, 12, 38)],
    "spans-out-of-order": [(1, 25, 38), (2, 0, 24)],
    "duplicate-page-split": [(1, 0, 11), (2, 12, 24), (1, 25, 38)],
    "out-of-range-end": [(1, 0, 11), (2, 12, 39)],
    "negative-start": [(1, -1, 11), (2, 12, 38)],
    "reversed-span": [(1, 11, 0), (2, 12, 38)],
    "non-whitespace-gap": [(1, 0, 11), (2, 18, 38)],
}


@pytest.mark.parametrize("case", list(A3_BAD), ids=list(A3_BAD))
def test_a3_invalid_charspans_raise_chunk_error(case):
    """A3 / AC3 (amendment 4, V2-3): a multi-page item's charspans must be in range, non-overlapping and in page
    order, with each page at most once; anything else raises ChunkError, never duplicated, reordered or guessed
    text. A gap holding non-whitespace text would be guessed text, so it raises too."""
    mod = _chunk()
    with pytest.raises(mod.ChunkError):
        run(_a3_doc(A3_BAD[case]).wrapper(), max_tokens=500, target_tokens=300)


@pytest.mark.parametrize("spans,marker", [
    ([(1, 0, 11), (2, 12, 38)], ""),
    ([(1, 0, 11), (2, 12, 24), (3, 25, 38)], ""),
    ([(1, 0, 11), (2, 11, 38)], ""),                    # touching spans: no overlap
    ([(1, 2, 13), (2, 14, 40)], "· "),                  # spans index orig (list marker)
    ([(1, 0, 11), (1, 12, 24), (2, 25, 38)], ""),       # amendment 5 (O-1): consecutive same-page entries are valid
], ids=["two-pages", "three-pages", "touching", "list-marker", "same-page-adjacent"])
def test_a3b_valid_charspans_split_once_per_page(spans, marker):
    """A3 / AC3 (amendment 4, V2-3) control: valid, ordered, non-overlapping charspans (whitespace-only gaps, touching
    spans, list-marker offset) split the item into per-page fragments with every word exactly once. Amendment 5 (O-1):
    the former invalid case `duplicate-page-adjacent` (pages [1, 1, 2]) is valid and is checked here as
    `same-page-adjacent`."""
    chunks = run(_a3_doc(spans, marker).wrapper(), max_tokens=500, target_tokens=300)
    check_invariants(chunks, 500)
    txt = all_text(chunks)
    for word in ("Alpha", "beta.", "Gamma", "delta.", "Epsilon", "zeta."):
        assert txt.count(word) == 1, (word, txt)
    pages = sorted({p for p, _, _ in spans})
    assert min(c.page_start for c in chunks) == pages[0] and max(c.page_end for c in chunks) >= pages[-1]


@pytest.mark.parametrize("case", ["overlap", "duplicate-page-split", "pages-out-of-order"])
def test_a3c_invalid_charspans_fail_loudly_on_file_and_cli(case, tmp_path, monkeypatch, capsys):
    """A3 / AC3 + §8 (amendment 4, V2-3): through chunk_file the invalid charspans raise ChunkError and leave no
    JSONL or temp file; through the CLI the exit code is 1 with a message on stderr."""
    mod = _chunk()
    w = _a3_doc(A3_BAD[case]).wrapper()
    out = tmp_path / "o"
    with pytest.raises(mod.ChunkError):
        mod.chunk_file(_write(tmp_path, w), out_dir=out, count_tokens=fake_count, max_tokens=500, target_tokens=300)
    assert not out.exists() or not any(out.iterdir())
    cli_mod = _cli_env(monkeypatch, tmp_path)
    p = _write(tmp_path, w, "acme-um__p5-6.json")
    assert exit_code(cli_mod.main, ["--parsed", str(p)]) == 1
    assert capsys.readouterr().err.strip()
    cli_out = tmp_path / "cli_out"
    assert not cli_out.exists() or not any(cli_out.iterdir())


# ================================================================= amendment 5 (Verify attempt 3: V3-1, V3-2, O-1)

A4_M = "Keep these bits zero."          # merged-cell text (distinct from every other cell)


def _a4_merge(d, table_ref, r, c, n):
    """Make grid cells c..c+n-1 of row r one real Docling merged cell (col_span n), as Docling exports it: the same
    cell (text of column c) repeated at every grid position it covers, with start/end column offsets."""
    item = d._node(table_ref)
    grid = item["data"]["grid"]
    cell = dict(grid[r][c], col_span=n, start_col_offset_idx=c, end_col_offset_idx=c + n)
    covered = [grid[r][k] for k in range(c, c + n)]
    item["data"]["table_cells"] = [x for x in item["data"]["table_cells"] if not any(x is y for y in covered)]
    item["data"]["table_cells"].append(cell)
    for k in range(c, c + n):
        grid[r][k] = cell


def _a4_doc(rows, merges):
    """A1-style register table: BAR_EN field, the rows under test, BAR_GO field. merges: [(row index in `rows`,
    start column, span)]; columns are Bit 0, Symbol 1, Value 2, Description 3, Reset value 4."""
    d = Doc()
    d.heading("5 Regs", 1)
    ref = d.table([A1_HDR, ["0", "BAR_EN", "", "Enable bar.", "0"]] + rows + [["4", "BAR_GO", "", "Start bar.", "1"]],
                  1, caption=A1_CAPTION)
    for r, c, n in merges:
        _a4_merge(d, ref, r + 2, c, n)
    return d


# case: (rows, merges, exact line or None, prefix the line starts with, merged text expected on the line)
A4_CASES = {
    "field-desc+reset": ([["2", "BAR_MD", "", A4_M, A4_M]], [(0, 3, 2)],
                         "- Bit 2, BAR_MD: Keep these bits zero.", None),
    "field-symbol+value": ([["2", "BAR_MD", "BAR_MD", "Pick mode.", "1"]], [(0, 1, 2)],
                           "- Bit 2, BAR_MD (reset 1): Pick mode.", None),
    "field-value+desc": ([["2", "BAR_MD", A4_M, A4_M, "0"]], [(0, 2, 2)], None, "- Bit 2, BAR_MD (reset 0):"),
    "field-value+desc+reset-3": ([["2", "BAR_MD", A4_M, A4_M, A4_M]], [(0, 2, 3)], None, "- Bit 2, BAR_MD:"),
    "value-row-desc+reset": ([["2", "BAR_MD", "", "Select.", "0"], ["2", "BAR_MD", "0x1", A4_M, A4_M]], [(1, 3, 2)],
                             "- Bit 2, BAR_MD (reset 0): Select. Value 0x1: Keep these bits zero.", None),
    "value-row-value+desc": ([["2", "BAR_MD", "", "Select.", "0"], ["2", "BAR_MD", A4_M, A4_M, "1"]], [(1, 2, 2)],
                             None, "- Bit 2, BAR_MD (reset 0, 1): Select."),
    "reserved-desc+reset": ([["3:1", "-", "-", A4_M, A4_M]], [(0, 3, 2)],
                            "- Bits 3:1: Reserved. Keep these bits zero.", None),
    "reserved-value+desc+reset-3": ([["3:1", "-", A4_M, A4_M, A4_M]], [(0, 2, 3)], None, "- Bits 3:1:"),
    "reserved-symbol..desc-3": ([["3:1", "Reserved", "Reserved", "Reserved", "0"]], [(0, 1, 3)],
                                "- Bits 3:1 (reset 0): Reserved.", None),
    "reserved-symbol..reset-4": ([["3:1", "Reserved", "Reserved", "Reserved", "Reserved"]], [(0, 1, 4)],
                                 "- Bits 3:1: Reserved.", None),
    "bit+symbol": ([["3:1", "3:1", "", "Reserved bits stay zero.", "0"]], [(0, 0, 2)], None, "- Bits 3:1 (reset 0):"),
}


@pytest.mark.parametrize("case", list(A4_CASES), ids=list(A4_CASES))
def test_a4_register_table_merged_cell_read_once(case):
    """A4 / AC6 (amendment 5, V3-1): in a register table (Bit + Symbol/Name header) a real Docling merged cell
    (col_span > 1) is read once, in its first column; the columns it covers are not read again, so its text is never
    written a second time, never as a reset value, and never as a symbol. Spans of 2, 3 and 4 columns on field rows,
    value rows and reserved rows, across bit/symbol/value/description/reset columns. Where the merge starts in the
    Value column only interpretation-independent facts are asserted (text exactly once, not a reset; see CR-5).
    Neighbouring fields are unchanged and there is one line per field."""
    rows, merges, exact, prefix = A4_CASES[case]
    chunks = run(_a4_doc(rows, merges).wrapper(), max_tokens=500, target_tokens=300)
    check_invariants(chunks, 500)
    lines = _a1_lines(chunks)
    assert lines[0] == "- Bit 0, BAR_EN (reset 0): Enable bar." and lines[-1] == "- Bit 4, BAR_GO (reset 1): Start bar."
    assert len(lines) == 3, lines
    line = lines[1]
    merged_text = rows[merges[0][0]][merges[0][1]]
    if exact is not None:
        assert line == exact, (line, exact)
    else:
        assert line.startswith(prefix), (line, prefix)
    assert line.count(merged_text) == 1, (merged_text, line)
    assert f"(reset {merged_text}" not in line and f", {merged_text})" not in line, line
    assert f"Value {merged_text}: {merged_text}" not in line, line


def test_a4b_unmerged_equal_cells_all_kept():
    """A4 / AC6 control (amendments 3 and 5): equal values in separate, unmerged cells are all kept; only a real
    col_span merge is read once."""
    chunks = run(_a4_doc([["2", "BAR_MD", "", A4_M, A4_M]], []).wrapper(), max_tokens=500, target_tokens=300)
    lines = _a1_lines(chunks)
    assert lines[1] == "- Bit 2, BAR_MD (reset Keep these bits zero.): Keep these bits zero.", lines


def test_a4c_merged_cells_on_every_entry_path(tmp_path, monkeypatch, capsys):
    """A4 / AC6 + AC1 (amendment 5, V3-1): the merged-cell lines are the same through chunk_document, chunk_file
    (JSONL) and the CLI, also when the table is split into several pieces by a small budget."""
    mod = _chunk()
    rows, merges, exact, _ = A4_CASES["reserved-desc+reset"]
    rows2, merges2, exact2, _ = A4_CASES["value-row-desc+reset"]
    d = _a4_doc(rows + rows2, merges + [(r + len(rows), c, n) for r, c, n in merges2])
    w = d.wrapper()
    want = {exact, exact2}
    for mx, tg in ((500, 300), (30, 20)):
        direct = _a1_lines(run(w, max_tokens=mx, target_tokens=tg))
        assert want <= set(direct), direct
    res = mod.chunk_file(_write(tmp_path, w), out_dir=tmp_path / "o", count_tokens=fake_count,
                         max_tokens=30, target_tokens=20)
    jsonl = [json.loads(x) for x in res.jsonl_path.read_text(encoding="utf-8").splitlines()]
    assert want <= {ln for r in jsonl if r["chunk_type"] == "table" for ln in r["text"].splitlines()[1:]}
    cli_mod = _cli_env(monkeypatch, tmp_path)
    p = _write(tmp_path, w, "acme-um__p3-4.json")
    assert exit_code(cli_mod.main, ["--parsed", str(p), "--max-tokens", "30", "--target-tokens", "20"]) == 0
    cli_rows = [json.loads(x) for x in (tmp_path / "cli_out" / "acme-um__p3-4.jsonl").read_text("utf-8").splitlines()]
    assert want <= {ln for r in cli_rows if r["chunk_type"] == "table" for ln in r["text"].splitlines()[1:]}


A5_VALUES = {"nan": float("nan"), "inf": float("inf"), "-inf": float("-inf")}
A5_WHERE = {"cand-all-pages": ("cand", (1, 2, 3)), "cand-one-page": ("cand", (2,)),
            "neighbour-one-page": ("neigh", (2,)), "table-neighbour-one-page": ("table", (3,))}


def _a5_doc(where, coord, value):
    d = _a2_doc(None)                                    # all positions known: the control drops A2_REP 3 times
    if where is not None:
        what, pages = A5_WHERE[where]
        for page in pages:
            ref = next(r for r in _a5_refs(d) if r[0] == what and r[1] == page)[2]
            d._node(ref)["prov"][0]["bbox"][coord] = A5_VALUES[value]
    return d


def _a5_refs(d):
    """(role, page, ref) for the items _a2_doc builds: role cand (A2_REP), neigh ('Body one ...'), table."""
    out = []
    for i, t in enumerate(d.texts):
        if t["text"] == A2_REP:
            out.append(("cand", t["prov"][0]["page_no"], f"#/texts/{i}"))
        elif t["text"].startswith("Body one on page"):
            out.append(("neigh", t["prov"][0]["page_no"], f"#/texts/{i}"))
    out += [("table", t["prov"][0]["page_no"], f"#/tables/{i}") for i, t in enumerate(d.tables)]
    return out


@pytest.mark.parametrize("value", list(A5_VALUES))
@pytest.mark.parametrize("coord", ["l", "t", "r", "b"])
@pytest.mark.parametrize("where", list(A5_WHERE))
def test_a5_non_finite_bbox_is_unknown_never_a_page_edge(where, coord, value, tmp_path):
    """A5 / AC2 (amendment 5, V3-2): a bbox with any non-finite coordinate (NaN, inf, -inf in l, t, r or b) counts as
    an unknown position. On the running-header candidate (all pages or one page) or on a compared item of that page
    (body text or table) the repeated text is therefore never at the page edge: kept on all 3 pages, stats
    dropped_running_headers 0, through chunk_document and chunk_file (JSON NaN/Infinity literals)."""
    mod = _chunk()
    w = _a5_doc(where, coord, value).wrapper()
    chunks = run(w, max_tokens=500, target_tokens=300)
    check_invariants(chunks, 500)
    txt = all_text(chunks)
    assert txt.count(A2_REP) == 3, (where, coord, value, txt.count(A2_REP))
    for page in (1, 2, 3):
        assert f"Body one on page {page}." in txt and f"Body two on page {page}." in txt
    res = mod.chunk_file(_write(tmp_path, w), out_dir=tmp_path / "o", count_tokens=fake_count,
                         max_tokens=500, target_tokens=300)
    assert res.stats["dropped_running_headers"] == 0
    rows = [json.loads(x) for x in res.jsonl_path.read_text(encoding="utf-8").splitlines()]
    assert sum(r["text"].count(A2_REP) for r in rows) == 3


def test_a5b_finite_control_still_dropped():
    """A5 / AC2 control: the same layout with every coordinate finite drops the top-of-page repeat on all 3 pages."""
    chunks = run(_a5_doc(None, None, None).wrapper(), max_tokens=500, target_tokens=300)
    assert A2_REP not in all_text(chunks)


A6_PARTS = ["Alpha one.", "Bravo two.", "Charlie three.", "Delta four.", "Echo five."]


def _a6_doc(pages, tops, marker="", gaps=None, heading_top=650):
    """Register AAA on page 1 (top 760), one multi-prov text item read right after it, register BBB on page 2 (top
    `heading_top`) read after the item. Part i of A6_PARTS lies on pages[i] at bbox top tops[i] (BOTTOMLEFT);
    charspans index orig = marker + parts joined by gaps."""
    parts = A6_PARTS[:len(pages)]
    gaps = gaps or [" "] * (len(parts) - 1)
    body = parts[0] + "".join(g + p for g, p in zip(gaps, parts[1:]))
    d = Doc()
    hd = d.heading("Register 1.1. AAA_REG (0x0000)", 1)
    d._node(hd)["prov"][0]["bbox"] = _bbox(760, 745)
    ref = d.text(body, pages[0], label="list_item" if marker else "text")
    node = d._node(ref)
    node["orig"] = marker + body
    s, prov = len(marker), []
    for i, (part, page, top) in enumerate(zip(parts, pages, tops)):
        prov.append({"page_no": page, "bbox": _bbox(top, top - 12, l=60.0 + 200 * (i % 2), r=250.0 + 200 * (i % 2)),
                     "charspan": [s, s + len(part)]})
        s += len(part) + (len(gaps[i]) if i < len(gaps) else 0)
    node["prov"] = prov
    hb = d.heading("Register 1.2. BBB_REG (0x0004)", 2)
    d._node(hb)["prov"][0]["bbox"] = _bbox(heading_top, heading_top - 15)
    return d


def _a6_owner(chunks, word):
    return [(c.register_name, c.page_start, c.page_end) for c in chunks if word in c.text]


# case: (pages, tops, marker, gaps, heading_top, expected owner register per part)
A6_VALID = {
    "p1p1-p2": ([1, 1, 2], [300, 300, 300], "", None, 650, ["AAA_REG", "AAA_REG", "BBB_REG"]),
    "p1p1p1-p2": ([1, 1, 1, 2], [300, 300, 280, 300], "", None, 650, ["AAA_REG"] * 3 + ["BBB_REG"]),
    "p1-p2p2": ([1, 2, 2], [300, 300, 280], "", None, 650, ["AAA_REG", "BBB_REG", "BBB_REG"]),
    "p1p1-p2p2": ([1, 1, 2, 2], [300, 300, 300, 280], "", None, 650, ["AAA_REG"] * 2 + ["BBB_REG"] * 2),
    "list-marker": ([1, 1, 2], [300, 300, 300], "· ", None, 650, ["AAA_REG", "AAA_REG", "BBB_REG"]),
    "number-marker-newline-gaps": ([1, 1, 2], [300, 300, 300], "12. ", ["\n", "\n"], 650,
                                   ["AAA_REG", "AAA_REG", "BBB_REG"]),
    "touching": ([1, 1, 2], [300, 300, 300], "", ["", " "], 650, ["AAA_REG", "AAA_REG", "BBB_REG"]),
    # union of the two p2 boxes reaches above BBB's heading (700 > 650): the p2 fragment is not below it, so it
    # stays in reading order (AAA_REG)
    "p2-union-above-heading": ([1, 2, 2], [300, 700, 300], "", None, 650, ["AAA_REG", "AAA_REG", "AAA_REG"]),
    "p2-union-above-heading-second-box": ([1, 2, 2], [300, 300, 700], "", None, 650,
                                          ["AAA_REG", "AAA_REG", "AAA_REG"]),
    # both p2 boxes below the heading: moved to BBB
    "p2-union-below-heading": ([1, 2, 2], [300, 600, 300], "", None, 650, ["AAA_REG", "BBB_REG", "BBB_REG"]),
}


@pytest.mark.parametrize("case", list(A6_VALID), ids=list(A6_VALID))
def test_a6_same_page_consecutive_prov_entries_form_one_fragment(case):
    """A6 / AC3 (amendment 5, O-1): consecutive prov entries on the same page (pages [p, p, p+1] and longer, as real
    Docling writes) are valid when their charspans are in text order and don't overlap (whitespace gaps, touching
    spans, list-marker offsets). They form ONE fragment for that page, positioned by the union of their bboxes:
    every word appears exactly once, in the register the fragment's page position gives it, citing its own page."""
    pages, tops, marker, gaps, htop, owners = A6_VALID[case]
    chunks = run(_a6_doc(pages, tops, marker, gaps, htop).wrapper(), max_tokens=500, target_tokens=300)
    check_invariants(chunks, 500)
    txt = all_text(chunks)
    for i, page in enumerate(pages):
        first, second = A6_PARTS[i].split()
        if not (gaps and i > 0 and gaps[i - 1] == ""):
            assert txt.count(first) == 1, (case, first, txt)
        assert txt.count(second) == 1, (case, second, txt)
        got = _a6_owner(chunks, second)
        assert [g[0] for g in got] == [owners[i]], (case, second, got)
        assert got[0][1] <= page <= got[0][2], (case, second, got)
    # one fragment per page: the parts of one page stay together in one chunk, in text order
    for page in set(pages):
        idx = [i for i, p in enumerate(pages) if p == page]
        holders = {c.chunk_id for c in chunks for i in idx if A6_PARTS[i].split()[1] in c.text}
        assert len(holders) == 1, (case, page, holders)
        holder = next(c for c in chunks if c.chunk_id in holders)
        pos = [holder.text.index(A6_PARTS[i].split()[1]) for i in idx]
        assert pos == sorted(pos), (case, page, holder.text)


A6_BAD = {
    "same-page-overlap": [(1, 0, 11), (1, 8, 24), (2, 25, 38)],
    "same-page-out-of-text-order": [(1, 12, 24), (1, 0, 11), (2, 25, 38)],
    "same-page-non-whitespace-gap": [(1, 0, 8), (1, 12, 24), (2, 25, 38)],
    "page-reappears-p1-p2-p1": [(1, 0, 11), (2, 12, 24), (1, 25, 38)],
    "page-reappears-p1p1-p2-p1": [(1, 0, 5), (1, 6, 11), (2, 12, 24), (1, 25, 38)],
    "pages-decreasing-p2p2-p1": [(2, 0, 11), (2, 12, 24), (1, 25, 38)],
}


@pytest.mark.parametrize("case", list(A6_BAD), ids=list(A6_BAD))
def test_a6b_invalid_same_page_shapes_still_raise(case):
    """A6 / AC3 (amendment 5, O-1): same-page entries must still be in text order without overlap or a non-whitespace
    gap, and a page that reappears after a different page ([p, p+1, p]) or pages that decrease are still an error:
    ChunkError, never duplicated, reordered or guessed text."""
    mod = _chunk()
    with pytest.raises(mod.ChunkError):
        run(_a3_doc(A6_BAD[case]).wrapper(), max_tokens=500, target_tokens=300)


def test_a6c_same_page_entries_on_every_entry_path(tmp_path, monkeypatch, capsys):
    """A6 / AC3 + AC1 (amendment 5, O-1): a [p, p, p+1] item chunks through chunk_file (JSONL written, every word
    once) and the CLI (exit 0)."""
    mod = _chunk()
    w = _a6_doc([1, 1, 2], [300, 300, 300]).wrapper()
    res = mod.chunk_file(_write(tmp_path, w), out_dir=tmp_path / "o", count_tokens=fake_count,
                         max_tokens=500, target_tokens=300)
    rows = [json.loads(x) for x in res.jsonl_path.read_text(encoding="utf-8").splitlines()]
    joined = "\n".join(r["text"] for r in rows)
    for part in A6_PARTS[:3]:
        assert joined.count(part.split()[1]) == 1, joined
    cli_mod = _cli_env(monkeypatch, tmp_path)
    p = _write(tmp_path, w, "acme-um__p1-2.json")
    assert exit_code(cli_mod.main, ["--parsed", str(p)]) == 0
    assert (tmp_path / "cli_out" / "acme-um__p1-2.jsonl").is_file()
