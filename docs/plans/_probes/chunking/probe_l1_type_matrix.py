"""Probe (registers, L1): every public argument of ingest.svd / ingest.registers refuses every wrong type class
(bool-for-int, int-for-path, bytes, None, float, str-for-list, tuple-for-list, dict subclass items, Path in a
str slot) with TypeError/ValueError (SvdError allowed for svd), never coerces, never writes output.
Exit 0 = correct, 1 = defect."""
import hashlib
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
try:
    import yaml
    from ingest import registers, svd
except Exception as exc:  # noqa: BLE001
    print(f"DEFECT: cannot import: {type(exc).__name__}: {exc}")
    sys.exit(1)

XML = """<?xml version="1.0" encoding="UTF-8"?>
<device schemaVersion="1.1"><vendor>ACME</vendor><name>ACME1</name><version>7</version><description>d</description>
<addressUnitBits>8</addressUnitBits><width>32</width><resetValue>0x0</resetValue><resetMask>0xFFFFFFFF</resetMask>
<peripherals><peripheral><name>FOO0</name><description>p</description><groupName>FOO</groupName>
<baseAddress>0x60000000</baseAddress><registers><register><name>CTRL</name><description>r</description>
<addressOffset>0x0</addressOffset><size>0x20</size><fields><field><name>ENA</name><description>f</description>
<bitOffset>0</bitOffset><bitWidth>1</bitWidth><access>read-write</access></field></fields></register></registers>
</peripheral><peripheral derivedFrom="FOO0"><name>FOO1</name><description>p</description>
<baseAddress>0x60010000</baseAddress></peripheral></peripherals></device>"""

tmp = Path(tempfile.mkdtemp())
(tmp / "acme.svd").write_text(XML, encoding="utf-8")
sha = hashlib.sha256((tmp / "acme.svd").read_bytes()).hexdigest()
src = {"id": "acme-svd", "vendor": "acme", "part": "ESP32-S3", "doc_type": "svd", "filename": "acme.svd",
       "status": "ready", "url": "https://example.com/acme.svd", "sha256": sha}
(tmp / "s.yaml").write_text(yaml.safe_dump({"documents": [src]}), encoding="utf-8")
chunk = {"chunk_id": "c1", "doc_id": "d", "vendor": "v", "part": "ESP32-S3", "doc_type": "reference_manual",
         "revision": "1", "page_start": 1, "page_end": 1, "section_path": ["1 FOO Registers"], "chunk_type": "register",
         "text": "Register 1.1. FOO_CTRL_REG (0x0000)\n- FOO_ENA (R/W): x.", "embed_text": "x", "n_tokens": 3,
         "oversize": False, "table_id": None, "register_name": "FOO_CTRL_REG", "register_address": "0x0000",
         "source_sha256": "0" * 64, "parser_version": "p"}
(tmp / "c.jsonl").write_text(json.dumps(chunk) + "\n", encoding="utf-8")
dev = svd.load_svd(tmp / "acme.svd")
regs = registers.build_registers(dev, source=dict(src))
out = tmp / "out"


class D(dict):
    pass


STR_BAD = [None, 0, 1, True, False, 1.0, float("nan"), b"x", bytearray(b"x"), ["x"], ("x",), {"x": 1}]
PATH_BAD = [0, 1, True, False, 1.5, None, b"p", ["p"], {"p": 1}]
DICT_BAD = [None, [], (), "x", 1, True, 1.0, b"x"]
LIST_BAD = ["c.jsonl", (), {"a": 1}, 1, True, b"x", [None], [1], [b"x"], [True]]
calls = []
for b in PATH_BAD:
    calls.append(("load_svd", lambda b=b: svd.load_svd(b), True))
for b in STR_BAD:
    calls.append(("parse_number", lambda b=b: svd.parse_number(b), True))
for b in DICT_BAD + [D()]:
    calls.append(("build_registers.device", lambda b=b: registers.build_registers(b, source=dict(src)), False))
for b in DICT_BAD:
    calls.append(("build_registers.source", lambda b=b: registers.build_registers(dev, source=b), False))
    calls.append(("crosscheck.registers", lambda b=b: registers.crosscheck(b, [chunk], part="ESP32-S3"), False))
    calls.append(("lookup.registers", lambda b=b: registers.lookup(b, "FOO0", "CTRL"), False))
for b in [None, "chunks", (chunk,), {"a": 1}, 1, True, [None], ["x"], [1], [[chunk]]]:
    calls.append(("crosscheck.chunks", lambda b=b: registers.crosscheck(regs, b, part="ESP32-S3"), False))
for b in STR_BAD:
    calls.append(("crosscheck.part", lambda b=b: registers.crosscheck(regs, [chunk], part=b), False))
    calls.append(("lookup.peripheral", lambda b=b: registers.lookup(regs, b, "CTRL"), False))
    calls.append(("lookup.register", lambda b=b: registers.lookup(regs, "FOO0", b), False))
    calls.append(("build_part.part", lambda b=b: registers.build_part(
        b, sources_path=tmp / "s.yaml", raw_dir=tmp, chunk_paths=[tmp / "c.jsonl"], out_dir=out), False))
for name in ("sources_path", "raw_dir", "out_dir"):
    for b in PATH_BAD:
        kw = {"sources_path": tmp / "s.yaml", "raw_dir": tmp, "chunk_paths": [tmp / "c.jsonl"], "out_dir": out}
        kw[name] = b
        calls.append((f"build_part.{name}", lambda kw=kw: registers.build_part("ESP32-S3", **kw), False))
for b in LIST_BAD:
    calls.append(("build_part.chunk_paths", lambda b=b: registers.build_part(
        "ESP32-S3", sources_path=tmp / "s.yaml", raw_dir=tmp, chunk_paths=b, out_dir=out), False))
built = []


def _no_build(*a, **k):  # main() must refuse the argv before any build (and never touch the real data dirs)
    built.append(a)
    raise RuntimeError("build_part reached")


for b in ["--part ESP32-S3", ("--part", "ESP32-S3"), 1, True, b"--all"]:
    def _main(b=b):
        real, registers.build_part = registers.build_part, _no_build
        try:
            return registers.main(b)
        finally:
            registers.build_part = real
    calls.append(("main.argv", _main, False))

bad = []
for name, fn, svd_ok in calls:
    ok = (TypeError, ValueError) + ((svd.SvdError,) if svd_ok else ())
    try:
        res = fn()
        if not (name == "main.argv" and res not in (0, None)):
            bad.append((name, "accepted"))
    except ok:
        pass
    except SystemExit as exc:
        if name != "main.argv" or exc.code == 0:
            bad.append((name, f"SystemExit {exc.code}"))
    except Exception as exc:  # noqa: BLE001
        bad.append((name, type(exc).__name__))
    if out.exists() and any(out.rglob("*.json")):
        bad.append((name, "wrote output"))
        break
if built:
    bad.append(("main.argv", f"build reached {len(built)}x"))
if bad:
    print(f"DEFECT: {len(bad)}/{len(calls)} wrong-type calls not refused cleanly, e.g. {bad[:4]}")
    sys.exit(1)
print(f"OK: {len(calls)} wrong-type calls refused with TypeError/ValueError, nothing written")
sys.exit(0)
