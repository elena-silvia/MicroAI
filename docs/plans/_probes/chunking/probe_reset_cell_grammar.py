"""Probe (registers, verify 3 A31, R1-1, AC3/L3): NXP PDF per-field reset cells through crosscheck. An edge table plus
600 seeded random cells are compared with an independent oracle: `0x`/`0X` + hex digits -> hex; ASCII digits only
(leading zeros allowed) -> decimal; anything else -> "not compared". The run never raises, the field is never reported
missing, and a mismatch names the field. Exit 0 = correct, 1 = defect."""
import random
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
try:
    from ingest import registers, svd
except Exception as exc:  # noqa: BLE001
    print(f"DEFECT: cannot import: {type(exc).__name__}: {exc}")
    sys.exit(1)


def oracle(cell: str):
    t = cell.strip()
    if len(t) > 2 and t[0] == "0" and t[1] in "xX" and all(ch in "0123456789abcdefABCDEF" for ch in t[2:]):
        return int(t[2:], 16)
    if t and all(ch in "0123456789" for ch in t):
        return int(t, 10)
    return None


XML = ("<device><vendor>A</vendor><name>A</name><version>1</version><size>32</size><peripherals>"
       "<peripheral><name>FOO0</name><groupName>FOO</groupName><baseAddress>0x40086000</baseAddress><registers>"
       "<register><name>CTRL</name><addressOffset>0x0</addressOffset><resetValue>{rv}</resetValue><fields>"
       "<field><name>VAL</name><bitOffset>0</bitOffset><bitWidth>8</bitWidth></field></fields></register>"
       "</registers></peripheral></peripherals></device>")


def chunk(cell: str) -> dict:
    return {"chunk_id": "um-1", "doc_id": "um", "vendor": "nxp", "part": "LPC55S69", "doc_type": "reference_manual",
            "revision": "r1", "page_start": 640, "page_end": 640,
            "section_path": ["12.6 Register description", "12.6.1 FOO control register"], "chunk_type": "table",
            "text": f"Table 1. CTRL (0x000)\n- Bits 7:0, VAL (reset {cell}): Value.\n- Bits 31:8: Reserved.",
            "embed_text": "", "n_tokens": 1, "oversize": False, "table_id": "t1", "register_name": "CTRL",
            "register_address": "0x000", "source_sha256": "0" * 64, "parser_version": "x"}


EDGE = ["0", "1", "01", "007", "010", "10", "255", "0x1F", "0X1F", "0x1f", "0xFF", "0x0000001F", "0x", "0X", "x1F",
        "0x1G", "0b1", "#01", "1b", "1h", "0h1", "1_0", "0x1_F", "-1", "+1", "1.0", "1e3", " 7 ", "\t3\t", "\u00a05\u00a0",
        "\uff11", "\u0663", "1 0", "1, 0", "0, 1", "NA", "n/a", "-", "", "x", "1 (R/W)", "(1)", "0 (see text)",
        "0" * 60 + "1", "0x" + "0" * 60 + "A", "undefined", "0xA5 (RO)"]
rng = random.Random(20261217)
ALPHA = "0123456789xXabfABFgG _-()#,.R/W"
cells = EDGE + ["".join(rng.choice(ALPHA) for _ in range(rng.randint(0, 6))) for _ in range(600)]
bad, n = [], 0
tmp = Path(tempfile.mkdtemp())
built = {}
for cell in cells:
    if re.search(r"[()]", cell) and not re.fullmatch(r"[^()]*(\([^()]*\)[^()]*)*", cell):
        continue                              # unbalanced/2-level parentheses: line-grammar limit, see the shapes probe
    want = oracle(cell)
    for svd_reset in ({want & 0xFF, (want + 1) & 0xFF} if want is not None else {0x5A}):
        if svd_reset not in built:
            p = tmp / f"r{svd_reset}.svd"
            p.write_text(XML.format(rv=hex(svd_reset)), encoding="utf-8")
            built[svd_reset] = registers.build_registers(svd.load_svd(p), source={"id": "a", "sha256": "0" * 64})
        n += 1
        try:
            _, rep = registers.crosscheck(built[svd_reset], [chunk(cell)], part="LPC55S69")
        except Exception as exc:  # noqa: BLE001
            bad.append((cell, "raised", type(exc).__name__))
            continue
        e = rep["registers"][0]
        other = [d for d in e["differences"] if d.get("item") != "reset"]
        resets = [d for d in e["differences"] if d.get("item") == "reset"]
        skipped = [x for x in e["not_compared"] if x.get("what") == "reset" and x.get("field") == "VAL"]
        if other:
            bad.append((cell, "other differences", other))
        elif want is None:
            if resets or len(skipped) != 1 or e["status"] != "match":
                bad.append((cell, "want not_compared", e["status"], resets, skipped))
        elif want == svd_reset:
            if resets or skipped or e["status"] != "match":
                bad.append((cell, "want match", svd_reset, e["status"], resets, skipped))
        elif skipped or e["status"] != "mismatch" or [d["field"] for d in resets] != ["VAL"]:
            bad.append((cell, "want mismatch", svd_reset, e["status"], resets, skipped))
if bad:
    print(f"DEFECT: reset-cell grammar: {len(bad)} of {n} cases wrong, e.g. {bad[:4]}")
    sys.exit(1)
print(f"OK: reset-cell grammar: {n} cases agree with the explicit-base oracle; never raised")
