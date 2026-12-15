"""Probe (chunking, AC3 amendment 2 / V1-1 class; Verify attempt 2): multi-page items are cut into per-page fragments
by prov charspan and each fragment is placed by page position. Covers: `orig` with a list marker (charspans index orig,
text is orig minus the marker), unicode (combining marks, emoji, CJK), items over 3 pages each below a later register
heading, BOTTOMLEFT and TOPLEFT origins, a fragment above its page's heading (stays), a numbered heading between the
register heading and the fragment (fragment goes to that section), a footer-only first fragment (removed). Every
fragment word appears exactly once, in the right register, citing its own page; invalid charspans (placeholder [0,0],
span beyond orig, uncovered text, non-int) raise ChunkError. Two counters, two budgets. Exit 0 = correct, 1 = defect."""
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


def item_over_pages(doc, parts, pages, tops, origin="BOTTOMLEFT", marker=""):
    """One text item whose parts lie on the given pages (charspans index orig = marker + text)."""
    text = " ".join(parts)
    orig = marker + text
    s, prov = len(marker), []
    for part, page, top in zip(parts, pages, tops):
        prov.append({"page_no": page, "bbox": bb(top, origin), "charspan": [s, s + len(part)]})
        s += len(part) + 1
    return doc.text(text, pages[0], prov=prov, orig=orig, label="list_item" if marker else "text")


def owner(cs, word):
    hits = [(c.register_name, c.page_start, c.page_end, c.chunk_type) for c in cs if word in c.text.split() or
            any(word in line for line in c.text.split("\n"))]
    return hits


CASES = 0
for counter in COUNTERS:
    for mx, tg in ((1000, 800), (12, 10)):
        # raw bbox t values: BOTTOMLEFT larger = higher; TOPLEFT smaller = higher
        for origin, hi, lo in (("BOTTOMLEFT", 700, 300), ("TOPLEFT", 80, 400)):
            for marker in ("", "· ", "12. "):
                # 1) three pages, item before both later headings in reading order
                d = Doc()
                d.heading("Register 1.1. AAA_REG (0x0000)", 1, hi, origin=origin)
                item_over_pages(d, ["FLD_PA one µΩ é. (R/W)", "FLD_PB two 😀 漢字. (RO)", "FLD_PC three ñ. (WT)"],
                                [1, 2, 3], [lo, lo, lo], origin, marker)
                d.heading("Register 1.2. BBB_REG (0x0004)", 2, hi, origin=origin)
                d.heading("Register 1.3. CCC_REG (0x0008)", 3, hi, origin=origin)
                cs = chunks(d, mx, tg, counter)
                CASES += 1
                tag = f"[{counter} {mx} {origin} marker={marker!r}]"
                for word, reg, page in (("FLD_PA", "AAA_REG", 1), ("FLD_PB", "BBB_REG", 2), ("FLD_PC", "CCC_REG", 3)):
                    hits = owner(cs, word)
                    check(len(hits) == 1, f"{tag} {word} appears {len(hits)}x")
                    check(all(h[0] == reg and h[1] <= page <= h[2] for h in hits), f"{tag} {word} -> {hits}, want {reg} p{page}")
                for w in ("µΩ", "😀", "漢字", "ñ."):
                    check(sum(c.text.count(w) for c in cs) == 1, f"{tag} unicode {w!r} not exactly once")
                check(not any(marker.strip() and c.text.startswith(marker.strip()) for c in cs if marker.strip()),
                      f"{tag} list marker leaked")
                # 2) fragment above the p2 heading stays with the p1 register
                d = Doc()
                d.heading("Register 1.1. AAA_REG (0x0000)", 1, hi, origin=origin)
                above = 760 if origin == "BOTTOMLEFT" else 40
                item_over_pages(d, ["FLD_QA one. (R/W)", "FLD_QB two. (R/W)"], [1, 2], [lo, above], origin, marker)
                d.heading("Register 1.2. BBB_REG (0x0004)", 2, hi, origin=origin)
                d.text("FLD_QC three. (R/W)", 2, lo, origin=origin)
                cs = chunks(d, mx, tg, counter)
                CASES += 1
                check([h[0] for h in owner(cs, "FLD_QB")] == ["AAA_REG"], f"{tag} above-fragment moved: {owner(cs, 'FLD_QB')}")
                check([h[0] for h in owner(cs, "FLD_QC")] == ["BBB_REG"], f"{tag} FLD_QC -> {owner(cs, 'FLD_QC')}")
                # 3) numbered section heading between register heading and fragment: fragment is section text
                d = Doc()
                d.heading("Register 1.1. AAA_REG (0x0000)", 1, hi, origin=origin)
                mid = 500 if origin == "BOTTOMLEFT" else 250
                item_over_pages(d, ["FLD_RA one. (R/W)", "Plain sentence of section two."], [1, 2], [lo, lo], origin, marker)
                d.heading("Register 1.2. BBB_REG (0x0004)", 2, hi, origin=origin)
                d.heading("1.3 Other section", 2, mid, origin=origin)
                cs = chunks(d, mx, tg, counter)
                CASES += 1
                h = [c for c in cs if "Plain sentence of section two." in c.text]
                check(len(h) == 1 and h[0].chunk_type == "text" and h[0].section_path == ("1.3 Other section",)
                      and h[0].page_start == h[0].page_end == 2, f"{tag} section fragment misplaced")
# 4) footer-only first fragment is removed, the rest lands in the p2 register
d = Doc()
d.heading("Register 1.1. AAA_REG (0x0000)", 1, 700)
d.text("FLD_Z0 zero. (R/W)", 1, 600)
item_over_pages(d, ["Submit Documentation Feedback", "FLD_Z1 one. (WT) FLD_Z2 two. (WT)"], [1, 2], [40, 615])
d.heading("Register 1.2. BBB_REG (0x0010)", 2, 780)
cs = chunks(d)
CASES += 1
check(not any("Submit Documentation" in c.text for c in cs), "footer fragment leaked")
check([h[0] for h in owner(cs, "FLD_Z2")] == ["BBB_REG"] and [h[0] for h in owner(cs, "FLD_Z1")] == ["BBB_REG"],
      f"footer-shape fragment misplaced: {owner(cs, 'FLD_Z1')} {owner(cs, 'FLD_Z2')}")
# 5) invalid charspans fail loudly
BAD = {"placeholder [0,0]": [[0, 0], [0, 0]], "beyond orig": [[0, 5], [6, 999]], "uncovered gap": [[0, 3], [10, 16]],
       "float": [[0, 5.0], [6, 16]], "bool": [[False, 5], [6, 16]], "reversed": [[5, 0], [6, 16]], "missing": None}
for name, spans in BAD.items():
    d = Doc()
    t = "Alpha beta gamma"
    prov = [{"page_no": 1, "bbox": bb(100)}, {"page_no": 2, "bbox": bb(700)}]
    if spans is not None:
        for p, s in zip(prov, spans):
            p["charspan"] = s
    d.text(t, 1, prov=prov)
    CASES += 1
    try:
        chunks(d)
        FAILS.append(f"invalid charspan ({name}) accepted silently")
    except chunk.ChunkError:
        pass

if FAILS:
    print(f"DEFECT: {len(FAILS)} of {CASES} fragment cases wrong; first: {FAILS[0]}")
    sys.exit(1)
print(f"OK: {CASES} multi-page fragment cases (marker/unicode/3 pages/both origins/budgets) placed by position; invalid charspans fail loudly")
