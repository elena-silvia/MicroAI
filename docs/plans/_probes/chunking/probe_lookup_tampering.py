"""Probe (registers, tampering/entry paths): lookup() on every register of every instance (base and derived) of a
synthetic device returns address = instance base + offset; tampered registers dicts (derivation cycles of length 1-3,
missing target, base peripheral deleted) raise KeyError/ValueError and never hang or answer.
Exit 0 = correct, 1 = defect."""
import copy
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

regs_xml = "".join(f"<register><name>R{i}</name><description>r</description><addressOffset>{hex(4 * i)}</addressOffset>"
                   "<size>0x20</size><fields><field><name>F</name><description>f</description><bitOffset>0</bitOffset>"
                   "<bitWidth>1</bitWidth><access>read-write</access></field></fields></register>" for i in range(5))
ps = ('<peripheral><name>P0</name><description>p</description><groupName>G</groupName><baseAddress>0x40000000'
      f"</baseAddress><registers>{regs_xml}</registers></peripheral>"
      + "".join(f'<peripheral derivedFrom="P0"><name>P{k}</name><description>p</description>'
                f"<baseAddress>{hex(0x40000000 + k * 0x1000)}</baseAddress></peripheral>" for k in range(1, 4)))
XML = ('<?xml version="1.0" encoding="UTF-8"?><device schemaVersion="1.1"><vendor>A</vendor><name>A</name>'
       "<version>1</version><description>d</description><addressUnitBits>8</addressUnitBits><width>32</width>"
       f"<resetValue>0x0</resetValue><resetMask>0xFFFFFFFF</resetMask><peripherals>{ps}</peripherals></device>")
tmp = Path(tempfile.mkdtemp())
(tmp / "a.svd").write_text(XML, encoding="utf-8")
regs = registers.build_registers(svd.load_svd(tmp / "a.svd"), source={"id": "x", "sha256": "0" * 64})
bad = []
snapshot = copy.deepcopy(regs)
for k in range(4):
    for i in range(5):
        try:
            got = registers.lookup(regs, f"P{k}", f"R{i}")
            a = got["address"] if type(got["address"]) is int else int(got["address"], 16)
            if a != 0x40000000 + k * 0x1000 + 4 * i:
                bad.append((f"P{k}.R{i}", hex(a)))
        except Exception as exc:  # noqa: BLE001
            bad.append((f"P{k}.R{i}", type(exc).__name__))
if regs != snapshot:
    bad.append(("mutation", "lookup changed the registers dict"))


def per(d, name):
    return next(p for p in d["peripherals"] if p["name"] == name)


tampers = {}
for n in (1, 2, 3):
    t = copy.deepcopy(regs)
    names = [f"P{k}" for k in range(n)]
    for j, nm in enumerate(names):
        per(t, nm)["derived_from"] = names[(j + 1) % n]
        per(t, nm)["registers"] = []
    tampers[f"cycle{n}"] = (t, "P0")
t = copy.deepcopy(regs)
per(t, "P2")["derived_from"] = "NOPE"
tampers["missing_target"] = (t, "P2")
t = copy.deepcopy(regs)
t["peripherals"] = [p for p in t["peripherals"] if p["name"] != "P0"]
tampers["base_deleted"] = (t, "P1")
for name, (t, inst) in tampers.items():
    try:
        registers.lookup(t, inst, "R0")
        bad.append((name, "answered"))
    except (KeyError, ValueError):
        pass
    except RecursionError:
        bad.append((name, "RecursionError"))
    except Exception as exc:  # noqa: BLE001
        bad.append((name, type(exc).__name__))
if bad:
    print(f"DEFECT: lookup wrong on {len(bad)} cases, e.g. {bad[:4]}")
    sys.exit(1)
print(f"OK: lookup exact on 20 instance registers; {len(tampers)} tampered inputs refused")
sys.exit(0)
