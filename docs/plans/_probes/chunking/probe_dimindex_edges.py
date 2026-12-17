"""Probe (registers, verify A1): dimIndex edge forms. Malformed lists/ranges (empty entry, trailing comma, duplicate,
backwards or negative range, mixed range+list, injected %s, letter range, count mismatch) raise SvdError (an empty <dimIndex/> counts as absent); accepted
forms (letters, spaces around commas, range starting above 0) expand with offset = position * dimIncrement, in register
and field and cluster positions. Exit 0 = correct, 1 = defect."""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
try:
    from ingest import svd
except Exception as exc:  # noqa: BLE001
    print(f"DEFECT: cannot import ingest.svd: {type(exc).__name__}: {exc}")
    sys.exit(1)

tmp = Path(tempfile.mkdtemp())


def dev(regs):
    return ("<device><vendor>A</vendor><name>A</name><version>1</version><size>32</size><resetValue>0</resetValue>"
            "<resetMask>0xFFFFFFFF</resetMask><peripherals><peripheral><name>P</name><baseAddress>0x0</baseAddress>"
            f"<registers>{regs}</registers></peripheral></peripherals></device>")


def reg(dim, idx, inc="4"):
    di = "" if idx is None else f"<dimIndex>{idx}</dimIndex>"
    return f"<register><name>R%s</name><addressOffset>0x10</addressOffset><dim>{dim}</dim><dimIncrement>{inc}</dimIncrement>{di}</register>"


def fld(dim, idx):
    return ("<register><name>R</name><addressOffset>0x0</addressOffset><fields><field><name>F%s</name>"
            f"<dim>{dim}</dim><dimIncrement>2</dimIncrement><dimIndex>{idx}</dimIndex><bitOffset>1</bitOffset>"
            "<bitWidth>1</bitWidth></field></fields></register>")


def clu(dim, idx):
    return (f"<cluster><name>C[%s]</name><dim>{dim}</dim><dimIncrement>0x20</dimIncrement><dimIndex>{idx}</dimIndex>"
            "<addressOffset>0x100</addressOffset><register><name>X</name><addressOffset>0x4</addressOffset></register></cluster>")


def load(body, n=[0]):
    n[0] += 1
    p = tmp / f"c{n[0]}.svd"
    p.write_text(dev(body), encoding="utf-8")
    return svd.load_svd(p)


bad = []
REJECT = [("3", "0,,1"), ("2", "0,1,"), ("2", "1,1"), ("2", "3-2"), ("2", "-1-0"), ("3", "0-1,2"), ("2", "%s,a"),
          ("3", "A-C"), ("3", "0,1"), ("2", "0-2"), ("2", "0;1"), ("2", "a b,c")]
for maker in (reg, fld, clu):
    for dim, idx in REJECT:
        try:
            load(maker(dim, idx))
            bad.append((maker.__name__, dim, idx, "accepted"))
        except svd.SvdError:
            pass
        except Exception as exc:  # noqa: BLE001
            bad.append((maker.__name__, dim, idx, type(exc).__name__))
ok = {
    ("reg", "A,B,C"): [("RA", 0x10), ("RB", 0x14), ("RC", 0x18)],
    ("reg", " 7 , 3 ,9"): [("R7", 0x10), ("R3", 0x14), ("R9", 0x18)],
    ("reg", "4-6"): [("R4", 0x10), ("R5", 0x14), ("R6", 0x18)],
}
for (_, idx), want in ok.items():
    try:
        got = [(r.name, r.offset) for r in load(reg("3", idx)).peripherals[0].registers]
        if got != want:
            bad.append(("reg", idx, got))
    except Exception as exc:  # noqa: BLE001
        bad.append(("reg", idx, type(exc).__name__, str(exc)[:60]))
try:
    fs = [(f.name, f.bit_offset) for f in load(fld("3", "4-6")).peripherals[0].registers[0].fields]
    if fs != [("F4", 1), ("F5", 3), ("F6", 5)]:
        bad.append(("fld", fs))
    rs = [(r.name, r.offset) for r in load(clu("2", "1,3")).peripherals[0].registers]
    if [(n.replace("_", ""), o) for n, o in rs] != [("C1X", 0x104), ("C3X", 0x124)]:
        bad.append(("clu", rs))
except Exception as exc:  # noqa: BLE001
    bad.append(("accepted forms", type(exc).__name__, str(exc)[:60]))
if bad:
    print(f"DEFECT: dimIndex edge forms: {bad[:6]}")
    sys.exit(1)
print(f"OK: {3 * len(REJECT)} malformed dimIndex forms raise SvdError; 5 accepted forms expand by position")
sys.exit(0)
