"""Probe (registers, verify A2, L3): per-field reset under every resetMask coverage: full -> the field's bits, none ->
null, partial -> null (never a guessed value) while the register keeps reset_value and reset_mask, so nothing is lost;
no reset at any level -> mask 0, every field null. lookup on cluster registers (dim cluster, dim register inside a dim
cluster) of a base and of a derived peripheral gives base + cluster offset + register offset. Exit 0 = correct, 1 = defect."""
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

F = lambda n, o, w: f"<field><name>{n}</name><bitOffset>{o}</bitOffset><bitWidth>{w}</bitWidth></field>"
FIELDS = F("FULL", 0, 4) + F("NONE", 8, 4) + F("PART", 14, 4) + F("TOP", 28, 4)
XML = ("<device><vendor>A</vendor><name>A</name><version>1</version><size>32</size><peripherals>"
       "<peripheral><name>P0</name><groupName>P</groupName><baseAddress>0x40000000</baseAddress><registers>"
       "<register><name>R</name><addressOffset>0x0</addressOffset><resetValue>0xA000C70B</resetValue>"
       f"<resetMask>0xF000C00F</resetMask><fields>{FIELDS}</fields></register>"
       f"<register><name>U</name><addressOffset>0x4</addressOffset><fields>{FIELDS}</fields></register>"
       "<cluster><name>CH[%s]</name><dim>3</dim><dimIncrement>0x10</dimIncrement><addressOffset>0x100</addressOffset>"
       "<register><name>CFG</name><addressOffset>0x4</addressOffset><resetValue>0</resetValue></register>"
       "<register><name>M%s</name><dim>2</dim><dimIncrement>4</dimIncrement><addressOffset>0x8</addressOffset>"
       "<resetValue>0</resetValue></register></cluster>"
       "</registers></peripheral>"
       '<peripheral derivedFrom="P0"><name>P1</name><baseAddress>0x40010000</baseAddress></peripheral>'
       "</peripherals></device>")
bad = []
path = Path(tempfile.mkdtemp()) / "a.svd"
path.write_text(XML, encoding="utf-8")
try:
    regs = registers.build_registers(svd.load_svd(path), source={"id": "a", "sha256": "0" * 64})
    by = {r["name"]: r for r in regs["peripherals"][0]["registers"]}
    r = {f["name"]: f["reset"] for f in by["R"]["fields"]}
    if r != {"FULL": 0xB, "NONE": None, "PART": None, "TOP": 0xA}:
        bad.append(("R field resets", r))
    if int(by["R"]["reset_value"], 16) != 0xA000C70B or int(by["R"]["reset_mask"], 16) != 0xF000C00F:
        bad.append(("R register reset kept", by["R"]["reset_value"], by["R"]["reset_mask"]))
    u = {f["name"]: f["reset"] for f in by["U"]["fields"]}
    if set(u.values()) != {None} or int(by["U"]["reset_mask"], 16) != 0:
        bad.append(("U no reset anywhere", u, by["U"]["reset_mask"]))
    want = {("P0", "CH0_CFG"): 0x40000104, ("P0", "CH2_CFG"): 0x40000124, ("P0", "CH1_M1"): 0x4000011C,
            ("P1", "CH2_M0"): 0x40010128, ("P1", "CH0_CFG"): 0x40010104}
    for (per, name), addr in want.items():
        got = registers.lookup(regs, per, name)
        if int(got["address"], 16) != addr:
            bad.append(("lookup", per, name, got["address"]))
    try:
        registers.lookup(regs, "P1", "CH3_CFG")
        bad.append(("lookup CH3_CFG", "found"))
    except KeyError:
        pass
except Exception as exc:  # noqa: BLE001
    bad.append((type(exc).__name__, str(exc)[:100]))
if bad:
    print(f"DEFECT: reset mask / cluster lookup: {bad[:5]}")
    sys.exit(1)
print("OK: field reset full/none/partial/undefined correct (partial -> null, register keeps value+mask); "
      "5 cluster lookups on base and derived exact")
sys.exit(0)
