"""Probe (chunking, AC3 sections; Verify attempt 1): on random valid outlines (levels 1-4, skipped levels, returns
to shallower levels, non-numbered leaf headings, a numbered heading and a running header repeated on 3+ pages),
every text chunk's section_path equals an independent oracle: the existing headings numbered num[:k] (k < len),
then the heading itself, then the current non-numbered leaf if any. Paths never contain running headers; text
never crosses a section. Exit 0 = correct, 1 = defect."""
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


TOKEN = re.compile(r"\bT\d{5}\b")


def gen(rng):
    d, exp, page, n = Doc(), {}, 1, 0
    by_num, cur, leaf = {}, None, None
    nums = []

    def walk(prefix, depth):
        for i in range(1, rng.randint(2, 3) + 1):
            num = prefix + (i,)
            if rng.random() < 0.85 or depth == 1:
                nums.append(num)
            if depth < 4 and rng.random() < 0.6:
                walk(num if num in nums else num, depth + (2 if rng.random() < 0.15 and depth < 3 else 1))

    walk((), 1)
    for num in nums:
        title = ".".join(map(str, num)) + f" Topic {'-'.join(map(str, num))}"
        d.heading(title, page)
        by_num[num] = title
        cur, leaf = num, None
        anc = [by_num[num[:k]] for k in range(1, len(num)) if num[:k] in by_num]
        for _ in range(rng.randint(0, 3)):
            r = rng.random()
            if r < 0.15:
                leaf = f"Leaf note {n}"
                d.heading(leaf, page)
                n += 1
            elif r < 0.3:
                page += 1
                d.text("ACME Corp Confidential Manual", page, label="section_header")  # running header
            else:
                n += 1
                t = f"T{n:05d}"
                d.text(f"{t} some body words.", page)
                exp[t] = tuple(anc + [title] + ([leaf] if leaf else []))
        if rng.random() < 0.5:
            page += 1
    for pg in (page + 1, page + 2, page + 3):
        d.text("ACME Corp Confidential Manual", pg, label="section_header")
    return d.wrapper(), exp


fails = []
for seed in range(80):
    rng = random.Random(seed)
    w, exp = gen(rng)
    for mx, tg in ((512, 350), (8, 8)):
        try:
            cs = chunk.chunk_document(w, words, max_tokens=mx, target_tokens=tg)
        except Exception as exc:
            fails.append(f"seed={seed}: raised {type(exc).__name__}: {str(exc)[:80]}")
            continue
        seen = {}
        for c in cs:
            if any("Confidential" in p for p in c.section_path) or "Confidential" in c.text:
                fails.append(f"seed={seed} running header in {c.chunk_id}")
            paths = {exp[t] for t in TOKEN.findall(c.text)}
            if len(paths) > 1:
                fails.append(f"seed={seed} {c.chunk_id} crosses sections")
            for t in TOKEN.findall(c.text):
                seen[t] = seen.get(t, 0) + 1
                if c.section_path != exp[t]:
                    fails.append(f"seed={seed} {t}: path {c.section_path} != {exp[t]}")
        lost = [t for t in exp if seen.get(t) != 1]
        if lost:
            fails.append(f"seed={seed}: {len(lost)} paragraphs not exactly once")
if fails:
    print(f"DEFECT: {len(fails)} problems, e.g. {fails[0]}")
    sys.exit(1)
print("OK: 80 random outlines x 2 budgets: section paths match the numbering oracle, no running header, no crossing")
sys.exit(0)
