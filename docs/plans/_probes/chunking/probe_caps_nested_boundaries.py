"""Probe (registers, verify attempt 2, V1-2/CR-2 fix): dim and register caps hold across nesting, before expansion.
One over the 1,000,000-register device cap via 3-level nested clusters or split over two peripherals; dim 65537 on a
cluster or a nested inner cluster; field dim exactly filling the register and one over; field dim 65537 with
dimIncrement 0; register size 64 with a field at bit 63 and size 65. Every refusal is SvdError and fast (counted, not
built); every boundary that fits loads with the expected count. Exit 0 = correct, 1 = defect."""
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
try:
    from ingest import svd
except Exception as exc:  # noqa: BLE001
    print(f"DEFECT: cannot import ingest.svd: {type(exc).__name__}: {exc}")
    sys.exit(1)


def dev(periphs, size=32):
    return (f"<device><name>D</name><version>1</version><size>{size}</size><peripherals>{periphs}</peripherals>"
            "</device>")


def per(name, regs):
    return f"<peripheral><name>{name}</name><baseAddress>0</baseAddress><registers>{regs}</registers></peripheral>"


def reg(dim=None, name="R", fields=""):
    arr = f"<dim>{dim}</dim><dimIncrement>4</dimIncrement>" if dim else ""
    return (f"<register><name>{name}{'%s' if dim else ''}</name><addressOffset>0</addressOffset>{arr}"
            f"{'<fields>' + fields + '</fields>' if fields else ''}</register>")


def cl(inner, dim, name="C"):
    return (f"<cluster><name>{name}%s</name><addressOffset>0</addressOffset><dim>{dim}</dim>"
            f"<dimIncrement>0x10000</dimIncrement>{inner}</cluster>")


def fld(dim, inc, offset=0):
    return (f"<field><name>F%s</name><bitOffset>{offset}</bitOffset><bitWidth>1</bitWidth><dim>{dim}</dim>"
            f"<dimIncrement>{inc}</dimIncrement></field>")


CASES = [
    ("nested 100^3 + 1 plain register", dev(per("P", cl(cl(reg(100), 100, "B"), 100) + reg(name="X"))), None),
    ("500000 + 500001 over two peripherals",
     dev(per("P", cl(reg(500), 1000)) + per("Q", cl(reg(500), 1000) + reg(name="X"))), None),
    ("cluster dim 65537", dev(per("P", cl(reg(), 65537))), None),
    ("inner cluster dim 65537 under dim 1", dev(per("P", cl(cl(reg(), 65537, "B"), 1))), None),
    ("field dim 33 x 1 bit in 32 bits", dev(per("P", reg(fields=fld(33, 1)))), None),
    ("field dim 65537 dimIncrement 0", dev(per("P", reg(fields=fld(65537, 0)))), None),
    ("register size 65", dev(per("P", reg()), size=65), None),
    ("field dim 32 x 1 bit fills 32 bits", dev(per("P", reg(fields=fld(32, 1)))), (1, 32)),
    ("size 64, field dim 64 to bit 63", dev(per("P", reg(fields=fld(64, 1))), size=64), (1, 64)),
    ("nested 10 x 10 x 10 registers", dev(per("P", cl(cl(reg(10), 10, "B"), 10))), (1000, 0)),
]
tmp = Path(tempfile.mkdtemp())
bad = []
for label, xml, expect in CASES:
    path = tmp / "c.svd"
    path.write_text(xml, encoding="utf-8")
    t0 = time.perf_counter()
    try:
        d = svd.load_svd(path)
        got = (sum(len(p.registers) for p in d.peripherals), sum(len(r.fields) for p in d.peripherals
                                                               for r in p.registers))
        if expect is None:
            bad.append((label, f"loaded {got}, expected SvdError"))
        elif got != expect:
            bad.append((label, f"loaded {got}, expected {expect}"))
    except svd.SvdError:
        if expect is not None:
            bad.append((label, "SvdError on a shape inside the caps"))
    except Exception as exc:  # noqa: BLE001
        bad.append((label, f"escaped {type(exc).__name__}"))
    if time.perf_counter() - t0 > 2:
        bad.append((label, "slow: the cap is not checked before expanding"))
if bad:
    print(f"DEFECT: caps not enforced at the boundary: {bad}")
    sys.exit(1)
print(f"OK: {len(CASES)} nested cap boundaries: over -> SvdError before expansion, at/inside -> exact counts")
sys.exit(0)
