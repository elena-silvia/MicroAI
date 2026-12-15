"""Probe (chunking, budget/no-loss/noise/determinism): 40 seeded random synthetic documents (sections, packed
paragraphs incl. over-long ones, tables, ESP-style registers with bit grids and diagrams, furniture, captionless
pictures, continuation markers, register headings of any label repeated on up to 4 pages, bit grids with any header flags, ESP boilerplate merged into field text, repeated '0: Not add' text inside registers that must be kept (amendment 2)) x two counters x random budgets, plus one large document under a time cap.
Every chunk obeys the AC1/AC5 invariants (an oversize chunk holds exactly one sentence/row/field); every body sentence / table row / register field appears exactly once in
a chunk of the right type; no noise survives; output is deterministic. Exit 0 = correct, 1 = defect."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
try:
    from ingest import chunk
except Exception as exc:  # report a missing/broken module as a defect line, exit 1
    print(f"DEFECT: cannot import ingest.chunk: {type(exc).__name__}: {str(exc)[:100]}")
    sys.exit(1)

# ---- synthetic Docling-shaped builder (inlined so every locked probe is self-contained; no vendor document text,
# only the AC2 boilerplate strings named by plan amendment 1)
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
import random
import re
import time

TOKEN = re.compile(r"\b(Q\d{6}|K\d{6}|F\d{6}|NOISE[A-Z]+\d{6})\b")


def gen(rng, scale=1):
    d = Doc()
    uid = [0]
    tables, expect = [0], {}
    repeats = [0]

    def nid(prefix):
        uid[0] += 1
        return f"{prefix}{uid[0]:06d}"

    page = 1
    nsec = rng.randint(2, 6) * scale
    for s in range(1, nsec + 1):
        d.heading(f"{s} Section{s}", page)
        for sub in range(rng.randint(0, 2) + 1):
            if sub:
                d.heading(f"{s}.{sub} Sub{s}x{sub}", page)
            for _ in range(rng.randint(1, 8) * scale):
                r = rng.random()
                if rng.random() < 0.15:
                    page += 1
                if r < 0.55:
                    sents = []
                    for _ in range(rng.randint(1, 6)):
                        q = nid("Q")
                        n = rng.choice([3, 5, 8, 12, 15, 70]) if rng.random() < 0.05 else rng.randint(3, 15)
                        sents.append(f"Sentence {q} " + " ".join(rng.choice(["alpha", "beta", "gamma", "delta"])
                                                                for _ in range(n)) + ".")
                        expect[q] = "text"
                    d.text(" ".join(sents), page, label=rng.choice(["text", "text", "list_item"]))
                elif r < 0.7:
                    tables[0] += 1
                    t = tables[0]
                    rows = [[f"H{t}a", f"H{t}b", f"H{t}c"]]
                    for _ in range(rng.randint(1, 25)):
                        k = nid("K")
                        rows.append([k, f"0x{rng.randint(0, 4095):03X}",
                                     " ".join(rng.choice(["rw", "ro", "reset", "value"]) for _ in range(rng.randint(1, 30)))])
                        expect[k] = ("table", t)
                    d.table(rows, page, caption=f"Table {t}. ACME things {t}" if rng.random() < 0.7 else None)
                elif r < 0.8:
                    d.text(f"NOISEFURN{nid('')}", page, label=rng.choice(["page_header", "page_footer", "text"]),
                           layer="furniture")
                elif r < 0.88:
                    d.picture(page, children=[f"NOISEPIC{uid[0] + 1:06d}"])
                    uid[0] += 1
                elif r < 0.94:
                    d.picture(page, children=[f"NOISEPIC{uid[0] + 1:06d}"], caption=f"Figure {uid[0]}. ACME view")
                    uid[0] += 1
                else:
                    d.text(rng.choice(["Continued on the next page...", "Continued from the previous page..."]), page)
        for rgi in range(rng.randint(0, 3)):
            name = f"ACME{s}X{rgi}_REG"
            head = f"Register {s}.{rgi + 1}. {name} (0x{4 * rgi:04X})"

            def place_heading(pg):  # amendment 1 (CR-1d): any label opens / repeats a register
                lab = rng.choice(["section_header", "caption", "text", "picture"])
                if lab == "picture":
                    d.picture(pg, children=[f"NOISEPIC{uid[0] + 1:06d}", "(reserved)"], caption=head)
                    uid[0] += 1
                else:
                    d.text(head, pg, label=lab)

            place_heading(page)
            if rng.random() < 0.5:
                d.picture(page, children=[f"NOISEPIC{uid[0] + 1:06d}", "(reserved)"])
                uid[0] += 1
            if rng.random() < 0.6:  # amendment 1 (CR-1c): bit grid, any header flags, picture may sit before it
                ref = d.table([["31", "30 29", "28", "1", "0"], ["0", "0 0", "1", "0", "0 Reset"]], page,
                              header=rng.random() < 0.5)
                for cell in d.tables[int(ref.split("/")[-1])]["data"]["grid"][0]:
                    cell["column_header"] = rng.random() < 0.5
            # amendment 1 (CR-1a): registers may continue over several pages (heading repeated on >=3 pages)
            conts = rng.choice([0, 0, 1, 2, 3])
            nfields = rng.randint(1, 12) + 2 * conts
            cut = sorted(rng.sample(range(1, nfields + 1), conts)) if conts and nfields > conts else []
            for fi in range(nfields):
                if fi in cut:
                    d.text("Continued on the next page...", page)
                    page += 1
                    place_heading(page)
                    d.heading("Continued from the previous page...", page)
                f = nid("F")
                body = (f"{f} Set this bit to configure part {fi} of the block. "
                        + " ".join("word" for _ in range(rng.randint(0, 40))) + " (R/W)")
                if rng.random() < 0.1:  # amendment 1 (CR-1b): ESP boilerplate merged into field text
                    junk = rng.choice(["Submit Documentation Feedback", "Espressif Systems ESP32-S3 TRM (Version 1.8)",
                                       "Cont'd on next page"])
                    body = rng.choice([f"{junk} {body}", f"{body} {junk}"])
                d.text(body, page)
                expect[f] = ("register", name)
                if rng.random() < 0.15:  # amendment 2 (V1-2): real repeated text inside a register is never dropped
                    d.text("0: Not add", page)
                    repeats[0] += 1
        page += 1
    expect["__repeats__"] = repeats[0]
    return d.wrapper(), expect


def check(w, expect, count, mx, tg, label):
    cs = chunk.chunk_document(w, count, max_tokens=mx, target_tokens=tg)
    bad = invariants(cs, count, mx)
    seen = {}
    tid_of_table = {}
    for c in cs:
        for tok in TOKEN.findall(c.text):
            if tok.startswith("NOISE"):
                bad.append(f"noise {tok} leaked")
                continue
            seen[tok] = seen.get(tok, 0) + 1
            want = expect.get(tok)
            if want is None:
                bad.append(f"unknown token {tok}")
            elif want == "text" and c.chunk_type != "text":
                bad.append(f"{tok} in a {c.chunk_type} chunk")
            elif isinstance(want, tuple) and want[0] == "table":
                if c.chunk_type != "table":
                    bad.append(f"row {tok} in a {c.chunk_type} chunk")
                elif tid_of_table.setdefault(want[1], c.table_id) != c.table_id:
                    bad.append(f"table {want[1]} split across table_ids")
            elif isinstance(want, tuple) and want[0] == "register":
                if c.chunk_type != "register" or c.register_name != want[1]:
                    bad.append(f"field {tok} in {c.chunk_type}/{c.register_name}")
        if c.oversize:  # only a lone sentence / row / field may exceed the budget (AC5)
            items = [t for t in TOKEN.findall(c.text) if not t.startswith("NOISE")]
            if len(items) != 1:
                bad.append(f"oversize {c.chunk_type} chunk holds {len(items)} items (expected exactly 1)")
        if any(x in c.text for x in ("Continued", "(reserved)", "Submit Documentation", "Espressif", "TRM (Version",
                                     "Cont'd", "0 Reset", "30 29")):
            bad.append("continuation marker or diagram text leaked")
        if c.chunk_type == "table" and not re.search(r"\bK\d{6}\b", c.text):
            bad.append("table chunk without a data row (bit grid?)")
    n_rep = sum(c.text.count("0: Not add") for c in cs)
    if n_rep != expect["__repeats__"]:
        bad.append(f"repeated register text '0: Not add' kept {n_rep}x, expected {expect['__repeats__']}x")
    missing = [t for t in expect if t != "__repeats__" and seen.get(t) != 1]
    if missing:
        bad.append(f"{len(missing)} items not exactly once, e.g. {missing[0]} x{seen.get(missing[0], 0)}")
    if len(set(tid_of_table.values())) != len(tid_of_table):
        bad.append("two tables share a table_id")
    again = chunk.chunk_document(w, count, max_tokens=mx, target_tokens=tg)
    if [c.to_dict() for c in again] != [c.to_dict() for c in cs]:
        bad.append("non-deterministic output")
    return [f"{label}: {b}" for b in bad[:3]]


fails = []
t0 = time.monotonic()
for seed in range(40):
    rng = random.Random(seed)
    w, expect = gen(rng)
    for count, cname in ((words, "words"), (chars4, "chars4")):
        mx = rng.randint(25, 300)
        tg = rng.randint(1, mx)
        try:
            fails += check(w, expect, count, mx, tg, f"seed={seed} {cname} max={mx} target={tg}")
        except Exception as exc:
            fails.append(f"seed={seed} {cname}: raised {type(exc).__name__}: {str(exc)[:80]}")
w, expect = gen(random.Random(999), scale=8)
t1 = time.monotonic()
try:
    fails += check(w, expect, words, 512, 350, "large")
except Exception as exc:
    fails.append(f"large: raised {type(exc).__name__}: {str(exc)[:80]}")
big_s = time.monotonic() - t1
if big_s > 4.0:
    fails.append(f"large document ({len(expect)} items) took {big_s:.1f}s (>4s for two runs)")
if fails:
    print(f"DEFECT: {len(fails)} problems, e.g. {fails[0]}")
    sys.exit(1)
print(f"OK: 80 random docs + large doc ({len(expect)} items, {big_s:.2f}s): invariants, no loss, no noise, deterministic")
sys.exit(0)
