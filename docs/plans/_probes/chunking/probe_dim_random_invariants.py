"""Probe (registers, L2/L4): 150 seeded random synthetic SVDs mixing every handled shape (device/peripheral/cluster
defaults, derived peripherals, register dim with no/range/list dimIndex and `[%s]`/`%s` names, clusters with dim and
dim registers inside, field dim, enums with dec/hex/#-binary values, registers without fields, alternateGroup).
For each: registers.json counts and (peripheral, offset, field, bit) keys equal an independent expansion; per-field
reset equals an independent computation; two builds are identical. Exit 0 = correct, 1 = defect."""
import json
import random
import re
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
try:
    from ingest import registers, svd
except Exception as exc:  # noqa: BLE001
    print(f"DEFECT: cannot import: {type(exc).__name__}: {exc}")
    sys.exit(1)


def lit(rng, v):
    return rng.choice([hex(v), str(v)] + ([f"#{v:b}"] if v < 64 else []))


def dim_xml(rng, n, inc, indent):
    form = rng.choice(["none", "range", "list"])
    out = f"{indent}<dim>{n}</dim><dimIncrement>{hex(inc)}</dimIncrement>"
    if form == "range":
        s = rng.randint(0, 5)
        out += f"<dimIndex>{s}-{s + n - 1}</dimIndex>"
    elif form == "list":
        out += "<dimIndex>" + ",".join(str(x) for x in sorted(rng.sample(range(1, 40), n))) + "</dimIndex>"
    return out


def gen_fields(rng):
    if rng.random() < 0.15:
        return ""
    out, bit = [], 0
    while bit < 28 and rng.random() < 0.85:
        w = rng.randint(1, 4)
        head, nd = "", 1
        if rng.random() < 0.2 and bit + 4 * w <= 32:
            nd = rng.randint(2, 4)
            head = dim_xml(rng, nd, w, "")
            name = f"F{bit}_%s"
        else:
            name = f"F{bit}"
        if bit + nd * w > 32:
            break
        ens = ""
        if rng.random() < 0.3:
            vals = rng.sample(range(0, 1 << w), min(3, 1 << w))
            ens = "<enumeratedValues>" + "".join(
                f"<enumeratedValue><name>E{v}</name><description>e</description><value>{lit(rng, v)}</value>"
                "</enumeratedValue>" for v in vals) + "</enumeratedValues>"
        out.append(f"<field>{head}<name>{name}</name><description>f µ</description><bitOffset>{bit}</bitOffset>"
                   f"<bitWidth>{w}</bitWidth><access>read-write</access>{ens}</field>")
        bit += nd * w
    return "<fields>" + "".join(out) + "</fields>"


def gen_reg(rng, name, off):
    head, nm = "", name
    if rng.random() < 0.3:
        n = rng.randint(2, 4)
        head = dim_xml(rng, n, 4, "")
        nm = name + rng.choice(["[%s]", "%s", "_%s"])
    own = ""
    if rng.random() < 0.5:
        own += f"<resetValue>{lit(rng, rng.randrange(1 << 32))}</resetValue>"
    if rng.random() < 0.3:
        own += f"<resetMask>{lit(rng, rng.randrange(1 << 32))}</resetMask>"
    alt = "<alternateGroup>ALT</alternateGroup>" if rng.random() < 0.1 else ""
    return (f"<register>{head}<name>{nm}</name><description>r</description>{alt}<addressOffset>{lit(rng, off)}"
            f"</addressOffset><size>0x20</size>{own}{gen_fields(rng)}</register>")


def gen_device(rng):
    ps = []
    for pi in range(rng.randint(1, 3)):
        items, off = [], 0
        for ri in range(rng.randint(1, 5)):
            if rng.random() < 0.2:
                n = rng.randint(2, 3)
                inner = "".join(gen_reg(rng, f"C{ri}R{k}", 0x20 * k) for k in range(rng.randint(1, 2)))
                items.append(f"<cluster>{dim_xml(rng, n, 0x100, '')}<name>CL{ri}[%s]</name><description>c</description>"
                             f"<addressOffset>{hex(off)}</addressOffset>{inner}</cluster>")
            else:
                items.append(gen_reg(rng, f"R{ri}", off))
            off += 0x1000
        ps.append(f"<peripheral><name>P{pi}</name><description>p</description><groupName>G{pi}</groupName>"
                  f"<baseAddress>{hex(0x40000000 + pi * 0x100000)}</baseAddress><registers>{''.join(items)}</registers>"
                  "</peripheral>")
        if rng.random() < 0.5:
            ps.append(f'<peripheral derivedFrom="P{pi}"><name>P{pi}D</name><description>d</description>'
                      f"<baseAddress>{hex(0x50000000 + pi * 0x100000)}</baseAddress></peripheral>")
    return ('<?xml version="1.0" encoding="UTF-8"?><device schemaVersion="1.1"><vendor>ACME</vendor><name>RND</name>'
            "<version>1</version><description>d</description><addressUnitBits>8</addressUnitBits><width>32</width>"
            "<resetValue>0x0</resetValue><resetMask>0xFFFFFFFF</resetMask><peripherals>" + "".join(ps) +
            "</peripherals></device>")


def num(t):
    t = t.strip()
    return int(t, 16) if t.lower().startswith("0x") else int(t[1:], 2) if t.startswith("#") else int(t)


def expand(e):
    if e.find("dim") is None:
        return [(e.findtext("name"), 0)]
    n, inc, di, name = num(e.findtext("dim")), num(e.findtext("dimIncrement")), e.findtext("dimIndex"), e.findtext("name")
    if di is None:
        idx = [str(i) for i in range(n)]
    elif "-" in di:
        a, b = di.split("-")
        idx = [str(i) for i in range(int(a), int(b) + 1)]
    else:
        idx = di.split(",")
    return [(name.replace("[%s]", i) if "[%s]" in name else name.replace("%s", i), k * inc) for k, i in enumerate(idx)]


def independent(xml):
    root = ET.fromstring(xml)
    keys, resets, regs_n = Counter(), Counter(), 0
    for p in root.find("peripherals"):
        rb = p.find("registers")
        if rb is None:
            continue

        def walk(node, base):
            nonlocal regs_n
            for ch in node:
                if ch.tag == "cluster":
                    for _, st in expand(ch):
                        walk(ch, base + num(ch.findtext("addressOffset")) + st)
                elif ch.tag == "register":
                    rv = num(ch.findtext("resetValue") or "0")
                    rm = num(ch.findtext("resetMask") or "0xFFFFFFFF")
                    for _, st in expand(ch):
                        off = base + num(ch.findtext("addressOffset")) + st
                        regs_n += 1
                        fs = ch.find("fields")
                        for f in (list(fs) if fs is not None else []):
                            w = num(f.findtext("bitWidth"))
                            for fname, fst in expand(f):
                                bo = num(f.findtext("bitOffset")) + fst
                                m = ((1 << w) - 1) << bo
                                keys[(p.findtext("name"), off, fname, bo, w,
                                      len(f.findall("enumeratedValues/enumeratedValue")))] += 1
                                if rm & m == m:
                                    resets[(p.findtext("name"), off, fname, (rv >> bo) & ((1 << w) - 1))] += 1
        walk(rb, 0)
    return regs_n, keys, resets


def iv(v):
    return v if type(v) is int else int(v, 16)


rng = random.Random(1215)
tmp = Path(tempfile.mkdtemp())
for case in range(150):
    xml = gen_device(rng)
    path = tmp / f"d{case}.svd"
    path.write_text(xml, encoding="utf-8")
    try:
        dev = svd.load_svd(path)
        a = registers.build_registers(dev, source={"id": "x", "sha256": "0" * 64})
        b = registers.build_registers(svd.load_svd(path), source={"id": "x", "sha256": "0" * 64})
    except Exception as exc:  # noqa: BLE001
        print(f"DEFECT: case {case} raised {type(exc).__name__}: {str(exc)[:100]}")
        sys.exit(1)
    if json.dumps(a) != json.dumps(b):
        print(f"DEFECT: case {case} not deterministic")
        sys.exit(1)
    regs_n, want, want_reset = independent(xml)
    got, got_reset, n = Counter(), Counter(), 0
    for p in a["peripherals"]:
        for r in p["registers"]:
            n += 1
            for f in r["fields"]:
                got[(p["name"], iv(r["offset"]), f["name"], f["bit_offset"], f["bit_width"], len(f.get("enums") or []))] += 1
                if f["reset"] is not None:
                    got_reset[(p["name"], iv(r["offset"]), f["name"], f["reset"])] += 1
    if n != regs_n or got != want:
        print(f"DEFECT: case {case}: registers {n} vs {regs_n}; field keys missing {list((want - got))[:2]} "
              f"extra {list((got - want))[:2]}")
        sys.exit(1)
    if not (want_reset <= got_reset):
        print(f"DEFECT: case {case}: per-field reset wrong, e.g. {list((want_reset - got_reset))[:2]}")
        sys.exit(1)
print("OK: 150 random SVDs: counts, keys, per-field resets and determinism all hold")
sys.exit(0)
