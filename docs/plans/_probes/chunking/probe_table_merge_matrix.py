"""Probe (chunking, AC4 ordering matrix): a table and the next table on the following page are merged iff no
numbered heading is between them and (the second has a continuation caption, or it has no caption and the same
header); a table with its own new caption is never merged (amendment 1). Noise between (furniture, a running header, a continuation marker) does not block a merge. Checked under
a large and a small budget: one/two table_ids, all rows exactly once and in order, every row an AC6 list line with the header inline (amendment 2), pages.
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
                            "label": "table", "prov": [{"page_no": page, "bbox": {"l": 1, "t": 2, "r": 3, "b": 1, "coord_origin": "BOTTOMLEFT"}, "charspan": [0, 0]}],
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
                              "label": "picture", "prov": [{"page_no": page, "bbox": {"l": 1, "t": 2, "r": 3, "b": 1, "coord_origin": "BOTTOMLEFT"}, "charspan": [0, 0]}],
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


def invariants(chunks, count, max_tokens):
    """Return a list of violation strings (empty = ok)."""
    bad = []
    for i, c in enumerate(chunks):
        if c.n_tokens != count(c.embed_text):
            bad.append(f"{c.chunk_id} n_tokens {c.n_tokens} != count {count(c.embed_text)}")
        if c.oversize is not (c.n_tokens > max_tokens):
            bad.append(f"{c.chunk_id} oversize={c.oversize} n={c.n_tokens} max={max_tokens}")
        if c.section_path and c.embed_text != SEP.join([SOURCE["part"], SOURCE["doc_type"], *c.section_path]) + "\n" + c.text:
            bad.append(f"{c.chunk_id} embed_text is not breadcrumb + text")
        if not c.text.strip():
            bad.append(f"{c.chunk_id} empty text")
        for leak in ("#/texts/", "#/tables/", "#/pictures/", "#/groups/", "$ref"):
            if leak in c.embed_text:
                bad.append(f"{c.chunk_id} leaks {leak}")
    ids = [c.chunk_id for c in chunks]
    if len(set(ids)) != len(ids):
        bad.append("duplicate chunk ids")
    return bad


# ---- probe
HDR = ["HdrName", "HdrOffset", "HdrNotes"]
OTHER = ["ColX", "ColY", "ColZ"]
CONT = {"ellipsis": "Table 7. ACME widget registers …continued", "contd": "Table 7 - cont'd from previous page"}


def build(cap2, between, same_header):
    d = Doc()
    d.heading("ACME Running Head", 1)
    d.heading("2 Registers", 1)
    d.text("Intro paragraph.", 1)
    d.table([HDR] + [[f"R1_{i:02d}", f"0x{i:03X}", f"note {i}"] for i in range(5)], 1,
            caption="Table 7. ACME widget registers")
    if between == "furniture":
        d.text("ACME footer text", 1, label="page_footer", layer="furniture")
        d.text("ACME header text", 2, label="page_header", layer="furniture")
    elif between == "running":
        d.heading("ACME Running Head", 2)
    elif between == "marker":
        d.text("Continued from the previous page...", 2)
    elif between == "heading":
        d.heading("2.1 Sub", 2)
    d.table([HDR if same_header else OTHER] + [[f"R2_{i:02d}", f"0x{i:03X}", f"note {i}"] for i in range(5, 9)], 2,
            caption=cap2)
    d.heading("ACME Running Head", 3)
    d.heading("3 After", 3)
    d.text("Closing.", 3)
    d.text("ACME Running Head", 4, label="caption")
    return d.wrapper()


matrix = []
for cap_kind, cap in CONT.items():
    for between in ("none", "furniture", "running", "marker"):
        matrix.append((f"{cap_kind}/{between}/same", cap, between, True, True))
for between in ("none", "furniture", "running", "marker"):
    matrix.append((f"nocap/{between}/same", None, between, True, True))
    matrix.append((f"nocap/{between}/diff", None, between, False, False))
matrix.append(("nocap/heading/same", None, "heading", True, False))
# amendment 1 (CR-1e): a table with its own new (non-continuation) caption is never merged
for between in ("none", "furniture", "running", "marker"):
    matrix.append((f"owncap/{between}/same", "Table 8. ACME other registers", between, True, False))
matrix.append(("nocap/heading/diff", None, "heading", False, False))

fails = []
for name, cap, between, same, merged in matrix:
    w = build(cap, between, same)
    for mx, tg in ((1000, 600), (40, 25)):
        try:
            cs = chunk.chunk_document(w, words, max_tokens=mx, target_tokens=tg)
        except Exception as exc:
            fails.append(f"{name}@{mx}: raised {type(exc).__name__}")
            continue
        bad = invariants(cs, words, mx)
        if bad:
            fails.append(f"{name}@{mx}: {bad[0]}")
        tabs = {}
        for c in cs:
            if c.chunk_type == "table":
                tabs.setdefault(c.table_id, []).append(c)
        if len(tabs) != (1 if merged else 2):
            fails.append(f"{name}@{mx}: {len(tabs)} tables, expected {1 if merged else 2}")
            continue
        joined = "\n".join(c.text for cs_ in tabs.values() for c in cs_)
        keys = [f"R1_{i:02d}" for i in range(5)] + [f"R2_{i:02d}" for i in range(5, 9)]
        if any(joined.count(k) != 1 for k in keys):
            fails.append(f"{name}@{mx}: a row is missing or duplicated")
        elif [joined.index(k) for k in keys] != sorted(joined.index(k) for k in keys):
            fails.append(f"{name}@{mx}: rows out of order")
        for pieces in tabs.values():
            second_only = not any("R1_" in c.text for c in pieces)
            hdr = (HDR if same else OTHER) if second_only else HDR
            for c in pieces:
                if "continued" in c.text or "cont'd" in c.text:
                    fails.append(f"{name}@{mx}: continuation suffix left in caption")
                # amendment 2 (AC6): no grid; each row is one '- <Hdr0>: <key>; ...' line (header inline once per row)
                rows_l = [line for line in c.text.splitlines() if "R1_" in line or "R2_" in line]
                if " | " in c.text or not rows_l or any(not line.startswith(f"- {hdr[0]}: R") or line.count(hdr[0]) != 1
                                                       for line in rows_l):
                    fails.append(f"{name}@{mx}: rows not written as '- {hdr[0]}: ...' list lines")
        if merged:
            ps = next(iter(tabs.values()))
            if (min(c.page_start for c in ps), max(c.page_end for c in ps)) != (1, 2):
                fails.append(f"{name}@{mx}: merged pages not 1-2")
if fails:
    print(f"DEFECT: {len(fails)} problems in {len(matrix)}x2 merge cases, e.g. {fails[0]}")
    sys.exit(1)
print(f"OK: {len(matrix)} table-ordering permutations x 2 budgets merge/split correctly")
sys.exit(0)
