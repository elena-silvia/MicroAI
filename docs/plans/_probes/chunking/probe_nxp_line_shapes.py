"""Probe (registers, verify 3 A32, R1-1 line grammar, AC3/L3): NXP field-line shapes as ingest/chunk.py writes them
('- Bit(s) <b>, <SYM> (reset <r1>, <r2>): <description>'; reserved '- Bit(s) <b> (reset <r>): Reserved.').
- Descriptions with parentheses, '(reset …)' text or ':' never change the reset that is read.
- Reset cells with one nesting level, several groups or several resets stay recognized ("not compared").
- Reserved lines never become fields.
- Shapes outside the grammar (two nesting levels, an unbalanced parenthesis) are never silent: the field is either
  recognized with its reset "not compared", or listed as missing with the line as unparsed (today: the latter). A
  second field on the same line is listed as missing. Never a raise; 20,000-char lines stay linear.
- Every line the pre-fix pattern accepted with no '(' in the reset cell parses to the same groups (seeded random).
Exit 0 = correct, 1 = defect."""
import random
import re
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
try:
    from ingest import registers, svd
except Exception as exc:  # noqa: BLE001
    print(f"DEFECT: cannot import: {type(exc).__name__}: {exc}")
    sys.exit(1)

F = lambda n, o, w: f"<field><name>{n}</name><bitOffset>{o}</bitOffset><bitWidth>{w}</bitWidth></field>"
XML = ("<device><vendor>A</vendor><name>A</name><version>1</version><size>32</size><peripherals>"
       "<peripheral><name>FOO0</name><groupName>FOO</groupName><baseAddress>0x40086000</baseAddress><registers>"
       "<register><name>CTRL</name><addressOffset>0x0</addressOffset><resetValue>0x0000000D</resetValue><fields>"
       f"{F('EN', 0, 1)}{F('MODE', 2, 2)}</fields></register></registers></peripheral></peripherals></device>")
OK_MODE = "- Bits 3:2, MODE (reset 3): Mode."
# name: (lines, want status, want differences (item, field), want not_compared fields, want unparsed count)
CASES = {
    "plain": (["- Bit 0, EN (reset 1): Enable.", OK_MODE], "match", [], [], 0),
    "desc_parens": (["- Bit 0, EN (reset 1): Enable (see Table 5). Value 0: off (default). Value 1: on (R/W).",
                     OK_MODE], "match", [], [], 0),
    "desc_reset_text_no_cell": (["- Bit 0, EN: Enable (reset 0) when idle.", OK_MODE], "match", [], [], 0),
    "desc_colons_parens_after_cell": (["- Bit 0, EN (reset 0): a (b): c (d).", OK_MODE], "mismatch",
                                      [("reset", "EN")], [], 0),
    "cell_nested_once": (["- Bit 0, EN (reset 1 (R/W)): Enable (x).", OK_MODE], "match", [], ["EN"], 0),
    "cell_two_groups": (["- Bit 0, EN (reset 1 (a) (b)): Enable.", OK_MODE], "match", [], ["EN"], 0),
    "cell_multi_resets": (["- Bit 0, EN (reset 0, 1): Enable.", OK_MODE], "match", [], ["EN"], 0),
    "cell_colon": (["- Bit 0, EN (reset 1: see): Enable.", OK_MODE], "match", [], ["EN"], 0),
    "reserved_plain": (["- Bit 0, EN (reset 1): Enable.", OK_MODE, "- Bits 31:4 (reset 0): Reserved."],
                       "match", [], [], 0),
    "reserved_no_cell": (["- Bit 0, EN (reset 1): Enable.", OK_MODE, "- Bit 1: Reserved. Value 0: x."],
                         "match", [], [], 0),
    "loud_two_levels": (["- Bit 0, EN (reset 1 ((a))): Enable.", OK_MODE], "mismatch",
                        [("field_missing_in_pdf", "EN")], [], 1),
    "loud_unbalanced_open": (["- Bit 0, EN (reset 1 (see): Enable.", OK_MODE], "mismatch",
                             [("field_missing_in_pdf", "EN")], [], 1),
    "loud_two_fields_one_line": (["- Bit 0, EN (reset 1): Enable. - Bits 3:2, MODE (reset 3): Mode."], "mismatch",
                                 [("field_missing_in_pdf", "MODE")], [], 0),
    "long_nested": (["- Bit 0, EN (reset 1" + " (a)" * 5000 + "): Enable.", OK_MODE], "match", [], ["EN"], 0),
    "long_unbalanced": (["- Bit 0, EN (reset 1" + " (a" * 5000 + ": Enable.", OK_MODE], "mismatch",
                        [("field_missing_in_pdf", "EN")], [], 1),
}


def chunk(lines: list) -> dict:
    return {"chunk_id": "um-1", "doc_id": "um", "vendor": "nxp", "part": "LPC55S69", "doc_type": "reference_manual",
            "revision": "r1", "page_start": 640, "page_end": 640,
            "section_path": ["12.6 Register description", "12.6.1 FOO control register"], "chunk_type": "table",
            "text": "Table 1. CTRL (0x000)\n" + "\n".join(lines), "embed_text": "", "n_tokens": 1, "oversize": False,
            "table_id": "t1", "register_name": "CTRL", "register_address": "0x000", "source_sha256": "0" * 64,
            "parser_version": "x"}


bad = []
p = Path(tempfile.mkdtemp()) / "a.svd"
p.write_text(XML, encoding="utf-8")
regs = registers.build_registers(svd.load_svd(p), source={"id": "a", "sha256": "0" * 64})
for name, (lines, status, diffs, skipped, n_unparsed) in CASES.items():
    t0 = time.perf_counter()
    try:
        _, rep = registers.crosscheck(regs, [chunk(lines)], part="LPC55S69")
    except Exception as exc:  # noqa: BLE001
        bad.append((name, "raised", type(exc).__name__))
        continue
    e = rep["registers"][0]
    got = (e["status"], sorted((d["item"], d.get("field")) for d in e["differences"]),
           sorted(x["field"] for x in e["not_compared"]), len(e["unparsed"]))
    alt = ("match", [], ["EN"], 0) if name.startswith(("loud_two_levels", "loud_unbalanced", "long_unbalanced")) else None
    if got != (status, sorted(diffs), sorted(skipped), n_unparsed) and got != alt:
        bad.append((name, got))
    if time.perf_counter() - t0 > 1.0:
        bad.append((name, "slow"))

OLD = re.compile(r"- Bits? (\d+)(?::(\d+))?, ([A-Za-z_][A-Za-z0-9_]*)(?: \(reset ([^)]*)\))?:")
NEW = registers._NXP_FIELD_RE
rng = random.Random(1217)
heads = ["- Bit 0, EN", "- Bits 3:2, MODE", "- Bit 7, X1", "- Bits 31:0, DATA_2", "- Bits 2:3, M", "- Bit 0,EN"]
cells = ["0", "0x1F", "01", "0, 1", "NA", "", "-", "1 R/W)", "1: x", " 1 "]
descs = ["", " Enable.", " Enable (see Table 5).", " a (b): c (d).", " (reset 1) x.", " Value 0: off (default).", ")",
         ": x", " ((", " (reset 0 (R/W)): y."]
checked = 0
for _ in range(3000):
    line = rng.choice(heads)
    if rng.random() < 0.7:
        line += " (reset " + rng.choice(cells) + ")"
    line += rng.choice([":", ":", ": ", "", " "]) + rng.choice(descs)
    m_old = OLD.match(line)
    if m_old and (m_old.group(4) is None or "(" not in m_old.group(4)):
        checked += 1
        m_new = NEW.match(line)
        if not m_new or m_new.groups() != m_old.groups():
            bad.append(("old-vs-new", line, m_old.groups(), m_new and m_new.groups()))
if checked < 1000:
    bad.append(("too few random lines checked", checked))
if bad:
    print(f"DEFECT: NXP field-line shapes: {bad[:4]}")
    sys.exit(1)
print(f"OK: NXP field-line shapes: {len(CASES)} shapes as specified; {checked} random pre-fix lines parse the same")
