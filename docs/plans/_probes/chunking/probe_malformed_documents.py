"""Probe (chunking): malformed wrappers/documents fail loudly with ChunkError, never a raw KeyError/IndexError/
TypeError/AttributeError and never a silent skip: missing wrapper/source/parser keys, wrong schema_name, missing
body, dangling or forged $refs (out of range, negative index, unknown kind, non-numeric, no '#/', non-string,
child without $ref), body/table/picture elements without page provenance, body text without 'text', table
without 'data'. Exit 0 = correct, 1 = defect."""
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
import copy


def base():
    d = Doc()
    d.heading("1 Intro", 1)
    d.text("Hello widget world.", 1)
    g = d.group("list")
    d.text("Item one.", 1, label="list_item", parent=g)
    d.table([["HdrA", "HdrB"], ["a1", "b1"]], 1, caption="Table 1. ACME map")
    d.picture(1, children=["DIAG"], caption="Figure 1. ACME diagram")
    return d.wrapper()


cases = {}


def case(name, mutate):
    w = base()
    mutate(w)
    cases[name] = w


for k in ("source", "parser", "document"):
    case(f"no {k}", lambda w, k=k: w.pop(k))
for k in ("id", "vendor", "part", "doc_type", "revision", "sha256"):
    case(f"no source.{k}", lambda w, k=k: w["source"].pop(k))
case("no parser.version", lambda w: w["parser"].pop("version"))
case("schema_name wrong", lambda w: w["document"].__setitem__("schema_name", "DoclingDoc"))
case("schema_name missing", lambda w: w["document"].pop("schema_name"))
case("body missing", lambda w: w["document"].pop("body"))
for ref in ("#/texts/999", "#/texts/-1", "#/tables/5", "#/tables/-1", "#/pictures/7", "#/groups/9", "#/groups/-1",
            "#/widgets/0", "#/texts/one", "texts/0", "#texts/0", "", "#/texts/0/extra"):
    case(f"body ref {ref!r}", lambda w, ref=ref: w["document"]["body"]["children"].append({"$ref": ref}))
case("group child dangling", lambda w: w["document"]["groups"][0]["children"].append({"$ref": "#/texts/4242"}))
case("table caption dangling", lambda w: w["document"]["tables"][0]["captions"].__setitem__(0, {"$ref": "#/texts/777"}))
case("picture caption dangling", lambda w: w["document"]["pictures"][0]["captions"].__setitem__(0, {"$ref": "#/texts/-9"}))
case("ref not a string", lambda w: w["document"]["body"]["children"].append({"$ref": 3}))
case("child without $ref", lambda w: w["document"]["body"]["children"].append({"ref": "#/texts/0"}))
case("heading prov empty", lambda w: w["document"]["texts"][0].__setitem__("prov", []))
case("text prov missing", lambda w: w["document"]["texts"][1].pop("prov"))
case("list item prov empty", lambda w: w["document"]["texts"][2].__setitem__("prov", []))
case("table prov empty", lambda w: w["document"]["tables"][0].__setitem__("prov", []))
case("table prov missing", lambda w: w["document"]["tables"][0].pop("prov"))
case("picture prov empty", lambda w: w["document"]["pictures"][0].__setitem__("prov", []))
case("text without text", lambda w: w["document"]["texts"][1].pop("text"))
case("table without data", lambda w: w["document"]["tables"][0].pop("data"))

fails = []
for name, w in cases.items():
    try:
        chunk.chunk_document(copy.deepcopy(w), words, max_tokens=100, target_tokens=50)
    except chunk.ChunkError:
        continue
    except Exception as exc:
        fails.append(f"{name}: {type(exc).__name__}")
        continue
    fails.append(f"{name}: accepted")
if fails:
    print(f"DEFECT: {len(fails)}/{len(cases)} malformed documents not rejected with ChunkError, e.g. {fails[0]}")
    sys.exit(1)
print(f"OK: {len(cases)} malformed documents rejected with ChunkError")
sys.exit(0)
