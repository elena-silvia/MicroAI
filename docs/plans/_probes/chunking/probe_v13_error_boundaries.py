"""Probe (registers, verify attempt 2, V1-3 fix): error kinds and messages at the crosscheck/lookup boundary. An
unknown peripheral or register in lookup is a KeyError with close matches (also through a derived instance); a
malformed registers dict (bad offset, non-str name, missing base_address on the instance) is a ValueError that names
the peripheral/register; a malformed chunk is a ValueError that names the chunk id ('?' when it has none); a valid
dict still matches. Exit 0 = correct, 1 = defect."""
import copy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
try:
    from ingest import registers as R
except Exception as exc:  # noqa: BLE001
    print(f"DEFECT: cannot import ingest.registers: {type(exc).__name__}: {exc}")
    sys.exit(1)

GOOD = {"source": {"id": "x"}, "counts": {}, "peripherals": [
    {"name": "UART0", "group": "UART", "base_address": "0x60000000", "derived_from": None, "description": "",
     "registers": [{"name": "CONF0", "offset": "0x0020", "size": 32, "access": "read-write", "reset_value": "0x0",
                    "reset_mask": "0xFFFFFFFF", "description": "", "alternate_group": None, "citations": [],
                    "fields": [{"name": "PARITY", "bit_offset": 0, "bit_width": 1, "bits": "0",
                                "access": "read-write", "reset": 0, "description": "", "enums": [],
                                "modified_write_values": None}]}]},
    {"name": "UART1", "group": None, "base_address": "0x60010000", "derived_from": "UART0", "description": "",
     "registers": []}]}
CHUNK = {"chunk_id": "c1", "doc_id": "d", "revision": "1", "page_start": 1, "page_end": 1, "chunk_type": "register",
         "register_name": "UART_CONF0_REG", "register_address": "0x0020", "section_path": ["s"],
         "text": "- UART_PARITY (R/W): x", "part": "ESP32-S3"}
bad = []


def expect(label, fn, exc_type, *needles):
    try:
        fn()
        bad.append((label, "no error"))
    except exc_type as exc:
        if type(exc) is not exc_type:
            bad.append((label, f"{type(exc).__name__} instead of {exc_type.__name__}"))
        elif not all(s in str(exc) for s in needles):
            bad.append((label, f"message {str(exc)[:80]!r} lacks {needles}"))
    except Exception as exc:  # noqa: BLE001
        bad.append((label, f"{type(exc).__name__}: {str(exc)[:60]}"))


snapshot = copy.deepcopy(GOOD)
if R.crosscheck(GOOD, [CHUNK], part="ESP32-S3")[1]["counts"]["match"] != 1:
    bad.append(("valid", "no match"))
if R.lookup(GOOD, "UART1", "CONF0")["address"] != "0x60010020":
    bad.append(("valid lookup", "wrong address"))
expect("unknown peripheral", lambda: R.lookup(GOOD, "UART9", "CONF0"), KeyError, "UART9", "UART0")
expect("unknown register", lambda: R.lookup(GOOD, "UART0", "CONF9"), KeyError, "CONF9", "CONF0")
expect("unknown register via derived", lambda: R.lookup(GOOD, "UART1", "CONF9"), KeyError, "CONF9", "CONF0")


def mutated(fn):
    d = copy.deepcopy(GOOD)
    fn(d)
    return d


bad_offset = mutated(lambda d: d["peripherals"][0]["registers"][0].__setitem__("offset", "0xZZ"))
bool_offset = mutated(lambda d: d["peripherals"][0]["registers"][0].__setitem__("offset", True))
none_name = mutated(lambda d: d["peripherals"][0].__setitem__("name", None))
no_base = mutated(lambda d: d["peripherals"][1].pop("base_address"))
for label, d, needles in (("bad offset", bad_offset, ("UART0", "offset")), ("bool offset", bool_offset, ("UART0",)),
                          ("None name", none_name, ("peripheral #0",))):
    expect(f"crosscheck {label}", lambda d=d: R.crosscheck(d, [CHUNK], part="ESP32-S3"), ValueError, *needles)
    expect(f"lookup {label}", lambda d=d: R.lookup(d, "UART1", "CONF0"), ValueError, *needles)
expect("lookup no base_address", lambda: R.lookup(no_base, "UART1", "CONF0"), ValueError, "UART1", "base_address")
for label, mut, needles in (
        ("no chunk_type", lambda c: c.pop("chunk_type"), ("'c1'", "chunk_type")),
        ("no id, no type", lambda c: (c.pop("chunk_id"), c.pop("chunk_type")), ("'?'",)),
        ("page_start str", lambda c: c.__setitem__("page_start", "1"), ("'c1'", "page")),
        ("section_path None", lambda c: c.__setitem__("section_path", None), ("'c1'", "section_path")),
        ("register_name empty", lambda c: c.__setitem__("register_name", ""), ("'c1'", "register_name"))):
    c = dict(CHUNK)
    mut(c)
    expect(f"chunk {label}", lambda c=c: R.crosscheck(GOOD, [c], part="ESP32-S3"), ValueError, *needles)
if GOOD != snapshot:
    bad.append(("inputs", "mutated"))
if bad:
    print(f"DEFECT: crosscheck/lookup error boundary: {bad}")
    sys.exit(1)
print("OK: lookup KeyError (close matches) vs ValueError (malformed, located); chunk errors name the chunk id")
sys.exit(0)
