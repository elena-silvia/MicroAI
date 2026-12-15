"""Probe (chunking, AC1 citations; Verify attempt 1): every chunk's page_start/page_end equal exactly the min/max
page of the units it holds (paragraph, sentence, table row, register field; a register's first piece also its
heading page), for multi-page provenance items (real per-page charspans, amendment 2; each fragment cites its page; no paragraph token lost), merged tables and registers continued over pages, under random
budgets and two counters. Exit 0 = correct, 1 = defect."""
import random
import re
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
import copy

SOURCE = {"id": "acme-um", "vendor": "acme", "part": "ACME100", "doc_type": "reference_manual",
          "revision": "Rev. 1", "filename": "acme_um.pdf", "sha256": "cd" * 32}
PARSER = {"name": "docling", "version": "9.9.9", "settings": {}}
SEP = " › "


class Doc:
    def __init__(self):
        self.texts, self.tables, self.pictures, self.groups = [], [], [], []
        self.body = {"self_ref": "#/body", "children": [], "content_layer": "body", "name": "_root_", "label": "unspecified"}

    def _node(self, ref):
        if ref == "#/body":
            return self.body
        _, kind, idx = ref.split("/")
        return getattr(self, kind)[int(idx)]

    def text(self, text, page, label="text", layer="body", parent="#/body"):
        ref = f"#/texts/{len(self.texts)}"
        item = {"self_ref": ref, "parent": {"$ref": parent}, "children": [], "content_layer": layer, "label": label,
                "prov": [{"page_no": page, "bbox": {"l": 1, "t": 2, "r": 3, "b": 1, "coord_origin": "BOTTOMLEFT"},
                          "charspan": [0, 0]}], "orig": text, "text": text}
        if label == "section_header":
            item["level"] = 1
        self.texts.append(item)
        self._node(parent)["children"].append({"$ref": ref})
        return ref

    def heading(self, text, page):
        return self.text(text, page, label="section_header")

    def group(self, label="list", parent="#/body"):
        ref = f"#/groups/{len(self.groups)}"
        self.groups.append({"self_ref": ref, "parent": {"$ref": parent}, "children": [], "content_layer": "body",
                            "name": label, "label": label})
        self._node(parent)["children"].append({"$ref": ref})
        return ref

    def table(self, rows, page, caption=None, header=True):
        ref = f"#/tables/{len(self.tables)}"
        cells, grid = [], []
        for r, row in enumerate(rows):
            gr = []
            for c, t in enumerate(row):
                cell = {"row_span": 1, "col_span": 1, "start_row_offset_idx": r, "end_row_offset_idx": r + 1,
                        "start_col_offset_idx": c, "end_col_offset_idx": c + 1, "text": t,
                        "column_header": bool(header and r == 0), "row_header": False, "row_section": False}
                cells.append(cell)
                gr.append(cell)
            grid.append(gr)
        self.tables.append({"self_ref": ref, "parent": {"$ref": "#/body"}, "children": [], "content_layer": "body",
                            "label": "table", "prov": [{"page_no": page, "bbox": {}, "charspan": [0, 0]}],
                            "captions": [], "references": [], "footnotes": [],
                            "data": {"table_cells": cells, "num_rows": len(rows), "num_cols": len(rows[0]), "grid": grid}})
        self.body["children"].append({"$ref": ref})
        if caption is not None:
            cap = self.text(caption, page, label="caption", parent=ref)
            self.tables[-1]["captions"].append({"$ref": cap})
        return ref

    def picture(self, page, children=(), caption=None):
        ref = f"#/pictures/{len(self.pictures)}"
        self.pictures.append({"self_ref": ref, "parent": {"$ref": "#/body"}, "children": [], "content_layer": "body",
                              "label": "picture", "prov": [{"page_no": page, "bbox": {}, "charspan": [0, 0]}],
                              "captions": []})
        self.body["children"].append({"$ref": ref})
        for ch in children:
            self.text(ch, page, parent=ref)
        if caption is not None:
            cap = self.text(caption, page, label="caption", parent=ref)
            self.pictures[-1]["captions"].append({"$ref": cap})
        return ref

    def wrapper(self):
        doc = {"schema_name": "DoclingDocument", "version": "1.12.0", "name": "acme",
               "furniture": {"self_ref": "#/furniture", "children": []}, "body": self.body, "groups": self.groups,
               "texts": self.texts, "pictures": self.pictures, "tables": self.tables, "key_value_items": [],
               "form_items": [], "pages": {}}
        return copy.deepcopy({"source": dict(SOURCE), "page_range": [1, 999], "parser": dict(PARSER),
                              "summary": {"tables": []}, "document": doc})


def words(text):
    return len(text.split())


def chars4(text):
    return len(text) // 4 + 1


TOKEN = re.compile(r"\b[PRF]\d{5}\b")


def gen(rng):
    d, page, pages = Doc(), 1, {}
    n = [0]

    def tok(prefix, pg):
        n[0] += 1
        t = f"{prefix}{n[0]:05d}"
        pages[t] = pg
        return t

    for s in range(1, rng.randint(2, 5)):
        d.heading(f"{s} Section {s}", page)
        for _ in range(rng.randint(1, 6)):
            kind = rng.random()
            if kind < 0.5:
                pg2 = page + (1 if rng.random() < 0.2 else 0)
                nsent = rng.randint(1, 4)
                if pg2 != page and nsent < 2:
                    nsent = 2
                cut = rng.randint(1, nsent - 1) if pg2 != page else nsent
                # amendment 2 (AC3): a multi-page item carries real per-page charspans; each fragment's tokens
                # cite their own page
                part1 = " ".join(f"{tok('P', (page, page))} word word." for _ in range(cut))
                part2 = " ".join(f"{tok('P', (pg2, pg2))} word word." for _ in range(nsent - cut))
                text = part1 + (" " + part2 if part2 else "")
                d.text(text, page)
                box = {"l": 1, "t": 2, "r": 3, "b": 1, "coord_origin": "BOTTOMLEFT"}
                if pg2 != page:
                    d.texts[-1]["prov"] = [{"page_no": page, "bbox": dict(box), "charspan": [0, len(part1)]},
                                           {"page_no": pg2, "bbox": dict(box),
                                            "charspan": [len(part1) + 1, len(text)]}]
                else:
                    d.texts[-1]["prov"][0]["charspan"] = [0, len(text)]
                page = pg2
            elif kind < 0.75:
                parts = rng.randint(1, 3)
                n[0] += 1
                cap = f"Table {s}.{n[0]}. Things"
                for k in range(parts):
                    rows = [["Name", "Value"]] + [[tok("R", (page, page)), "v v v"] for _ in range(rng.randint(1, 5))]
                    d.table(rows, page, caption=cap if k == 0 else cap + " …continued")
                    if k < parts - 1:
                        page += 1
            else:
                n[0] += 1
                name = f"ACME_{n[0]}_REG"
                head = f"Register {s}.{n[0]}. {name} (0x{n[0]:04X})"
                d.text(head, page, label="section_header")
                pages[name] = (page, page)
                for k in range(rng.randint(0, 2)):
                    for _ in range(rng.randint(1, 4)):
                        d.text(f"{tok('F', (page, page))} field text here. (R/W)", page)
                    if k < 1 and rng.random() < 0.5:
                        page += 1
                        d.text(head, page, label="section_header")
            if rng.random() < 0.4:
                page += 1
    return d.wrapper(), pages


fails = []
for seed in range(60):
    rng = random.Random(seed)
    w, pages = gen(rng)
    for count in (words, chars4):
        mx = rng.randint(12, 200)
        tg = rng.randint(1, mx)
        try:
            cs = chunk.chunk_document(w, count, max_tokens=mx, target_tokens=tg)
        except Exception as exc:
            fails.append(f"seed={seed}: raised {type(exc).__name__}: {str(exc)[:80]}")
            continue
        first_piece = set()
        seen_p = [t for c in cs for t in TOKEN.findall(c.text) if t.startswith("P")]
        want_p = [t for t in pages if t.startswith("P")]
        if sorted(seen_p) != sorted(want_p):
            fails.append(f"seed={seed}: paragraph tokens lost or duplicated ({len(seen_p)} != {len(want_p)})")
        for c in cs:
            toks = TOKEN.findall(c.text)
            spans = [pages[t] for t in toks]
            if c.chunk_type == "register" and c.register_name not in first_piece:
                first_piece.add(c.register_name)
                spans.append(pages[c.register_name])
            if not spans:
                continue
            want = (min(a for a, _ in spans), max(b for _, b in spans))
            if (c.page_start, c.page_end) != want:
                fails.append(f"seed={seed} {c.chunk_id} {c.chunk_type} pages {(c.page_start, c.page_end)} != {want}")
if fails:
    print(f"DEFECT: {len(fails)} citation mismatches, e.g. {fails[0]}")
    sys.exit(1)
print("OK: 60 random docs x 2 counters: every chunk's page_start/page_end equal its units' page span")
sys.exit(0)
