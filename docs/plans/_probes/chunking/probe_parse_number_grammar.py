"""Probe (registers, L1/L2): parse_number accepts exactly 0x-hex, ASCII decimal and #-binary; every other string
(seeded fuzz over a hostile alphabet: unicode digits, underscores, signs, spaces, prefixes) raises SvdError and
nothing else; non-str types are refused. Exit 0 = correct, 1 = defect."""
import random
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
try:
    from ingest import svd
except Exception as exc:  # noqa: BLE001 - report any import failure as a defect line
    print(f"DEFECT: cannot import ingest.svd: {type(exc).__name__}: {exc}")
    sys.exit(1)


def expected(s):
    if re.fullmatch(r"0x[0-9A-Fa-f]+", s):
        return int(s[2:], 16)
    if re.fullmatch(r"[0-9]+", s):
        return int(s)
    if re.fullmatch(r"#[01]+", s):
        return int(s[1:], 2)
    return None


rng = random.Random(20261215)
alphabet = list("0123456789abcdefABCDEFxX#_+-. ") + ["１", "٣", " ", "\n", "e", "o", "b", "Z"]
cases = ["0x1000001C", "#0101", "42", "0", "0x", "#", "", " 1", "1 ", "0x_1", "1_0", "+1", "-0", "0x-1", "１２",
         "٣", "#1x", "0b11", "0o7", "1e2", "0X1F"]
for _ in range(4000):
    n = rng.randint(1, 6)
    head = rng.choice(["", "", "0x", "#", "0X"])
    cases.append(head + "".join(rng.choice(alphabet) for _ in range(n)))
bad = []
for s in cases:
    want = expected(s)
    try:
        got = svd.parse_number(s)
    except svd.SvdError:
        got = "SvdError"
    except Exception as exc:  # noqa: BLE001
        got = f"{type(exc).__name__}"
    if (want is None and got != "SvdError") or (want is not None and (got != want or type(got) is not int)):
        bad.append((s, want, got))
for t in (5, True, 1.0, None, b"0x1", ["1"]):
    try:
        svd.parse_number(t)
        bad.append((repr(t), "refused", "accepted"))
    except (TypeError, ValueError, svd.SvdError):
        pass
    except Exception as exc:  # noqa: BLE001
        bad.append((repr(t), "refused", type(exc).__name__))
if bad:
    print(f"DEFECT: {len(bad)} parse_number cases wrong, e.g. {bad[:3]}")
    sys.exit(1)
print(f"OK: parse_number grammar exact on {len(cases)} strings + 6 non-str types")
sys.exit(0)
