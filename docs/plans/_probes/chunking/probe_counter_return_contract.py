"""Probe (chunking, fail loudly; Verify attempt 1): a token counter that returns a wrong type or value (bool,
float, None, str, negative, int subclass) or raises makes chunk_document and chunk_file fail loudly (ValueError,
or the counter's own exception), never a silent wrong n_tokens, and chunk_file then leaves no JSONL or temp file.
Exit 0 = correct, 1 = defect."""
import json
import tempfile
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


class Sub(int):
    pass


class Boom(RuntimeError):
    pass


def boom(text):
    raise Boom("tokenizer broke")


d = Doc()
d.heading("1 Intro", 1)
d.text("Alpha beta gamma. Delta epsilon.", 1)
d.table([["Name", "Value"], ["A", "1"]], 1, caption="Table 1. Things")
d.text("Register 1.1. ACME_A_REG (0x0000)", 2, label="section_header")
d.text("ACME_A_X Field. (R/W)", 2)
w = d.wrapper()

bad_counters = {"bool": lambda t: True, "float": lambda t: 3.0, "none": lambda t: None, "str": lambda t: "3",
                "negative": lambda t: -1, "int_subclass": lambda t: Sub(3)}
fails = []
for name, fn in list(bad_counters.items()) + [("raises", boom)]:
    want = Boom if name == "raises" else ValueError
    try:
        chunk.chunk_document(w, fn)
        fails.append(f"chunk_document accepted counter returning {name}")
    except want:
        pass
    except Exception as exc:
        fails.append(f"chunk_document counter {name}: {type(exc).__name__} instead of {want.__name__}")
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "acme.json"
        src.write_text(json.dumps(w), encoding="utf-8")
        out = Path(td) / "out"
        try:
            chunk.chunk_file(src, out_dir=out, count_tokens=fn)
            fails.append(f"chunk_file accepted counter returning {name}")
        except want:
            pass
        except Exception as exc:
            fails.append(f"chunk_file counter {name}: {type(exc).__name__} instead of {want.__name__}")
        left = sorted(p.name for p in out.glob("*")) if out.exists() else []
        if left:
            fails.append(f"chunk_file counter {name} left files {left}")
ok = chunk.chunk_document(w, lambda t: 0, max_tokens=1, target_tokens=1)
if not ok or any(c.n_tokens != 0 or c.oversize for c in ok):
    fails.append("a counter returning 0 (valid) was not accepted as-is")
if fails:
    print(f"DEFECT: {len(fails)} problems, e.g. {fails[0]}")
    sys.exit(1)
print(f"OK: {len(bad_counters) + 1} bad counters fail loudly on chunk_document and chunk_file, no files left")
sys.exit(0)
