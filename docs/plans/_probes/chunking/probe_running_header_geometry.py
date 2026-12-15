"""Probe (chunking, AC2 amendments 2-3 / V1-2 class; Verify attempt 2): the running-header page-edge rule by bbox.
Dropped: a header at the top edge on 3-5 pages, stacked header lines at the top, stacked footer lines at the bottom,
top on some pages and bottom on others, in BOTTOMLEFT and TOPLEFT coordinates, whatever the reading order puts before
it; stats['dropped_running_headers'] equals the items removed. Kept (every occurrence, count 0): the same text
mid-page on just one of its pages, a two-column page where it tops the right column below the left column's first
line, a repeat inside a register block, a repeat on only 2 pages, and a stacked line separated from the edge by a
non-candidate. Exit 0 = correct, 1 = defect."""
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


import tempfile

HDR, HDR2 = "ACME Product Manual Header", "Doc ID ACME-77"


def y(v, origin):
    """v as a BOTTOMLEFT height on a 800-high page -> raw t for the origin."""
    return v if origin == "BOTTOMLEFT" else 800 - v


def page(d, p, origin, items):
    """items: [(text, height)] in reading order."""
    for text, h in items:
        d.text(text, p, y(h, origin), origin=origin)


def count(cs, s):
    return sum(c.text.count(s) + sum(x.count(s) for x in c.section_path) + c.embed_text.count(s) for c in cs)


CASES = 0
for origin in ("BOTTOMLEFT", "TOPLEFT"):
    for npages in (3, 5):
        layouts = {
            # name: (per-page item list builder, expected dropped items, texts that must vanish, texts kept)
            "top, read after body": (lambda p: [(f"Body alpha {p}.", 600), (HDR, 780), (f"Body beta {p}.", 300)],
                                     npages, [HDR], []),
            "stacked top": (lambda p: [(HDR2, 790), (HDR, 775), (f"Body alpha {p}.", 600)], 2 * npages, [HDR, HDR2], []),
            "stacked bottom": (lambda p: [(f"Body alpha {p}.", 600), (HDR, 40), (HDR2, 25)], 2 * npages, [HDR, HDR2], []),
            "top/bottom mix": (lambda p: [(f"Body alpha {p}.", 600)] + ([(HDR, 780)] if p % 2 else [(HDR, 20)]),
                               npages, [HDR], []),
            "mid-page on one page": (lambda p: [(f"Body alpha {p}.", 600), (HDR, 780 if p != 2 else 450),
                                                (f"Body beta {p}.", 300)], 0, [], [HDR]),
            "two-column, right column top lower": (lambda p: [(f"Left first {p}.", 700), (HDR, 690),
                                                              (f"Left more {p}.", 400)], 0, [], [HDR]),
            "stacked, non-candidate between": (lambda p: [(f"Body alpha {p}.", 600), (HDR, 40), (f"Page {p} of 9", 32),
                                                          (HDR2, 25)], npages, [HDR2], [HDR]),
        }
        for name, (items, n_drop, gone, kept) in layouts.items():
            d = Doc()
            d.heading("1 Intro", 0, y(795, origin), origin=origin)      # own page: nothing above the headers
            for p in range(1, npages + 1):
                page(d, p, origin, items(p))
            CASES += 1
            tag = f"[{origin} {npages}p {name}]"
            with tempfile.TemporaryDirectory() as td:
                rows, stats = file_stats(d, td)
            cs = chunks(d)
            check(stats.get("dropped_running_headers") == n_drop,
                  f"{tag} dropped_running_headers={stats.get('dropped_running_headers')} want {n_drop}")
            for g in gone:
                check(count(cs, g) == 0, f"{tag} {g!r} not dropped")
            for k in kept:
                check(sum(c.text.count(k) for c in cs) == npages, f"{tag} {k!r} kept {sum(c.text.count(k) for c in cs)}x of {npages}")
            check(all(sum(c.text.count(f"alpha {p}.") for c in cs) == 1 for p in range(1, npages + 1)
                      if any(t.startswith("Body alpha") for t, _ in items(1))), f"{tag} body text lost")

    # inside a register block on one page -> never a running header
    d = Doc()
    d.heading("1 Regs", 1, y(795, origin), origin=origin)
    d.heading("Register 1.1. AAA_REG (0x0000)", 1, y(700, origin), origin=origin)
    d.text("FLD_A one. (R/W)", 1, y(600, origin), origin=origin)
    d.text(HDR, 1, y(20, origin), origin=origin)
    d.heading("1.2 Next", 2, y(700, origin), origin=origin)
    for p in (2, 3):
        page(d, p, origin, [(HDR, 780), (f"Body alpha {p}.", 600)])
    cs = chunks(d)
    CASES += 1
    check(sum(c.text.count(HDR) for c in cs) == 3, f"[{origin} register] repeat inside a register block dropped")
    # only 2 pages -> kept
    d = Doc()
    d.heading("1 Intro", 0, y(795, origin), origin=origin)
    for p in (1, 2):
        page(d, p, origin, [(HDR, 780), (f"Body alpha {p}.", 600)])
    cs = chunks(d)
    CASES += 1
    check(sum(c.text.count(HDR) for c in cs) == 2, f"[{origin} 2 pages] dropped")

if FAILS:
    print(f"DEFECT: {len(FAILS)} problems in {CASES} running-header layouts; first: {FAILS[0]}")
    sys.exit(1)
print(f"OK: {CASES} running-header page layouts (stacked top/bottom, mixed edges, two-column, mid-page, register, both origins) dropped/kept by bbox with exact stats")
