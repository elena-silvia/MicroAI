"""Probe (chunking, amendment 5 / fix round 3 classes; Verify attempt 4). Three groups, synthetic only, no vendor text:

(a) AC6 / V3-1 + CR-5 merged cells in register tables: real Docling col_span merges (the same cell repeated over the
    grid positions it covers) of 2-5 columns starting in the Bit, Symbol, Value, Description and Reset columns, on
    field rows, value rows and reserved rows; the table continued on the next page (merge in the continuation part);
    budgets that split the list. Asserts: the merged text appears exactly once on its field's line, never as a reset,
    never as `Value X: X`, never with `..`; a merge covering Description (CR-5 reading b) is never a `Value` option;
    neighbouring fields are unchanged; one line per field; caption and register metadata on every piece; the same
    lines via chunk_document and chunk_file.
(b) AC2 / V3-2 x AC3 relocation: a multi-page item whose next-page part lies below a register heading on that page.
    Non-finite coordinates (NaN, inf, -inf in l/t/r/b, also through JSON) on any same-page entry of the fragment make
    it unknown, so it is never moved; a non-finite heading is never a relocation target; finite controls move.
(c) AC3 / O-1 union: consecutive same-page prov entries form one fragment positioned by the highest top, in both
    coordinate origins (BOTTOMLEFT t, TOPLEFT -t): the union below the heading moves, the union reaching above it
    stays; 3 pages with two entries each; each word once, on its own page. Reappearing or decreasing pages still raise
    ChunkError and chunk_file writes no JSONL.
Exit 0 = correct, 1 = defect."""
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
try:
    from ingest import chunk
except Exception as exc:  # report a missing/broken module as a defect line, exit 1
    print(f"DEFECT: cannot import ingest.chunk: {type(exc).__name__}: {str(exc)[:100]}")
    sys.exit(1)

SOURCE = {"id": "acme-um", "vendor": "acme", "part": "ACME100", "doc_type": "reference_manual",
          "revision": "Rev. 1", "filename": "acme_um.pdf", "sha256": "ef" * 32}
NAN, INF = float("nan"), float("inf")


def bb(t, origin="BOTTOMLEFT", **kw):
    box = {"l": 10.0, "t": t, "r": 500.0, "b": 0.0, "coord_origin": origin}
    box.update(kw)
    return box


class Doc:
    def __init__(self):
        self.texts, self.tables, self.pictures, self.groups = [], [], [], []
        self.body = {"self_ref": "#/body", "children": [], "content_layer": "body", "name": "_root_",
                     "label": "unspecified"}

    def text(self, text, page, top=500, label="text", prov=None, parent="#/body", origin="BOTTOMLEFT", box=None):
        ref = f"#/texts/{len(self.texts)}"
        prov = prov or [{"page_no": page, "bbox": box or bb(top, origin), "charspan": [0, len(text)]}]
        self.texts.append({"self_ref": ref, "parent": {"$ref": parent}, "children": [], "content_layer": "body",
                           "label": label, "prov": prov, "orig": text, "text": text})
        node = self.body if parent == "#/body" else self.tables[int(parent.split("/")[-1])]
        node["children"].append({"$ref": ref})
        return ref

    def table(self, rows, page, caption=None, top=400, merges=()):
        """merges: [(grid row, start column, span)] -> one real Docling merged cell repeated over its columns."""
        ref = f"#/tables/{len(self.tables)}"
        grid = [[{"row_span": 1, "col_span": 1, "start_row_offset_idx": r, "end_row_offset_idx": r + 1,
                  "start_col_offset_idx": c, "end_col_offset_idx": c + 1, "text": v, "column_header": r == 0,
                  "row_header": False, "row_section": False} for c, v in enumerate(row)] for r, row in enumerate(rows)]
        cells = [c for row in grid for c in row]
        for r, s, n in merges:
            cell = dict(grid[r][s], col_span=n, end_col_offset_idx=s + n)
            cells = [c for c in cells if not any(c is grid[r][k] for k in range(s, s + n))] + [cell]
            for k in range(s, s + n):
                grid[r][k] = cell
        self.tables.append({"self_ref": ref, "parent": {"$ref": "#/body"}, "children": [], "content_layer": "body",
                            "label": "table", "prov": [{"page_no": page, "bbox": bb(top), "charspan": [0, 0]}],
                            "captions": [], "data": {"table_cells": cells, "num_rows": len(rows),
                                                     "num_cols": len(rows[0]), "grid": grid}})
        self.body["children"].append({"$ref": ref})
        if caption is not None:
            cap = self.text(caption, page, top + 20, label="caption", parent=ref)
            self.tables[-1]["captions"].append({"$ref": cap})
        return ref

    def wrapper(self):
        return {"source": dict(SOURCE), "page_range": None,
                "parser": {"name": "docling", "version": "9.9.9", "settings": {}}, "summary": {},
                "document": {"schema_name": "DoclingDocument", "texts": self.texts, "tables": self.tables,
                             "pictures": self.pictures, "groups": self.groups, "body": self.body}}


def words(t):
    return len(t.split())


FAILS = []
CASES = 0


def check(cond, msg):
    if not cond:
        FAILS.append(msg)


def run(doc, mx=500, tg=300):
    return chunk.chunk_document(doc.wrapper(), words, max_tokens=mx, target_tokens=tg)


def via_file(doc, mx=500, tg=300):
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "acme-um__p1-3.json"
        p.write_text(json.dumps(doc.wrapper()), encoding="utf-8")   # NaN / Infinity literals, as json.dumps writes
        res = chunk.chunk_file(p, out_dir=Path(tmp) / "out", count_tokens=words, max_tokens=mx, target_tokens=tg)
        rows = [json.loads(x) for x in res.jsonl_path.read_text(encoding="utf-8").splitlines()]
    return rows


# ------------------------------------------------------------------ (a) merged cells in register tables
HDR = ["Bit", "Symbol", "Value", "Description", "Reset value"]
CAP = "Table 9. FOO register (FOO, offset 0x004)"
M = "Keep zero"                     # merged text (no final period, so a '..' would show)
FIRST, LAST = ["0", "FOO_EN", "", "Enable foo.", "0"], ["9", "FOO_GO", "", "Start foo.", "1"]
FIRST_L, LAST_L = "- Bit 0, FOO_EN (reset 0): Enable foo.", "- Bit 9, FOO_GO (reset 1): Start foo."
# name: (rows between FIRST and LAST, merges as (row index, start col, span), covers Description?)
MERGES = {
    "field-sym+val": ([["2", "FOO_MD", "FOO_MD", "Pick.", "1"]], [(0, 1, 2)], False),
    "field-val+desc": ([["2", "FOO_MD", M, M, "0"]], [(0, 2, 2)], True),
    "field-val..reset": ([["2", "FOO_MD", M, M, M]], [(0, 2, 3)], True),
    "field-desc+reset": ([["2", "FOO_MD", "", M, M]], [(0, 3, 2)], True),
    "field-reset+extra": ([["2", "FOO_MD", "", "Pick.", M, M]], [(0, 4, 2)], None),   # merge starts at Reset
    "value-row-val+desc": ([["2", "FOO_MD", "", "Pick.", "0"], ["", "", M, M, ""]], [(1, 2, 2)], True),
    "value-row-desc+reset": ([["2", "FOO_MD", "", "Pick.", "0"], ["", "", "0x1", M, M]], [(1, 3, 2)], True),
    "value-only-row-dot": ([["2", "FOO_MD", "", M + ".", M + "."], ["", "", "0x1.", "", ""]], [(0, 3, 2)], True),
    "reserved-val+desc": ([["7:3", "-", M, M, "NA"]], [(0, 2, 2)], True),
    "reserved-val..reset": ([["7:3", "-", M, M, M]], [(0, 2, 3)], True),
    "reserved-desc+reset": ([["7:3", "-", "-", M, M]], [(0, 3, 2)], True),
    "reserved-bit+sym": ([["7:3", "7:3", "", "Reserved bits.", "0"]], [(0, 0, 2)], False),
    "reserved-bit..desc": ([["7:3", "7:3", "7:3", "7:3", "NA"]], [(0, 0, 4)], True),
}


def table_lines(chunks):
    out = []
    for c in chunks:
        if c.chunk_type != "table":
            continue
        lines = c.text.split("\n")
        check(lines[0] == CAP, f"(a) piece without caption: {lines[0]!r}")
        check((c.register_name, c.register_address) == ("FOO", "0x004"), "(a) register metadata missing on a piece")
        out += lines[1:]
    return out


for name, (rows, merges, covers_desc) in MERGES.items():
    for split in (False, True):
        for mx, tg in ((500, 300), (24, 16)):
            CASES += 1
            body = [FIRST] + rows + [LAST]
            width = max(len(r) for r in body)
            hdr = HDR + ["Access"] * (width - len(HDR))
            body = [r + [""] * (width - len(r)) for r in body]
            d = Doc()
            d.text("1.2 Regs", 1, top=750, label="section_header")
            if split:                                   # continuation part on page 2 (no caption, same header)
                d.table([hdr, body[0]], 1, caption=CAP)
                d.table([hdr] + body[1:], 2, merges=[(r + 1, s, n) for r, s, n in merges])
            else:
                d.table([hdr] + body, 1, caption=CAP, merges=[(r + 2, s, n) for r, s, n in merges])
            tag = f"(a) {name} split={split} max={mx}"
            try:
                chunks = run(d, mx, tg)
                file_lines = [x for r in via_file(d, mx, tg) if r["chunk_type"] == "table"
                              for x in r["text"].split("\n")[1:]]
            except Exception as exc:
                FAILS.append(f"{tag}: {type(exc).__name__}: {exc}")
                continue
            lines = table_lines(chunks)
            check(lines == file_lines, f"{tag}: chunk_file lines differ from chunk_document")
            check(len(lines) == 3, f"{tag}: expected 3 field lines, got {lines}")
            if len(lines) != 3:
                continue
            check(lines[0] == FIRST_L and lines[2] == LAST_L, f"{tag}: neighbour fields changed: {lines}")
            line = lines[1]
            text = rows[merges[0][0]][merges[0][1]]
            check(line.count(text) == 1, f"{tag}: merged text {text!r} not exactly once: {line!r}")
            if covers_desc is None:                     # a Reset+Access merge is the reset value, read once
                check(f"(reset {text})" in line, f"{tag}: Reset merge not read as the reset: {line!r}")
            else:
                check(f"(reset {text}" not in line and f", {text})" not in line, f"{tag}: merged text as reset: {line!r}")
            check(f"Value {text}: {text}" not in line, f"{tag}: merged text as Value X: X: {line!r}")
            check(".." not in line, f"{tag}: double period: {line!r}")
            if covers_desc:
                check(f"Value {text}" not in line, f"{tag}: Description merge read as a Value option: {line!r}")

# ------------------------------------------------------------------ (b)+(c) fragments: union and non-finite
H1, H2 = "Register 1.1. FOO_A_REG (0x0000)", "Register 1.2. FOO_B_REG (0x0004)"


def frag_doc(p2_tops, origin="BOTTOMLEFT", head2_box=None, p2_box_kw=None, pages=None):
    """Item: 'FOO_ONE one' on p1, then one entry per p2_tops on p2 ('FOO_TWO two', 'FOO_THREE three').
    Heading H2 on p2 at BOTTOMLEFT t=600 / TOPLEFT t=200 unless head2_box is given."""
    # raw t per origin: BOTTOMLEFT larger t = higher; TOPLEFT smaller t = higher
    pos_t = ({"title": 800, "h1": 780, "p1": 750, "h2": 600, "last": 100} if origin == "BOTTOMLEFT"
             else {"title": 10, "h1": 30, "p1": 60, "h2": 200, "last": 700})
    segs = ["FOO_ONE one", "FOO_TWO two", "FOO_THREE three"][:1 + len(p2_tops)]
    tops = [pos_t["p1"]] + list(p2_tops)
    pages = pages or [1] + [2] * len(p2_tops)
    prov, pos = [], 0
    for k, (s, t, p) in enumerate(zip(segs, tops, pages)):
        box = bb(t, origin)
        if k > 0 and p2_box_kw:
            box.update(p2_box_kw)
        prov.append({"page_no": p, "bbox": box, "charspan": [pos, pos + len(s)]})
        pos += len(s) + 1
    d = Doc()
    d.text("1 Regs", 1, top=pos_t["title"], label="section_header", origin=origin)
    d.text(H1, 1, top=pos_t["h1"], label="section_header", origin=origin)
    d.text(" ".join(segs), 1, prov=prov)
    d.text(H2, 2, label="section_header", box=head2_box or bb(pos_t["h2"], origin))
    d.text("FOO_LAST last (R/W)", 2, top=pos_t["last"], origin=origin)
    return d


def regs(chunks_or_rows):
    out = {}
    for c in chunks_or_rows:
        text, reg, lo, hi = ((c.text, c.register_name, c.page_start, c.page_end) if hasattr(c, "text")
                             else (c["text"], c["register_name"], c["page_start"], c["page_end"]))
        for w in ("FOO_ONE", "FOO_TWO", "FOO_THREE", "FOO_LAST"):
            out.setdefault(w, []).extend([(reg, lo, hi)] * text.count(w))
    return out


def expect(tag, doc, moved):
    """moved: True -> p2 words in FOO_B_REG, cited p2 only; False -> they stay in FOO_A_REG (reading order), in a
    chunk whose page range covers p2. Every word exactly once."""
    global CASES
    CASES += 1
    want = "FOO_B_REG" if moved else "FOO_A_REG"
    try:
        results = [("doc", regs(run(doc))), ("file", regs(via_file(doc)))]
    except Exception as exc:
        FAILS.append(f"{tag}: {type(exc).__name__}: {exc}")
        return
    for path, got in results:
        one = got.get("FOO_ONE", [])
        check(len(one) == 1 and one[0][:2] == ("FOO_A_REG", 1), f"{tag} [{path}]: p1 part misplaced: {got}")
        check(got.get("FOO_LAST") == [("FOO_B_REG", 2, 2)], f"{tag} [{path}]: FOO_LAST misplaced: {got}")
        for w in ("FOO_TWO", "FOO_THREE"):
            if w == "FOO_THREE" and len(doc.texts[2]["prov"]) < 3:
                continue
            g = got.get(w, [])
            ok = len(g) == 1 and g[0][0] == want and (g[0][1:] == (2, 2) if moved else g[0][1] <= 2 <= g[0][2])
            check(ok, f"{tag} [{path}]: {w} expected once in {want} covering p2, got {g}")


# finite controls, BOTTOMLEFT and TOPLEFT unions
expect("(c) BL one entry below", frag_doc([500]), True)
expect("(c) BL union below", frag_doc([500, 400]), True)
expect("(c) BL union reaches above (2nd)", frag_doc([500, 650]), False)
expect("(c) BL union reaches above (1st)", frag_doc([650, 400]), False)
expect("(c) BL union equal to heading", frag_doc([500, 600]), False)
expect("(c) TL union below", frag_doc([300, 400], origin="TOPLEFT"), True)
expect("(c) TL union reaches above (2nd)", frag_doc([300, 150], origin="TOPLEFT"), False)
expect("(c) TL union reaches above (1st)", frag_doc([150, 400], origin="TOPLEFT"), False)
# non-finite on any p2 entry -> unknown -> never moved
for bad in (NAN, INF, -INF):
    for key in ("t", "l", "r", "b"):
        for which in (0, 1):
            tops = [500, 400]
            d = frag_doc(tops)
            d.texts[2]["prov"][1 + which]["bbox"][key] = bad
            expect(f"(b) p2 entry {which} {key}={bad}", d, False)
    expect(f"(b) heading t={bad} is no target", frag_doc([500, 400], head2_box=bb(bad)), False)
    expect(f"(b) heading l={bad} is no target", frag_doc([500, 400], head2_box=bb(600, l=bad)), False)

# 3 pages, two entries each: one fragment per page, each to its own page's register
CASES += 1
d = Doc()
d.text("1 Regs", 1, top=800, label="section_header")
d.text(H1, 1, top=780, label="section_header")
segs = ["FOO_P1A a.", "FOO_P1B b.", "FOO_P2A c.", "FOO_P2B d.", "FOO_P3A e.", "FOO_P3B f."]
prov, pos = [], 0
for s, p, t in zip(segs, [1, 1, 2, 2, 3, 3], [600, 500, 400, 300, 600, 200]):
    prov.append({"page_no": p, "bbox": bb(t), "charspan": [pos, pos + len(s)]})
    pos += len(s) + 1
d.text(" ".join(segs), 1, prov=prov)
d.text(H2, 2, top=650, label="section_header")
d.text("Register 1.3. FOO_C_REG (0x0008)", 3, top=650, label="section_header")
try:
    got = {}
    for c in run(d):
        for w in segs:
            got.setdefault(w.split()[0], []).extend([(c.register_name, c.page_start, c.page_end)] * c.text.count(w.split()[0]))
    want = {"FOO_P1A": ("FOO_A_REG", 1, 1), "FOO_P1B": ("FOO_A_REG", 1, 1), "FOO_P2A": ("FOO_B_REG", 2, 2),
            "FOO_P2B": ("FOO_B_REG", 2, 2), "FOO_P3A": ("FOO_C_REG", 3, 3), "FOO_P3B": ("FOO_C_REG", 3, 3)}
    for w, v in want.items():
        check(got.get(w) == [v], f"(c) 3-page runs: {w} expected once in {v}, got {got.get(w)}")
except Exception as exc:
    FAILS.append(f"(c) 3-page runs: {type(exc).__name__}: {exc}")

# still invalid: reappearing / decreasing pages -> ChunkError, no JSONL
for pages in ([1, 2, 1], [1, 1, 2, 1], [2, 2, 1], [1, 2, 2, 1]):
    CASES += 1
    d = frag_doc([500] * (len(pages) - 1), pages=pages) if len(pages) <= 3 else None
    if d is None:
        segs = ["FOO_ONE one", "FOO_TWO two", "FOO_THREE three", "FOO_FOUR four"]
        prov, pos = [], 0
        for s, p in zip(segs, pages):
            prov.append({"page_no": p, "bbox": bb(500), "charspan": [pos, pos + len(s)]})
            pos += len(s) + 1
        d = Doc()
        d.text(H1, 1, top=780, label="section_header")
        d.text(" ".join(segs), 1, prov=prov)
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "acme-um__p1-3.json"
        p.write_text(json.dumps(d.wrapper()), encoding="utf-8")
        try:
            chunk.chunk_file(p, out_dir=Path(tmp) / "out", count_tokens=words, max_tokens=500, target_tokens=300)
            FAILS.append(f"(c) pages {pages}: no ChunkError")
        except chunk.ChunkError:
            check(not any((Path(tmp) / "out").glob("*")) if (Path(tmp) / "out").exists() else True,
                  f"(c) pages {pages}: output written despite ChunkError")
        except Exception as exc:
            FAILS.append(f"(c) pages {pages}: {type(exc).__name__} instead of ChunkError")

if FAILS:
    print(f"DEFECT: {len(FAILS)} of {CASES} cases failed; first: {FAILS[0]}")
    for f in FAILS[1:6]:
        print("  also:", f)
    sys.exit(1)
print(f"OK: {CASES} cases: register-table merges read once (CR-5 b, continuation parts, splits); non-finite "
      "fragment/heading boxes never relocate; same-page unions in both origins; invalid page orders raise")
sys.exit(0)
