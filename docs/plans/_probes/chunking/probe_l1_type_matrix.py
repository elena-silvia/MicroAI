"""Probe (chunking, lesson L1): every public argument on every entry path rejects the wrong type class with
ValueError and never coerces (bool, float, str, None, bytes, Decimal, Fraction, complex, int subclass, nan/inf,
0, negatives, target>max); valid edges (max=target=1, target==max, huge int, str/Path paths) work; the CLI
rejects non-int budgets with a non-zero exit and writes nothing. Exit 0 = correct, 1 = defect."""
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
import contextlib
import io
import json
import tempfile
from decimal import Decimal
from fractions import Fraction


class IntSub(int):
    pass


BAD_NUM = [True, False, 1.0, 7.0, "7", None, b"7", Decimal(7), Fraction(7, 1), complex(7, 0), IntSub(7),
           float("nan"), float("inf"), 0, -1, -7, [7], (7,)]
d = Doc()
d.heading("1 Intro", 1)
d.text("Hello widget world. Second sentence here.", 1)
d.table([["HdrA", "HdrB"], ["a1", "b1"], ["a2", "b2"]], 1, caption="Table 1. ACME map")
W = d.wrapper()
fails = []
checked = 0


def expect_value_error(label, fn):
    global checked
    checked += 1
    try:
        fn()
    except ValueError:
        return
    except Exception as exc:  # wrong exception class is a defect too
        fails.append(f"{label}: {type(exc).__name__}")
        return
    fails.append(f"{label}: accepted")


for bad in BAD_NUM:
    expect_value_error(f"chunk_document max_tokens={bad!r}",
                       lambda: chunk.chunk_document(W, words, max_tokens=bad, target_tokens=1))
    expect_value_error(f"chunk_document target_tokens={bad!r}",
                       lambda: chunk.chunk_document(W, words, max_tokens=50, target_tokens=bad))
for bad in [None, 0, "len", b"x", [words], 1.5]:
    expect_value_error(f"chunk_document count_tokens={bad!r}",
                       lambda: chunk.chunk_document(W, bad, max_tokens=50, target_tokens=10))
for bad in [None, [], "{}", b"{}", 3, (1,), json.dumps(W)]:
    expect_value_error(f"chunk_document wrapper={type(bad).__name__}",
                       lambda: chunk.chunk_document(bad, words, max_tokens=50, target_tokens=10))
expect_value_error("chunk_document target>max", lambda: chunk.chunk_document(W, words, max_tokens=5, target_tokens=6))
for bad in [None, 1, 1.5, b"1 X", ["1 X"], ("1 X",)]:
    expect_value_error(f"section_level({bad!r})", lambda: chunk.section_level(bad))
for bad in [None, 1, b"BAAI/bge-small-en-v1.5", ["x"], True]:
    expect_value_error(f"load_token_counter({bad!r})", lambda: chunk.load_token_counter(bad))

with tempfile.TemporaryDirectory() as td:
    tdp = Path(td)
    src = tdp / "acme-um__p1-2.json"
    src.write_text(json.dumps(W), encoding="utf-8")
    out = tdp / "out"
    for bad in BAD_NUM:
        expect_value_error(f"chunk_file max_tokens={bad!r}",
                           lambda: chunk.chunk_file(src, out_dir=out, count_tokens=words, max_tokens=bad, target_tokens=1))
        expect_value_error(f"chunk_file target_tokens={bad!r}",
                           lambda: chunk.chunk_file(src, out_dir=out, count_tokens=words, max_tokens=50, target_tokens=bad))
    for bad in [0, "len", b"x", [words]]:
        expect_value_error(f"chunk_file count_tokens={bad!r}",
                           lambda: chunk.chunk_file(src, out_dir=out, count_tokens=bad))
    for bad in [None, 3, 2.5, b"p.json", [str(src)]]:
        expect_value_error(f"chunk_file parsed_path={bad!r}",
                           lambda: chunk.chunk_file(bad, out_dir=out, count_tokens=words))
    for bad in [3, b"out", [str(out)], None]:
        expect_value_error(f"chunk_file out_dir={bad!r}",
                           lambda: chunk.chunk_file(src, out_dir=bad, count_tokens=words))
    if out.exists() and any(out.iterdir()):
        fails.append("rejected chunk_file calls left files in out_dir")

    # valid edges
    try:
        cs = chunk.chunk_document(W, words, max_tokens=1, target_tokens=1)
        if not cs or not all(c.oversize for c in cs):
            fails.append("max=target=1: expected all chunks oversize")
        chunk.chunk_document(W, words, max_tokens=10**12, target_tokens=10**12)
        chunk.chunk_document(W, words, max_tokens=40, target_tokens=40)
        r1 = chunk.chunk_file(str(src), out_dir=str(tdp / "s"), count_tokens=words)
        r2 = chunk.chunk_file(src, out_dir=tdp / "p", count_tokens=words)
        if Path(r1.jsonl_path).read_bytes() != Path(r2.jsonl_path).read_bytes():
            fails.append("str vs Path paths give different output")
    except Exception as exc:
        fails.append(f"valid edge raised {type(exc).__name__}: {exc}")

    # CLI: budgets that are not whole numbers -> non-zero exit, nothing written
    written = []
    orig = chunk.chunk_file

    def redirected(parsed_path, **kw):
        kw["out_dir"] = tdp / "cli"
        written.append(parsed_path)
        return orig(parsed_path, **kw)

    chunk.chunk_file = redirected
    chunk.load_token_counter = lambda model_name=chunk.EMBED_MODEL: words
    for flag, val in [("--max-tokens", "1.0"), ("--max-tokens", "true"), ("--max-tokens", ""), ("--max-tokens", "0"),
                      ("--max-tokens", "-3"), ("--target-tokens", "2.5"), ("--target-tokens", "0"),
                      ("--target-tokens", "600")]:
        checked += 1
        err = io.StringIO()
        try:
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                code = chunk.main(["--parsed", str(src), flag, val])
        except SystemExit as exc:
            code = exc.code
        if code in (0, None):
            fails.append(f"CLI {flag} {val!r}: exit {code}")
        if (tdp / "cli").exists() and any((tdp / "cli").iterdir()):
            fails.append(f"CLI {flag} {val!r}: wrote output")
            for f in (tdp / "cli").iterdir():
                f.unlink()
    chunk.chunk_file = orig

if fails:
    print(f"DEFECT: {len(fails)}/{checked} L1 cases wrong, e.g. {fails[0]}")
    sys.exit(1)
print(f"OK: {checked} wrong-type/value cases rejected with ValueError on every entry path; valid edges work")
sys.exit(0)
