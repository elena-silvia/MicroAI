"""Probe (registers, tampering): hostile SVD XML never reads local files, never hangs and only ever raises SvdError:
external SYSTEM entity, parameter entity, billion-laughs internal entities, a 200k-deep nesting, NUL bytes, UTF-16 BOM
with wrong declared encoding. Exit 0 = correct, 1 = defect."""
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

tmp = Path(tempfile.mkdtemp())
secret = tmp / "secret.txt"
secret.write_text("TOPSECRET-42", encoding="utf-8")
BODY = ("<device schemaVersion=\"1.1\"><vendor>A</vendor><name>A</name><version>1</version><description>d</description>"
        "<peripherals><peripheral><name>P</name><description>{d}</description><baseAddress>0x0</baseAddress>"
        "<registers><register><name>R</name><description>{d}</description><addressOffset>0x0</addressOffset>"
        "<size>0x20</size></register></registers></peripheral></peripherals></device>")
lol = "".join(f'<!ENTITY l{i} "{"&l%d;" % (i - 1) * 10 if i else "lol"}">' for i in range(10))
cases = {
    "external_entity": f'<?xml version="1.0"?><!DOCTYPE device [<!ENTITY e SYSTEM "{secret.as_uri()}">]>'
                       + BODY.format(d="&e;"),
    "parameter_entity": f'<?xml version="1.0"?><!DOCTYPE device [<!ENTITY % p SYSTEM "{secret.as_uri()}"> %p;]>'
                        + BODY.format(d="x"),
    "billion_laughs": f'<?xml version="1.0"?><!DOCTYPE device [{lol}]>' + BODY.format(d="&l9;"),
    "deep_nesting": '<?xml version="1.0"?>' + "<a>" * 200000 + "</a>" * 200000,
    "nul_bytes": '<?xml version="1.0"?>' + BODY.format(d="a\x00b"),
}
bad = []
for name, text in cases.items():
    path = tmp / f"{name}.svd"
    path.write_bytes(text.encode("utf-8"))
    t0 = time.perf_counter()
    try:
        dev = svd.load_svd(path)
        if "TOPSECRET" in repr(dev) or len(repr(dev)) > 2_000_000:
            bad.append((name, "expanded"))
    except svd.SvdError:
        pass
    except Exception as exc:  # noqa: BLE001
        bad.append((name, type(exc).__name__))
    if time.perf_counter() - t0 > 3:
        bad.append((name, "slow"))
path = tmp / "bom.svd"
path.write_bytes('<?xml version="1.0" encoding="ascii"?>'.encode("utf-16") + BODY.format(d="x").encode("utf-16")[2:])
try:
    svd.load_svd(path)
except svd.SvdError:
    pass
except Exception as exc:  # noqa: BLE001
    bad.append(("bom", type(exc).__name__))
if bad:
    print(f"DEFECT: hostile XML not contained: {bad}")
    sys.exit(1)
print(f"OK: {len(cases) + 1} hostile XML files: no file read, no blow-up, only SvdError")
sys.exit(0)
