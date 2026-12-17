"""Probe (registers, verify 3 A33, N-1, AC1/AC2): inherited resetValue/resetMask from device, peripheral or cluster
defaults is masked to the register size for 8-, 16-, 32- and 64-bit registers (size own, or inherited from a cluster).
An own value or mask that fits is kept and combines with a masked inherited one; an own too-wide value or mask raises
SvdError (CR-2). A 64-bit register under 32-bit defaults is not widened (upper fields reset null). registers.json
carries the masked numbers and field resets. Exit 0 = correct, 1 = defect."""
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

TMP = Path(tempfile.mkdtemp())


def props(size=None, rv=None, rm=None) -> str:
    return "".join(f"<{t}>{v}</{t}>" for t, v in (("size", size), ("resetValue", rv), ("resetMask", rm))
                   if v is not None)


def load(dev="", per="", cl="", reg="", in_cluster=False, fields=(("LO", 0, 8),)):
    fl = "".join(f"<field><name>{n}</name><bitOffset>{o}</bitOffset><bitWidth>{w}</bitWidth></field>"
                 for n, o, w in fields)
    r = f"<register><name>R</name><addressOffset>0x0</addressOffset>{reg}<fields>{fl}</fields></register>"
    if in_cluster:
        r = f"<cluster><name>C</name><addressOffset>0x10</addressOffset>{cl}{r}</cluster>"
    xml = ("<device><vendor>A</vendor><name>A</name><version>1</version>" + dev + "<peripherals><peripheral>"
           f"<name>P</name><baseAddress>0x40000000</baseAddress>{per}<registers>{r}</registers></peripheral>"
           "</peripherals></device>")
    p = TMP / "a.svd"
    p.write_text(xml, encoding="utf-8")
    dv = svd.load_svd(p)
    return dv, registers.build_registers(dv, source={"id": "a", "sha256": "0" * 64})


bad, n = [], 0
WV, WM = 0xFEDCBA9876543210, 0xFFFFFFFFFFFFFFFF
for size in (8, 16, 32, 64):
    full = (1 << size) - 1
    for level in ("device", "peripheral", "cluster"):
        for own in ("none", "value", "mask"):
            lv = {"device": "", "peripheral": "", "cluster": ""}
            lv[level] = props(rv=hex(WV), rm=hex(WM))
            reg = props(size=size)
            want_v, want_m = WV & full, WM & full
            if own == "value":
                reg += props(rv=hex(0x5A)); want_v = 0x5A
            elif own == "mask":
                reg += props(rm=hex(0xF0)); want_m = 0xF0
            n += 1
            try:
                dv, js = load(dev=props(size=32) + lv["device"], per=lv["peripheral"], cl=lv["cluster"], reg=reg,
                              in_cluster=level == "cluster")
            except Exception as exc:  # noqa: BLE001
                bad.append((size, level, own, type(exc).__name__, str(exc)[:60]))
                continue
            r = dv.peripherals[0].registers[0]
            jr = js["peripherals"][0]["registers"][0]
            lo = jr["fields"][0]["reset"]
            want_lo = (want_v & 0xFF) if want_m & 0xFF == 0xFF else None
            if (r.size, r.reset_value, r.reset_mask) != (size, want_v, want_m) or \
                    (int(jr["reset_value"], 16), int(jr["reset_mask"], 16), lo) != (want_v, want_m, want_lo):
                bad.append((size, level, own, hex(r.reset_value), hex(r.reset_mask), jr["reset_value"], lo))
# size inherited from the cluster, defaults from the device
n += 1
dv, js = load(dev=props(size=32, rv="0xFFFFFFFF", rm="0xFFFFFFFF"), cl=props(size=8), in_cluster=True)
r = dv.peripherals[0].registers[0]
if (r.size, r.reset_value, r.reset_mask) != (8, 0xFF, 0xFF):
    bad.append(("cluster size", r.size, hex(r.reset_value), hex(r.reset_mask)))
# 64-bit register under 32-bit device defaults: not widened; an upper field is undefined
n += 1
dv, js = load(dev=props(size=32, rv="0xFFFFFFFF", rm="0xFFFFFFFF"), reg=props(size=64),
              fields=(("LO", 0, 8), ("HI", 56, 8)))
jr = js["peripherals"][0]["registers"][0]
if (int(jr["reset_value"], 16), int(jr["reset_mask"], 16), [f["reset"] for f in jr["fields"]]) != \
        (0xFFFFFFFF, 0xFFFFFFFF, [0xFF, None]):
    bad.append(("64 under 32", jr["reset_value"], jr["reset_mask"], [f["reset"] for f in jr["fields"]]))
# own too wide still raises, inherited from any level
for size in (8, 16, 32):
    for tag in ("rv", "rm"):
        n += 1
        try:
            load(dev=props(size=32, rv="0"), reg=props(size=size, **{tag: hex(1 << size)}))
            bad.append(("own too wide accepted", size, tag))
        except svd.SvdError:
            pass
        except Exception as exc:  # noqa: BLE001
            bad.append(("own too wide", size, tag, type(exc).__name__))
if bad:
    print(f"DEFECT: inherited reset/mask sizes: {len(bad)} of {n} wrong, e.g. {bad[:4]}")
    sys.exit(1)
print(f"OK: inherited reset/mask sizes: {n} cases (8/16/32/64-bit x device/peripheral/cluster x own) correct")
