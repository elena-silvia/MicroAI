"""Probe (chunking, AC6 list serialization + AC2 bit grid; Verify attempt 2). Generic tables: cells holding ';', ':',
newlines or text that looks like a list line, empty header names (bare value), all-empty rows (skipped), a real
col_span merged cell (written once) next to equal unmerged cells (all kept), two header rows, and a 40-column table
under a tiny budget (one row per piece, caption on every piece, oversize only for a lone row). Every piece is the caption
line plus lines starting '- ' (one per row), and every data cell value appears exactly once in its row's line.
Register tables (non-reserved fields): Bit/Bits, symbol, first reset, description, every Value option in source order and
extra columns all appear on the field's single line; missing Reset / Description / Value columns. Bit grids inside a
register block: true grids dropped; numeric tables that aren't (x in the reset row, ascending, >63) kept with every cell.
Exit 0 = correct, 1 = defect."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
try:
    from ingest import chunk
except Exception as exc:  # report a missing/broken module as a defect line, exit 1
    print(f"DEFECT: cannot import ingest.chunk: {type(exc).__name__}: {str(exc)[:100]}")
    sys.exit(1)

# ---- synthetic Docling-shaped builder (inlined so every locked probe is self-contained; no vendor text)
SOURCE = {"id": "acme-um", "vendor": "acme", "part": "ACME100", "doc_type": "reference_manual",
          "revision": "Rev. 1", "filename": "acme_um.pdf", "sha256": "cd" * 32}


def bb(t, origin="BOTTOMLEFT"):
    return {"l": 10, "t": t, "r": 500, "b": (t - 10 if origin == "BOTTOMLEFT" else t + 10), "coord_origin": origin}


class Doc:
    def __init__(self):
        self.texts, self.tables, self.pictures, self.groups = [], [], [], []
        self.body = {"self_ref": "#/body", "children": [], "content_layer": "body", "name": "_root_",
                     "label": "unspecified"}

    def _node(self, ref):
        if ref == "#/body":
            return self.body
        _, kind, idx = ref.split("/")
        return getattr(self, kind)[int(idx)]

    def text(self, text, page, top=500, label="text", parent="#/body", prov=None, orig=None, origin="BOTTOMLEFT"):
        ref = f"#/texts/{len(self.texts)}"
        o = text if orig is None else orig
        prov = prov or [{"page_no": page, "bbox": bb(top, origin), "charspan": [0, len(o)]}]
        self.texts.append({"self_ref": ref, "parent": {"$ref": parent}, "children": [], "content_layer": "body",
                           "label": label, "prov": prov, "orig": o, "text": text})
        self._node(parent)["children"].append({"$ref": ref})
        return ref

    def heading(self, text, page, top=700, **kw):
        return self.text(text, page, top, label="section_header", **kw)

    def table(self, rows, page, caption=None, header_rows=1, top=400, spans=None):
        """spans: {(r, c): n} makes grid cells c..c+n-1 of row r one real Docling merged cell (col_span n)."""
        ref = f"#/tables/{len(self.tables)}"
        grid = []
        for r, row in enumerate(rows):
            gr, c = [], 0
            while c < len(row):
                sp = (spans or {}).get((r, c), 1)
                cell = {"row_span": 1, "col_span": sp, "start_row_offset_idx": r, "end_row_offset_idx": r + 1,
                        "start_col_offset_idx": c, "end_col_offset_idx": c + sp, "text": row[c],
                        "column_header": r < header_rows, "row_header": False, "row_section": False}
                gr.extend([cell] * sp)
                c += sp
            grid.append(gr)
        self.tables.append({"self_ref": ref, "parent": {"$ref": "#/body"}, "children": [], "content_layer": "body",
                            "label": "table", "prov": [{"page_no": page, "bbox": bb(top), "charspan": [0, 0]}],
                            "captions": [], "data": {"table_cells": [], "num_rows": len(rows),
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


COUNTERS = {"words": lambda t: len(t.split()), "chars4": lambda t: len(t) // 4 + 1}
FAILS = []


def check(cond, msg):
    if not cond:
        FAILS.append(msg)


def chunks(doc, mx=512, tg=350, counter="words"):
    return chunk.chunk_document(doc.wrapper(), COUNTERS[counter], max_tokens=mx, target_tokens=tg)


def file_stats(doc, tmp, mx=512, tg=350):
    import json
    p = Path(tmp) / "doc.json"
    p.write_text(json.dumps(doc.wrapper()), encoding="utf-8")
    res = chunk.chunk_file(p, out_dir=Path(tmp) / "out", count_tokens=COUNTERS["words"], max_tokens=mx,
                           target_tokens=tg)
    rows = [json.loads(line) for line in res.jsonl_path.read_text(encoding="utf-8").splitlines()]
    return rows, res.stats


import re

CASES = 0


def table_chunks(cs, caption):
    return [c for c in cs if c.chunk_type == "table" and c.text.split("\n")[0] == caption]


def lines_of(pieces):
    return [ln for c in pieces for ln in c.text.split("\n")[1:]]


# ---- generic tables
for counter in COUNTERS:
    for mx, tg in ((512, 350), (14, 10)):
        d = Doc()
        d.heading("1 Tables", 1, 790)
        rows = [["Name", "", "Notes", "Kind"],
                ["GA1;GB1", "GX:1", "line one\nline two", "K_1"],
                ["", "", "", ""],
                ["GC2", "", "- Fake: row", "K_2"],
                ["GD3", "GM3", "GM3", "K_3"],          # equal neighbours, NOT merged: both kept
                ["GE4", "GMERGED4", "GMERGED4", "K_4"]]  # real merged cell (col_span 2): once
        d.table(rows, 1, caption="Table 1. Misc", spans={(5, 1): 2})
        cs = chunks(d, mx, tg, counter)
        CASES += 1
        tag = f"[generic {counter} {mx}]"
        pieces = table_chunks(cs, "Table 1. Misc")
        check(pieces and all(c.text.startswith("Table 1. Misc\n") for c in pieces), f"{tag} caption not on every piece")
        ls = lines_of(pieces)
        check(all(ln.startswith("- ") for ln in ls), f"{tag} a non-list line: {[ln for ln in ls if not ln.startswith('- ')]}")
        check(len(ls) == 4, f"{tag} want 4 row lines (empty row skipped), got {len(ls)}: {ls}")
        want = {"GA1;GB1": ["Name: GA1;GB1", "GX:1", "Notes: line one line two", "Kind: K_1"],
                "GC2": ["Name: GC2", "Notes: - Fake: row", "Kind: K_2"],
                "GD3": ["Name: GD3", "; GM3;", "Notes: GM3", "Kind: K_3"],
                "GE4": ["Name: GE4", "; GMERGED4;", "Kind: K_4"]}
        for key, parts in want.items():
            hit = [ln for ln in ls if f"Name: {key};" in ln]
            check(len(hit) == 1 and all(p in hit[0] for p in parts), f"{tag} row {key}: {hit}")
        ge4 = [ln for ln in ls if "GE4" in ln]
        check(len(ge4) == 1 and ge4[0].count("GMERGED4") == 1, f"{tag} merged cell not written once: {ge4}")
        gd3 = [ln for ln in ls if "GD3" in ln]
        check(len(gd3) == 1 and gd3[0].count("GM3") == 2, f"{tag} unmerged equal cells collapsed: {gd3}")
        for c in cs:
            check(not c.oversize or len(c.text.split("\n")) == 2, f"{tag} oversize piece holds several rows")

# two header rows (title merged across two columns)
d = Doc()
d.heading("1 Tables", 1, 790)
d.table([["Group", "Group", "Other"], ["K1", "K2", "K3"], ["va", "vb", "vc"]], 1, caption="Table 4. Two hdr",
        header_rows=2, spans={(0, 0): 2})
ls = lines_of(table_chunks(chunks(d), "Table 4. Two hdr"))
CASES += 1
check(ls == ["- Group K1: va; Group K2: vb; Other K3: vc"], f"[two header rows] {ls}")

# 40-column table, tiny budget
hdr = [f"H{i}" for i in range(40)]
d = Doc()
d.heading("1 Tables", 1, 790)
d.table([hdr] + [[f"w{r}c{i}" for i in range(40)] for r in range(3)], 1, caption="Table 2. Wide")
for counter in COUNTERS:
    cs = chunks(d, 30, 20, counter)
    CASES += 1
    pieces = table_chunks(cs, "Table 2. Wide")
    check(len(pieces) == 3 and all(c.oversize and len(c.text.split("\n")) == 2 for c in pieces), f"[wide {counter}] pieces")
    allt = "\n".join(c.text for c in pieces)
    check(all(allt.count(f"H{i}: w{r}c{i};") + allt.count(f"H{i}: w{r}c{i}\n") + allt.endswith(f"H{i}: w{r}c{i}")
              >= 1 for r in range(3) for i in range(40)), f"[wide {counter}] cell lost")

# ---- register tables (non-reserved fields only)
REG_CASES = {
    "full": ([["Bit", "Symbol", "Value", "Description", "Reset value", "Access"],
              ["0", "ENA", "", "Enable thing.", "R0", "R/W"],
              ["0", "", "1", "On state.", "", "R/W"],
              ["0", "", "0", "Off state.", "", "R/W"],
              ["5:4", "MODE", "", "Mode select.", "R2", "RO"],
              ["5:4", "MODE", "0x3", "Fast.", "", "RO"]],
             {"ENA": "- Bit 0, ENA (reset R0): Enable thing. Value 1: On state. Value 0: Off state. Access: R/W.",
              "MODE": "- Bits 5:4, MODE (reset R2): Mode select. Value 0x3: Fast. Access: RO."}),
    "no reset col": ([["Bits", "Name", "Description"], ["3:0", "DIV", "Divider."], ["7", "GO", "Start."]],
                     {"DIV": "- Bits 3:0, DIV: Divider.", "GO": "- Bit 7, GO: Start."}),
    "no description col": ([["bit", "symbol", "Function"], ["1", "XEN", "Turns X on."]],
                           {"XEN": "- Bit 1, XEN: Function: Turns X on."}),
}
for name, (rows, want) in REG_CASES.items():
    for mx in (512, 18):
        d = Doc()
        d.heading("1 Regs", 1, 790)
        cap = "Table 9. Foo register (FOO, offset 0x010)"
        d.table(rows, 1, caption=cap)
        cs = chunks(d, mx, min(mx, 350))
        CASES += 1
        pieces = table_chunks(cs, cap)
        ls = lines_of(pieces)
        check(all(c.register_name == "FOO" and c.register_address == "0x010" for c in pieces), f"[reg {name}] metadata")
        for sym, line in want.items():
            check(ls.count(line) == 1, f"[reg {name} {mx}] want {line!r} once, got {[ln for ln in ls if sym in ln]}")
        check(len(ls) == len(want), f"[reg {name} {mx}] extra lines {ls}")

# ---- bit grid vs numeric tables inside a register block
GRIDS = {"esp shape": ([["31", "29 28", "27", "1 0"], ["0", "0 0", "1", "0 0 Reset"]], False),
         "reset digits only": ([["7 6", "5", "4 3 2 1 0"], ["0 0", "1", "0 0 0 0 0"]], False),
         "x in reset row": ([["31", "30", "0"], ["x", "0", "Reset"]], True),
         "ascending": ([["0", "1", "2"], ["9600", "19200", "115200"]], True),
         "over 63": ([["128", "64", "0"], ["1", "0", "0"]], True)}
for name, (rows, keep) in GRIDS.items():
    for hdr in (0, 1):
        d = Doc()
        d.heading("Register 1.1. AAA_REG (0x0000)", 1, 700)
        d.table(rows, 1, header_rows=hdr)
        d.text("FLD_A desc. (R/W)", 1, 300)
        cs = chunks(d)
        CASES += 1
        tabs = [c for c in cs if c.chunk_type == "table"]
        if keep:
            allt = "\n".join(c.text for c in tabs)
            check(len(tabs) == 1 and all(v in allt for row in rows for v in row), f"[grid {name} hdr={hdr}] numeric table lost")
        else:
            check(not tabs, f"[grid {name} hdr={hdr}] bit grid emitted")
        check(any(c.register_name == "AAA_REG" and "- FLD_A (R/W): desc." in c.text for c in cs), f"[grid {name}] field lost")

if FAILS:
    print(f"DEFECT: {len(FAILS)} problems in {CASES} AC6 cases; first: {FAILS[0]}")
    sys.exit(1)
print(f"OK: {CASES} AC6 list cases (generic edge cells, merged vs equal, wide, register fields, bit grid vs numeric) serialized one line per row/field, nothing lost")
