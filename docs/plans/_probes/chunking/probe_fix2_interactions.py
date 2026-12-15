"""Probe (chunking, amendment 4 / fix round 2 classes; Verify attempt 3). Three groups, synthetic only, no vendor text:

(a) AC6 / V2-1 register tables on odd inputs (no merged cells): reserved rows (`-`, empty, `Reserved`, `RESERVED`)
    spread over several rows with Value cells on later rows, distinct and repeated resets (`0`, `NA`, `0x0`, not in sorted order), a reserved
    row without a bit cell, a reserved row continued on the next page (merged table), tiny budgets. Every non-empty,
    non-dash cell of every row appears on its field's line; every line holds exactly one field; no `(reset -)` and no
    `Value -`; resets listed once each in source order; a line is never split; pages cover the rows' pages.
(b) AC2 / V2-2 unknown positions combined with AC3 fragment relocation (a page fragment moved after a
    register heading on its page): eight unknown-bbox shapes (missing, {}, no
    `t`, string `t`, bool `t`, no origin, lower-case origin, a list) on the running-header candidate (all pages, one
    page) or on a relocated page fragment. Unknown is never an edge (header kept on all 3 pages, stats 0); an unknown
    fragment is never moved (stays in reading order); with all positions known the header is dropped (stats 3) and the
    fragment goes to the register heading above it on its page.
(c) AC3 / V2-3 charspans in the shapes real Docling 2.x writes: spans index `orig` (list marker `· ` included, first
    span starting at 0 or after the marker), whitespace-only gaps (space, newline, tab, NBSP, several spaces), touching
    spans, 2 and 3 pages, unicode. Each fragment's words appear exactly once and cite their own page. Invalid shapes (a
    one-character non-whitespace gap, uncovered trailing text, uncovered leading non-marker text, end past `orig`, overlapping spans) raise ChunkError, and chunk_file writes no JSONL.
Exit 0 = correct, 1 = defect."""
import copy
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
try:
    from ingest import chunk
except Exception as exc:  # report a missing/broken module as a defect line, exit 1
    print(f"DEFECT: cannot import ingest.chunk: {type(exc).__name__}: {str(exc)[:100]}")
    sys.exit(1)

SOURCE = {"id": "acme-um", "vendor": "acme", "part": "ACME100", "doc_type": "reference_manual",
          "revision": "Rev. 1", "filename": "acme_um.pdf", "sha256": "ef" * 32}


def bb(t):
    return {"l": 10, "t": t, "r": 500, "b": t - 10, "coord_origin": "BOTTOMLEFT"}


class Doc:
    def __init__(self):
        self.texts, self.tables, self.pictures, self.groups = [], [], [], []
        self.body = {"self_ref": "#/body", "children": [], "content_layer": "body", "name": "_root_",
                     "label": "unspecified"}

    def text(self, text, page, top=500, label="text", parent="#/body", prov=None, orig=None):
        ref = f"#/texts/{len(self.texts)}"
        o = text if orig is None else orig
        prov = prov or [{"page_no": page, "bbox": bb(top), "charspan": [0, len(o)]}]
        self.texts.append({"self_ref": ref, "parent": {"$ref": parent}, "children": [], "content_layer": "body",
                           "label": label, "prov": prov, "orig": o, "text": text})
        node = self.body if parent == "#/body" else self.tables[int(parent.split("/")[-1])]
        node["children"].append({"$ref": ref})
        return ref

    def heading(self, text, page, top=700):
        return self.text(text, page, top, label="section_header")

    def table(self, rows, page, caption=None, top=400):
        ref = f"#/tables/{len(self.tables)}"
        grid = [[{"row_span": 1, "col_span": 1, "start_row_offset_idx": r, "end_row_offset_idx": r + 1,
                  "start_col_offset_idx": c, "end_col_offset_idx": c + 1, "text": v, "column_header": r == 0,
                  "row_header": False, "row_section": False} for c, v in enumerate(row)] for r, row in enumerate(rows)]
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


def words(t):
    return len(t.split())


FAILS = []
CASES = 0


def check(cond, msg):
    if not cond:
        FAILS.append(msg)


def run(doc, mx=500, tg=300):
    return chunk.chunk_document(doc.wrapper(), words, max_tokens=mx, target_tokens=tg)


def via_file(doc, mx=500, tg=300):
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "acme-um__p1-3.json"
        p.write_text(json.dumps(doc.wrapper()), encoding="utf-8")
        res = chunk.chunk_file(p, out_dir=Path(tmp) / "out", count_tokens=words, max_tokens=mx, target_tokens=tg)
        rows = [json.loads(x) for x in res.jsonl_path.read_text(encoding="utf-8").splitlines()]
    return rows, res.stats


# ------------------------------------------------------------------ (a) register tables, odd inputs (V2-1)
HDR = ["Bit", "Symbol", "Value", "Description", "Reset value"]
DASH = {"", "-"}
TABLES = {
    "reserved-multirow": [["31:8", "-", "-", "Reserved, write as zero.", "NA"],
                          ["31:8", "", "0x1", "Undefined on read.", "0"],
                          ["", "", "", "", "NA"]],
    "reserved-word-values": [["7:4", "Reserved", "0", "Do not use.", "-"],
                             ["7:4", "Reserved", "1", "Do not use either.", "0x0"]],
    "reserved-upper-no-desc": [["3", "RESERVED", "V7", "", "1"]],
    "reserved-no-bit": [["", "-", "", "", "0x0"]],
    "reserved-dash-everything": [["2:1", "-", "-", "-", "-"]],
    "field-resets": [["0", "ENA", "", "Enable.", "1"], ["0", "ENA", "0", "Off.", "0"],
                     ["0", "", "1", "On.", "1"], ["0", "", "", "", "NA"]],
    "mixed": [["15", "MODE", "", "Mode.", "0"], ["14:9", "-", "", "Reserved.", "0x00"],
              ["8", "TRIG", "0", "Edge.", "1"], ["8", "TRIG", "1", "Level.", "1"], ["7:0", "", "", "Reserved.", ""]],
}


def field_key(row):
    return row[0]


for name, rows in TABLES.items():
    for mx, tg in ((500, 300), (16, 12)):
        for split in (False, True):
            CASES += 1
            d = Doc()
            d.heading("1.2 Regs", 1)
            if split and len(rows) > 1:                         # continued on the next page (no caption: same header)
                cut = len(rows) // 2
                d.table([HDR] + rows[:cut], 1, caption="Table 9. FOO register (FOO, offset 0x004)")
                d.table([HDR] + rows[cut:], 2)
            else:
                d.table([HDR] + rows, 1, caption="Table 9. FOO register (FOO, offset 0x004)")
            cs = run(d, mx, tg)
            tag = f"[a {name} mx={mx} split={split}]"
            check(len({c.table_id for c in cs}) == 1, f"{tag} expected one table_id, got {[c.table_id for c in cs]}")
            lines = [ln for c in cs for ln in c.text.split("\n")[1:]]
            for c in cs:
                check(c.text.split("\n")[0] == "Table 9. FOO register (FOO, offset 0x004)", f"{tag} caption missing")
                check(c.register_name == "FOO" and c.register_address == "0x004", f"{tag} register metadata")
            check(all(ln.startswith("- ") for ln in lines), f"{tag} non-list line: {lines}")
            check(not any("(reset -" in ln or "reset -)" in ln or "Value -" in ln for ln in lines),
                  f"{tag} dash cell written: {lines}")
            # group rows into fields as AC6 describes: same bit + symbol; empty bit/symbol continue the field
            groups = []
            for r in rows:
                if not groups or (r[0] and r[0] != groups[-1][0][0]) or (
                        r[1] and groups[-1][0][1] and r[1] != groups[-1][0][1]):
                    groups.append([r])
                else:
                    groups[-1].append(r)
            check(len(lines) == len(groups), f"{tag} {len(lines)} lines for {len(groups)} fields: {lines}")
            for g, ln in zip(groups, lines):
                cells = [v for r in g for v in (r[2], r[3]) if v not in DASH]
                for v in cells:
                    check(v in ln, f"{tag} cell {v!r} lost from {ln!r}")
                resets = []
                for r in g:
                    if r[4] not in DASH and r[4] not in resets:
                        resets.append(r[4])
                if resets:
                    check(f"(reset {', '.join(resets)})" in ln, f"{tag} resets {resets} not listed in order: {ln!r}")
                else:
                    check("(reset" not in ln, f"{tag} invented reset: {ln!r}")
                if g[0][0]:
                    word = "Bits" if ":" in g[0][0] else "Bit"
                    check(ln.startswith(f"- {word} {g[0][0]}"), f"{tag} bit prefix: {ln!r}")
                sym = next((r[1] for r in g if r[1] not in DASH), "")
                if sym and sym.lower() != "reserved":
                    check(f", {sym}" in ln.split(":")[0] + ":" or f", {sym} (" in ln or f", {sym}:" in ln,
                          f"{tag} symbol {sym} not in head: {ln!r}")
                else:
                    check("Reserved" in ln or "RESERVED" in ln, f"{tag} reserved line without Reserved: {ln!r}")
            pages = sorted({p for c in cs for p in range(c.page_start, c.page_end + 1)})
            check(pages == ([1, 2] if split and len(rows) > 1 else [1]), f"{tag} pages {pages}")

# ------------------------------------------------------------------ (b) unknown positions x relocation (V2-2)
UNKNOWN = {"missing": None, "empty": {}, "no-t": {"l": 1, "r": 2, "b": 3, "coord_origin": "BOTTOMLEFT"},
           "t-str": {"t": "400", "coord_origin": "BOTTOMLEFT"}, "t-bool": {"t": True, "coord_origin": "BOTTOMLEFT"},
           "no-origin": {"t": 400}, "origin-lower": {"t": 400, "coord_origin": "bottomleft"}, "list": [1, 2, 3, 4]}


def setbox(prov, v):
    if v is None:
        prov.pop("bbox", None)
    else:
        prov["bbox"] = copy.deepcopy(v)


def layout(kind=None, where=None, pages=(1, 2, 3)):
    # reading order: HDR p1, '1 Intro', item(p1 -> p2), HDR p2, BBB heading p2, '2 Next' p3, HDR p3, body p3.
    # The p2 fragment lies below BBB's heading (relocated after it); no header is inside a register block in
    # reading order (AC2), and the p3 header is read after the heading although it sits above it (edge by bbox).
    d = Doc()
    hdr = [d.text("ACME CONFIDENTIAL", 1, 790)]
    d.heading("1 Intro", 1, 650)
    parts = ["AAA_F1 first field. (R/W)", "BBB_F1 second field. (RO)"]
    text = " ".join(parts)
    prov = [{"page_no": 1, "bbox": bb(300), "charspan": [0, len(parts[0])]},
            {"page_no": 2, "bbox": bb(300), "charspan": [len(parts[0]) + 1, len(text)]}]
    item = d.text(text, 1, prov=prov)
    hdr.append(d.text("ACME CONFIDENTIAL", 2, 790))
    d.heading("Register 1.2. BBB_REG (0x0004)", 2, 650)
    d.heading("2 Next", 3, 650)
    hdr.append(d.text("ACME CONFIDENTIAL", 3, 790))
    d.text("Body on three.", 3, 400)
    if where == "cand":
        for p in pages:
            setbox(d.texts[int(hdr[p - 1].split("/")[-1])]["prov"][0], UNKNOWN[kind])
    elif where == "frag":
        setbox(d.texts[int(item.split("/")[-1])]["prov"][1], UNKNOWN[kind])
    return d


for kind in [None] + list(UNKNOWN):
    for where, pages in ((None, ()),) if kind is None else (("cand", (1, 2, 3)), ("cand", (2,)), ("frag", ())):
        for mx, tg in ((500, 300), (14, 10)):
            CASES += 1
            tag = f"[b {kind} {where} {pages} mx={mx}]"
            d = layout(kind, where, pages)
            cs = run(d, mx, tg)
            txt = "\n".join(c.text for c in cs)
            exp_hdr = 0 if kind is None else 3
            check(txt.count("ACME CONFIDENTIAL") == exp_hdr,
                  f"{tag} header kept {txt.count('ACME CONFIDENTIAL')}, expected {exp_hdr}")
            check(txt.count("BBB_F1") == 1 and txt.count("AAA_F1") == 1, f"{tag} fragment text not exactly once")
            a = {(c.register_name, c.page_start, c.page_end) for c in cs if "AAA_F1" in c.text}
            b = {(c.register_name, c.page_start, c.page_end) for c in cs if "BBB_F1" in c.text}
            check({r for r, _, _ in a} == {None}, f"{tag} AAA_F1 owner {a}")
            exp_b = None if where == "frag" else "BBB_REG"             # unknown fragment position: never moved
            check({r for r, _, _ in b} == {exp_b}, f"{tag} BBB_F1 owner {b}, expected {exp_b}")
            check(all(lo <= 2 <= hi for _, lo, hi in b), f"{tag} BBB_F1 does not cite page 2: {b}")
            if mx == 500:
                _, stats = via_file(d, mx, tg)
                check(stats["dropped_running_headers"] == (3 - exp_hdr),
                      f"{tag} stats dropped {stats['dropped_running_headers']}, expected {3 - exp_hdr}")

# ------------------------------------------------------------------ (c) charspans as real Docling writes them (V2-3)
PARTS3 = ["FLD_A café µΩ one.", "FLD_B 漢字 two.", "FLD_C ñ three."]


def charspan_doc(parts, gaps, marker="", first_start=0, pages=None):
    """One multi-page text item: orig = marker + parts joined by gaps; text = orig minus marker; spans index orig."""
    pages = pages or list(range(1, len(parts) + 1))
    d = Doc()
    for p in range(1, max(3, max(pages)) + 1):                     # running header at the top of >= 3 pages
        d.text("ACME UM", p, 790)
    d.heading("Register 1.1. AAA_REG (0x0000)", pages[0], 700)
    body = parts[0]
    for g, part in zip(gaps, parts[1:]):
        body += g + part
    orig = marker + body
    s, prov = len(marker), []
    for i, (part, page) in enumerate(zip(parts, pages)):
        start = first_start if i == 0 and first_start is not None else s
        prov.append({"page_no": page, "bbox": bb(300), "charspan": [start, s + len(part)]})
        s += len(part) + (len(gaps[i]) if i < len(gaps) else 0)
    d.text(body, pages[0], prov=prov, orig=orig, label="list_item" if marker else "text")
    for p in sorted(set(pages))[1:]:
        d.heading(f"Register 1.{p}. R{p}_REG (0x00{p}0)", p, 700)
    return d


VALID = []
for gap in (" ", "\n", "\t", " ", "   ", ""):
    for marker, first in (("", 0), ("· ", 0), ("· ", 2), ("12. ", 0)):
        for n in (2, 3):
            VALID.append((gap, marker, first, n))
for gap, marker, first, n in VALID:
    CASES += 1
    tag = f"[c valid gap={gap!r} marker={marker!r} first={first} pages={n}]"
    parts = PARTS3[:n]
    d = charspan_doc(parts, [gap] * (n - 1), marker, first)
    try:
        cs = run(d)
    except chunk.ChunkError as exc:
        check(False, f"{tag} valid charspans raised ChunkError: {exc}")
        continue
    txt = "\n".join(c.text for c in cs)
    check("ACME UM" not in txt, f"{tag} running header kept")
    for i, part in enumerate(parts, start=1):
        fld = part.split()[0]
        owners = [c for c in cs if fld in c.text]
        exp_reg = "AAA_REG" if i == 1 else f"R{i}_REG"
        check(len(owners) == 1 and owners[0].register_name == exp_reg and owners[0].page_end >= i >= owners[0].page_start,
              f"{tag} {fld} owners {[(c.register_name, c.page_start, c.page_end) for c in owners]}, expected {exp_reg} p{i}")
        for w in part.split():
            if gap != "":                                         # touching parts glue the last/first word
                check(txt.count(w) == 1, f"{tag} word {w!r} appears {txt.count(w)} times")


INVALID = {
    "non-ws-gap": dict(parts=PARTS3[:2], gaps=["x"]),
    "trailing-uncovered": dict(parts=PARTS3[:2], gaps=[" "], extra="trail"),
    "leading-uncovered": dict(parts=PARTS3[:2], gaps=[" "], first_start=None, extra="lead"),
    "end-past-orig": dict(parts=PARTS3[:2], gaps=[" "], extra="past"),
    "overlap": dict(parts=PARTS3[:2], gaps=[" "], extra="overlap"),
}
for name, spec in INVALID.items():
    CASES += 1
    tag = f"[c invalid {name}]"
    d = charspan_doc(spec["parts"], spec["gaps"], first_start=spec.get("first_start", 0), pages=spec.get("pages"))
    item = next(t for t in d.texts if len(t["prov"]) > 1)
    ex = spec.get("extra")
    if ex == "trail":
        item["orig"] += " TAIL"
        item["text"] += " TAIL"
    elif ex == "lead":
        item["prov"][0]["charspan"][0] = 2                          # 'FL' of FLD_A uncovered (no marker)
    elif ex == "overlap":
        item["prov"][1]["charspan"][0] -= 4                         # last 3 chars of part 1 on both pages
    elif ex == "past":
        item["prov"][-1]["charspan"][1] = len(item["orig"]) + 1
    try:
        run(d)
        check(False, f"{tag} did not raise ChunkError")
    except chunk.ChunkError:
        pass
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "acme-um__p1-3.json"
        p.write_text(json.dumps(d.wrapper()), encoding="utf-8")
        out = Path(tmp) / "out"
        try:
            chunk.chunk_file(p, out_dir=out, count_tokens=words)
            check(False, f"{tag} chunk_file did not raise")
        except chunk.ChunkError:
            pass
        check(not out.exists() or not any(out.iterdir()), f"{tag} chunk_file left output")

if FAILS:
    for f in FAILS[:25]:
        print("DEFECT:", f)
    print(f"{len(FAILS)} failure(s) over {CASES} cases")
    sys.exit(1)
print(f"OK: {CASES} cases: register-table odd inputs keep every cell on one line per field; unknown positions never "
      f"an edge and never moved; real-Docling charspan shapes split once per page, invalid shapes raise")
