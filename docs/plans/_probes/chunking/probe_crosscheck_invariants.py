"""Probe (registers, L3/ordering): for 300 seeded random subsets, permutations and duplications of synthetic ESP-style
and NXP-style chunks (matching, mismatching, unknown, ambiguous, text) against a synthetic device: inputs are never
mutated; the SVD-side statuses add up to all SVD registers; statuses, counts and citation sets do not depend on chunk
order; an ambiguous chunk never cites any candidate; only match/mismatch registers carry citations.
Exit 0 = correct, 1 = defect."""
import copy
import json
import random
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


def f(name, bo, bw, acc="read-write"):
    return (f"<field><name>{name}</name><description>f</description><bitOffset>{bo}</bitOffset>"
            f"<bitWidth>{bw}</bitWidth><access>{acc}</access></field>")


def r(name, off, fields, reset="0x1C"):
    return (f"<register><name>{name}</name><description>r</description><addressOffset>{off}</addressOffset>"
            f"<size>0x20</size><resetValue>{reset}</resetValue><fields>{fields}</fields></register>")


def p(name, base, group, regs="", derived=None):
    d = f' derivedFrom="{derived}"' if derived else ""
    g = f"<groupName>{group}</groupName>" if group else ""
    body = f"<registers>{regs}</registers>" if regs else ""
    return f"<peripheral{d}><name>{name}</name><description>p</description>{g}<baseAddress>{base}</baseAddress>{body}</peripheral>"


CTRL = f("ENA", 0, 1) + f("MODE", 2, 2) + f("STOPB", 4, 2)
XML = ('<?xml version="1.0" encoding="UTF-8"?><device schemaVersion="1.1"><vendor>ACME</vendor><name>A</name>'
       "<version>1</version><description>d</description><addressUnitBits>8</addressUnitBits><width>32</width>"
       "<resetValue>0x0</resetValue><resetMask>0xFFFFFFFF</resetMask><peripherals>"
       + p("FOO0", "0x60000000", "FOO", r("CTRL", "0x0", CTRL) + r("STAT", "0x4", f("BUSY", 0, 1, "read-only"))
           + r("INT_CLR", "0x10", f("A_INT_CLR", 0, 1, "write-only")))
       + p("FOO1", "0x60010000", None, derived="FOO0")
       + p("QUX0", "0x40000000", "QUX", r("CFG", "0", f("ENA", 0, 1), "0"))
       + p("QUX1", "0x40001000", "QUX", r("CFG", "0", f("ENA", 0, 1), "0"))
       + p("BAR0", "0x61000000", "BAR", r("FOO_CTRL", "0x0", f("ENA", 0, 1)))
       + p("BAR_FOO0", "0x62000000", "BAR_FOO", r("CTRL", "0x0", f("ENA", 0, 1)))
       + "</peripherals></device>")


def ch(cid, **kw):
    base = {"chunk_id": cid, "doc_id": "d", "vendor": "v", "part": "X", "doc_type": "reference_manual", "revision": "1",
            "page_start": int(cid[1:]) % 50 + 1, "page_end": int(cid[1:]) % 50 + 2, "section_path": ["1 Regs"],
            "chunk_type": "register", "text": "", "embed_text": "", "n_tokens": 1, "oversize": False, "table_id": None,
            "register_name": None, "register_address": None, "source_sha256": "0" * 64, "parser_version": "p"}
    base.update(kw)
    return base


ESP = [lambda i: ch(f"c{i}", register_name="FOO_CTRL_REG", register_address="0x0000",
                    text="Register 1. FOO_CTRL_REG (0x0000)\n- FOO_ENA (R/W): a.\n- FOO_MODE (R/W): b."),
       lambda i: ch(f"c{i}", register_name="FOO_CTRL_REG", register_address="0x0000",
                    text="Register 1. FOO_CTRL_REG (0x0000)\n- FOO_STOPB (R/W): c."),
       lambda i: ch(f"c{i}", register_name="FOO_STAT_REG", register_address="0x0004",
                    text="Register 2. FOO_STAT_REG (0x0004)\n- FOO_BUSY (R/W): wrong access."),
       lambda i: ch(f"c{i}", register_name="FOO_INT_CLR_REG", register_address="0x0010",
                    text="Register 3. FOO_INT_CLR_REG (0x0010)\n- FOO_A_INT_CLR (WO): a."),
       lambda i: ch(f"c{i}", register_name="FOO_GHOST_REG", register_address="0x0040",
                    text="Register 4. FOO_GHOST_REG (0x0040)\n- FOO_X (R/W): x."),
       lambda i: ch(f"c{i}", register_name="BAR_FOO_CTRL_REG", register_address="0x0000",
                    text="Register 5. BAR_FOO_CTRL_REG (0x0000)\n- BAR_FOO_ENA (R/W): x."),
       lambda i: ch(f"c{i}", chunk_type="text", text="FOO_CTRL_REG is set first.")]
NXP = [lambda i: ch(f"c{i}", chunk_type="table", register_name="CFG", register_address="0x000",
                    section_path=["12.6 Register description", "12.6.1 QUX configuration register"],
                    text="Table 1. QUX configuration register (CFG, offset 0x000)\n- Bit 0, ENA (reset 0): e."),
       lambda i: ch(f"c{i}", chunk_type="table", register_name="CTRL", register_address="0x000",
                    section_path=["12.6 Register description", "12.6.2 FOO control register"],
                    text="Table 2. FOO control register (CTRL, offset 0x000)\n- Bit 0, ENA (reset 0): e.\n"
                         "- Bits 3:2, MODE (reset 3): m.\n- Bits 5:4, STOPB (reset 1): s.\n- Bits 31:6: Reserved."),
       lambda i: ch(f"c{i}", chunk_type="table", register_name="STAT", register_address="0x004",
                    section_path=["12.6 Register description", "12.6.3 FOO status register"],
                    text="Table 3. FOO status register (STAT, offset 0x004)\n- Bit 0, BUSY (reset 1): b."),
       lambda i: ch(f"c{i}", chunk_type="table", text="Table 4. Pins\n- Pin: X.")]

tmp = Path(tempfile.mkdtemp())
(tmp / "a.svd").write_text(XML, encoding="utf-8")
regs = registers.build_registers(svd.load_svd(tmp / "a.svd"), source={"id": "x", "sha256": "0" * 64})
n_svd = sum(len(pp["registers"]) for pp in regs["peripherals"])
rng = random.Random(42)


def view(out, rep):
    st = {(e["peripheral"], e["register"]): e["status"] for e in rep["registers"]}
    cites = {}
    for pp in out["peripherals"]:
        for rr in pp["registers"]:
            cites[(pp["name"], rr["name"])] = sorted(json.dumps(c, sort_keys=True) for c in rr.get("citations") or [])
    return st, cites, rep["counts"]


for case in range(300):
    part, makers = rng.choice([("ESP32-S3", ESP), ("LPC55S69", NXP)])
    chunks = [rng.choice(makers)(i) for i in range(rng.randint(0, 8))]
    regs0, chunks0 = copy.deepcopy(regs), copy.deepcopy(chunks)
    try:
        out, rep = registers.crosscheck(regs, chunks, part=part)
        perm = chunks[:]
        rng.shuffle(perm)
        out2, rep2 = registers.crosscheck(regs, perm, part=part)
    except Exception as exc:  # noqa: BLE001
        print(f"DEFECT: case {case} raised {type(exc).__name__}: {str(exc)[:100]}")
        sys.exit(1)
    if regs != regs0 or chunks != chunks0:
        print(f"DEFECT: case {case}: inputs mutated")
        sys.exit(1)
    st, cites, counts = view(out, rep)
    if view(out2, rep2) != (st, cites, counts):
        print(f"DEFECT: case {case}: result depends on chunk order")
        sys.exit(1)
    if len(st) != n_svd or counts["match"] + counts["mismatch"] + counts["svd_only"] != n_svd:
        print(f"DEFECT: case {case}: SVD statuses do not add up ({counts}, {n_svd} registers)")
        sys.exit(1)
    for k, s in st.items():
        if (s in ("match", "mismatch")) != bool(cites[k]):
            print(f"DEFECT: case {case}: {k} status {s} with {len(cites[k])} citations")
            sys.exit(1)
    for k in (("QUX0", "CFG"), ("QUX1", "CFG"), ("BAR0", "FOO_CTRL"), ("BAR_FOO0", "CTRL")):
        if cites.get(k):
            print(f"DEFECT: case {case}: ambiguous candidate {k} was cited")
            sys.exit(1)
print("OK: 300 random chunk sets: no mutation, order-independent, statuses add up, ambiguous never cited")
sys.exit(0)
